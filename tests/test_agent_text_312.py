"""#312: agent-facing text agrees on stamps, hashes, install and network.

- upload_data takes a usable stamp from list_stamps; purchase_stamp only
  when none is usable and the user approved.
- Two hashes, two fixed terms: the data hash (SHA-256 of the data, the key
  the chain tools take) and the Swarm reference (what upload_data returns,
  what storage_ref and download_data take). Never "Swarm hash".
- The skill leads with uvx, and the docs name the hosts the server calls.
"""

import asyncio
import re
from pathlib import Path

import pytest
from mcp.types import (
    GetPromptRequest,
    ListPromptsRequest,
    ListToolsRequest,
)

from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.chain.provider import CHAIN_PRESETS

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "swarm_provenance_mcp" / "SKILLS.md"
SKILL = ROOT / "skills" / "swarm-provenance-mcp" / "SKILL.md"
README = ROOT / "README.md"
ECOSYSTEM = ROOT / "MCP_usage_ecosystem.md"
DOCS = [SKILLS, SKILL, README, ECOSYSTEM]

DATA_HASH = "data hash"
SWARM_REF = "Swarm reference"
EXAMPLE = "anchor_hash(swarm_hash=<data hash>, storage_ref=<Swarm reference>)"

# tool -> {parameter: term}. Verified against the handlers: the chain tools
# pass the value as the record key (bytes32), storage_ref as the linked
# storage reference, download_data as the Swarm address.
HASH_PARAMETERS = {
    "anchor_hash": {"swarm_hash": DATA_HASH, "storage_ref": SWARM_REF},
    "verify_hash": {"swarm_hash": DATA_HASH},
    "get_provenance": {"swarm_hash": DATA_HASH},
    "get_provenance_chain": {"swarm_hash": DATA_HASH},
    "record_transform": {"original_hash": DATA_HASH, "new_hash": DATA_HASH},
    "record_merge_transform": {"source_hashes": DATA_HASH, "new_hash": DATA_HASH},
    "set_storage_ref": {"data_hash": DATA_HASH, "storage_ref": SWARM_REF},
    "lookup_by_storage_ref": {"storage_ref": SWARM_REF},
    "download_data": {"reference": SWARM_REF},
}


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.setattr(srv, "CHAIN_AVAILABLE", True)
    monkeypatch.setattr(srv.settings, "chain_enabled", True)
    listed = asyncio.run(
        srv.create_server().request_handlers[ListToolsRequest](
            ListToolsRequest(method="tools/list")
        )
    ).root.tools
    return {t.name: t for t in listed}


def _prompt_texts():
    server = srv.create_server()
    prompts = asyncio.run(
        server.request_handlers[ListPromptsRequest](
            ListPromptsRequest(method="prompts/list")
        )
    ).root.prompts
    texts = {}
    for prompt in prompts:
        for args in ({}, {a.name: "x" for a in (prompt.arguments or [])}):
            result = asyncio.run(
                server.request_handlers[GetPromptRequest](
                    GetPromptRequest(
                        method="prompts/get",
                        params={"name": prompt.name, "arguments": args},
                    )
                )
            ).root
            parts = [prompt.description or "", result.description or ""]
            parts += [m.content.text for m in result.messages]
            texts[(prompt.name, bool(args))] = "\n".join(parts)
    return texts


def _all_agent_texts(tools):
    texts = {"MCP_INSTRUCTIONS": srv.MCP_INSTRUCTIONS}
    for name, tool in tools.items():
        texts[f"tool {name}"] = tool.description or ""
        for pname, schema in tool.inputSchema.get("properties", {}).items():
            texts[f"tool {name}.{pname}"] = schema.get("description", "")
    for key, text in _prompt_texts().items():
        texts[f"prompt {key}"] = text
    for doc in DOCS:
        texts[doc.name] = doc.read_text(encoding="utf-8")
    return texts


class TestUploadStampGuidance:
    def test_upload_data_description(self, tools):
        desc = tools["upload_data"].description
        assert "Requires a stamp_id from purchase_stamp" not in desc
        assert "list_stamps" in desc
        assert "approv" in desc
        # list_stamps comes first, purchase_stamp is the fallback.
        assert desc.index("list_stamps") < desc.index("purchase_stamp")

    def test_stamp_id_parameter(self, tools):
        desc = tools["upload_data"].inputSchema["properties"]["stamp_id"][
            "description"
        ]
        assert "list_stamps" in desc

    def test_no_text_sends_the_agent_to_buy_first(self, tools):
        """A step list that names purchase_stamp names list_stamps first."""
        texts = {"MCP_INSTRUCTIONS": srv.MCP_INSTRUCTIONS}
        texts.update({f"prompt {k}": v for k, v in _prompt_texts().items()})
        for name, text in texts.items():
            for line in text.splitlines():
                if re.match(r"\s*\d+\.\s+(Call )?purchase_stamp", line):
                    before = text[: text.index(line)]
                    assert "list_stamps" in before, (name, line)

    def test_instructions_tool_relationships(self):
        assert (
            "purchase_stamp → returns stamp_id → use with upload_data"
            not in srv.MCP_INSTRUCTIONS
        )


class TestHashTerms:
    @pytest.mark.parametrize(
        "tool, param, term",
        [(t, p, term) for t, ps in HASH_PARAMETERS.items() for p, term in ps.items()],
    )
    def test_parameter_names_the_right_term(self, tools, tool, param, term):
        desc = tools[tool].inputSchema["properties"][param]["description"]
        assert term in desc, (tool, param, desc)
        other = SWARM_REF if term == DATA_HASH else DATA_HASH
        assert other.lower() not in desc.lower() or param == "storage_ref", (
            tool,
            param,
            desc,
        )

    @pytest.mark.parametrize(
        "tool",
        [t for t, ps in HASH_PARAMETERS.items() if "swarm_hash" in ps],
    )
    def test_swarm_hash_says_it_is_the_data_hash(self, tools, tool):
        desc = tools[tool].inputSchema["properties"]["swarm_hash"]["description"]
        assert "data hash" in desc and "SHA-256" in desc

    @pytest.mark.parametrize(
        "tool", ["verify_hash", "get_provenance", "get_provenance_chain"]
    )
    def test_read_tools_explain_older_records(self, tools, tool):
        desc = tools[tool].description
        assert "Swarm reference as its key" in desc

    def test_anchor_hash_worked_example(self, tools):
        desc = tools["anchor_hash"].description
        assert EXAMPLE in desc
        assert "usually the Swarm reference" not in desc

    def test_no_swarm_hash_in_agent_text(self, tools):
        found = [
            name
            for name, text in _all_agent_texts(tools).items()
            if re.search(r"swarm[ _-]hash(?!\w)", text.replace("swarm_hash", ""), re.I)
        ]
        assert found == []

    def test_no_branch_that_anchors_the_swarm_reference(self, tools):
        for name, text in _all_agent_texts(tools).items():
            assert "the Swarm reference itself" not in text, name
            assert "anchor_hash with the reference hash" not in text, name

    def test_skills_worked_example_and_glossary(self):
        text = SKILLS.read_text(encoding="utf-8")
        assert EXAMPLE in text
        assert "| **Data hash** |" in text
        assert "| **Swarm reference** |" in text


class TestInstallAndNetwork:
    def test_skill_leads_with_uvx(self):
        text = SKILL.read_text(encoding="utf-8")
        install = text.split("## Install", 1)[1].split("\n## ", 1)[0]
        assert "uvx swarm-provenance-mcp" in install
        assert install.index("uvx swarm-provenance-mcp") < install.index("git clone")

    def test_skill_connect_shows_uvx_config_first(self):
        text = SKILL.read_text(encoding="utf-8")
        connect = text.split("## Connect", 1)[1].split("\n## ", 1)[0]
        first_json = connect.split("```json", 1)[1].split("```", 1)[0]
        assert '"command": "uvx"' in first_json
        assert '"args": ["swarm-provenance-mcp"]' in first_json

    def test_readme_documents_uvx(self):
        text = README.read_text(encoding="utf-8")
        assert "uvx swarm-provenance-mcp" in text
        assert '"command": "uvx"' in text

    @pytest.mark.parametrize("doc", [README, SKILL], ids=lambda p: p.name)
    def test_network_hosts_match_the_code(self, doc):
        text = doc.read_text(encoding="utf-8")
        assert "outbound HTTPS" in text
        assert "provenance-gateway.datafund.io" in text
        preset = CHAIN_PRESETS["base-sepolia"]
        for url in [preset["rpc_url"]] + preset["rpc_fallbacks"]:
            host = url.split("://", 1)[1].split("/", 1)[0]
            assert host in text, (doc.name, host)
