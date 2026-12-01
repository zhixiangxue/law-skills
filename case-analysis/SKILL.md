---
name: case-analysis
description: 分析一宗案件的案卷材料，输出结构化案件图谱（case-graph.json：当事人、诉请、法律关系、事实时间线、证据、争议焦点），并对每个诉请做诉讼时效判定与诉讼费测算。在当事人要求分析案情、评估案件风险、梳理案件关系，或需要案件结构数据供文书起草/证据核查等下游任务使用时触发。
---

# 案件分析 (Case Analysis)

把一宗案件的案卷材料（case.yaml、起诉/应诉材料、证据、合同、往来记录等）转化为一份结构化案件图谱。图谱是唯一权威产出：前端用它渲染案件关系图，文书起草、证据核查、档案生成等下游任务直接读它做进一步推理。

## 分析流程

1. **通读案卷**：先列目录（filesystem-list_dir / filesystem-tree）摸清案卷结构，再读 case.yaml 和关键材料；不要凭文件名猜内容。
2. **抽取结构化事实**：按下方 schema 逐项抽取 parties / claims / relations / events / evidence。
3. **时效判定**：对每个诉请调用 `limitation_calc.py`（确定性脚本），把结果写入 limitation[]。
4. **诉讼费测算**：对有金额的诉请调用 `court_fee_calc.py`（确定性脚本），把结果写入 fees[]。
5. **争议焦点归纳**：对比双方主张，归纳 issues[]。
6. **校验与落盘**：把完整图谱 JSON 交给 `graph_validate.py` 校验，通过后写入 `cases/<slug>/analysis/case-graph.json`；再给律师一份简明中文摘要（不要贴原始 JSON）。

## 图谱 schema（case-graph.json）

```json
{
  "schema": 1,
  "case": "案件名称",
  "parties": [
    {"id": "P1", "name": "张三", "role": "plaintiff", "kind": "individual", "note": "..."}
  ],
  "claims": [
    {"id": "C1", "type": "payment", "description": "要求被告支付货款 75 万元",
     "amount": 750000, "legal_basis": "《民法典》第 626 条", "party": "P1", "against": "P2"}
  ],
  "relations": [
    {"id": "R1", "from": "P1", "to": "P2", "type": "contract",
     "description": "2023-03 签订《采购合同》", "start": "2023-03-01", "end": null}
  ],
  "events": [
    {"id": "E1", "date": "2023-03-01", "title": "签订采购合同",
     "description": "...", "parties": ["P1", "P2"], "evidence": ["V1"]}
  ],
  "evidence": [
    {"id": "V1", "name": "采购合同.pdf", "path": "cases/<slug>/2-evidence/采购合同.pdf",
     "form": "document", "proves": ["C1"], "note": "原件核对无误"}
  ],
  "issues": [
    {"id": "I1", "title": "货款金额是否包含违约金",
     "claims": ["C1"], "summary": "原告主张…，被告认为…"}
  ],
  "limitation": [
    {"claim": "C1", "period_years": 3, "basis": "《民法典》第 188 条",
     "start": "2023-06-01", "expiry": "2026-05-31",
     "interruptions": [{"date": "2024-01-15", "type": "demand", "note": "催款函"}],
     "verdict": "in-time"}
  ],
  "fees": [
    {"claim": "C1", "amount": 750000, "fee": 11300, "halved": false,
     "breakdown": "分段累计明细（见脚本输出）"}
  ]
}
```

**字段约定**：

- `parties[].role`：`plaintiff`（原告/申请人）| `defendant`（被告/被申请人）| `third`（第三人）
- `parties[].kind`：`individual` | `company` | `organization`
- `claims[].type`：`payment`（给付之诉）| `confirmation`（确认之诉）| `change`（变更之诉）
- `relations[].type`：`contract` | `tort` | `employment` | `family` | `property` | `loan` | `other`
- `evidence[].form`：`document` | `electronic` | `witness` | `physical` | `audio_video`
- `limitation[].verdict`：`in-time`（在时效内）| `expired`（已过时效）| `borderline`（临界，需人工确认）
- 金额一律为数字（人民币元），不带千分位；日期一律 `YYYY-MM-DD`。
- `id` 引用用 `P1/C1/R1/E1/V1/I1` 形式；能确定出处的内容务必写 `legal_basis` / `path`，不确定的字段置 `null` 或留空，不要编造。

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

### graph_validate.py — 图谱校验

```bash
echo '<case-graph.json 内容>' | python scripts/graph_validate.py
```

输出 `{"ok": true}` 或错误列表。**落盘前必须校验通过**；校验失败按提示修正后重试。

## 输出要求

1. `cases/<slug>/analysis/case-graph.json`：校验通过的完整图谱（UTF-8，2 空格缩进）。
2. 对话回复：简明中文摘要——案件概况、当事人关系、每个诉请的时效判定结论、诉讼费合计、争议焦点列表、证据缺口提示。不贴原始 JSON。
3. 案卷中没有的信息不要推断：当事人不明、金额不确定、证据缺失，如实注明。
