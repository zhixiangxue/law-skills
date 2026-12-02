"""Publish a CaseGraph as case-graph.json + case-graph.html.

确定性脚本: the skill's end-to-end delivery endpoint. The host feeds the
typed graph it collected (chak structured output, schema-validated) in as
stdin JSON; this script validates it against schema.py once more, writes
case-graph.json, and renders case-graph.html via render_graph.py. One
call delivers both file artifacts.

Input (stdin JSON), either:
  {"graph": {...}, "output_dir": "/abs/.../analysis"}
  {"graph_path": "/abs/.../case-graph.json", "output_dir": "/abs/.../analysis"}

Output (stdout JSON):
  {"ok": true, "json": ..., "html": ..., "bytes": ...} or {"error": ...}.

This is the host side of the contract: the model analyzes and answers,
the host renders (see examples/host_example.py for the reference
wrapper). As an importable module `publish(graph_dict, output_dir)`
serves the same purpose inside the host process.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# examples/ holds this host-side script and the sibling render script;
# the skill root holds schema.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schema import CaseGraph  # noqa: E402
from render_graph import render_html  # noqa: E402


def publish(graph: dict, output_dir: Path) -> dict:
    """Validate, persist case-graph.json, render case-graph.html."""
    # Re-checked against the same Pydantic model the host's structured
    # output used — publish never writes a broken graph.
    typed = CaseGraph.model_validate(graph)
    dumped = typed.model_dump(by_alias=True, mode="json")

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "case-graph.json"
    json_path.write_text(
        json.dumps(dumped, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # render_html re-validates too (cheap, keeps the two outputs in sync).
    html_path = output_dir / "case-graph.html"
    doc = render_html(dumped)
    html_path.write_text(doc, encoding="utf-8")

    return {
        "ok": True,
        "json": str(json_path),
        "html": str(html_path),
        "bytes": len(doc.encode("utf-8")),
    }


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"bad JSON: {exc}"}, ensure_ascii=False))
        return 2

    try:
        if "graph" in payload:
            graph = payload["graph"]
        elif payload.get("graph_path"):
            graph = json.loads(Path(payload["graph_path"]).read_text(encoding="utf-8"))
        else:
            raise ValueError('expect {"graph": ...} or {"graph_path": ...}')

        output_dir = Path(payload["output_dir"])
        print(json.dumps(publish(graph, output_dir), ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001 — the model reads the error and retries
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    main()
