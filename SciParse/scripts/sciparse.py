#!/usr/bin/env python3
"""Extract auditable research PDF blocks. Python 3.10+."""
import argparse
from collections import Counter
from contextlib import ExitStack, closing
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import shutil
from statistics import median
import subprocess
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET


def box(items):
    return [min(b[0] for b in items), min(b[1] for b in items),
            max(b[2] for b in items), max(b[3] for b in items)]


def clean(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold()
                   if c.isalnum())


def word_lines(words):
    """Split geometric rows at large blank gaps; retain word coordinates."""
    rows = []
    for word in sorted(words, key=lambda w: ((w["bbox"][1] + w["bbox"][3]) / 2, w["bbox"][0])):
        b = word["bbox"]
        center = (b[1] + b[3]) / 2
        if not rows or center - rows[-1][0] > max(2.5, (b[3] - b[1]) * .29):
            rows.append((center, []))
        rows[-1][1].append(word)
    lines = []
    for _, row in rows:
        groups = []
        for word in sorted(row, key=lambda w: w["bbox"][0]):
            gap = max(14, (word.get("size") or 10) * 1.65)
            if not groups or word["bbox"][0] - groups[-1][-1]["bbox"][2] > gap:
                groups.append([])
            groups[-1].append(word)
        for group in groups:
            chunks = [group[0]["text"]]
            for prev, current in zip(group, group[1:]):
                gap = current["bbox"][0] - prev["bbox"][2]
                if gap > max(0.9, (current.get("size") or 10) * .11):
                    chunks.append(" ")
                chunks.append(current["text"])
            lines.append({"text": "".join(chunks), "bbox": box([w["bbox"] for w in group]),
                          "words": group, "type": "text"})
    return lines


def native_lines(page):
    words = page.extract_words(x_tolerance_ratio=.12, return_chars=True, expand_ligatures=False, split_at_punctuation=False)
    result = []
    for w in words:
        chars = w["chars"]
        entry = {"text": w["text"], "bbox": [w["x0"], w["top"], w["x1"], w["bottom"]],
                 "size": round(median(c["size"] for c in chars), 2),
                 "fonts": sorted({c["fontname"] for c in chars}),
                 "upright": w["upright"]}
        styles = {(c["fontname"], round(c["size"], 2)) for c in chars}
        if len(styles) > 1:
            entry["spans"] = [
                {"text": c["text"], "font": c["fontname"], "size": round(c["size"], 2),
                 "baseline": round(page.height - c["matrix"][5], 2),
                 "bbox": [c["x0"], c["top"], c["x1"], c["bottom"]]} for c in chars
            ]
        result.append(entry)
    upright = word_lines([w for w in result if w["upright"]])
    rotated = [{"text": w["text"], "bbox": w["bbox"], "words": [w], "type": "side_text"}
               for w in result if not w["upright"]]
    return upright + rotated


def tables_on(page):
    output = []
    for table in page.find_tables():
        values = table.extract()
        if len(values) < 2 or len(values[0]) < 2 or sum(bool(v) for row in values for v in row) < 4:
            continue
        rows = [[{"text": v, "bbox": list(b) if b is not None else None}
                 for v, b in zip(values[i], row.cells)] for i, row in enumerate(table.rows)]
        output.append({"type": "table", "text": "\n".join(
            "\t".join(v or "" for v in row) for row in values),
            "bbox": list(table.bbox), "rows": rows, "words": []})
    return output


def midpoint(item):
    _, top, _, bottom = item["bbox"]
    return (top + bottom) / 2


def gutter(lines, width):
    """Find a persistent open strip supported by aligned text on both sides."""
    lines = [line for line in lines if line["type"] == "text"]
    best = None
    if len(lines) < 6:
        return best
    pad = max(5, width * .009)
    for x in range(int(width * .18), int(width * .83), max(2, int(width / 150))):
        left, right, crossing = [], [], []
        for line in lines:
            x0, _, x1, _ = line["bbox"]
            (left if x1 <= x - pad else right if x0 >= x + pad else crossing).append(line)
        if min(len(left), len(right)) < 3 or len(crossing) > len(lines) * .23:
            continue
        left_y, right_y = [midpoint(l) for l in left], [midpoint(l) for l in right]
        lo, hi = max(min(left_y), min(right_y)), min(max(left_y), max(right_y))
        if min(sum(lo - 8 <= y <= hi + 8 for y in ys) for ys in [left_y, right_y]) < 3:
            continue
        edge = min(l["bbox"][0] for l in right) - max(l["bbox"][2] for l in left)
        # Prefer stable starts over divisions caused by labels or inline whitespace.
        right_start = median(r["bbox"][0] for r in right)
        aligned = sum(abs(l["bbox"][0] - right_start) <= 10 for l in right)
        if aligned < max(3, len(right) * .45):
            continue
        score = (min(len(left), len(right)) - 2 * len(crossing), aligned, edge)
        if best is None or score > best[0]:
            best = score, x
    return best


def layout(items, width, depth=0):
    ordered = sorted(items, key=lambda l: (l["bbox"][1], l["bbox"][0]))
    detected = gutter(ordered, width) if depth < 2 else None
    if not detected:
        return ordered, []
    _, x = detected
    out, gutters, band = [], [x], []

    def flush():
        for side in ([l for l in band if l["bbox"][2] <= x],
                     [l for l in band if l["bbox"][2] > x]):
            result, sub = layout(side, width, depth + 1)
            out.extend(result)
            gutters.extend(sub)
        band.clear()

    for item in ordered:
        x0, _, x1, _ = item["bbox"]
        if x0 < x < x1:
            flush()
            item["spans_gutter"] = True
            out.append(item)
        else:
            band.append(item)
    flush()
    return out, sorted(set(gutters))


def margin_key(line, height):
    if line["bbox"][1] < height * .09:
        edge = "header"
    elif line["bbox"][3] > height * .92:
        edge = "footer"
    else:
        return None
    text = " ".join(line["text"].lower().split())
    if re.fullmatch(r"(?:page\s+)?\d+(?:\s+of\s+\d+)?", text):
        text = re.sub(r"\d+", "#", text)
    # Match the same running label at roughly the same position.
    return edge, text, round(line["bbox"][0] / 12), round(line["bbox"][1] / 8)


NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)(?:\.|\))?\s+(\D.+)$")
STANDARD = re.compile(r"^(abstract|introduction|background|methods?|materials and methods|results|discussion|conclusions?|references|bibliography|acknowledg\w+|appendix(?:\s+[A-Z])?|摘要|引言|方法|结果|讨论|结论|参考文献)\s*[:：.]?$", re.I)
CAPTION = re.compile(r"^(?:(?:figure|fig\.?|table)\s+\d+[a-z]?\s*[:.：]|[图表]\s*\d+\s*[:：])", re.I)
FOOTNOTE = re.compile(r"^(?:\d{1,2}(?:[.)]|\s)|[*†‡§])")
MANGLED = re.compile(r"\(cid:\d+\)|\ufffd|[\x00-\x08\ue000-\uf8ff]")


def classify(line, page, size, reference_section):
    text = line["text"].strip()
    if CAPTION.match(text):
        return "caption", None
    if re.search(r"\(\d+(?:\.\d+)*\)\s*$", text) and re.search(r"[=∑∫±≤≥]", text):
        return "equation", None
    measured = [w["size"] for w in line["words"] if w.get("size")]
    font_size = median(measured) if measured else size
    bold = any("bold" in f.lower() for w in line["words"] for f in w.get("fonts", []))
    number = NUMBERED.match(text)
    heading_style = bold or font_size >= size * 1.12
    if STANDARD.fullmatch(text):
        return "heading", 1
    if page["page"] == 1 and line["bbox"][1] < page["height"] * .24 and font_size >= size * 1.5:
        return "title", None
    if len(text) <= 105 and number and heading_style:
        return "heading", number[1].count(".") + 1
    if len(text) <= 85 and heading_style and not text.endswith((".", ",", ";")) and not reference_section:
        return "heading", 1
    if line["bbox"][1] > page["height"] * .69 and font_size < size * .91 and FOOTNOTE.match(text):
        return "footnote", None
    return ("reference" if reference_section else "text"), None


def pdfium_read(doc, index, bounds=None, height=None):
    with closing(doc[index]) as page, closing(page.get_textpage()) as text:
        if bounds is None:
            return text.get_text_bounded()
        x0, y0, x1, y1 = bounds
        return text.get_text_bounded(left=x0-.7, bottom=height-y1-.7, right=x1+.7, top=height-y0+.7)


def verify_regions(doc, page, deadline, budget=8):
    if doc is None or page["rotation"] or any(page["origin"]):
        return
    checked = []
    for line in page["blocks"]:
        suspect = bool(MANGLED.search(line["text"]))
        if (not suspect and not line.get("spans_gutter")) or line["type"] not in ("text", "title", "heading"):
            continue
        if len(checked) == budget or time.monotonic() >= deadline:
            page["warnings"].append("Independent region check stopped at region or time limit")
            break
        try:
            alt = pdfium_read(doc, page["page"] - 1, line["bbox"], page["height"]).strip()
        except (ValueError, RuntimeError, IndexError) as exc:
            page["warnings"].append(f"Independent region check unavailable: {exc}")
            break
        a, b = clean(line["text"]), clean(alt)
        ratio = SequenceMatcher(None, a, b, autojunk=False).ratio()
        agrees = (ratio >= .93 and not suspect and
                  re.sub(r"\s+", "", line["text"]) == re.sub(r"\s+", "", alt))
        check = {"block_id": line["id"], "similarity": round(ratio, 3),
                 "status": "agrees" if agrees else "review", "pdfium_text": alt}
        checked.append(check)
        if check["status"] == "review":
            line["needs_visual_review"] = True
    page["cross_checks"] = checked


def scan_ocr(image, width, height, command, language, timeout):
    tsv = subprocess.run([command, str(image), "stdout", "-l", language, "tsv"],
                         capture_output=True, text=True, check=True, timeout=timeout).stdout
    import csv
    rows = []
    with image.open("rb") as stream:
        stream.seek(16)
        px = int.from_bytes(stream.read(4), "big")
        py = int.from_bytes(stream.read(4), "big")
    for row in csv.DictReader(tsv.splitlines(), delimiter="\t"):
        if row["level"] == "5" and row["text"] and row["text"].strip():
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            rows.append({"text": row["text"], "bbox": [x*width/px, y*height/py,
                         (x+w)*width/px, (y+h)*height/py],
                         "ocr_confidence": float(row["conf"])})
    return word_lines(rows)


def poppler_pages(pdf, executable, first, last, timeout):
    proc = subprocess.run([executable, "-f", str(first), "-l", str(last), "-r", "72",
                           "-cropbox", "-bbox-layout", str(pdf), "-"], check=True,
                          capture_output=True, timeout=timeout)
    root = ET.fromstring(proc.stdout)
    for p in root.findall(".//{*}page"):
        words = [{"text": w.text or "", "bbox": [float(w.attrib[key])
                   for key in ("xMin", "yMin", "xMax", "yMax")]}
                 for w in p.findall(".//{*}word")]
        yield float(p.attrib["width"]), float(p.attrib["height"]), word_lines(words)


def page_record(number, width, height, lines, engine, label=None, rotation=0, origin=(0, 0)):
    return {"page": number, "page_label": label, "width": width, "height": height,
            "rotation": rotation, "origin": list(origin), "engine": engine, "blocks": lines,
            "warnings": [], "cross_checks": [], "features": {}}


def extract(pdf, first=1, last=None, max_seconds=180, ocr_lang="eng", mode="enhanced",
            pdftotext=None, tesseract=None, pdftoppm=None):
    start = time.monotonic()
    deadline = start + max_seconds
    result = {"schema_version": 1, "source": str(pdf), "status": "failed",
              "coordinate_system": "points, displayed page, top-left; origin offset normalized",
              "pages": [], "warnings": [], "sections": [], "possible_continuations": []}
    if not pdf.is_file():
        result["warnings"].append("missing_source")
        return result
    with pdf.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    result["sha256"] = digest.hexdigest()
    poppler = pdftotext or shutil.which("pdftotext")
    ocr = tesseract or shutil.which("tesseract")
    renderer = pdftoppm or shutil.which("pdftoppm")
    with ExitStack() as stack:
        try:
            import pypdfium2
            alt = stack.enter_context(pypdfium2.PdfDocument(pdf))
        except (ImportError, OSError, RuntimeError, ValueError):
            alt = None
        try:
            import pdfplumber
            from pdfminer.pdfdocument import PDFPasswordIncorrect
            doc = stack.enter_context(pdfplumber.open(pdf))
            count = len(doc.pages)
        except ImportError:
            doc, count = None, len(alt) if alt is not None else None
        except Exception as exc:
            cause = exc.__cause__ or exc.__context__ or exc
            if isinstance(cause, PDFPasswordIncorrect):
                result["warnings"].append("encrypted_pdf: a valid password is required")
                return result
            doc, count = None, len(alt) if alt is not None else None
            result["warnings"].append(f"pdfplumber could not open source: {exc}")
        if doc is None and poppler is None:
            result["warnings"].append("No usable PDF extraction engine; install pdfplumber or provide pdftotext")
            return result

        end = min(last or count or (first + 999), count or (first + 999))
        result["page_count"] = count
        if doc is None:
            if last is None and count is None:
                result["warnings"].append("Page count unavailable; fallback bounded to 1000 pages per call")
            try:
                for i, (w, h, lines) in enumerate(poppler_pages(pdf, poppler, first, end,
                                                               max(1, deadline-time.monotonic())), first):
                    page = page_record(i, w, h, lines, "poppler")
                    page["features"]["ocr_candidate_no_text"] = not lines
                    result["pages"].append(page)
            except (OSError, subprocess.SubprocessError, ET.ParseError, ValueError) as exc:
                reason = getattr(exc, "stderr", None)
                result["warnings"].append(f"Poppler failed: {reason.decode(errors='replace').strip() if reason else exc}")
        else:
            for index in range(first - 1, end):
                if time.monotonic() >= deadline:
                    result["warnings"].append(f"Time limit before PDF page {index + 1}")
                    break
                result["pages"].append(read_page(doc.pages[index], mode, poppler, pdf, deadline))
        for p in result["pages"]:
            if alt is not None and hasattr(alt, "get_page_label"):
                p["page_label"] = alt.get_page_label(p["page"] - 1) or None
            if mode == "enhanced" and (p["features"].get("scan_candidate")
                                       or p["features"].get("ocr_candidate_no_text")):
                try_ocr(p, pdf, alt, renderer, ocr, ocr_lang, deadline)
        if mode == "baseline":
            usable = any(p["blocks"] for p in result["pages"])
        else:
            organize(result, alt, deadline, whole_document=first == 1 and last is None)
            usable = any(p["blocks"] for p in result["pages"])
        if usable:
            result["status"] = "partial" if (result["warnings"] or any(
                p["warnings"] or not p["blocks"] for p in result["pages"])) else "ok"
        else:
            result["warnings"].append("No readable text in selected pages")
    return result


def read_page(page, mode, poppler, pdf, deadline):
    p = page_record(page.page_number, page.width, page.height, [], "pdfplumber",
                    page.page_obj.attrs.get("Label"), page.rotation, page.bbox[:2])
    try:
        if mode == "baseline":
            p["blocks"] = [{"text": line["text"], "bbox": [line["x0"], line["top"],
                            line["x1"], line["bottom"]], "type": "text"}
                           for line in page.extract_text_lines(return_chars=False)]
        else:
            p["blocks"] = native_lines(page)
            dx, dy = page.bbox[:2]
            p["raw_chars"] = "".join(c["text"] for c in page.chars)
            images = [[round(i["x0"]-dx,3),round(i["top"]-dy,3),
                       round(i["x1"]-dx,3),round(i["bottom"]-dy,3)] for i in page.images]
            # A scanned paper can have a digital copyright footer on every page.
            # Count characters inside the body of the dominant image, not its margins.
            scan = False
            for x0,y0,x1,y1 in images:
                if (x1-x0)*(y1-y0) < .30*page.width*page.height:
                    continue
                interior = sum(x0 < (c["x0"]+c["x1"])/2-dx < x1 and
                               y0 < (c["top"]+c["bottom"])/2-dy < y1 for c in page.chars)
                if len(page.chars)<15 or ((x1-x0)*(y1-y0)>.65*page.width*page.height
                                          and interior<15 and len(page.chars)<120):
                    scan = True
                    break
            p["features"] = {"image_count":len(images), "image_regions":images,
                             "native_char_count":len(page.chars), "scan_candidate":scan}
            if len(page.edges) and time.monotonic() < deadline:
                p["blocks"].extend(tables_on(page))
    except Exception as exc:
        p["warnings"].append(f"Page extraction incomplete: {exc}")
        if not p["blocks"] and poppler and time.monotonic() < deadline:
            try:
                w, h, lines = next(poppler_pages(pdf, poppler, p["page"], p["page"],
                                                max(1, deadline-time.monotonic())))
                p.update(width=w, height=h, origin=[0, 0], blocks=lines, engine="poppler")
            except (OSError, subprocess.SubprocessError, ET.ParseError, StopIteration, ValueError) as alt_exc:
                p["warnings"].append(f"Page fallback failed: {alt_exc}")
    return p


def try_ocr(page, pdf, alt, renderer, command, language, deadline):
    if not command or (alt is None and not renderer) or time.monotonic() >= deadline:
        page["warnings"].append("Scan candidate; OCR unavailable or time exhausted")
        return
    try:
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "page.png"
            if alt is not None:
                with closing(alt[page["page"] - 1]) as source, closing(source.render(scale=2.5)) as bitmap:
                    bitmap.to_pil().save(image)
            else:
                number = str(page["page"])
                subprocess.run([renderer, "-png", "-r", "180", "-cropbox", "-singlefile",
                                "-f", number, "-l", number, str(pdf), str(image.with_suffix(""))],
                               capture_output=True, check=True, timeout=max(1, deadline-time.monotonic()))
            blocks = scan_ocr(image, page["width"], page["height"], command, language,
                              max(1, min(45, deadline-time.monotonic())))
        if blocks:
            page["native_blocks_before_ocr"] = page["blocks"]
            page["blocks"] = blocks
            page["origin"] = [0, 0]
            page["engine"] = "tesseract"
            page["warnings"].append("OCR transcription; verify quotations and small symbols against the image")
        else:
            page["warnings"].append("OCR found no readable text")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        page["warnings"].append(f"OCR failed: {exc}")


def organize(result, alt, deadline, whole_document):
    pages = result["pages"]
    sizes = []
    repeated = Counter()
    for page in pages:
        dx, dy = page["origin"]
        keys = set()
        for line in page["blocks"]:
            regions = [line, *line["words"]]
            regions.extend(s for w in line["words"] for s in w.get("spans", []))
            regions.extend(cell for row in line.get("rows", []) for cell in row if cell["bbox"])
            for item in regions:
                x0, y0, x1, y1 = item["bbox"]
                item["bbox"] = [round(x0-dx, 3), round(y0-dy, 3), round(x1-dx, 3), round(y1-dy, 3)]
            key = margin_key(line, page["height"])
            if key and line["type"] == "text":
                keys.add(key)
            sizes.extend(w["size"] for w in line["words"] if w.get("size"))
        repeated.update(keys)
    body_size = median(sizes) if sizes else 10
    active_section = None
    reference_section = False
    prior = None
    for page in pages:
        tables = [l for l in page["blocks"] if l["type"] == "table"]
        margins, body = [], []
        for line in page["blocks"]:
            key = margin_key(line, page["height"])
            if line["type"] == "text" and key and (
                    repeated[key] >= max(2, (len(pages) + 1)//2)
                    or (key[0] == "footer" and re.fullmatch(r"\d+|[ivxlcdm]{1,6}", line["text"].strip(), re.I))):
                line["type"] = key[0]
                margins.append(line)
            else:
                for table in tables:
                    x0, y0, x1, y1 = table["bbox"]
                    b = line["bbox"]
                    if line is not table and b[0] >= x0-2 and b[2] <= x1+2 and b[1] >= y0-3 and b[3] <= y1+3:
                        line["type"] = "table_text"
                        break
                body.append(line)
        table_text = [l for l in body if l["type"] == "table_text"]
        ordered, gutters = layout([l for l in body if l["type"] != "table_text"], page["width"])
        page["features"]["gutters"] = gutters
        page["blocks"] = sorted(margins, key=lambda a: a["bbox"][1]) + ordered + table_text
        for i, line in enumerate(page["blocks"], 1):
            line["id"] = f"p{page['page']:04d}-b{i:04d}"
            if line["type"] == "text":
                kind, level = classify(line, page, body_size, reference_section)
                line["type"] = kind
                if level is not None:
                    active_section = line["id"]
                    reference_section = bool(re.match(r"references|bibliography|参考文献", line["text"], re.I))
                    result["sections"].append({"title": line["text"], "level": level,
                                               "page": page["page"], "block_id": line["id"]})
            line["section_id"] = active_section
            if MANGLED.search(line["text"]):
                line["needs_visual_review"] = True
        page["reading_order"] = [line["id"] for line in ordered if line["type"] not in
                                 ("table_text", "side_text", "footnote")]
        prose = [l for l in ordered if l["type"] == "text"]
        if (prior and ordered and prose and ordered[0] is prose[0]
                and prior[0] + 1 == page["page"] and re.match(r"^[a-z]", prose[0]["text"])
                and not re.search(r"[.!?。！？]$", prior[1]["text"])):
            result["possible_continuations"].append({"from": prior[1]["id"], "to": prose[0]["id"],
                                                     "status": "needs_review"})
        prior = (page["page"], prose[-1]) if prose and ordered[-1] is prose[-1] else None
        if page["engine"] == "pdfplumber" and time.monotonic() < deadline:
            verify_regions(alt, page, deadline)
        if any(l.get("needs_visual_review") for l in page["blocks"]):
            page["warnings"].append("One or more blocks need visual verification")
        if not page["blocks"]:
            page["warnings"].append("No extractable text or table blocks on this page")
    if not whole_document:
        result["scope"] = "selected_pages"


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(obj, stream, ensure_ascii=False, indent=2, default=str, allow_nan=False)
            stream.write("\n")
            stream.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("-o", "--output", required=True, type=Path)
    parser.add_argument("--pages", help="One-based physical page N or inclusive N:M")
    parser.add_argument("--seconds", type=float, default=180)
    parser.add_argument("--ocr-lang", default="eng")
    parser.add_argument("--pdftotext", help="Optional Poppler executable path")
    parser.add_argument("--pdftoppm", help="Optional Poppler renderer path")
    parser.add_argument("--tesseract", help="Optional Tesseract executable path")
    parser.add_argument("--mode", choices=["enhanced", "baseline"], default="enhanced")
    args = parser.parse_args()
    match = re.fullmatch(r"([1-9]\d*)(?::([1-9]\d*))?", args.pages or "1")
    if not match or (match[2] and int(match[2]) < int(match[1])) or not 0 < args.seconds <= 600:
        parser.error("Use a valid ascending page range and a time budget of 1–600 seconds.")
    page = int(match[1])
    last = int(match[2] or match[1]) if args.pages else None
    if args.output.resolve() == args.pdf.resolve():
        parser.error("Output path must differ from the source PDF.")
    try:
        result = extract(args.pdf, page, last, args.seconds, args.ocr_lang, args.mode,
                         args.pdftotext, args.tesseract, args.pdftoppm)
    except (OSError, ValueError) as exc:
        result = {"source": str(args.pdf), "status": "failed", "pages": [], "warnings": [str(exc)]}
    write_json(args.output, result)
    print(f"{result['status']}: {len(result['pages'])} page(s) -> {args.output}")
    return int(result["status"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
