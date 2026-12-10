#!/usr/bin/env python3
"""Scan a discussion draft for redundant defensive wording and overclaiming.

The script never edits or deletes text. It reports, sentence by sentence, which
pattern fired, whether the sentence carries a concrete anchor (number, interval,
design term, group), and what to do about it. A limit sentence that passes the
anchor test is demoted to P3 "keep, just verify" so necessary scientific
qualifications survive the pass.

Usage:
    python3 scripts/lint_defense.py --text draft.txt
    python3 scripts/lint_defense.py --input <input.json> --text draft.txt --json out.json
"""

from __future__ import annotations

import argparse
import os
import re
import sys

sys.dont_write_bytecode = True  # keep the package free of .pyc binaries

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import skilllib  # noqa: E402

SEVERITY_ORDER = {"P1": 0, "P2": 1, "P3": 2}
HEDGE_RE = re.compile(r"可能|或许|也许|似乎|大概|在一定程度|某种程度上|尚|仍需|有待|有限|不足")


def _sentence_for(text, offset):
    for item in skilllib.sentences(text):
        if item["start"] <= offset < item["end"]:
            return item["text"]
    return text[max(0, offset - 40): offset + 40]


def defect_ization_sentences(text, rules):
    """Sentence-level defect-ization check: "本研究的局限在于…未能…".

    Two conditions must both hold in the same sentence: a framing clause
    ("本研究的局限/不足/缺陷/限制 在于/是/为") and a capability-gap predicate
    ("未能/未做/未测/缺乏/没有/未纳入…"). This is deliberately stronger than the
    anchor rule: a sentence of this shape is defect-ization even when it also
    carries a design anchor such as "批次", so it never gets demoted to P3.
    """
    cfg = rules.get("defect_ization") or {}
    if not cfg.get("frame") or not cfg.get("gap"):
        return []
    try:
        frame = re.compile(cfg["frame"])
        gap = re.compile(cfg["gap"])
    except re.error as exc:
        print(f"[warn] bad defect_ization rule: {exc}", file=sys.stderr)
        return []
    found = []
    for item in skilllib.sentences(text):
        m = frame.search(item["text"])
        if m and gap.search(item["text"]):
            found.append({"sentence": item["text"], "frame": m.group(0),
                          "rule": cfg.get("id", "Z1-07"),
                          "repair": cfg.get("repair", "")})
    return found


def lint(text, rules=None):
    rules = rules or skilllib.load_rules()
    cats = rules.get("categories", {})
    hits, seen = [], set()

    for rule in rules.get("patterns", []):
        try:
            pattern = re.compile(rule["re"])
        except re.error as exc:  # a broken rule must not abort the pass
            print(f"[warn] bad rule {rule.get('id')}: {exc}", file=sys.stderr)
            continue
        for match in pattern.finditer(text or ""):
            sentence = _sentence_for(text, match.start())
            # Same span can trip two rules in one category (e.g. two Z3 phrases
            # in one clause): keep one report per category/span/sentence.
            key = (rule["cat"], match.group(0), sentence)
            if key in seen:
                continue
            seen.add(key)
            anchors = skilllib.anchor_hits(sentence, rules)
            policy = cats.get(rule["cat"], {}).get("anchor_policy", "keep")
            severity = cats.get(rule["cat"], {}).get("severity", "P2")
            action = "rewrite_or_delete"
            if policy == "demote" and anchors:
                severity, action = "P3", "keep_if_evidence_confirms"
            hits.append({
                "rule": rule["id"],
                "cat": rule["cat"],
                "label": cats.get(rule["cat"], {}).get("label", rule["cat"]),
                "severity": severity,
                "match": match.group(0),
                "sentence": sentence,
                "anchors": anchors,
                "action": action,
                "repair": cats.get(rule["cat"], {}).get("repair", ""),
            })

    # Defect-ization wins over the anchor demotion: on a matching sentence any
    # existing Z1 hit is replaced by one P1 hit, so an anchor such as "批次"
    # can never turn "本研究的局限在于未能…" into "keep, P3".
    for item in defect_ization_sentences(text or "", rules):
        sentence = item["sentence"]
        hits[:] = [h for h in hits if not (h["sentence"] == sentence and h["cat"] == "Z1")]
        hits.append({
            "rule": item["rule"],
            "cat": "Z1",
            "label": cats.get("Z1", {}).get("label", "Z1"),
            "severity": "P1",
            "match": item["frame"],
            "sentence": sentence,
            "anchors": skilllib.anchor_hits(sentence, rules),
            "action": "rewrite_or_delete",
            "repair": item["repair"] or cats.get("Z1", {}).get("repair", ""),
        })

    hits.sort(key=lambda h: (SEVERITY_ORDER.get(h["severity"], 9), h["rule"]))

    paragraphs = skilllib.paragraphs(text)
    limits = []
    for idx, para in enumerate(paragraphs, start=1):
        for sent in skilllib.sentences(para):
            if HEDGE_RE.search(sent["text"]) and skilllib.anchor_hits(sent["text"], rules):
                limits.append({"paragraph": idx, "sentence": sent["text"]})
    cross_para = len({item["paragraph"] for item in limits}) > 2
    summary = {
        "chars": skilllib.metrics(text),
        "paragraphs": len(paragraphs),
        "P1": sum(1 for h in hits if h["severity"] == "P1"),
        "P2": sum(1 for h in hits if h["severity"] == "P2"),
        "P3_keep": sum(1 for h in hits if h["severity"] == "P3"),
        "anchored_limit_sentences": len(limits),
    }
    notes = []
    if len(limits) > 3:
        notes.append(f"带锚点的限定句 {len(limits)} 处，偏多：同一限制只写一次，限定集中在设计边界段与结论范围句。")
    if cross_para:
        notes.append("限定句散落到 3 个以上段落：把它们收回边界段与结论范围句，其他段落删除。")
    if summary["P1"] == 0:
        notes.append("无 P1 命中：正文未出现无锚点的防御性让步。")
    return {"summary": summary, "hits": hits, "limit_sentences": limits, "notes": notes}


def render(report, max_hits=12):
    s = report["summary"]
    lines = [
        f"[lint] 字数 cjk={s['chars']['cjk']} composite={s['chars']['composite']} 段落={s['paragraphs']}",
        f"[lint] P1={s['P1']} P2={s['P2']} 保留待核={s['P3_keep']} 带锚点限定句={s['anchored_limit_sentences']}",
    ]
    for hit in report["hits"][:max_hits]:
        lines.append(f"  {hit['severity']} {hit['rule']} {hit['cat']} | {hit['match']} | 锚点={hit['anchors'] or '无'}")
        lines.append(f"    句：{hit['sentence'][:90]}")
        lines.append(f"    处置：{hit['action']} — {hit['repair'][:80]}")
    if len(report["hits"]) > max_hits:
        lines.append(f"  …另有 {len(report['hits']) - max_hits} 条命中，见 JSON 报告")
    for note in report["notes"]:
        lines.append(f"  提示：{note}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="扫描讨论稿中的冗余防御性表达与越级断言")
    parser.add_argument("--text", help="草稿文件；省略则读 stdin")
    parser.add_argument("--input", help="案例 input.json（仅用于回填案例信息）")
    parser.add_argument("--json", help="把完整报告写到该路径")
    parser.add_argument("--max-hits", type=int, default=12)
    parser.add_argument("--strict", action="store_true", help="存在 P1 时以退出码 1 结束")
    args = parser.parse_args(argv)

    if args.text and os.path.isfile(args.text):
        with open(args.text, "r", encoding="utf-8") as fh:
            text = fh.read()
    else:
        text = sys.stdin.read()

    report = lint(text)
    if args.input and os.path.isfile(args.input):
        report["case_id"] = skilllib.load_case(args.input).get("case_id")
    print(render(report, args.max_hits))
    if args.json:
        skilllib.write_json(args.json, report)
        print(f"[lint] 报告已写入 {args.json}")
    if args.strict and report["summary"]["P1"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
