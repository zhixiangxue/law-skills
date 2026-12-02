"""Deterministic unit tests for the case-analysis scripts and schema.

No LLM involved — these pin the statutory math and the CaseGraph
validation rules so a refactor can never silently change a number or a
schema rule. Run from the skill dir:

    .venv/bin/python -m pytest test/test_scripts.py -v
"""
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SKILL_DIR))

import limitation_calc  # noqa: E402
import court_fee_calc  # noqa: E402
from schema import CaseGraph  # noqa: E402


# ── limitation_calc ─────────────────────────────────────────────────────────

def _limit(payload: dict) -> list[dict]:
    out = subprocess.run(
        [sys.executable, str(SCRIPTS / "limitation_calc.py")],
        input=json.dumps(payload), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)["results"]


def test_general_three_years():
    """民法典第 188 条: 3 years from the day the right-holder knew."""
    rows = _limit({"claims": [{"claim_id": "C1", "claim_type": "general",
                               "known_date": "2023-06-01"}],
                   "today": "2026-06-01"})
    assert rows[0]["period_years"] == 3
    assert rows[0]["expiry"] == "2026-06-01"
    # the expiry day itself is still within the period, but flagged
    # borderline so the lawyer sees the deadline looming
    assert rows[0]["verdict"] == "borderline"


def test_expired_next_day():
    rows = _limit({"claims": [{"claim_id": "C1", "claim_type": "general",
                               "known_date": "2023-06-01"}],
                   "today": "2026-06-02"})
    assert rows[0]["verdict"] == "expired"


def test_interruption_restarts_clock():
    """民法典第 195 条: interruption restarts the period from its date."""
    rows = _limit({"claims": [{"claim_id": "C1", "claim_type": "general",
                               "known_date": "2023-06-01",
                               "interruptions": [{"date": "2024-01-15",
                                                  "type": "demand"}]}],
                   "today": "2026-06-02"})
    assert rows[0]["start"] == "2024-01-15"
    assert rows[0]["expiry"] == "2027-01-15"
    assert rows[0]["verdict"] == "in-time"


def test_labor_one_year():
    """劳动争议调解仲裁法第 27 条: 1 year."""
    rows = _limit({"claims": [{"claim_id": "C1", "claim_type": "labor",
                               "known_date": "2023-06-01"}],
                   "today": "2024-07-01"})
    assert rows[0]["period_years"] == 1
    assert rows[0]["expiry"] == "2024-06-01"
    assert rows[0]["verdict"] == "expired"


def test_twenty_year_cap():
    """第 188 条第 2 款: 20 years from when the right was harmed."""
    rows = _limit({"claims": [{"claim_id": "C1", "claim_type": "general",
                               "known_date": "2020-01-01",
                               "damage_date": "2000-01-01"}],
                   "today": "2021-06-01"})
    assert rows[0]["max_period_expiry"] == "2020-01-01"
    assert rows[0]["verdict"] == "expired"  # cap overrides the 3y clock


def test_suspension_in_last_six_months():
    """第 194 条: suspension in the final 6 months adds 6 months after it ends."""
    rows = _limit({"claims": [{"claim_id": "C1", "claim_type": "general",
                               "known_date": "2023-06-01",
                               "suspensions": [{"start": "2026-01-10",
                                                "end": "2026-03-10",
                                                "type": "force_majeure"}]}],
                   "today": "2026-06-02"})
    assert rows[0]["expiry"] == "2026-09-10"


def test_february_leap_clamp():
    """民法典第 201 条: Feb-29 start clamps to Feb-28 the next year."""
    rows = _limit({"claims": [{"claim_id": "C1", "claim_type": "labor",
                               "known_date": "2024-02-29"}],
                   "today": "2025-02-28"})
    assert rows[0]["expiry"] == "2025-02-28"


def test_bad_date_rejected():
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "limitation_calc.py")],
        input=json.dumps({"claims": [{"claim_id": "C1",
                                      "known_date": "not-a-date"}]}),
        capture_output=True, text=True)
    assert proc.returncode != 0
    assert "error" in json.loads(proc.stdout)


# ── court_fee_calc ───────────────────────────────────────────────────────────

def _fee(payload: dict) -> dict:
    out = subprocess.run(
        [sys.executable, str(SCRIPTS / "court_fee_calc.py")],
        input=json.dumps(payload), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@pytest.mark.parametrize("amount,expected", [
    (5_000, 50),          # ≤1万 flat
    (10_000, 50),         # bracket edge
    (100_000, 2_300),     # 2.5% − 200
    (200_000, 4_300),     # 2% + 300
    (500_000, 8_800),     # 1.5% + 1,300
    (750_000, 11_300),    # 1% + 3,800
    (1_000_000, 13_800),  # 1% + 3,800 at edge
    (2_000_000, 22_800),  # 0.9% + 4,800
    (30_000_000, 191_800),  # >2000万: 0.5% + 41,800
])
def test_property_schedule(amount, expected):
    out = _fee({"claims": [{"claim_id": "C1", "case_type": "property",
                            "amount": amount}]})
    assert out["fees"][0]["fee"] == expected


def test_labor_flat_ten():
    out = _fee({"claims": [{"claim_id": "C1", "case_type": "labor"}]})
    assert out["fees"][0]["fee"] == 10


def test_divorce_excess():
    """离婚: 300 base + 0.5% of marital property above ¥200k."""
    out = _fee({"claims": [{"claim_id": "C1", "case_type": "divorce",
                            "amount": 500_000}]})
    assert out["fees"][0]["fee"] == 1_800  # 300 + 0.5% × 300k


def test_personality_cap():
    """人格权: capped at ¥100k total."""
    out = _fee({"claims": [{"claim_id": "C1", "case_type": "personality",
                            "amount": 20_000_000}]})
    assert out["fees"][0]["fee"] == 100_000


def test_preservation_cap():
    out = _fee({"claims": [{"claim_id": "C1", "case_type": "property",
                            "amount": 100_000}],
                "preservation_amount": 25_000_000})
    assert out["preservation"]["fee"] == 5_000  # capped


def test_halving():
    out = _fee({"claims": [{"claim_id": "C1", "case_type": "property",
                            "amount": 750_000}], "halved": True})
    assert out["fees"][0]["fee"] == 5_650  # 11300 // 2


# ── CaseGraph schema ───────────────────────────────────────────────────────

def _valid_graph() -> dict:
    return {
        "schema": 1,
        "case": "测试案件",
        "parties": [{"id": "P1", "name": "张三", "role": "plaintiff",
                     "kind": "individual"},
                    {"id": "P2", "name": "某公司", "role": "defendant",
                     "kind": "company"}],
        "claims": [{"id": "C1", "type": "payment",
                    "description": "支付货款", "amount": 100000,
                    "party": "P1", "against": "P2"}],
        "relations": [{"id": "R1", "from": "P1", "to": "P2",
                       "type": "contract"}],
        "events": [{"id": "E1", "date": "2023-03-01", "title": "签约"}],
        "evidence": [{"id": "V1", "name": "合同", "form": "document",
                      "proves": ["C1"]}],
        "issues": [{"id": "I1", "title": "金额争议", "claims": ["C1"]}],
        "limitation": [{"claim": "C1", "verdict": "in-time",
                        "period_years": 3, "expiry": "2026-06-01"}],
        "fees": [{"claim": "C1", "fee": 2300, "amount": 100000}],
    }


def test_valid_graph_passes():
    CaseGraph.model_validate(_valid_graph())


def test_missing_required_sections():
    with pytest.raises(ValidationError):
        CaseGraph.model_validate({"schema": 1, "case": "x"})


def test_dangling_relation_reference():
    graph = _valid_graph()
    graph["relations"] = [{"id": "R1", "from": "P1", "to": "P99",
                           "type": "contract"}]
    with pytest.raises(ValidationError, match="unknown party"):
        CaseGraph.model_validate(graph)


def test_bad_event_date():
    graph = _valid_graph()
    graph["events"] = [{"id": "E1", "date": "2023/03/01", "title": "x"}]
    with pytest.raises(ValidationError):
        CaseGraph.model_validate(graph)


def test_bad_verdict_enum():
    graph = _valid_graph()
    graph["limitation"] = [{"claim": "C1", "verdict": "maybe",
                            "period_years": 3, "expiry": "2026-06-01"}]
    with pytest.raises(ValidationError):
        CaseGraph.model_validate(graph)


def test_relation_from_alias():
    """The JSON key is `from` (alias); the field is `from_`."""
    graph = CaseGraph.model_validate(_valid_graph())
    assert graph.relations[0].from_ == "P1"
    dumped = graph.model_dump(mode="json", by_alias=True)
    assert dumped["relations"][0]["from"] == "P1"


# ── direct function imports (same math, no subprocess) ──────────────────────

def test_limitation_compute_claim_direct():
    row = limitation_calc.compute_claim(
        {"claim_id": "C1", "claim_type": "general",
         "known_date": "2023-06-01"},
        today=date(2026, 12, 1))
    assert row["expiry"] == "2026-06-01"
    assert row["verdict"] == "expired"


def test_fee_property_direct():
    out = court_fee_calc.property_fee(750_000)
    assert out["fee"] == 11_300


def test_casegraph_direct_ok():
    graph = CaseGraph.model_validate(_valid_graph())
    assert graph.case == "测试案件"
