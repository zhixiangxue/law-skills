# law-skills

Law Work 的 agent skill 市场仓库。law-work 应用把本仓库作为 market
（`MARKET_URL`），启动时 clone/pull 到 `~/LawWork/law-skills`，用户在
应用内「工具市场」安装（`uv sync`）、开关（`skill.local.toml`）。

## 目录约定

每个顶层目录是一个 skill：

```
<skill-id>/
├── SKILL.md          # Anthropic SKILL.md 格式（frontmatter 的 name 即工具名）
├── skill.toml        # 市场元数据：name / description / version / installable / default_enabled
├── pyproject.toml    # uv 项目：dependencies + dev dependencies（含 pytest）
├── scripts/          # 确定性脚本：stdin JSON → stdout JSON，纯标准库优先
└── test/
    ├── test_scripts.py   # 脚本单元测试（离线可跑）
    ├── test_e2e.py       # 端到端（需 ~/LawWork/settings/settings.yaml 的 LLM 配置，否则 skip）
    └── fixtures/         # 测试案卷
```

## 约定

- 确定性计算（诉讼时效、诉讼费……）必须用脚本，LLM 只做编排，永不心算。
- 脚本纯标准库优先；需要第三方库时声明在 `pyproject.toml`，安装由应用内
  `uv sync` 完成。
- 设备本地状态不入库：`*/uv.lock`、`*/skill.local.toml`、`*/.venv/`
  已在 `.gitignore`。
- 发布新 skill = push 本仓库；用户端在应用内「工具市场」点刷新即拉取，
  无需升级应用。

## 本地开发

```bash
cd case-analysis
uv sync
.venv/bin/python -m pytest test/test_scripts.py -q
```

## 技能清单

| 目录 | 说明 |
| --- | --- |
| `case-analysis` | 案件分析：读案卷 → 出结构化案件图（case-graph.json）+ 中文摘要 |
