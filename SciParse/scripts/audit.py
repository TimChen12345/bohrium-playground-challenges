"""Validate final field values against the actual contract and the indexed source blocks."""
import argparse
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re

from case_io import check, load
from evidence import connect, lookup
from sciparse import write_json

NUMBER = re.compile(r"(?<![\w.])[-+−]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?(?:\s*(?:[KMGT]i?B/s|[KMGT]i?B|FLOPs|bytes|B|%|‰|°C|ms|μs|µs|kg|mg|cm|mm|Hz|kHz|MHz|GHz|MPa|kPa|Pa|mL|km|mol|nm|mM|μM|ns|s|m|g|K|V|W)(?!\w))?(?!\d|\.\d)")
MISSING = object()
META = {"case_id","evidence","sources","citations","status","uncertainty","changes","change_records","warnings"}


def pointer(doc, path):
    if not isinstance(path,str) or not path.startswith("/"):
        return MISSING
    node = doc
    for key in path[1:].split("/"):
        key = key.replace("~1","/").replace("~0","~")
        if isinstance(node,dict) and key in node:
            node = node[key]
        elif isinstance(node,list) and re.fullmatch(r"0|[1-9]\d*",key) and int(key)<len(node):
            node = node[int(key)]
        else:
            return MISSING
    return node


def numbers(value):
    return [re.sub(r"\s+", "", m[0]).replace("−","-").replace("µ","μ")
            for m in NUMBER.finditer(str(value))]


def source(db, cite):
    b = lookup(db, cite.get("doc"),cite.get("page"),cite.get("block_id"))
    if not b or type(cite.get("page")) is not int:
        return None,"Unknown source, physical page or block"
    quote = cite.get("quote")
    if not isinstance(quote,str) or not quote.strip() or quote not in b["text"]:
        return b,"Quoted text differs from source block"
    target = b["bbox"]
    if "cell" in cite:
        pos = cite["cell"]
        try:
            if len(pos)!=2 or any(type(n) is not int or n<0 for n in pos):
                raise ValueError
            row,col = pos
            cell = b["rows"][row][col]
            if not cell["text"] or quote not in cell["text"]:
                return b,"Quote differs from selected table cell"
            for label,index,axis in (("row_label",row,0),("column_label",col,1)):
                header = cite.get(label)
                if not isinstance(header, str) or not header.strip():
                    return b,"Missing table row or column label"
                candidates = (b["rows"][index][:col] if axis==0 else
                              [r[index] for r in b["rows"][:row] if len(r)>index])
                if not any(header == c.get("text") for c in candidates):
                    return b,"Table label differs from original row or column"
            target = cell["bbox"]
        except (ValueError,KeyError,TypeError,IndexError):
            return b,"Invalid table cell or missing geometry"
    elif b["kind"]=="table":
        return b,"Cite the row and column for a table value"
    if "bbox" in cite and cite["bbox"]!=target:
        return b,"Bounding box differs from selected source"
    return b,None


def audit_calculation(calc, quotes, value):
    if not isinstance(calc, dict):
        return "Missing derivation"
    try:
        operands = []
        for operand in calc["inputs"]:
            n = operand["value"]
            ix = operand["citation"]
            if type(ix) is not int or ix<0 or str(n) not in [
                    re.match(r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?",s)[0]
                    for s in numbers(quotes[ix])]:
                return "Calculation input not in cited quote"
            operands.append(Decimal(str(n)))
        if len(operands)!=2:
            return "Expected two operands; document other methods for independent review"
        a,b = operands
        operations = {"sum":lambda:a+b, "difference":lambda:a-b, "ratio":lambda:a/b,
                      "product":lambda:a*b, "percent":lambda:100*a/b,
                      "relative_change_percent":lambda:100*(a-b)/b}
        expected = operations[calc["op"]]()
        places = calc.get("decimal_places")
        if places is not None:
            if type(places) is not int or not 0<=places<=12:
                return "Invalid rounding precision"
            expected = expected.quantize(Decimal(1).scaleb(-places))
        output = str(calc["result"])
        return None if Decimal(output)==expected and any(
            Decimal(m.group())==expected for token in numbers(value)
            if (m:=re.match(r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?",token))) else "Calculation disagrees with final answer"
    except (ValueError,ArithmeticError,InvalidOperation,KeyError,IndexError,TypeError):
        return "Invalid or unsupported calculation; inspect formula, units and references"


def leaves(value, path=""):
    if isinstance(value,dict) and value:
        for k,v in value.items():
            yield from leaves(v, path+"/"+k.replace("~","~0").replace("/","~1"))
    elif isinstance(value,list) and value:
        for i,v in enumerate(value):
            yield from leaves(v,path+"/"+str(i))
    else:
        yield path


def evaluate(case, draft, plan, ledger, db):
    errors = []
    observations = []
    unresolved = []
    def fail(category, rid, msg):
        errors.append({"check":category,"id":rid,"reason":msg})

    for msg in check(case,draft):
        fail("schema","$",msg)
    if not isinstance(plan,list) or not plan or not isinstance(ledger,list):
        fail("completeness","$","Missing nonempty requirement plan or claim ledger")
        return {"errors":errors,"passed":False,"observations":[],"unresolved":[]}
    items = {x.get("id"):x for x in ledger if isinstance(x,dict)}
    plan_ids = [x.get("id") for x in plan if isinstance(x,dict)]
    if len(plan_ids)!=len(plan) or len(set(plan_ids))!=len(plan) or len(items)!=len(ledger) or set(items)!=set(plan_ids):
        fail("completeness","$","Plan and ledger require matching unique IDs")
    paths = {p.get("path") for p in plan if isinstance(p,dict)}
    for path in leaves(draft):
        if path.split("/")[1:2] and path.split("/")[1] not in META and path not in paths:
            fail("completeness",path,"Final answer leaf has no mapped requirement")
    docs = {r["doc"]:json.loads(r["meta"]) for r in db.execute("SELECT * FROM documents")}
    def final_citations(node):
        if isinstance(node,list):
            for v in node:
                yield from final_citations(v)
        elif isinstance(node,dict):
            if {"doc","page","block_id","quote"} <= node.keys():
                yield node
            else:
                for v in node.values():
                    yield from final_citations(v)
    for c in final_citations(draft):
        _, msg = source(db,c)
        if msg:
            fail("citation","final_result",msg)
    for req in plan:
        if not isinstance(req,dict):
            continue
        rid = req.get("id")
        entry = items.get(rid,{})
        val = pointer(draft,req.get("path"))
        kind = entry.get("kind")
        if not rid or not req.get("task") or not req.get("materials"):
            fail("completeness",rid,"Specify task text, materials and ID")
        if val is MISSING:
            fail("completeness",rid,"Missing final answer at JSON pointer")
            continue
        if kind not in {"reported","derived","conflict","not_found","not_reported","uncertain"}:
            fail("completeness",rid,"Missing claim classification")
            continue
        if val in (None,"",[],{}) and kind in ("reported","derived","conflict"):
            fail("completeness",rid,"Empty affirmative answer")
        review = entry.get("review") or {}
        if review.get("answer",MISSING)!=val or not str(review.get("rationale","")).strip():
            fail("semantic_review",rid,"Missing answer-bound support review or explanation")
        citations = entry.get("citations",[])
        if not isinstance(citations,list) or not all(isinstance(c,dict) for c in citations):
            fail("citation",rid,"Expected citation objects")
            continue
        quotes = []
        for c in citations:
            block,msg = source(db,c)
            if msg:
                fail("citation",rid,msg)
            if block and (block.get("needs_visual_review") or block.get("engine")=="tesseract"):
                if not review.get("visual_check"):
                    if kind not in ("conflict","uncertain"):
                        fail("conflict",rid,"Flagged region requires rendered-page check or explicit uncertainty")
            quotes.append(c.get("quote","") if isinstance(c.get("quote"),str) else "")
        if kind in {"reported","derived","conflict"}:
            missing = set(req["materials"] if isinstance(req.get("materials"),list) else []) - {c.get("doc") for c in citations}
            if not citations or missing:
                fail("coverage",rid,"Evidence missing for required material(s): "+", ".join(sorted(missing)))
            if review.get("verdict") != ("conflicting" if kind=="conflict" else "supported"):
                fail("semantic_review",rid,"Explain support, compared objects and conditions or record conflict")
            if kind=="conflict" and len(set(quotes))<2 and not review.get("visual_check"):
                fail("conflict",rid,"Record both incompatible observations")
            if kind=="reported":
                actual = {n for q in quotes for n in numbers(q)}
                for n in numbers(val):
                    # A unitless numeric field may point to a quantity with units in the source.
                    matches = n in actual or (re.fullmatch(r"[-+\d.eE]+",n) and
                        any(re.fullmatch(re.escape(n)+r"[^\d.eE+-]+",a) for a in actual))
                    if not matches:
                        fail("numerical",rid,"Unmatched quantity: "+n)
            if kind=="derived":
                msg = audit_calculation(entry.get("calculation"),quotes,val)
                if msg:
                    fail("numerical",rid,msg)
        else:
            unresolved.append(rid)
            search = entry.get("search") or {}
            if not search.get("queries") or not search.get("scope"):
                fail("coverage",rid,"Document actual search terms, pages and limitations")
            if kind=="not_reported":
                for doc in req.get("materials",[]):
                    m = docs.get(doc,{})
                    count = m.get("page_count")
                    if (m.get("status")!="ok" or not count or m.get("pages")!=list(range(1,count+1))
                            or doc not in search.get("inspected_docs",[])):
                        fail("coverage",rid,"Cannot establish absence across "+doc)
            if review.get("verdict")!="limited":
                fail("semantic_review",rid,"Disclose the limit on this finding")
        observations.append({"id":rid,"kind":kind,"source_count":len(citations),
                             "semantic_review":"agent_attested" if review.get("rationale") else "pending"})
    return {"errors":errors,"passed":not errors,"unresolved":unresolved,"observations":observations}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case",type=Path,default=Path("/input/case.json"))
    cli.add_argument("--work",type=Path,default=Path("/app/work"))
    cli.add_argument("--output",type=Path,default=Path("/app/output"))
    cli.add_argument("--publish",action="store_true")
    args = cli.parse_args()
    draft = load(args.work/"draft.json")
    plan = load(args.work/"requirements.json")
    ledger = load(args.work/"claims.json")
    db = connect(args.work/"evidence.sqlite")
    report = evaluate(load(args.case),draft,plan,ledger,db)
    write_json(args.work/"audit.json",report)
    if report["passed"] and args.publish:
        # Retain the exact ledger used to review the result, including evidence mappings.
        write_json(args.output/"evidence-audit.json",{"plan":plan,"claims":ledger,"audit":report})
        write_json(args.output/"result.json",draft)
    print(json.dumps({"passed":report["passed"],"errors":report["errors"][:12],
                      "unresolved":report["unresolved"]},ensure_ascii=False))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
