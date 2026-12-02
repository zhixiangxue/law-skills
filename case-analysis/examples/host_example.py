"""Host reference wrapper for the case-analysis skill.

The skill itself stays pure — SKILL.md (workflow manual) + scripts/
(deterministic tools) only. This file is NOT part of the skill semantics;
it is the host side of the contract and lives in examples/ as the
reference implementation for any upper-level agent that wants to run the
skill end-to-end:

    python examples/host_example.py --case-dir <案卷目录> --output-dir <产物目录>

  1. Build the skill tools (ClaudeSkill + PyRunner) plus the two host
     capabilities the skill needs: FileSystem walks the case directory,
     read_case_file (fyle) turns any file format into Markdown.
  2. Run a chak Conversation with the SKILL.md workflow; the model
     analyzes the case files and calls the deterministic calc scripts
     itself.
  3. Collect the typed CaseGraph via chak structured output
     (asend(..., returns=CaseGraph)) — schema-validated by the host.
  4. Render after collection: publish_graph.py (a skill tool) writes
     case-graph.json + case-graph.html from that very data. No model
     involvement, no hand-written HTML.
  5. Print the lawyer-facing summary and the two artifact paths.

Copy and adapt this file for your own host — the model URI / API key
resolution and the file-reading tools are host decisions, everything
else can stay as-is.

Needs a configured LLM — the key is read from the app's runtime settings
(~LawWork/settings/settings.yaml, `llm:` section), exactly like the app
resolves providers.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date
from pathlib import Path

import yaml

import chak
from chak.tools.skills import ClaudeSkill, PyRunner
from chak.tools.std import FileSystem

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR))
# examples/ holds the host-side reference: the render pipeline (render + publish)
# sits here next to this wrapper, not in the skill's scripts/ — rendering is a
# host decision, the skill only produces the data structure.
sys.path.insert(0, str(SKILL_DIR / "examples"))

from publish_graph import publish  # noqa: E402
from schema import CaseGraph  # noqa: E402

# ── model config (same resolution path as the app: settings/llm.py) ──
_SETTINGS = Path.home() / "LawWork" / "settings" / "settings.yaml"
if not _SETTINGS.exists():
    # legacy filename, migrated by the app on first boot
    _SETTINGS = Path.home() / "LawWork" / "settings" / "models.yaml"

# Provider is fixed; the app picks the model from the settings list.
MODEL_URI = "deepseek/deepseek-v4-flash"

SYSTEM_PROMPT = (
    "你是案件分析助手。激活 case-analysis skill，严格按 SKILL.md 的流程"
    "分析案卷目录（FileSystem 的 workdir）下的案卷：用 read_case_file "
    "读取材料，调用确定性脚本计算时效与诉讼费，归纳争议焦点，最后给出"
    "结构化案件图谱与中文摘要。"
)


def _api_key() -> str | None:
    if not _SETTINGS.exists():
        return None
    try:
        cfg = yaml.safe_load(_SETTINGS.read_text("utf-8"))
        return cfg["llm"]["deepseek"]["api_key"]
    except (KeyError, TypeError):
        return None


def _skill_python() -> Path:
    """The skill's own venv python (created by `uv sync`)."""
    if sys.platform == "win32":
        return SKILL_DIR / ".venv" / "Scripts" / "python.exe"
    return SKILL_DIR / ".venv" / "bin" / "python"


def read_case_file(case_dir: Path, path: str) -> str:
    """Read a case file of any format (PDF, DOCX, XLSX, image, audio,
    video, markdown, ...) into LLM-ready Markdown via fyle.

    Use this for everything in the case directory — both plain-text and
    binary formats are handled. `path` may be absolute, relative to the
    case directory, or a path the FileSystem tool already resolved.
    """
    import fyle

    p = Path(path)
    if p.is_absolute():
        return fyle.read(str(p))
    # The model may echo a path it saw in filesystem-tree output or one
    # relative to the case dir. Try the case dir first, then the path as-is.
    for candidate in (case_dir / p, p):
        if candidate.exists():
            return fyle.read(str(candidate))
    return f"File not found: {path} (also tried under {case_dir})"


async def analyze(
    case_dir: Path,
    output_dir: Path,
    *,
    extra_prompt: str = "",
    today: date | None = None,
) -> tuple[CaseGraph, str]:
    """Analyze one case and publish case-graph.json + case-graph.html.

    Args:
        case_dir: the case's file directory (any formats).
        output_dir: where the two artifacts land.
        extra_prompt: appended to the standard analysis prompt (e.g. a
            fixed "today" for the limitation calc).
        today: defaults to the current date; shown to the model as the
            limitation reference date.

    Returns:
        (graph, summary) where graph is the schema-validated CaseGraph
        and summary is the lawyer-facing Chinese prose. On return the two
        artifacts already exist under output_dir.
    """
    today = today or date.today()
    # The read_case_file closure pins the case directory for the model.
    def read(path: str) -> str:
        return read_case_file(case_dir, path)

    skill = ClaudeSkill(str(SKILL_DIR), runner=PyRunner(python=str(_skill_python())))
    fs = FileSystem(workdir=str(case_dir), mode="r")
    conv = chak.Conversation(
        MODEL_URI,
        api_key=_api_key(),
        system_prompt=SYSTEM_PROMPT,
        tools=[skill, fs, read],
    )
    conv.tool.loop.max(40)
    prompt = (
        f"请分析案卷目录（FileSystem 的 workdir）下的案卷：先列目录，再读取"
        f"所有材料，按 SKILL.md 流程分析并产出案件图谱。今天按 "
        f"{today.isoformat()} 计算时效。{extra_prompt}"
    )
    # Two-phase chak flow: the tool loop runs first (skill activation,
    # file reads, script calls), then a schema-forced extraction pass
    # returns the typed CaseGraph.
    graph = await conv.asend(prompt, returns=CaseGraph)
    if graph is None:
        raise RuntimeError("structured output (returns=CaseGraph) failed")

    # The lawyer-facing summary is the last assistant prose in the
    # tool-loop history (the structured pass returns the graph itself).
    summary = ""
    for msg in reversed(getattr(conv, "messages", [])):
        if (
            getattr(msg, "role", None) == "assistant"
            and isinstance(msg.content, str)
            and msg.content.strip()
        ):
            summary = msg.content
            break

    # Render after collection — publish the artifacts from the very data
    # the host validated: the json, the html and the structured output
    # are one and the same graph. The model never runs this step.
    publish(graph.model_dump(by_alias=True, mode="json"), output_dir)
    return graph, summary


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the case-analysis skill end-to-end: "
                    "two paths in, case-graph.json + case-graph.html out.")
    parser.add_argument(
        "--case-dir", type=Path, required=True,
        help="absolute path of the case file directory")
    parser.add_argument(
        "--output-dir", type=Path, required=True,
        help="absolute path where case-graph.json/html are published")
    parser.add_argument(
        "--today", default=None,
        help="optional reference date YYYY-MM-DD for the limitation calc")
    args = parser.parse_args()

    if _api_key() is None:
        print("No LLM configured in ~LawWork/settings/settings.yaml — "
              "the skill needs a model to run.")
        return 1

    case_dir = args.case_dir.resolve()
    output_dir = args.output_dir.resolve()
    today = date.fromisoformat(args.today) if args.today else None

    print(f"case dir  : {case_dir}")
    print(f"output dir: {output_dir}")
    print("running the skill (this takes a minute) ...")

    graph, summary = await analyze(case_dir, output_dir, today=today)

    json_path = output_dir / "case-graph.json"
    html_path = output_dir / "case-graph.html"
    print(f"\n{'=' * 60}")
    print(f"[structured CaseGraph collected] "
          f"parties={len(graph.parties)} claims={len(graph.claims)} "
          f"events={len(graph.events)} evidence={len(graph.evidence)} "
          f"issues={len(graph.issues)}")
    print("[artifacts published]")
    print(f"  {json_path}")
    print(f"  {html_path}")
    print(f"\n{'=' * 60}\n[summary for the lawyer]\n{summary}")
    print(f"\n{'=' * 60}\nOK — open the html in a browser to inspect the graph.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
