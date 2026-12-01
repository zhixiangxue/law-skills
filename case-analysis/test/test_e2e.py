"""case-analysis e2e test — drives a chak Conversation through the skill.

Needs a configured LLM. The key is read from the app's runtime settings
(~LawWork/settings/settings.yaml, `llm:` section), exactly like the app
resolves providers. When no model is configured the test skips — the
deterministic test_scripts.py suite stays the CI gate.

From this skill dir (skill venv from `uv sync`):
    .venv/bin/python -m pytest test/test_e2e.py -v --asyncio-mode=auto
"""
import json
import sys
from pathlib import Path

import pytest
import yaml

import chak
from chak.tools.skills import ClaudeSkill, PyRunner
from chak.tools.std import FileSystem

SKILL_DIR = Path(__file__).resolve().parents[1]
FIXTURES = SKILL_DIR / "test" / "fixtures" / "买卖合同纠纷"

# ── model config (same resolution path as the app: settings/llm.py) ──
_SETTINGS = Path.home() / "LawWork" / "settings" / "settings.yaml"
if not _SETTINGS.exists():
    # legacy filename, migrated by the app on first boot
    _SETTINGS = Path.home() / "LawWork" / "settings" / "models.yaml"

MODEL_URI = "anthropic/claude-sonnet-4-5"
API_KEY = None
if _SETTINGS.exists():
    try:
        cfg = yaml.safe_load(_SETTINGS.read_text("utf-8"))
        API_KEY = cfg["llm"]["anthropic"]["api_key"]
    except (KeyError, TypeError):
        API_KEY = None


def _skill_python() -> Path:
    """The skill's own venv python (created by `uv sync`)."""
    if sys.platform == "win32":
        return SKILL_DIR / ".venv" / "Scripts" / "python.exe"
    return SKILL_DIR / ".venv" / "bin" / "python"


def _build_tools() -> list:
    skill = ClaudeSkill(str(SKILL_DIR), runner=PyRunner(python=str(_skill_python())))
    # Read-only access to the fixture case file so the skill can walk the
    # case folder the same way it would in the app.
    fs = FileSystem(workdir=str(FIXTURES), mode="r")
    return [skill, fs]


async def _run(prompt: str) -> str:
    conv = chak.Conversation(
        MODEL_URI,
        api_key=API_KEY,
        system_prompt=(
            "你是案件分析助手。激活 case-analysis skill，按 SKILL.md 的流程"
            "分析 fixture 案卷，调用确定性脚本计算时效与诉讼费。"
            "最后用中文给出简明摘要，包含每个诉请的时效判定结论和诉讼费数字。"
        ),
        tools=_build_tools(),
    )
    conv.tool.loop.max(40)
    answer = ""
    stream = await conv.asend(prompt, stream=True, event=True)
    async for ev in stream:
        if type(ev).__name__ == "MessageChunk":
            answer += ev.content
    return answer


@pytest.mark.asyncio
async def test_analyze_fixture_case():
    if API_KEY is None:
        pytest.skip("no LLM configured in ~LawWork/settings/settings.yaml")
    answer = await _run(
        "请分析 cases 目录下的买卖合同纠纷案卷：读取 case.yaml 和起诉材料，"
        "按 skill 流程输出案件图谱并给出中文摘要。今天按 2026-11-27 计算时效。"
    )
    # The fixture pins the numbers: 750k claim → 11,300 fee; the demand
    # letter (2024-01-15) restarted the clock → expiry 2027-01-15.
    assert "11,300" in answer or "11300" in answer
    assert "2027-01-15" in answer
    assert "恒泰" in answer  # the defendant made it into the summary
