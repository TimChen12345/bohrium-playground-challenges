#!/usr/bin/env python3
"""One-command driver for the discussion-drafting skill.

    python3 scripts/run_case.py prepare --case C01
    python3 scripts/run_case.py check   --case C01 --draft draft.md
    python3 scripts/run_case.py all     --input <input.json> --draft draft.md

`prepare` locates the case, resolves materials, and writes a working bundle:
  <work>/bundle.json   case metadata, scope, material paths, gaps
  <work>/ledger.json   evidence facts + outline items with a first-pass triage
  <work>/run-record.json  hashes and status (reproducibility trail)

`check` runs the defensive lint and the delivery contract, writes both reports,
and exits non-zero when the draft still violates the contract (P1 lint hits or
FAIL delivery). The working files are internal; they are never part of the
delivered discussion body.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import os
import re
import sys

sys.dont_write_bytecode = True  # keep the package free of .pyc binaries

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_delivery  # noqa: E402
import lint_defense  # noqa: E402
import skilllib  # noqa: E402

SKILL_VERSION = "1.0.0"
TRIAGE_MARKERS = [
    ("Q", ("待核实", "是否", "会不会", "有无", "尚不清楚", "待确认", "疑问", "？", "?")),
    ("FU", ("下一步", "后续", "建议", "未来", "可检验", "进一步研究", "计划")),
    ("B", ("局限", "限制", "边界", "非随机", "单中心", "样本", "外部效度", "注意")),
]


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def first_pass_triage(outline_text):
    """Label outline lines F / N / B / L / Q / FU / X. Advisory only.

    The model must confirm every label against the evidence file; this function
    exists so nothing is silently classified as a study defect.
    """
    items = []
    for raw in (outline_text or "").splitlines():
        line = re.sub(r"^\s*(?:[-*•·]|\d+[.、)]|[（(]\d+[)）])\s*", "", raw).strip()
        if not line or line.startswith("#") or len(line) < 4:
            continue
        status = "F"
        if any(m in line for m in ("未观察", "未见", "无差异", "不显著", "阴性", "未达")):
            status = "N"
        for tag, markers in TRIAGE_MARKERS:
            if any(m in line for m in markers):
                status = tag
                break
        items.append({"text": line, "first_pass": status})
    return items


def build_ledger(case):
    evidence_text = "\n".join(m["text"] for m in case["materials"] if m["role"] == "evidence")
    outline_text = "\n".join(m["text"] for m in case["materials"] if m["role"] == "outline")
    if not outline_text:
        outline_text = "\n".join(m["text"] for m in case["materials"] if m["role"] == "other")
    facts = skilllib.evidence_lines(evidence_text)
    return {
        "case_id": case["case_id"],
        "note": "first_pass 只是线索，不是结论；逐条回证据文件确认后再用。Q/X 不得写成研究缺陷。",
        "evidence_facts": facts,
        "evidence_numbers": skilllib.numbers_in(evidence_text)[:80],
        "outline_items": first_pass_triage(outline_text),
        "missing_materials": case["missing"],
    }


def cmd_prepare(args):
    path, candidates = skilllib.find_input(args.input, args.case)
    if not path:
        print("[prepare] 未找到 input.json。", file=sys.stderr)
        if candidates:
            print(f"[prepare] 候选：{candidates}", file=sys.stderr)
        print("[prepare] 处理方式：改用对话中给出的材料文本，按 references/workflow.md 手工执行；"
              "在运行记录里写明缺口，不编造材料。", file=sys.stderr)
        return 2
    if len(candidates) > 1 and not args.case:
        print(f"[prepare] 发现 {len(candidates)} 个 input.json，取第一个；"
              f"多个案例时请用 --case C0X 指定：{candidates}", file=sys.stderr)

    case = skilllib.load_case(path)
    work = os.path.abspath(args.work or os.path.join("runs", str(case.get("case_id") or "case")))
    os.makedirs(work, exist_ok=True)

    requested = [f for f in (case["spec"].get("materials") or [])]
    status = "complete" if not case["missing"] else ("none" if case["materials"] == [] and requested else "partial")
    bundle = {
        "skill": "discussion-drafting",
        "material_status": status,
        "skill_version": SKILL_VERSION,
        "case_id": case["case_id"],
        "input_path": case["input_path"],
        "task": case["task"],
        "output_mode": case["output_mode"],
        "network": case["network"],
        "scope": {k: case["scope"][k] for k in ("min_chars", "max_chars", "target_low", "target_high", "style")},
        "materials": [{"rel": m["rel"], "role": m["role"], "chars": m["chars"], "path": m["path"]} for m in case["materials"]],
        "missing": case["missing"],
    }
    skilllib.write_json(os.path.join(work, "bundle.json"), bundle)
    skilllib.write_json(os.path.join(work, "ledger.json"), build_ledger(case))
    record = {
        "skill_version": SKILL_VERSION,
        "case_id": case["case_id"],
        "input_sha256": sha256_file(path),
        "material_sha256": {m["rel"]: sha256_file(m["path"]) for m in case["materials"]},
        "prepared_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": "prepared",
        "missing": case["missing"],
    }
    skilllib.write_json(os.path.join(work, "run-record.json"), record)

    s = bundle["scope"]
    print(f"[prepare] case={case['case_id']} 字数区间={s['min_chars']}—{s['max_chars']} 编辑目标带={s['target_low']}—{s['target_high']}")
    for m in bundle["materials"]:
        print(f"[prepare] 材料 {m['role']:<8} {m['rel']} ({m['chars']} 字)")
    if case["missing"]:
        print(f"[prepare] 缺失 {case['missing']} → 只写材料支持的内容，记录缺口，不补造。")
    if status == "none":
        print("[prepare] 全部材料缺失：input.json 只有案例说明，不含研究数据。"
              "此时不要按 task 描述编研究内容；改用对话中给出的材料，或向作者索取材料后重跑。"
              "把该情况写进 run-record.json 的 missing 字段。")
    print(f"[prepare] 工作目录 {work}")
    return 0


def cmd_check(args):
    if not args.draft or not os.path.isfile(args.draft):
        print("[check] 需要 --draft <起草稿>", file=sys.stderr)
        return 2
    with open(args.draft, "r", encoding="utf-8") as fh:
        text = fh.read()

    path, _ = skilllib.find_input(args.input, args.case)
    scope, evidence, case_id = None, "", None
    if path:
        case = skilllib.load_case(path)
        case_id, scope = case["case_id"], case["scope"]
        evidence = "\n".join(m["text"] for m in case["materials"])

    work = os.path.abspath(args.work or os.path.join("runs", str(case_id or "case")))
    os.makedirs(work, exist_ok=True)
    lint_report = lint_defense.lint(text)
    delivery = check_delivery.check(text, scope=scope, evidence_text=evidence)
    if case_id:
        lint_report["case_id"] = case_id
        delivery["case_id"] = case_id
    skilllib.write_json(os.path.join(work, "lint-report.json"), lint_report)
    skilllib.write_json(os.path.join(work, "delivery-report.json"), delivery)

    record_path = os.path.join(work, "run-record.json")
    record = {}
    if os.path.isfile(record_path):
        import json as _json
        with open(record_path, "r", encoding="utf-8") as fh:
            record = _json.load(fh)
    record.update({
        "checked_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "draft_sha256": sha256_file(args.draft),
        "status": "checked" if delivery["status"] != "FAIL" and lint_report["summary"]["P1"] == 0 else "needs_revision",
        "lint": lint_report["summary"],
        "delivery": {"status": delivery["status"], "length": delivery["length"]["status"]},
    })
    skilllib.write_json(record_path, record)

    print(lint_defense.render(lint_report))
    print(check_delivery.render(delivery))
    print(f"[check] 工作目录 {work}")
    blocking = delivery["status"] == "FAIL" or lint_report["summary"]["P1"] > 0
    return 1 if blocking else 0


def cmd_all(args):
    rc = cmd_prepare(args)
    if rc != 0:
        return rc
    return cmd_check(args)


def main(argv=None):
    parser = argparse.ArgumentParser(description="讨论起草 Skill 驱动：定位案例、生成台账、检查草稿")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--input", help="案例 input.json 路径；省略则自动搜索")
        p.add_argument("--case", help="案例编号，如 C01/C02/C03，用于在多个 input.json 中选择")
        p.add_argument("--work", help="工作目录，默认 runs/<case_id>")
        p.add_argument("--draft", help="起草稿路径（check/all 需要）")

    for name in ("prepare", "check", "all"):
        common(sub.add_parser(name))
    args = parser.parse_args(argv)
    return {"prepare": cmd_prepare, "check": cmd_check, "all": cmd_all}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
