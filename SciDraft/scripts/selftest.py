#!/usr/bin/env python3
"""Self-test for the scripts, using synthetic abstract snippets only.

The fixtures are invented toy sentences about an unnamed generic study; they
are deliberately NOT derived from any evaluation case, so this file cannot leak
or pre-bake case answers. Their only purpose is to pin the rules' behaviour:
necessary qualifications must survive, redundant ones must be flagged.

Usage:
    python3 scripts/selftest.py      # exit 0 = all assertions pass
"""

from __future__ import annotations

import os
import sys

sys.dont_write_bytecode = True  # keep the package free of .pyc binaries

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_delivery  # noqa: E402
import lint_defense  # noqa: E402
import skilllib  # noqa: E402

CASES = []


def case(name):
    """Register a test as a decorator: @case("name") def test_xxx()."""
    def register(fn):
        CASES.append((name, fn))
        return fn
    return register


def rules_of(report, pid=None, cat=None):
    hits = report["hits"]
    if pid:
        hits = [h for h in hits if h["rule"].startswith(pid)]
    if cat:
        hits = [h for h in hits if h["cat"] == cat]
    return hits


# --------------------------------------------------------------- lint cases


@case("缺陷化假设（无锚点）判 P1")
def _expect_defectify():
    text = "本研究未排除其他混杂因素，结论仍需谨慎。"
    r = lint_defense.lint(text)
    hits = rules_of(r, cat="Z1")
    assert hits, "Z1 未命中"
    assert hits[0]["severity"] == "P1", hits[0]["severity"]
    assert hits[0]["action"] == "rewrite_or_delete"


@case("带锚点的真实限制降级为 P3 保留")
def _expect_keep_anchored_limit():
    text = "该批样本量较小（48 例，95% CI 0.42—0.88），区间宽度限制了精度判断。"
    r = lint_defense.lint(text)
    hits = rules_of(r, cat="Z5")
    assert hits, "Z5 未命中"
    assert hits[0]["severity"] == "P3", hits[0]["severity"]
    assert hits[0]["action"] == "keep_if_evidence_confirms"


@case("叠加限定判 P1")
def _expect_stacked_hedge():
    r = lint_defense.lint("结果可能提示该方法或许有效。")
    hits = rules_of(r, cat="Z3")
    assert hits and hits[0]["severity"] == "P1", hits


@case("阴性结果趋势化判 P1")
def _expect_trendify():
    r = lint_defense.lint("干预组虽未达到统计学显著，但呈现出明显的趋势。")
    hits = rules_of(r, cat="Z6")
    assert hits, "Z6 未命中"


@case("外推与越级断言判 P1")
def _expect_overclaim():
    r = lint_defense.lint("本研究证明了该机制的普适性，可推广到所有临床人群。")
    assert rules_of(r, cat="Z7"), "Z7 未命中"
    assert rules_of(r, cat="Z8"), "Z8 未命中"


@case("有据正文不产生 P1")
def _expect_clean_lint():
    text = ("在该放大规模下，产物浓度由 2.1 g/L 升至 3.4 g/L（95% CI 1.2—1.5），菌体量未见同步上升。"
            "两组差异在本研究条件下稳定出现，但非随机设计只支持关联性表述。")
    r = lint_defense.lint(text)
    assert r["summary"]["P1"] == 0, [h["rule"] for h in r["hits"] if h["severity"] == "P1"]


@case("缺陷化措辞判 P1（带锚点也不降级）")
def _expect_defect_ization_with_anchor():
    # "批次" is a design anchor, yet the frame+gap shape must stay P1: this is
    # the exact failure mode of turning an outline's open question into a defect.
    text = "本研究的局限在于未能排除培养基批次差异的影响。"
    r = lint_defense.lint(text)
    hits = rules_of(r, pid="Z1-07")
    assert hits, [h["rule"] for h in r["hits"]]
    assert hits[0]["severity"] == "P1", hits[0]["severity"]
    assert hits[0]["action"] == "rewrite_or_delete", hits[0]["action"]
    assert hits[0]["anchors"], "样例应带锚点，用以验证叠加规则"
    assert "待核实" in hits[0]["repair"], hits[0]["repair"]


@case("真实带锚点限制不判 P1（放大验证/非随机设计）")
def _expect_real_limits_stay_clean():
    text = ("5 L 罐的放大验证仅完成一次，产物浓度为 2.1 g/L，尚无重复与区间。"
            "在缺乏随机化的条件下，上述结果更适合作为假设生成。")
    r = lint_defense.lint(text)
    assert r["summary"]["P1"] == 0, [(h["rule"], h["severity"]) for h in r["hits"]]


@case("带数值锚点的合规边界写法不判 P1")
def _expect_anchored_scope_not_defect():
    # Framing word "局限" + concrete n/CI: a legitimate, checkable boundary,
    # not the Q-as-defect shape (no capability-gap predicate).
    text = "本研究局限在于样本量较小（48 例，95% CI 0.42—0.88）。"
    r = lint_defense.lint(text)
    assert r["summary"]["P1"] == 0, [(h["rule"], h["severity"]) for h in r["hits"]]
    assert any(h["severity"] == "P3" for h in r["hits"]), "应降级为 P3 保留待核"


# ----------------------------------------------------------- delivery cases


def _composed(target_composite, with_interval=True, start=1):
    """Build unique, number-bearing filler until the composite count is reached.

    Unique sentences keep the duplicate-sentence warn out of the assertions and
    the digits keep the "no digits" warn out. The content is invented filler.
    """
    out, i = [], start
    while skilllib.metrics("".join(out))["composite"] < target_composite:
        if with_interval:
            out.append(
                f"第{i}批记录显示产物浓度为 {2.0 + i * 0.1:.1f} g/L"
                f"（95% CI {1.0 + i * 0.01:.2f}—{1.3 + i * 0.01:.2f}），菌体量在该批中未见同步变化。"
            )
        else:
            out.append(f"第{i}批记录中产物浓度点估计为 {2.0 + i * 0.1:.1f} g/L，两批之间的差异方向一致。")
        i += 1
    return "".join(out)


@case("交付：合格正文通过")
def _expect_delivery_pass():
    text = f"{_composed(170)}\n\n{_composed(170, start=7)}\n\n{_composed(150, start=20)}"
    report = check_delivery.check(text)
    assert report["length"]["status"] == "PASS", report["length"]
    assert report["status"] in ("OK", "WARN"), report["fails"]
    assert not report["fails"], report["fails"]


@case("交付：标题/列表/元话语判 FAIL")
def _expect_delivery_fail():
    text = "## 讨论\n\n- 要点一\n\n字数：420"
    report = check_delivery.check(text)
    assert report["status"] == "FAIL"
    joined = " ".join(report["fails"])
    assert "D-heading" in joined and "D-bullet" in joined and "D-meta" in joined, joined


@case("交付：字数不足判 FAIL")
def _expect_length_fail():
    report = check_delivery.check("结果稳定，未观察到差异。\n\n第二段给出范围。\n\n第三段衔接后续工作。")
    assert report["length"]["status"] == "FAIL", report["length"]


@case("交付：材料区间未交代产生 WARN")
def _expect_interval_warn():
    evidence = "产物浓度 2.1 g/L，95% CI 1.2—1.5；菌体量未见差异。"
    report = check_delivery.check(_composed(400, with_interval=False), evidence_text=evidence)
    joined = " ".join(report["warns"])
    assert "区间" in joined, joined
    assert "阴性" in joined, joined


@case("范围解析：多种区间写法")
def _expect_scope_parse():
    assert skilllib.parse_scope("起草350—500字中文讨论")["min_chars"] == 350
    assert skilllib.parse_scope("写 500-700 字讨论")["max_chars"] == 700
    assert skilllib.parse_scope("不少于 400 字")["min_chars"] == 400
    s = skilllib.parse_scope("起草350—500字中文讨论")
    assert s["target_low"] >= 350 and s["target_high"] <= 500


@case("三分类预判：待核实不被标为事实")
def _expect_triage():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import run_case
    items = run_case.first_pass_triage("- 会不会还有其他因素参与\n- 建议下一阶段做放大验证\n- 产物浓度显著升高")
    statuses = {i["text"][:6]: i["first_pass"] for i in items}
    assert any(v == "Q" for v in statuses.values()), statuses
    assert any(v == "FU" for v in statuses.values()), statuses


def main():
    failed = 0
    for name, fn in CASES:
        try:
            fn()
            print(f"PASS  {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL  {name}  -> {exc}")
        except Exception as exc:  # noqa: BLE001 - report, do not crash the batch
            failed += 1
            print(f"ERROR {name}  -> {type(exc).__name__}: {exc}")
    print(f"\n{len(CASES) - failed}/{len(CASES)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
