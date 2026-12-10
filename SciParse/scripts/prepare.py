"""Read case instructions, inventory every input and create a bounded-query evidence index."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from case_io import fields, load
from evidence import connect, index_document
from sciparse import write_json

TEXT_TYPES = {".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".xml", ".tex", ".html"}


def text_document(path):
    blocks = []
    with path.open(encoding="utf-8-sig") as stream:
        for line, text in enumerate(stream, 1):
            text = text.rstrip("\r\n")
            for i in range(0, len(text), 2000):
                blocks.append({"id": f"line-{line}-{i}", "type": "text", "bbox": None,
                               "line": line, "text": text[i:i+2000]})
    return {"status": "ok" if blocks else "failed", "page_count": 1,
            "pages":[{"page":1, "engine":"utf8-lines", "blocks":blocks}]}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024*1024), b""):
            h.update(part)
    return h.hexdigest()


def prepare(root, work, task, seconds, options=()):
    root, work = root.resolve(), work.resolve()
    if work.is_relative_to(root):
        raise ValueError("Work directory must be outside input")
    case_file = root/"case.json"
    case = load(case_file)
    task_text = task.read_text(encoding="utf-8")
    work.mkdir(parents=True, exist_ok=True)
    inputs = [p for p in sorted(root.rglob("*")) if p.is_file() and p.resolve().is_relative_to(root)
              and p.resolve() not in {case_file, task.resolve()}]
    goals = fields(case.get("output_contract"))
    write_json(work/"brief.json", {"case":case, "task":task_text, "task_file":str(task),
                                   "material_names":[str(p.relative_to(root)) for p in inputs],
                                   "contract_fields":goals})
    inventory = []
    db = connect(work/"evidence.sqlite")
    # Reused work directories must never retain another case's evidence.
    with db:
        for table in ("postings", "blocks", "documents"):
            db.execute("DELETE FROM "+table)
    deadline = time.monotonic()+seconds
    write_json(work/"inventory.json", inventory)
    for i, path in enumerate(inputs):
        name = path.relative_to(root).as_posix()
        remaining = deadline-time.monotonic()
        result = {"status":"failed", "pages":[], "warnings":[]}
        try:
            if remaining < 1:
                raise ValueError("case parsing budget exhausted")
            if path.suffix.lower() == ".pdf":
                budget = min(560, max(1, remaining/(len(inputs)-i)))
                dest = work/f"pdf-{i}.json"
                dest.unlink(missing_ok=True)
                cmd = [sys.executable, str(Path(__file__).with_name("sciparse.py")), str(path),
                       "-o", str(dest), "--seconds", str(max(.2, budget*.93)), *options]
                proc = subprocess.run(cmd, capture_output=True, timeout=budget)
                if proc.returncode not in (0,1) or not dest.exists():
                    raise ValueError(f"parser exit {proc.returncode}")
                result = load(dest)
            elif path.suffix.lower() in TEXT_TYPES:
                result = text_document(path)
            else:
                result["warnings"] = ["Needs a format-specific reader or visual inspection"]
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            result["warnings"] = [str(exc)]
        if not result.get("sha256"):
            result["sha256"] = digest(path)
        index_document(db,name,result)
        meta = json.loads(db.execute("SELECT meta FROM documents WHERE doc=?",(name,)).fetchone()[0])
        inventory.append({"doc":name, **meta})
        write_json(work/"inventory.json", inventory)
    db.close()
    return {"case_id": case.get("case_id"), "inputs":len(inputs),
            "usable":sum(m["status"]!="failed" for m in inventory),
            "brief":str(work/"brief.json"), "inventory":str(work/"inventory.json")}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input",type=Path, default=Path("/input"))
    cli.add_argument("--task",type=Path)
    cli.add_argument("--work",type=Path, default=Path("/app/work"))
    cli.add_argument("--seconds",type=int,default=360,choices=range(1,601),metavar="1..600")
    for name in ("pdftotext","pdftoppm","tesseract","ocr-lang"):
        cli.add_argument("--"+name)
    args = cli.parse_args()
    options = []
    for name in ("pdftotext","pdftoppm","tesseract","ocr-lang"):
        val = getattr(args,name.replace("-","_"))
        if val:
            options.extend(["--"+name,val])
    print(json.dumps(prepare(args.input,args.work,args.task or args.input/"task.md",args.seconds,options)))


if __name__ == "__main__":
    main()
