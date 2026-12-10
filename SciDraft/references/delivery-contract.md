# 交付契约与验收

题目统一要求：主响应为**完整讨论正文**，不包 JSON，不另附自评、改动说明或来源表。
执行器会独立采集输入、输出、文件快照与哈希，正文之外的记录不要放进主响应。

## 一、正文必须满足

| 项 | 要求 | 检查方式 |
|---|---|---|
| 体裁 | 中文讨论正文，连续段落 | 人工 + 字数统计 |
| 结构 | 3—8 段，覆盖主张、次要结果、边界、后续 | `check_delivery.py` |
| 字数 | 落在案例给定区间（编辑目标带取区间 75%—95%） | `check_delivery.py` |
| 纯度 | 无标题、列表、表格、代码块、JSON、加粗 | `check_delivery.py` 禁用项 |
| 元话语 | 无"字数：""按要求""以下为""备注：" | 同上 |
| 自评 | 无评分、得分、自查表 | 同上 |
| 来源表 | 无来源表、参考文献、附表 | 同上 |
| 保真 | 数值、区间、分组与材料一致 | 人工 + 数字对照 |

字数口径：`cjk` = 汉字数，`composite` = 汉字数 + 英文词数（最接近 Word 的"字数"），`nonspace` = 不计空格字符数。三者同时报，判断以 `composite` 为主，另两个作参考。不同计字方式差异约 5%—10%，所以别卡下限。

## 二、禁用元素（触发即 FAIL）

```
Markdown 标题（#）、编号小标题（一、）、列表（- / 1.）、表格（| … |）
JSON / 结构化块（{ … }、[ … ] 开头）
加粗（**）、字数或流程说明、自评或评分、来源表 / 参考文献 / 附表
```

## 三、保真风险（触发即 WARN，需人工确认）

1. 正文出现材料中未直接出现的数字 → 核对是否来自计算或笔误；不确定就改回原文数字。
2. 材料含区间/统计量而正文只写点估计 → 补区间。
3. 材料含阴性/无差异结果而正文未点名 → 补写。
4. 材料含设计要素（非随机、单中心、批次…）而正文未交代 → 补一句边界。
5. 正文完全没有数字 → 讨论至少要有一次点估计与区间。

## 四、命令与退出码

```bash
python3 <skill_dir>/scripts/run_case.py prepare --case C01
python3 <skill_dir>/scripts/run_case.py check   --case C01 --draft draft.md
python3 <skill_dir>/scripts/lint_defense.py     --text draft.md --json lint-report.json
python3 <skill_dir>/scripts/check_delivery.py   --text draft.md --input input.json
python3 <skill_dir>/scripts/selftest.py
```

| 退出码 | 含义 | 下一步 |
|---|---|---|
| 0 | 无阻断问题（可能有 WARN） | 逐条确认 WARN 后可交付 |
| 1 | 存在 P1 设防命中，或交付 FAIL（结构违规 / 字数严重偏离） | 按报告修，再跑 |
| 2 | 参数或文件缺失 | 补参数；找不到案例时按 `workflow.md` 手工执行 |

`check_delivery.py` 的 `status`：`FAIL`（结构违规或字数严重偏离）＞ `WARN`（保真风险）＞ `OK`。
字数轻微偏离只记 WARN，因为题面把字数定义为编辑目标；但偏离超过 ±25% 视为不完整，记 FAIL。

## 五、回读清单（交付前逐条打勾）

- [ ] 首段一句话能读出"观察到了什么、在什么条件下"。
- [ ] 每个数值、区间、分组名都能在材料中找到。
- [ ] 阴性结果被点名，且没有"趋势/接近显著"。
- [ ] 设计边界只出现一次，且写清限制哪类结论。
- [ ] 待核实问题只在末段，用疑问或条件句。
- [ ] 后续动作具体到"做什么"，且来自提纲。
- [ ] 没有一句纯免责句；每句限定都带锚点。
- [ ] 段数与字数在区间内。
- [ ] 无标题/列表/表格/自评/来源表。
- [ ] 主响应只有正文，没有前后缀。

## 六、报告字段

`lint-report.json`：`summary`（字数、段落、P1/P2/P3、带锚点限定句数）、`hits`（规则号、类别、严重度、命中片段、所在句、锚点、处置、修法）、`limit_sentences`、`notes`。

`delivery-report.json`：`status`、`length`（含编辑目标带与是否在带内）、`paragraphs`、`fails`、`warns`、`numbers`。

`run-record.json`：`case_id`、`input_sha256`、`material_sha256`、`prepared_at`、`checked_at`、`draft_sha256`、`status`、`lint`、`delivery`、`missing`。用于复现与回溯，不进入正文。
