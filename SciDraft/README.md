# 使用说明（discussion-drafting）

本包是一个可直接被 Agent 加载的 Skill：输入研究记录 + 讨论提纲 + 文体与字数要求，输出一版可直接编辑的讨论正文，并自带设防扫描与交付检查。

## 一、安装

包内全是 UTF-8 文本，无第三方依赖、无网络访问、无凭据。

```bash
# 任选其一
cp -R <package> ~/.dsh/skills/discussion-drafting          # 个人 skill 目录
# 或由执行器挂载到 /skills/weekly-skill（本题评测位置）
```

要求：Python 3.8+（仅用标准库）。没有 Python 也能用——规则全在 `references/`，手工程序见 `references/workflow.md`。

> `GITHUB_URL.txt` 指向公开仓库中的 SciDraft 作品目录。

目录结构：

```
SKILL.md                 入口（frontmatter: name/description + 流程 + 门禁 + 硬规则）
README.md                本文件
SUBMISSION.md            提交说明（任务/设计/效果）
GITHUB_URL.txt           公开作品链接
config/rules.json        扫描规则、锚点词表、交付禁用项
scripts/run_case.py      prepare / check / all
scripts/lint_defense.py  冗余设防扫描
scripts/check_delivery.py 字数·结构·纯度·保真检查
scripts/skilllib.py      案例定位与解析工具
scripts/selftest.py      15 项自检
references/              判定树、写作规则、八类症状、交付契约、手工流程
```

## 二、调用

```bash
# 1) 装载案例：找到 input.json，解析 materials，写 bundle/ledger/run-record
python3 scripts/run_case.py prepare --case C01
#    也支持显式路径
python3 scripts/run_case.py prepare --input /app/environment/cases/C01/input.json

# 2) 起草后自检
python3 scripts/run_case.py check --case C01 --draft draft.md

# 也可分开跑
python3 scripts/lint_defense.py --text draft.md --json lint-report.json
python3 scripts/check_delivery.py --text draft.md --input input.json

# 3) 验证脚本自身
python3 scripts/selftest.py
```

在 Agent 里：加载本 Skill 后，直接按 `SKILL.md` 读材料、写作和双向回读。命令是本地诊断工具；任务说明无需终端计数时，直接完成正文。

## 三、输入约定

`input.json` 至少含 `case_id`、`task`、`materials`；`material_base` 为"相对此 input.json"时有则按它解析。材料文件名不固定：脚本按文件名中的 `evidence`/`outline`/`record`/`result` 归类，认不出就归到 `other`，仍会读入。

`task` 里的字数写法支持 `350—500字`、`500-700 字`、`不少于 400 字`；解析不到时用默认区间 350—700 并按整个区间验收（不强加编辑目标带）。

## 四、输出约定

主响应**只有正文**：中文连续段落，无标题、列表、表格、JSON、加粗、来源表、自评、字数说明。
工作文件（`runs/<case_id>/*.json`）只作留档，不随正文交付。

## 五、限制

- 不做统计重算：区间、检验量只搬运不改写；需要重算请另配工具。
- 不引入外部文献：材料以外的机制、对比、引用一律不写。
- 规则表是提示器不是裁判：Z1—Z8 命中需回台账判断，误报要记录理由后保留。
- 中文为主；英文写作可复用状态分类与力度阶梯，但句式模板需改写。
- 脚本依赖 Python 3；无 Python 时走手工流程，功能等价但无自动计数。

## 六、失败与处理

| 现象 | 处理 |
|---|---|
| `prepare` 找不到 input.json | 用对话中给的材料继续；手工执行 `references/workflow.md`；记录缺口 |
| 材料缺失 | 只写其余材料支持的结论，不补造；运行记录写 `missing` |
| `lint` 大量误报 | 检查 `config/rules.json` 的锚点词表是否覆盖本领域术语；误报理由写入 run-record |
| `check_delivery` FAIL | 先修结构（标题/列表/表格/元话语），再调字数；字数靠补有依据内容，不注水 |
| 字数总差一点 | 补区间、分组、边界句；仍不足则减少同义重复而非删事实 |

## 七、自查

```bash
python3 scripts/selftest.py       # 期望 15/15 通过
python3 scripts/run_case.py check --case C01 --draft draft.md   # 期望 P1=0、status 非 FAIL
```

再按 `references/delivery-contract.md` 第五节回读清单逐条打勾。

## 八、复用到新案例

1. 放好新案例的 `input.json` 与材料目录（结构可不同，文件名含 evidence/outline 即可）。
2. `prepare --input <新 input.json>`：得到该案例的字数区间、材料清单与提纲预判。
3. 按 `SKILL.md` 第 2—4 步定状态、建台账、起草。
4. `check` 过关后输出正文。
5. 领域术语若常被误判，把该术语加入 `config/rules.json` 的 `anchor` 词表——这是唯一的领域适配点。
