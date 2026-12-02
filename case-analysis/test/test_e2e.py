"""case-analysis e2e test — runs the skill through the host reference wrapper.

Needs a configured LLM. The key is read from the app's runtime settings
(~LawWork/settings/settings.yaml, `llm:` section), exactly like the app
resolves providers. When no model is configured the test skips — the
deterministic test_scripts.py suite stays the CI gate.

The assembly mirrors production: the host side of the contract is
examples/host_example.py — it drives a chak Conversation with ClaudeSkill
+ PyRunner, FileSystem lists the case directory, a thin fyle wrapper
turns any file format into Markdown. The host collects the typed CaseGraph
via chak structured output (asend(..., returns=CaseGraph)) and renders
after collection via the skill's publish_graph.py tool — the model never
writes raw JSON and never touches rendering.

From this skill dir (skill venv from `uv sync`):
    .venv/bin/python -m pytest test/test_e2e.py -v --asyncio-mode=auto
"""
import json
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

from schema import CaseGraph

SKILL_DIR = Path(__file__).resolve().parents[1]
CASE_DIR = SKILL_DIR / "test" / "fixtures" / "买卖合同纠纷"
sys.path.insert(0, str(SKILL_DIR))
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "examples"))

from court_fee_calc import property_fee  # noqa: E402
from host_example import analyze  # noqa: E402

# ── model config (same resolution path as the app: settings/llm.py) ──
_SETTINGS = Path.home() / "LawWork" / "settings" / "settings.yaml"
if not _SETTINGS.exists():
    # legacy filename, migrated by the app on first boot
    _SETTINGS = Path.home() / "LawWork" / "settings" / "models.yaml"

API_KEY = None
if _SETTINGS.exists():
    try:
        cfg = yaml.safe_load(_SETTINGS.read_text("utf-8"))
        API_KEY = cfg["llm"]["deepseek"]["api_key"]
    except (KeyError, TypeError):
        API_KEY = None


@pytest.fixture
def output_dir(request) -> Path:
    """Where the host wrapper publishes its artifacts.

    Override with --case-graph-out; by default the artifacts land under
    the repo's ignored tmp/ dir (cases/ is a runtime output dir, not part
    of the skill).
    """
    out = request.config.getoption("--case-graph-out")
    if out:
        return Path(out)
    return (
        Path(__file__).resolve().parents[2]
        / "tmp" / "cases" / "买卖合同纠纷" / "analysis"
    )


@pytest.mark.asyncio
async def test_analyze_fixture_case(output_dir: Path):
    if API_KEY is None:
        pytest.skip("no LLM configured in ~LawWork/settings/settings.yaml")
    graph, summary = await analyze(
        CASE_DIR, output_dir, today=date(2026, 11, 27))
    # The fixture pins the numbers: 750k claim → 11,300 fee. For the
    # limitation rows the verdict must be in-time and the expiry must be a
    # legal restart date + 3 years — the model may pick any of the
    # interruption events (demand letter 2024-01-15, signed reconciliation
    # 2025-05-20, filing 2026-11-20), and each answer is correct.
    assert graph is not None, "structured output failed (see warnings above)"
    assert any("恒泰" in p.name for p in graph.parties)
    # Fees are statutory: every row must match the bracket schedule for its
    # own amount (catches mental math), and the 750k claim row must exist.
    assert graph.fees, "no fee rows"
    for f in graph.fees:
        expected = property_fee(f.amount)["fee"]
        assert f.fee == expected, (
            f"fee {f.fee} != statutory fee {expected} for amount {f.amount}")
    assert any(f.fee == 11_300 for f in graph.fees), \
        f"fee rows: {[(f.claim, f.amount, f.fee) for f in graph.fees]}"
    legal_expiries = {
        date(2027, 1, 15),   # 催款函 2024-01-15 中断 + 3 年
        date(2028, 5, 20),   # 对账确认 2025-05-20 中断 + 3 年
        date(2029, 11, 20),  # 起诉 2026-11-20 中断 + 3 年
    }
    rows = [(l.claim, l.expiry, l.verdict, l.start) for l in graph.limitation]
    assert any(
        verdict == "in-time" and expiry in legal_expiries
        for _, expiry, verdict, _ in rows
    ), f"limitation rows: {rows}"
    assert summary  # the lawyer-facing summary is part of the output
    # The wrapper published both artifacts from the same data the host
    # validated — the json on disk must round-trip to the collected graph.
    json_path = output_dir / "case-graph.json"
    html_path = output_dir / "case-graph.html"
    assert json_path.exists(), f"missing artifact: {json_path}"
    assert html_path.exists(), f"missing artifact: {html_path}"
    dumped = json.loads(json_path.read_text(encoding="utf-8"))
    assert CaseGraph.model_validate(dumped) == graph
    assert html_path.stat().st_size > 30_000, "html looks empty"
