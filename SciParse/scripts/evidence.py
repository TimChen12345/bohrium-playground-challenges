"""Disk-backed evidence retrieval. Original text is the only quotable representation."""
import argparse
from collections import Counter
import json
import math
import re
import sqlite3
import unicodedata


def tokens(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("−", "-")
    # CJK bigrams also work with SQLite builds without a CJK tokenizer.
    result = []
    for token in re.findall(r"[\u3400-\u9fff]+|[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?%?|[^\W\d_]+", text):
        if re.fullmatch(r"[\u3400-\u9fff]+", token) and len(token) > 1:
            result.extend(token[i:i+2] for i in range(len(token)-1))
        else:
            result.append(token)
    return result


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS documents(doc TEXT PRIMARY KEY, meta TEXT);
        CREATE TABLE IF NOT EXISTS blocks(
          doc TEXT, page INTEGER, block_id TEXT, seq INTEGER, text TEXT,
          section TEXT, engine TEXT, kind TEXT, bbox TEXT, details TEXT,
          PRIMARY KEY(doc,page,block_id));
        CREATE INDEX IF NOT EXISTS block_seq ON blocks(doc,page,seq);
        CREATE TABLE IF NOT EXISTS postings(term TEXT, block INTEGER, weight INTEGER);
        CREATE INDEX IF NOT EXISTS lookup_term ON postings(term);
    """)
    return db


def index_document(db, doc_id, parsed):
    sections = {}
    stack = []
    for s in parsed.get("sections", []):
        while stack and stack[-1]["level"] >= s["level"]:
            stack.pop()
        stack.append(s)
        sections[s["block_id"]] = " / ".join(x["title"] for x in stack)
    pages = parsed.get("pages", [])
    meta = {k: parsed.get(k) for k in ("sha256", "page_count", "status", "warnings", "scope")}
    meta["pages"] = [p["page"] for p in pages]
    meta["page_warnings"] = {str(p["page"]): p["warnings"] for p in pages if p.get("warnings")}
    with db:
        db.execute("DELETE FROM postings WHERE block IN (SELECT rowid FROM blocks WHERE doc=?)", (doc_id,))
        db.execute("DELETE FROM blocks WHERE doc=?", (doc_id,))
        db.execute("INSERT OR REPLACE INTO documents VALUES(?,?)", (doc_id, json.dumps(meta)))
        for p in pages:
            by_id = {b["id"]: b for b in p["blocks"]}
            order = dict.fromkeys([*p.get("reading_order", []), *by_id])
            checks = {x["block_id"]: x for x in p.get("cross_checks", [])}
            for seq, bid in enumerate(order):
                b = by_id[bid]
                text = b.get("text", "")
                section = sections.get(b.get("section_id"), "")
                details = {k: b[k] for k in ("rows", "needs_visual_review", "line") if k in b}
                if bid in checks:
                    details["cross_check"] = checks[bid]
                engine = p.get("engine", "unknown")
                row = db.execute("INSERT INTO blocks VALUES(?,?,?,?,?,?,?,?,?,?)",
                                 (doc_id, p["page"], bid, seq, text, section, engine, b["type"],
                                  json.dumps(b["bbox"]), json.dumps(details, ensure_ascii=False)))
                terms = Counter(tokens(text))
                terms.update(set(tokens(section)))
                db.executemany("INSERT INTO postings VALUES(?,?,?)",
                               ((t, row.lastrowid, min(n, 4)) for t, n in terms.items()))


def lookup(db, doc, page, block_id):
    row = db.execute("SELECT * FROM blocks WHERE doc=? AND page=? AND block_id=?",
                     (doc, page, block_id)).fetchone()
    if not row:
        return None
    b = dict(row)
    b["bbox"] = json.loads(b["bbox"])
    b.update(json.loads(b.pop("details")))
    return b


def excerpt(text, terms, size):
    if len(text) <= size:
        return text
    # Prefer a window containing the richest set of query terms.
    chunks = range(0, len(text), max(1, size//2))
    start = max(chunks, key=lambda i: sum(t in text[i:i+size].casefold() for t in terms))
    return text[start:start+size]


def search(db, query, limit=5, doc=None):
    terms = list(dict.fromkeys(tokens(query)))[:64]
    if not terms:
        return []
    limit = min(max(1, limit), 20)
    marks = ",".join("?" for _ in terms)
    total = db.execute("SELECT count(*) FROM blocks").fetchone()[0]
    freqs = dict(db.execute(f"SELECT term,count(*) FROM postings WHERE term IN ({marks}) GROUP BY term", terms))
    scores = Counter()
    sql = f"SELECT p.block,p.term,p.weight FROM postings p JOIN blocks b ON p.block=b.rowid WHERE p.term IN ({marks})"
    args = tuple(terms)
    if doc is not None:
        sql += " AND b.doc=?"
        args += (doc,)
    for block, term, weight in db.execute(sql, args):
        scores[block] += math.log1p((total-freqs[term]+.5)/(freqs[term]+.5)) * weight/(weight+1)
    results = []
    for rid, score in scores.most_common(limit):
        r = db.execute("SELECT * FROM blocks WHERE rowid=?", (rid,)).fetchone()
        entry = {k: r[k] for k in ("doc","page","block_id","section","engine","kind")}
        entry.update(bbox=json.loads(r["bbox"]), score=round(score, 4),
                     text=excerpt(r["text"], terms, 800), truncated=len(r["text"])>800)
        entry["neighbors"] = [dict(n) for n in db.execute(
            "SELECT block_id,substr(text,1,300) AS text FROM blocks WHERE doc=? AND page=? "
            "AND seq BETWEEN ? AND ? AND seq != ? ORDER BY seq", (r["doc"],r["page"],r["seq"]-2,r["seq"]+2,r["seq"]))]
        results.append(entry)
    return results


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--db", default="/app/work/evidence.sqlite")
    cmds = cli.add_subparsers(dest="cmd", required=True)
    q = cmds.add_parser("search")
    q.add_argument("query")
    q.add_argument("--doc")
    q.add_argument("--limit", type=int, default=5)
    view = cmds.add_parser("view")
    view.add_argument("doc")
    view.add_argument("page", type=int)
    view.add_argument("--block")
    view.add_argument("--offset", type=int, default=0)
    args = cli.parse_args()
    db = connect(args.db)
    if args.cmd == "search":
        out = search(db,args.query,args.limit,args.doc)
    elif args.block:
        out = lookup(db,args.doc,args.page,args.block)
        if out is None:
            cli.error("Unknown document, page or block")
        start = max(0, args.offset)
        if "rows" in out:
            out["row_count"] = len(out["rows"])
            out["rows"] = out["rows"][start:start+8]
        out["text_length"] = len(out["text"])
        out["text"] = out["text"][start:start+1600]
    else:
        out = [dict(row) for row in db.execute("SELECT block_id,kind,substr(text,1,200) AS text "
               "FROM blocks WHERE doc=? AND page=? ORDER BY seq LIMIT 16 OFFSET ?",
               (args.doc,args.page,max(0,args.offset)))]
    print(json.dumps(out,ensure_ascii=False))


if __name__ == "__main__":
    main()
