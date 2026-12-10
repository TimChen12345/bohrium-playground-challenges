#!/usr/bin/env python3
"""Check a draft against the delivery contract: length, shape, purity, fidelity.

Separates three verdicts so the caller knows what to fix first:
  FAIL  -> contract violation (structure, meta text, out-of-range length)
  WARN  -> fidelity/coverage risk that a human must confirm against materials
  OK    -> nothing to fix

The script reads the case scope from input.json when given, so the same call
works for 350-500 and 500-700 word cases without edits.

Usage:
    python3 scripts/check_delivery.py --text draft.txt --input <input.json>
"""

from __future__ import annotations

import argparse
import os
import re
import sys

sys.dont_write_bytecode = True  # keep the package free of .pyc binaries

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import skilllib  # noqa: E402

DESIGN_TOKENS = ["随机", "非随机", "对照", "单中心", "多中心", "单臂", "队列", "回顾", "前瞻", "离体", "体外", "体内", "放大", "批次", "验证"]
NULL_TOKENS = ["未观察到", "未见", "无显著", "未达", "无差异", "未见差异", "不显著"]
INTERVAL_TOKENS = ["95%", "CI", "置信区间", "区间"]


def check(text, scope=None, rules=None, evidence_text=""):
    rules = rules or skilllib.load_rules()
    scope = scope or skilllib.parse_scope("", rules)
    text = text or ""
    m = skilllib.metrics(text)
    lo, hi = int(scope.get("min_chars", 350)), int(scope.get("max_chars", 700))
    tlow, thigh = int(scope.get("target_low", lo)), int(scope.get("target_high", hi))
    composite = m["composite"]

    if lo <= composite <= hi:
        length_status = "PASS"
    elif abs(composite - lo) <= lo * 0.1 or abs(composite - hi) <= hi * 0.1:
        length_status = "NEAR"
    else:
        length_status = "FAIL"
    in_band = tlow <= composite <= thigh

    fails, warns = [], []
    # The case says the count is an editing target, so length alone warns; only a
    # draft that is far off (clearly incomplete or padded) blocks the delivery.
    wildly_off = composite < lo * 0.75 or composite > hi * 1.25
    length_note = None
    if not (lo <= composite <= hi):
        length_note = (f"字数 {composite} 不在 {lo}—{hi} 内（编辑目标带 {tlow}—{thigh}）："
                       f"按目标带增删内容，不靠注水或截断。")
        if wildly_off:
            fails.append(length_note)
        else:
            warns.append(length_note)
    paras = skilllib.paragraphs(text)
    if len(paras) < int(rules["delivery"].get("min_paragraphs", 3)):
        fails.append(f"段落数 {len(paras)} 过少：完整讨论至少 3 段（发现/次要结果/边界与后续）。")
    if len(paras) > int(rules["delivery"].get("max_paragraphs", 8)):
        fails.append(f"段落数 {len(paras)} 过多：讨论应≤8 段，合并同类内容。")

    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule in rules["delivery"].get("forbidden_line_regex", []):
            if re.search(rule["re"], line):
                fails.append(f"第 {lineno} 行触发 {rule['id']}：{rule['why']} → {line.strip()[:60]}")
    if text.strip().startswith("```"):
        fails.append("正文含代码块围栏：交付为纯段落正文。")

    sentences = [s["text"] for s in skilllib.sentences(text)]
    dupes = {s for s in sentences if sentences.count(s) > 1 and len(s) > 12}
    for dup in list(dupes)[:3]:
        warns.append(f"重复句：{dup[:40]}…（同一断言只写一次）")

    evidence = evidence_text or ""
    if evidence:
        draft_numbers = skilllib.numbers_in(text)
        unknown = [n for n in draft_numbers if n not in evidence]
        if unknown:
            warns.append(f"正文出现材料中未直接出现的数字 {unknown[:8]}：核对是否来自计算或为笔误；不确定就改回原文数字。")
        if any(tok in evidence for tok in INTERVAL_TOKENS) and not any(tok in text for tok in INTERVAL_TOKENS):
            warns.append("材料含区间/统计量，正文未出现区间：点估计与区间应同时交代。")
        if any(tok in evidence for tok in NULL_TOKENS) and not any(tok in text for tok in NULL_TOKENS):
            warns.append("材料含阴性/无差异结果，正文未见对应表述：阴性结果必须点名。")
        present_design = [t for t in DESIGN_TOKENS if t in evidence]
        if present_design and not any(t in text for t in present_design):
            warns.append(f"材料含设计要素 {present_design[:4]}，正文未交代：设计边界需写清它限制了哪类结论。")
        if not re.search(r"\d", text):
            warns.append("正文无任何数字：讨论应至少给出点估计/区间与样本或剂量。")

    if scope.get("style") and "zh" in scope["style"]:
        ratio = m["cjk"] / max(1, m["nonspace"])
        if ratio < 0.5:
            warns.append(f"中文字符占比 {ratio:.2f} 偏低：交付为中文正文，术语可保留英文。")

    status = "FAIL" if fails else ("WARN" if warns else "OK")
    return {
        "status": status,
        "length": {
            "status": length_status,
            "composite": composite,
            "cjk": m["cjk"],
            "nonspace": m["nonspace"],
            "min": lo,
            "max": hi,
            "target_band": [tlow, thigh],
            "in_target_band": in_band,
            "note": length_note,
        },
        "paragraphs": len(paras),
        "fails": fails,
        "warns": warns,
        "numbers": m["numbers"],
    }


def render(report):
    L = report["length"]
    lines = [
        f"[delivery] 状态={report['status']} 长度={L['composite']}（区间 {L['min']}—{L['max']}，编辑目标带 {L['target_band'][0]}—{L['target_band'][1]}，判定 {L['status']}）",
        f"[delivery] 段落={report['paragraphs']} 数字处数={report['numbers']} cjk={L['cjk']}",
    ]
    for item in report["fails"]:
        lines.append(f"  FAIL {item}")
    for item in report["warns"]:
        lines.append(f"  WARN {item}")
    if report["status"] == "OK":
        lines.append("  无违规、无保真风险。")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="检查讨论正文是否满足交付契约")
    parser.add_argument("--text", help="草稿文件；省略则读 stdin")
    parser.add_argument("--input", help="案例 input.json，用于读取字数区间与材料")
    parser.add_argument("--json", help="把完整报告写到该路径")
    args = parser.parse_args(argv)

    if args.text and os.path.isfile(args.text):
        with open(args.text, "r", encoding="utf-8") as fh:
            text = fh.read()
    else:
        text = sys.stdin.read()

    scope, evidence = None, ""
    if args.input and os.path.isfile(args.input):
        case = skilllib.load_case(args.input)
        scope = case["scope"]
        evidence = "\n".join(item["text"] for item in case["materials"])
        if case["missing"]:
            print(f"[delivery] 注意：材料缺失 {len(case['missing'])} 项 {case['missing']}")

    report = check(text, scope=scope, evidence_text=evidence)
    print(render(report))
    if args.json:
        skilllib.write_json(args.json, report)
    return 1 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
