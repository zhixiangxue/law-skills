---
name: case-analysis
description: 分析一宗案件的案卷目录（任意数量、任意格式的案卷文件），输出结构化案件图谱（CaseGraph：当事人、诉请、法律关系、事实时间线、证据、争议焦点），并对每个诉请做诉讼时效判定与诉讼费测算。在当事人要求分析案情、评估案件风险、梳理案件关系，或需要案件结构数据供文书起草/证据核查等下游任务使用时触发。
---

# 案件分析 (Case Analysis)

把一宗案件的案卷目录（起诉/应诉材料、证据、合同、往来记录等，任意数量、任意格式的文件）转化为一份结构化案件图谱（CaseGraph）。图谱是唯一权威产出：你的最终回复里必须完整给出结构化数据与中文摘要。**本 skill 只产出数据结构**——文件产物（`case-graph.json` / `case-graph.html`）与渲染由宿主在收集结构化输出后生成（参考实现见 `examples/`，skill 语义之外的宿主侧代码），你不需要写文件，也不需要调用渲染脚本。

**边界约定**：本 skill 只定义分析流程、图谱 schema 与确定性计算脚本。案卷文件怎么读（PDF、扫描件、图片、Excel 等具体格式的处理）由宿主工具完成——调用哪个工具、如何处理具体格式，由你根据案卷情况自行决定。渲染、文件落盘等展示/持久化动作是宿主侧的职责（参考实现见 `examples/`），不属于本 skill。

## 分析流程

1. **摸清案卷**：用可用的文件系统工具列出案卷目录，弄清案卷里有哪些文件；不要凭文件名猜内容。
2. **通读材料**：用可用的文件读取工具逐个读取案卷材料（起诉状/答辩状、合同、对账单、流水、聊天记录、生效裁判文书等），事实以材料记载为准。
3. **抽取结构化事实**：按下方 schema 逐项抽取 parties / claims / relations / events / evidence。
4. **时效判定**：对每个诉请调用 `limitation_calc.py`（确定性脚本），把结果写入 limitation[]。
5. **诉讼费测算**：对有金额的诉请调用 `court_fee_calc.py`（确定性脚本），把结果写入 fees[]。
6. **争议焦点归纳**：对比双方主张，归纳 issues[]。
7. **输出**：在最终回复中完整给出结构化数据（当事人、诉请、关系、事件、证据、争议焦点、每个诉请的时效判定与诉讼费数字），并附一段简明中文摘要。文件产物由宿主在收集结构化输出后生成——你不需要写文件，也不需要调用渲染脚本。

## 图谱结构（结构化输出）

分析结果是一张图：**节点表 + 边表**。宿主通过 chak 结构化输出（`returns=CaseGraph`）收集，类型、枚举、日期格式与引用完整性由 schema（Pydantic 模型）强制校验——你按下面的语义填充，引用必须指向已存在的节点，否则校验失败。

**节点**：

- `parties[]` 当事人。`role`：`plaintiff`（原告/申请人）| `defendant`（被告/被申请人）| `third`（第三人）；`kind`：`individual` | `company` | `organization`
- `claims[]` 诉请。`type`：`payment`（给付之诉）| `confirmation`（确认之诉）| `change`（变更之诉）；`amount` 人民币元数字，无金额置 null；`party`/`against` 指向当事人节点
- `events[]` 事实时间线。`date` 一律 `YYYY-MM-DD`；`parties`/`evidence` 指向对应节点
- `evidence[]` 证据。`form`：`document` | `electronic` | `witness` | `physical` | `audio_video`；`path` 填文件在案卷目录内的实际相对路径；`proves` 指向被证明的诉请节点
- `issues[]` 争议焦点。`claims` 指向涉及的诉请节点

**边**：

- `relations[]` 当事人关系边（`from`→`to` 指向当事人节点）。`type`：`contract` | `tort` | `employment` | `family` | `property` | `loan` | `other`；`start`/`end` 为日期或 null
- `limitation[]`、`fees[]` 挂到诉请节点上，`claim` 指向诉请节点

**约定**：

- `id` 用 `P1/C1/R1/E1/V1/I1` 形式；金额一律数字不带千分位；日期一律 `YYYY-MM-DD`
- `limitation[].verdict`：`in-time`（在时效内）| `expired`（已过时效）| `borderline`（临界，需人工确认）
- 能确定出处的内容务必写 `legal_basis` / `path`；不确定的字段置 `null` 或留空，不要编造

## 确定性脚本（禁止心算）

时效与诉讼费必须由脚本计算，把事实参数喂给脚本，引用脚本输出；绝不自己推算数字。

### limitation_calc.py — 诉讼时效判定

```bash
echo '{"claims": [{"claim_id": "C1", "claim_type": "general",
  "known_date": "2023-06-01",
  "interruptions": [{"date": "2024-01-15", "type": "demand"}],
  "suspensions": []}], "today": "2026-12-01"}' \
  | python scripts/limitation_calc.py
```

- `claim_type`：`general`（普通民事 3 年）| `labor`（劳动仲裁 1 年）| `international_trade`（4 年）| `life_insurance`（人寿保险金 5 年）
- `known_date`：权利人知道或应当知道权利受损及义务人之日（起算日）；无把握时用事件发生日并注明
- `interruptions[].type`：`suit`（起诉/仲裁）| `demand`（主张权利）| `agreement`（义务人同意履行）
- `suspensions[].type`：`force_majeure` | `incapacity` | `control`（权利人被控制）| `other`
- 脚本按《民法典》第 188-199 条、《劳动争议调解仲裁法》第 27 条推导起算/中断/中止/到期日，输出 verdict 供你直接引用

### court_fee_calc.py — 诉讼费测算

```bash
echo '{"claims": [{"claim_id": "C1", "case_type": "property", "amount": 750000}],
  "halved": false, "preservation_amount": 0}' \
  | python scripts/court_fee_calc.py
```

- `case_type`：`property`（财产案件，分段累计）| `labor`（劳动争议 10 元）| `divorce`（离婚 50-300，财产超 20 万部分 0.5%）| `personality`（人格权 100-500，损害赔偿超 5 万部分 1%，上限 10 万）| `other_non_property`（其他非财产 50-100）| `admin`（行政案件）
- `halved: true` 表示调解结案/撤诉/简易程序的减半情形
- `preservation_amount` 为财产保全金额（0 表示未申请保全）
- 脚本按《诉讼费用交纳办法》（国务院令第 481 号）分段累计，输出费用明细

## 输出要求

1. 最终回复包含两部分：先完整给出结构化数据（当事人、诉请、关系、事件、证据、争议焦点，以及每个诉请的时效判定与诉讼费数字），再给律师一段简明中文摘要——案件概况、当事人关系、每个诉请的时效判定结论、诉讼费合计、争议焦点列表、证据缺口提示。不贴原始 JSON。
-2. 文件产物由宿主在收集结构化输出后生成（写 json、渲染 html，参考 `examples/`），你不需要产文件，也不调用渲染脚本。
-3. 结构化输出（`returns=CaseGraph`）是唯一权威数据：json 与 html 都从它生成，回复中贴出的结构化数据必须与之一致。
-4. 时效与诉讼费数字必须引用脚本输出，禁止心算；案卷中没有的信息不要推断：当事人不明、金额不确定、证据缺失，如实注明。
