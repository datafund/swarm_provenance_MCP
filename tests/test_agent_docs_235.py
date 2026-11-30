"""The agent-facing documents name every registered tool and prompt (#235).

SKILLS.md (served as provenance://skills), MCP_usage_ecosystem.md and the
agent skill must follow server.py: every tool and prompt, every gas-spending
tool in the spending rules, the quote flow, and one maturity label.
"""

import re
from pathlib import Path
from unittest.mock import patch

import pytest
from mcp.types import ListPromptsRequest, ListToolsRequest

from swarm_provenance_mcp import server as srv

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "swarm_provenance_mcp" / "SKILLS.md"
ECOSYSTEM = ROOT / "MCP_usage_ecosystem.md"
SKILL = ROOT / "skills" / "swarm-provenance-mcp" / "SKILL.md"
AGENTS = ROOT / "AGENTS.md"


async def _tool_names():
    server = srv.create_server()
    with patch.object(srv, "CHAIN_AVAILABLE", True), patch.object(
        srv.settings, "chain_enabled", True
    ):
        result = await server.request_handlers[ListToolsRequest](
            ListToolsRequest(method="tools/list")
        )
    return [t.name for t in result.root.tools]


async def _prompt_names():
    server = srv.create_server()
    result = await server.request_handlers[ListPromptsRequest](
        ListPromptsRequest(method="prompts/list")
    )
    return [p.name for p in result.root.prompts]


@pytest.mark.parametrize("doc", [SKILLS, ECOSYSTEM], ids=lambda p: p.name)
async def test_documents_name_every_tool(doc):
    names = await _tool_names()
    assert len(names) == len(srv.TOOL_ANNOTATIONS)
    text = doc.read_text(encoding="utf-8")
    missing = [n for n in names if f"`{n}`" not in text]
    assert missing == [], f"{doc.name} does not name {missing}"


@pytest.mark.parametrize("doc", [SKILLS, ECOSYSTEM], ids=lambda p: p.name)
async def test_documents_name_every_prompt(doc):
    names = await _prompt_names()
    text = doc.read_text(encoding="utf-8")
    missing = [n for n in names if f"`{n}`" not in text]
    assert missing == [], f"{doc.name} does not name {missing}"


def test_skills_lists_every_gas_spending_tool_in_the_spending_rules():
    text = SKILLS.read_text(encoding="utf-8")
    rules = text.split("### 8. Get the user's approval")[1].split("\n---\n")[0]
    for tool in srv.SPENDING_CHAIN_TOOLS:
        assert f"`{tool}`" in rules, tool
    gas_line = next(
        line for line in text.splitlines() if line.startswith("| **Gas** |")
    )
    for tool in srv.SPENDING_CHAIN_TOOLS:
        assert f"`{tool}`" in gas_line, tool


def test_skills_spending_workflows_mark_the_quote_flow():
    text = SKILLS.read_text(encoding="utf-8")
    workflows = text.split("## Workflows")[1].split("### G:")[0]
    # A numbered step with its continuation lines, in the workflow code blocks.
    steps = re.findall(r"^\d+\. .*(?:\n(?!\d+\. |```).*)*", workflows, re.MULTILINE)
    spending = re.compile(
        r"^\d+\. "
        r"(anchor_hash|record_transform|record_merge_transform|set_storage_ref)\b"
    )
    checked = [step for step in steps if spending.match(step)]
    assert len(checked) >= 6
    for step in checked:
        assert "quote flow" in step, step
    for word in ("confirm: true", "quote_id", "CHAIN_REQUIRE_CONFIRM"):
        assert word in text


def test_ecosystem_extend_stamp_takes_duration():
    text = ECOSYSTEM.read_text(encoding="utf-8")
    line = next(
        row for row in text.splitlines() if row.startswith("- `extend_stamp`")
    )
    assert "duration_hours" in line
    assert "Add funds" not in line


def _assert_pre_release(text):
    assert not re.search(r"\b(beta|alpha)\b", text, re.IGNORECASE)
    assert "pre-release" in text


@pytest.mark.parametrize("doc", [SKILLS, SKILL, AGENTS], ids=lambda p: p.name)
def test_one_maturity_label(doc):
    _assert_pre_release(doc.read_text(encoding="utf-8"))


def test_readme_banner_uses_the_same_maturity_label():
    # The banner is the first block quote; the pyproject classifier keeps
    # its fixed "Alpha" vocabulary.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    banner = readme.split("\n\n")[2]
    assert banner.startswith("> ")
    _assert_pre_release(banner)


def test_mcp_instructions_use_the_same_maturity_label():
    # Agents receive MCP_INSTRUCTIONS in the initialize handshake.
    _assert_pre_release(srv.MCP_INSTRUCTIONS)


def test_skill_front_matter():
    text = SKILL.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    front = text.split("---\n")[1]
    assert re.search(r"^name: swarm-provenance-mcp$", front, re.MULTILINE)
    assert re.search(r"^description: \S", front, re.MULTILINE)


def test_skill_first_step_is_verification_with_the_demo_placeholder():
    text = SKILL.read_text(encoding="utf-8")
    steps = re.findall(r"^## Step (\d+): (.+)$", text, re.MULTILINE)
    assert steps[0] == ("1", "verify a receipt")
    marker = (
        "<!-- TODO(datafund/provenance#33): replace <REFERENCE> with the "
        "published demo receipt. -->"
    )
    after = text.split(marker)[1].lstrip("\n")
    assert after.startswith("```") and "<REFERENCE>" in after.split("```")[1]


def test_mcp_instructions_chain_workflows_list_stamps_and_approval():
    text = srv.MCP_INSTRUCTIONS
    blocks = [
        b for b in text.split("\n\n") if b.startswith("CHAIN WORKFLOW — store")
    ]
    assert len(blocks) == 2
    for block in blocks:
        assert block.index("list_stamps") < block.index("purchase_stamp"), block
        assert "approval" in block, block
    spending = next(b for b in text.split("\n\n") if b.startswith("SPENDING:"))
    for word in ("confirm: true", "quote_id", "CHAIN_REQUIRE_CONFIRM"):
        assert word in spending
    for tool in srv.SPENDING_CHAIN_TOOLS:
        assert tool in spending, tool
