#!/usr/bin/env python3
"""Court fee calculator for Chinese civil litigation (确定性脚本).

Deterministic computation of litigation fees — never trust LLM math.

Legal basis (法律依据): 《诉讼费用交纳办法》（国务院令第 481 号）
  - 第十三条: property cases use a progressive (分段累计) schedule;
    non-property cases charge per-case amounts
  - 第十四条: preservation (保全费) schedule, capped at ¥5,000
  - 第十五/十六条: mediation/withdrawal/summary procedure halve the fee

Property-case schedule (amount in ¥, fee in ¥):
  ≤10k        50
  10k–100k    2.5% − 200
  100k–200k   2% + 300
  200k–500k   1.5% + 1,300
  500k–1M     1% + 3,800
  1M–2M       0.9% + 4,800
  2M–5M       0.8% + 6,800
  5M–10M      0.7% + 11,800
  10M–20M     0.6% + 21,800
  >20M        0.5% + 41,800

Non-property fees:
  labor (劳动争议)            10 per case
  divorce (离婚)              300 base + 0.5% of marital property above ¥200k
  personality (人格权)        500 base + 1% of damages above ¥50k, capped ¥100k
  other_non_property          100 per case
  admin (行政)                50 per case

Preservation (保全费):
  ≤1k                    30
  1k–100k                1% + 20
  >100k                  0.5% + 520, capped at 5,000

Input (stdin JSON):
  {
    "claims": [
      {"claim_id": "C1", "case_type": "property", "amount": 750000},
      {"claim_id": "C2", "case_type": "labor", "amount": 0}
    ],
    "halved": false,                 // mediation/withdrawal/summary procedure
    "preservation_amount": 0         // 0 = no preservation application
  }

Output (stdout JSON):
  {"fees": [
    {"claim": "C1", "case_type": "property", "amount": 750000,
     "fee": 11300, "halved": false, "breakdown": "1% × 750000 + 3800"}
  ], "preservation": {"amount": 0, "fee": 0},
   "total": 11310, "halved": false}

Exit code 0 on success; non-zero with {"error": ...} on bad input.
"""

from __future__ import annotations

import json
import sys

# 分段累计 table: (upper_bound, rate, quick_deduction / offset) — fee =
# amount × rate + offset within each bracket. upper_bound None = open-ended.
PROPERTY_SCHEDULE = [
    (10_000, 0.0, 50),      # ≤1万: 50
    (100_000, 0.025, -200), # 1万–10万: 2.5% − 200
    (200_000, 0.02, 300),   # 10万–20万: 2% + 300
    (500_000, 0.015, 1_300),# 20万–50万: 1.5% + 1,300
    (1_000_000, 0.01, 3_800),   # 50万–100万: 1% + 3,800
    (2_000_000, 0.009, 4_800),  # 100万–200万: 0.9% + 4,800
    (5_000_000, 0.008, 6_800),  # 200万–500万: 0.8% + 6,800
    (10_000_000, 0.007, 11_800),# 500万–1000万: 0.7% + 11,800
    (20_000_000, 0.006, 21_800),# 1000万–2000万: 0.6% + 21,800
    (None, 0.005, 41_800),      # >2000万: 0.5% + 41,800
]

NON_PROPERTY_BASE = {
    "labor": 10,
    "other_non_property": 100,
    "admin": 50,
}

DIVORCE_BASE = 300
DIVORCE_EXCESS_THRESHOLD = 200_000  # 0.5% of marital property above this
PERSONALITY_BASE = 500
PERSONALITY_EXCESS_THRESHOLD = 50_000  # 1% of damages above this
PERSONALITY_CAP = 100_000
PRESERVATION_CAP = 5_000


def _bad_input(msg: str) -> dict:
    return {"error": msg}


def property_fee(amount: float) -> dict:
    """Progressive fee for one property claim (第十三条)."""
    for upper, rate, offset in PROPERTY_SCHEDULE:
        if upper is None or amount <= upper:
            fee = round(amount * rate + offset)
            return {"fee": fee,
                    "breakdown": f"{rate*100:g}% × {amount:g} + {offset:g}"}
    raise AssertionError("schedule exhausted")  # unreachable


def compute_fee(claim: dict) -> dict:
    """Fee for one claim, dispatching on case_type."""
    claim_id = claim.get("claim_id", "?")
    case_type = claim.get("case_type", "property")
    amount = float(claim.get("amount") or 0)

    if case_type == "property":
        if amount <= 0:
            raise ValueError(f"claim {claim_id}: property amount must be > 0")
        base = property_fee(amount)
    elif case_type in NON_PROPERTY_BASE:
        base = {"fee": NON_PROPERTY_BASE[case_type],
                "breakdown": f"{case_type} 每件 {NON_PROPERTY_BASE[case_type]} 元"}
    elif case_type == "divorce":
        excess = max(0.0, amount - DIVORCE_EXCESS_THRESHOLD)
        fee = round(DIVORCE_BASE + excess * 0.005)
        base = {"fee": fee,
                "breakdown": f"300 + 0.5% × {excess:g}（财产分割超 20 万部分）"}
    elif case_type == "personality":
        excess = max(0.0, amount - PERSONALITY_EXCESS_THRESHOLD)
        fee = min(PERSONALITY_CAP, round(PERSONALITY_BASE + excess * 0.01))
        base = {"fee": fee,
                "breakdown": f"500 + 1% × {excess:g}（损害赔偿超 5 万部分，封顶 10 万）"}
    else:
        raise ValueError(f"claim {claim_id}: unknown case_type {case_type!r}")

    return {"claim": claim_id, "case_type": case_type, "amount": amount,
            **base}


def preservation_fee(amount: float) -> dict:
    """Preservation fee (第十四条), capped at ¥5,000."""
    if amount <= 0:
        return {"amount": 0, "fee": 0}
    if amount <= 1_000:
        fee = 30
    elif amount <= 100_000:
        fee = round(amount * 0.01 + 20)
    else:
        fee = round(amount * 0.005 + 520)
    fee = min(fee, PRESERVATION_CAP)
    return {"amount": amount, "fee": fee}


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(json.dumps(_bad_input(f"stdin is not valid JSON: {exc}"), ensure_ascii=False))
        return 2
    if not isinstance(payload, dict) or "claims" not in payload:
        print(json.dumps(_bad_input("expect {\"claims\": [...]}"), ensure_ascii=False))
        return 2

    halved = bool(payload.get("halved", False))
    fees = []
    try:
        for claim in payload["claims"]:
            fees.append(compute_fee(claim))
        preservation = preservation_fee(float(payload.get("preservation_amount") or 0))
    except (ValueError, TypeError) as exc:
        print(json.dumps(_bad_input(str(exc)), ensure_ascii=False))
        return 2

    total = sum(f["fee"] for f in fees) + preservation["fee"]
    if halved:
        for f in fees:
            f["fee"] = f["fee"] // 2  # halved fees round down to whole yuan
        preservation["fee"] = preservation["fee"] // 2
        total = total // 2

    print(json.dumps(
        {"fees": [dict(f, halved=halved) for f in fees],
         "preservation": preservation,
         "total": total, "halved": halved},
        ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
