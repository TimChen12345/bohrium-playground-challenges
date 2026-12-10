# SciParse

Bohrium Playground · `product-arena-08-3027d350`

SciParse extracts research PDF text and evidence regions. The Agent uses the resulting index to fulfill each case's own extraction, verification or question-answering contract.

## Run locally

Use Python 3.10+; the pinned stack was tested on Python 3.12. Install `python -m pip install -r submission/requirements.txt`. The main engine is [pdfplumber](https://github.com/jsvine/pdfplumber) with pdfminer.six, Pillow, and [pypdfium2](https://pypi.org/project/pypdfium2/). Optional system commands are Poppler `pdftotext` and `pdftoppm` (typically `poppler-utils`) and Tesseract 5.x with appropriate trained data. Explicit command paths are supported. During the evaluation, prefer preinstalled software. See [minimal example](EXAMPLE.md).

```sh
python submission/scripts/sciparse.py paper.pdf -o ./parsed.json
python submission/scripts/sciparse.py paper.pdf --pages 4:5 --ocr-lang eng -o ./selected.json
```

The parser's status describes extraction only. `ok` means content was extracted without recorded warnings, `partial` means some content was retained despite warnings or empty pages, and `failed` means no usable text or table blocks were available. The CLI writes the diagnostic JSON before returning exit code 1 for failed extraction. Intermediate parser output is separate from the Agent's `/app/output/result.json`.

## Evidence and reading order

- Each page carries a physical page number, dimensions, rotation, optional PDF-encoded label, input SHA-256 at document level, and the extraction engine. Bboxes use displayed-page points from top left, as `[left, top, right, bottom]`. For printed page numbers, check the rendered document. Cite IDs from the particular extraction artifact used, since rerunning a page range can change contextual classification and IDs.
- `reading_order` gives the main reading sequence. `blocks` includes original table text, running margins, footnotes, and rotated side text. The native path retains font and size on words and records character spans when a word contains mixed styles. The heading list gives candidate levels; footnotes and references use typography and position heuristics. Paragraph continuation links are provisional and do not modify quoted text.
- A persistent horizontal gap must have distinct aligned text on both sides with overlapping vertical support. Low-support pages stay in vertical order. Cross-gutter blocks break the page into independently ordered bands. PDFium independently re-extracts a bounded number of suspicious or spanning text regions; the script preserves disagreement and flags it for visual inspection.
- The configured table detector favors ruled tables. Cells preserve row/column slots, text and bboxes from the underlying library, including null placeholders. The original extracted lines remain available for verification. Borderless, image-only, merged and multi-page structures may require visual interpretation; the script does not infer missing cells or merge across pages.
- Tesseract is invoked for image-dominated pages with very few native characters, or on text-empty pages in the Poppler fallback. Keep OCR language appropriate to the source and verify original typography before quoting. Mixed image/native content, math typesetting, unusual fonts, cropped or rotated text, complex sidebars and unconventional layouts can require manual review. This tool preserves available symbols and location data; it does not reconstruct LaTeX or infer figure semantics.

## Dependencies and alternatives

| Engine | Role and trade-off |
| --- | --- |
| pdfplumber | Reuses character geometry and fonts, plus line-based table detection; available in local development, and needs no model service. The untouched `extract_text_lines` is the comparison baseline. |
| PDFium | Independent local text and rendering engine, exposed through the tested pdfplumber dependency stack. Useful for targeted cross-checks with no additional model call. |
| Poppler | Fallback uses `pdftotext -bbox-layout`, including with Python site packages disabled; fonts and table cell grids are absent from that fallback. |
| PyMuPDF | Viable native option with text dictionaries, table detection and OCR integration; unavailable in the local environment, so it was not used as an untested default. |

API references: [pdfplumber](https://github.com/jsvine/pdfplumber), [PDFium Python API](https://pypdfium2.readthedocs.io/en/stable/python_api.html), [PyMuPDF Page API](https://pymupdf.readthedocs.io/en/latest/page.html). No speed ranking between these tools was assumed.

## Reproduce the checks

From the full repository root, run `python -m pip install -r tests/requirements.txt`, `python -m pytest -q`, and `python tests/benchmark.py --repeats 11`. The suite generates PDFs in temporary folders and skips the native OCR test if Tesseract is unavailable. The Poppler test uses PATH or `SCIPARSE_TEST_PDFTOTEXT`. Fixture generators and tests live outside the competition package. See [competition notes](SUBMISSION.md).

## V2 case workflow

Run `python submission/scripts/prepare.py --input CASE_DIR --work WORK_DIR` to read instructions and index every PDF and UTF-8 supplement. SQLite and Python are sufficient for keyword retrieval. Use `python submission/scripts/evidence.py --db WORK_DIR/evidence.sqlite search "query"` for short original excerpts, and `view DOC PAGE` for a paginated reading view. Original PDF characters and image bboxes remain in per-document artifacts. UTF-8 supplements use line identifiers with null bbox and one logical page. Only the semantic reviewer can decide whether a quotation supports the scientific claim.

Use requirements.json and claims.json as demonstrated in EXAMPLE.md and publish the audited draft with `python submission/scripts/audit.py --case CASE_DIR/case.json --work WORK_DIR --output OUTPUT_DIR --publish`. jsonschema 4.25.1 validates standard schemas with local references. With only stdlib available, advanced constraints are flagged for review. Poppler-only mode exposes limited geometry and fonts. Dependencies install from PyPI via requirements.txt. Scratch outputs and public paper PDFs belong outside the submission directory.
