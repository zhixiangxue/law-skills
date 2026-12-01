#!/usr/bin/env python3
"""Case-graph JSON schema validator (确定性脚本).

Validates a case-graph.json produced by the case-analysis skill before it is
written to cases/<slug>/analysis/. Catches LLM output drift: missing fields,
bad enum values, dangling id references, malformed dates.

Input (stdin JSON): the case-graph object (same shape as in SKILL.md).
Output (stdout JSON): {"ok": true} or {"ok": false, "errors": [...]}.
Exit code 0 when ok, 1 when invalid, 2 on unreadable input.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime

PARTY_ROLES = {"plaintiff", "defendant", "third"}
PARTY_KINDS = {"individual", "company", "organization"}
CLAIM_TYPES = {"payment", "confirmation", "change"}
RELATION_TYPES = {"contract", "tort", "employment", "family", "property",
                  "loan", "other"}
EVIDENCE_FORMS = {"document", "electronic", "witness", "physical",
                  "audio_video"}
VERDICTS = {"in-time", "expired", "borderline"}


def _is_date(raw: object) -> bool:
    if not isinstance(raw, str):
        return False
    try:
        datetime.strptime(raw, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def validate(graph: dict) -> list[str]:
    """Return a list of problems; empty means the graph is valid."""
    errors: list[str] = []
    if not isinstance(graph, dict):
        return ["root must be a JSON object"]

    if graph.get("schema") != 1:
        errors.append("schema must be 1")
    if not isinstance(graph.get("case"), str) or not graph["case"].strip():
        errors.append("case (案件名称) is required")

    for section, required in (
        ("parties", True), ("claims", True), ("relations", True),
        ("events", False), ("evidence", False), ("issues", False),
        ("limitation", False), ("fees", False),
    ):
        value = graph.get(section)
        if value is None:
            if required:
                errors.append(f"{section} is required")
            continue
        if not isinstance(value, list):
            errors.append(f"{section} must be a list")
            continue
        # limitation/fees rows key on the claim they refer to; every other
        # section keys on its own id.
        key = "claim" if section in ("limitation", "fees") else "id"
        for i, item in enumerate(value):
            if not isinstance(item, dict):
                errors.append(f"{section}[{i}] must be an object")
                continue
            if not item.get(key):
                errors.append(f"{section}[{i}] is missing {key}")

    # Parties
    for i, p in enumerate(graph.get("parties") or []):
        if not isinstance(p, dict):
            continue
        if p.get("role") not in PARTY_ROLES:
            errors.append(f"parties[{i}].role must be one of {sorted(PARTY_ROLES)}")
        if p.get("kind") not in PARTY_KINDS:
            errors.append(f"parties[{i}].kind must be one of {sorted(PARTY_KINDS)}")
        if not isinstance(p.get("name"), str) or not p["name"].strip():
            errors.append(f"parties[{i}].name is required")

    # Claims
    for i, c in enumerate(graph.get("claims") or []):
        if not isinstance(c, dict):
            continue
        if c.get("type") not in CLAIM_TYPES:
            errors.append(f"claims[{i}].type must be one of {sorted(CLAIM_TYPES)}")
        if not isinstance(c.get("description"), str) or not c["description"].strip():
            errors.append(f"claims[{i}].description is required")
        amount = c.get("amount")
        if amount is not None and not isinstance(amount, (int, float)):
            errors.append(f"claims[{i}].amount must be a number or null")

    # Relations reference existing party ids
    party_ids = {p.get("id") for p in graph.get("parties") or []}
    for i, r in enumerate(graph.get("relations") or []):
        if not isinstance(r, dict):
            continue
        if r.get("type") not in RELATION_TYPES:
            errors.append(f"relations[{i}].type must be one of {sorted(RELATION_TYPES)}")
        for end in ("from", "to"):
            ref = r.get(end)
            if not ref:
                errors.append(f"relations[{i}].{end} is required")
            elif party_ids and ref not in party_ids:
                errors.append(f"relations[{i}].{end} references unknown party {ref!r}")

    # Events
    for i, e in enumerate(graph.get("events") or []):
        if not isinstance(e, dict):
            continue
        if not _is_date(e.get("date")):
            errors.append(f"events[{i}].date must be YYYY-MM-DD")
        if not isinstance(e.get("title"), str) or not e["title"].strip():
            errors.append(f"events[{i}].title is required")
        parties = e.get("parties") or []
        if not isinstance(parties, list):
            errors.append(f"events[{i}].parties must be a list")

    # Evidence proves references claim ids
    claim_ids = {c.get("id") for c in graph.get("claims") or []}
    for i, v in enumerate(graph.get("evidence") or []):
        if not isinstance(v, dict):
            continue
        if v.get("form") not in EVIDENCE_FORMS:
            errors.append(f"evidence[{i}].form must be one of {sorted(EVIDENCE_FORMS)}")
        for ref in (v.get("proves") or []):
            if claim_ids and ref not in claim_ids:
                errors.append(f"evidence[{i}].proves references unknown claim {ref!r}")

    # Issues reference claim ids
    for i, issue in enumerate(graph.get("issues") or []):
        if not isinstance(issue, dict):
            continue
        for ref in (issue.get("claims") or []):
            if claim_ids and ref not in claim_ids:
                errors.append(f"issues[{i}].claims references unknown claim {ref!r}")

    # Limitation rows reference claim ids
    for i, row in enumerate(graph.get("limitation") or []):
        if not isinstance(row, dict):
            continue
        ref = row.get("claim")
        if claim_ids and ref not in claim_ids:
            errors.append(f"limitation[{i}].claim references unknown claim {ref!r}")
        if row.get("verdict") not in VERDICTS:
            errors.append(f"limitation[{i}].verdict must be one of {sorted(VERDICTS)}")
        if not _is_date(row.get("expiry")):
            errors.append(f"limitation[{i}].expiry must be YYYY-MM-DD")

    # Fee rows reference claim ids
    for i, row in enumerate(graph.get("fees") or []):
        if not isinstance(row, dict):
            continue
        ref = row.get("claim")
        if claim_ids and ref not in claim_ids:
            errors.append(f"fees[{i}].claim references unknown claim {ref!r}")
        if not isinstance(row.get("fee"), (int, float)):
            errors.append(f"fees[{i}].fee must be a number")

    return errors


def main() -> int:
    try:
        graph = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False,
                          "errors": [f"stdin is not valid JSON: {exc}"]},
                         ensure_ascii=False))
        return 2
    errors = validate(graph)
    if errors:
        print(json.dumps({"ok": False, "errors": errors}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
