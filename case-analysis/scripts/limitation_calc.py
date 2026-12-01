#!/usr/bin/env python3
"""Limitation period calculator for Chinese civil claims (确定性脚本).

Deterministic computation of limitation periods — never trust LLM math.

Legal basis (法律依据):
  - 《中华人民共和国民法典》第 188 条: general 3-year period, 20-year cap
  - 民法典第 594 条: 4 years for international goods sale / tech import-export
  - 《中华人民共和国保险法》第 26 条: 5 years for life-insurance benefits
  - 《中华人民共和国劳动争议调解仲裁法》第 27 条: 1 year for labor arbitration
  - 民法典第 195 条 (interruption), 第 194 条 (suspension)
  - 民法典第 200/201 条 (period counting: the starting day itself is not
    counted; the last day is the corresponding day in the expiry month,
    falling back to the month's last day when absent)

Input (stdin JSON):
  {
    "claims": [
      {
        "claim_id": "C1",
        "claim_type": "general",        // general|labor|international_trade|life_insurance
        "known_date": "2023-06-01",     // date the right-holder knew/should have known
        "damage_date": "2023-05-01",    // optional: when the right was harmed (20y cap)
        "interruptions": [{"date": "2024-01-15", "type": "demand", "note": "催款函"}],
        "suspensions": [{"start": "2025-11-01", "end": "2026-01-10", "type": "force_majeure"}]
      }
    ],
    "today": "2026-12-01"               // optional, defaults to system date
  }

Output (stdout JSON):
  {"results": [
    {"claim": "C1", "period_years": 3, "basis": "《民法典》第 188 条",
     "start": "2023-06-01", "expiry": "2026-06-01",
     "interruptions": [...], "suspensions": [...],
     "verdict": "in-time"}              // in-time|expired|borderline
  ]}

Exit code 0 on success; non-zero with {"error": ...} on bad input.
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime

# period_years per claim type (values are stated in the statutes above)
PERIODS = {
    "general": 3,
    "labor": 1,
    "international_trade": 4,
    "life_insurance": 5,
}

BASIS = {
    "general": "《民法典》第 188 条",
    "labor": "《劳动争议调解仲裁法》第 27 条",
    "international_trade": "《民法典》第 594 条",
    "life_insurance": "《保险法》第 26 条",
}

MAX_PERIOD_YEARS = 20  # 民法典第 188 条第 2 款

# A "borderline" verdict fires within this many days before expiry.
BORDERLINE_DAYS = 90

VALID_INTERRUPTION = {"suit", "demand", "agreement"}
VALID_SUSPENSION = {"force_majeure", "incapacity", "control", "other"}


def _parse_date(raw: str) -> date:
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError(f"invalid date: {raw!r} (expect YYYY-MM-DD)")


def add_years(d: date, years: int) -> date:
    """Corresponding day in the target month; clamp to month end when absent.

    Example: 2024-02-29 + 1y -> 2025-02-28 (民法典第 201 条).
    """
    y = d.year + years
    m = d.month
    day = d.day
    while True:
        try:
            return date(y, m, day)
        except ValueError:
            # day overflows the month (e.g. 31 -> Feb) — use the month's last day
            if day == 1:
                raise
            day -= 1


def _timeline(claim: dict) -> list[tuple[date, str, str]]:
    """Flatten interruptions + suspensions into a chronological event list."""
    events: list[tuple[date, str, str]] = []
    for it in claim.get("interruptions") or []:
        events.append((_parse_date(it["date"]), "interruption", it.get("type", "demand")))
    for su in claim.get("suspensions") or []:
        events.append((_parse_date(su["start"]), "suspend-start", su.get("type", "other")))
        events.append((_parse_date(su["end"]), "suspend-end", su.get("type", "other")))
    return sorted(events, key=lambda e: e[0])


def _bad_input(msg: str) -> dict:
    return {"error": msg}


def compute_claim(claim: dict, today: date) -> dict:
    """Compute period start/expiry/verdict for one claim."""
    claim_id = claim.get("claim_id", "?")
    claim_type = claim.get("claim_type", "general")
    if claim_type not in PERIODS:
        raise ValueError(f"claim {claim_id}: unknown claim_type {claim_type!r}")
    period = PERIODS[claim_type]
    basis = BASIS[claim_type]

    known = _parse_date(claim["known_date"])
    # Starting day itself is not counted (民法典第 200 条); the period runs
    # from the next day, so the last day is known + period years (对应日).
    start = known
    expiry = add_years(known, period)

    # Interruption restarts the clock from the interruption date (第 195 条).
    for it in claim.get("interruptions") or []:
        it_date = _parse_date(it["date"])
        if it_date >= known and it_date < expiry:
            start = it_date
            expiry = add_years(it_date, period)
    final_start = start

    # Suspension inside the final 6 months: the clock resumes for 6 months
    # from the day the cause disappears (第 194 条).
    suspensions = claim.get("suspensions") or []
    for su in suspensions:
        su_start, su_end = _parse_date(su["start"]), _parse_date(su["end"])
        # Only suspensions whose cause starts in the final six months count.
        six_month_mark = _months_before(expiry, 6)
        if su_start >= six_month_mark:
            expiry = _months_after(su_end, 6)
            break  # only the latest effective suspension extends the clock

    verdict = "in-time"
    if today > expiry:
        verdict = "expired"
    elif (expiry - today).days <= BORDERLINE_DAYS:
        verdict = "borderline"

    result = {
        "claim": claim_id,
        "period_years": period,
        "basis": basis,
        "start": final_start.isoformat(),
        "expiry": expiry.isoformat(),
        "verdict": verdict,
    }

    # 20-year absolute cap from the day the right was harmed (第 188 条第 2 款)
    if claim.get("damage_date"):
        damage = _parse_date(claim["damage_date"])
        cap = add_years(damage, MAX_PERIOD_YEARS)
        result["max_period_expiry"] = cap.isoformat()
        if today > cap:
            result["verdict"] = "expired"
    return result


def _months_before(d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) - months
    return date(total // 12, total % 12 + 1, min(d.day, 28))


def _months_after(d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) + months
    return date(total // 12, total % 12 + 1, min(d.day, 28))


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(json.dumps(_bad_input(f"stdin is not valid JSON: {exc}"), ensure_ascii=False))
        return 2
    if not isinstance(payload, dict) or "claims" not in payload:
        print(json.dumps(_bad_input("expect {\"claims\": [...]}"), ensure_ascii=False))
        return 2

    today = _parse_date(payload.get("today") or date.today().isoformat())
    results = []
    for claim in payload["claims"]:
        try:
            results.append(compute_claim(claim, today))
        except (ValueError, KeyError) as exc:
            print(json.dumps(_bad_input(str(exc)), ensure_ascii=False))
            return 2

    print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
