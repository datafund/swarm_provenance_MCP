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
EXAMPLE = "anchor_hash(data_hash=<data hash>, storage_ref=<Swarm reference>)"

# tool -> {parameter: term}. Verified against the handlers: the chain tools
# pass the value as the record key (bytes32), storage_ref as the linked
# storage reference, download_data as the Swarm address.
HASH_PARAMETERS = {
    "anchor_hash": {"data_hash": DATA_HASH, "storage_ref": SWARM_REF},
    "verify_hash": {"data_hash": DATA_HASH},
    "get_provenance": {"data_hash": DATA_HASH},
    "get_provenance_chain": {"data_hash": DATA_HASH},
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
        [t for t, ps in HASH_PARAMETERS.items() if "data_hash" in ps],
    )
    def test_data_hash_says_it_is_the_data_hash(self, tools, tool):
        desc = tools[tool].inputSchema["properties"]["data_hash"]["description"]
        assert "data hash" in desc and "SHA-256" in desc

    @pytest.mark.parametrize(
        "tool", ["anchor_hash", "verify_hash", "get_provenance", "get_provenance_chain"]
    )
    def test_swarm_hash_is_the_deprecated_name_of_data_hash(self, tools, tool):
        desc = tools[tool].inputSchema["properties"]["swarm_hash"]["description"]
        assert desc.startswith("Deprecated: old name of data_hash")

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

    @pytest.mark.parametrize(
        "doc", [README, SKILL, SKILLS, ECOSYSTEM], ids=lambda p: p.name
    )
    def test_docs_teach_data_hash_not_swarm_hash(self, doc):
        """swarm_hash is a deprecated alias of data_hash: no example passes
        it, and every line that names it says it is deprecated."""
        text = doc.read_text(encoding="utf-8")
        assert "swarm_hash=" not in text
        assert '"swarm_hash":' not in text
        for line in text.splitlines():
            if "swarm_hash" in line:
                assert "deprecated" in line.lower(), (doc.name, line)

    def test_agent_texts_pass_data_hash(self, tools):
        for name, text in _all_agent_texts(tools).items():
            assert "swarm_hash=" not in text, name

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

    @pytest.mark.parametrize("doc", [README, SKILL], ids=lambda p: p.name)
    def test_rpc_override_rules_match_the_provider(self, doc, monkeypatch):
        """CHAIN_RPC_URL alone drops the preset fallbacks; CHAIN_RPC_URLS alone
        keeps the preset primary (chain/provider.py, ChainProvider.__init__)."""
        from swarm_provenance_mcp.chain.provider import ChainProvider

        # Only the URL order is checked: skip the start-up eth_chainId call,
        # which would reach the public preset RPC (tests/conftest.py fails it).
        monkeypatch.setattr(
            ChainProvider, "_check_chain_id_at_startup", lambda self, web3: None
        )

        preset = CHAIN_PRESETS["base-sepolia"]
        only_url = ChainProvider(chain="base-sepolia", rpc_url="https://a.example")
        assert only_url._rpc_urls == ["https://a.example"]
        only_urls = ChainProvider(
            chain="base-sepolia", rpc_fallbacks=["https://b.example"]
        )
        assert only_urls._rpc_urls == [preset["rpc_url"], "https://b.example"]

        text = doc.read_text(encoding="utf-8")
        assert "set alone, it also drops the preset fallbacks" in text
        assert "set alone, the preset primary stays first" in text


class TestStampListGuidance:
    def test_stamp_management_prompt_asks_for_the_full_list(self):
        texts = _prompt_texts()
        text = texts[("stamp-management", False)]
        assert "list_stamps with all=true" in text
        assert "to see all stamps" not in text


class TestStorageRefInWorkflows:
    """Every anchoring workflow links the data hash to its Swarm reference."""

    @staticmethod
    def _anchor_steps(text):
        """Each anchor_hash( call, up to the next numbered step, arrow,
        paragraph or code fence."""
        return [
            re.split(r"\n\s*\d+\. |\n→|\n\n|```", text[m.start():], maxsplit=1)[0]
            for m in re.finditer(r"anchor_hash\(", text)
        ]

    def test_every_instruction_anchor_links_storage_ref(self):
        steps = self._anchor_steps(srv.MCP_INSTRUCTIONS)
        assert steps
        for step in steps:
            assert "storage_ref=<Swarm reference>" in step, step

    def test_every_skills_anchor_links_storage_ref(self):
        steps = self._anchor_steps(SKILLS.read_text(encoding="utf-8"))
        assert steps
        for step in steps:
            assert "storage_ref=<Swarm reference>" in step, step

    @pytest.mark.parametrize("section", ["### B:", "### C:", "### D:", "### F:"])
    def test_transform_and_merge_workflows_set_storage_ref(self, section):
        text = SKILLS.read_text(encoding="utf-8")
        body = text.split(section, 1)[1].split("\n### ", 1)[0]
        assert "set_storage_ref" in body, section

    def test_chain_prompt_links_both(self):
        text = _prompt_texts()[("provenance-chain-workflow", True)]
        assert "storage_ref=<Swarm reference>" in text
        assert "set_storage_ref(" in text


class TestOutputWording:
    async def test_no_stamps_line_asks_for_approval(self):
        from unittest.mock import patch

        from tests.test_tool_execution import call_tool_directly

        with patch("swarm_provenance_mcp.server.gateway_client") as gw:
            gw.list_stamps.return_value = {"stamps": [], "total_count": 0}
            result = await call_tool_directly(srv.create_server(), "list_stamps", {})
        text = result.content[0].text
        assert "create your first stamp!" not in text
        assert "only after the user approves its duration and size" in text

    def test_no_writable_stamp_text_asks_for_approval(self):
        blocked = {"pool": 1, "owned": 0, "other": 0, "spent": 0}
        text = srv._no_writable_stamp_text(blocked, [], other_unnamed=0)
        assert text.endswith(
            "Purchase a stamp with purchase_stamp, only after the user approves "
            "its duration and size"
        )

    def test_invalid_hash_message_names_both_terms(self):
        with pytest.raises(ValueError) as err:
            srv.validate_and_clean_reference_hash("xyz")
        assert "reference hash" not in str(err.value)
        assert "data hash or Swarm reference" in str(err.value)


class TestRegistryManifestTerms:
    def test_registry_uses_the_fixed_terms(self):
        import json

        path = ROOT / "docker" / "mcp-registry" / "tools.json"
        entries = {e["name"]: e for e in json.loads(path.read_text("utf-8"))}
        texts = [e["description"] for e in entries.values()]
        texts += [t for e in entries.values() for t in e["parameters"].values()]
        for text in texts:
            assert "storage reference" not in text.lower(), text
            plain = text.replace("swarm_hash", "")
            assert not re.search(r"swarm[ _-]hash(?!\w)", plain, re.I), text
        assert entries["anchor_hash"]["description"].startswith("Register a data hash")


class TestDownloadAndNotaryDataHash:
    def test_binary_download_uses_the_same_sha256_label(self):
        data = b"\xff\xfe\x00binary"
        summary, fenced = srv._describe_download("a" * 64, data)
        assert fenced is None
        expected = srv.hashlib.sha256(data).hexdigest()
        assert f"   SHA-256 of the original bytes: {expected}\n" in summary
        assert "   SHA-256: " not in summary

    def test_text_download_label_unchanged(self):
        summary, _ = srv._describe_download("a" * 64, b'{"a": 1}')
        assert "SHA-256 of the original bytes: " in summary

    def test_notary_data_hash_is_the_canonical_data_field(self, tools):
        texts = {
            "MCP_INSTRUCTIONS": srv.MCP_INSTRUCTIONS,
            "anchor_hash": tools["anchor_hash"].description,
            "prompt": _prompt_texts()[("provenance-chain-workflow", True)],
            "SKILLS.md": SKILLS.read_text(encoding="utf-8"),
            "README.md": README.read_text(encoding="utf-8"),
        }
        for name, text in texts.items():
            assert "notary-signed upload" in text, name
            assert "sort_keys=True" in text, name
            assert "not compute it" in text, name
            assert "use that line for a notary-signed upload" not in text, name
            assert "also for a notary-signed upload" not in text, name

    def test_skills_workflow_c_has_no_empty_fence(self):
        text = SKILLS.read_text(encoding="utf-8")
        assert "```\n```" not in text


# A sentence that ties the SHA-256 of uploaded, downloaded or stored bytes
# to the data hash must say for which upload it holds: for a notary-signed
# upload the stored bytes are the signed document, not the data (#312).
_BYTES_HASH = re.compile(
    r"SHA-256 of the (?:(?:uploaded|downloaded|original|stored) )?bytes"
    r"|SHA-256 of the bytes you uploaded"
    r"|compare its SHA-256 with the data hash",
    re.I,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z`])|\n\s*\n|\n\s*[-*] |\n\s*\d+\. ")


def _bytes_hash_sentences(text):
    for sentence in _SENTENCE_END.split(text):
        flat = " ".join(sentence.split())
        if _BYTES_HASH.search(flat) and re.search(r"data hash", flat, re.I):
            yield flat


class TestBytesHashIsQualified:
    def test_every_sentence_names_the_upload_kind(self, tools):
        texts = _all_agent_texts(tools)
        for name in ("CLAUDE.md", "tools.json"):
            path = (
                ROOT / name
                if name == "CLAUDE.md"
                else ROOT / "docker" / "mcp-registry" / name
            )
            texts[name] = path.read_text(encoding="utf-8")
        bad = [
            (name, sentence)
            for name, text in texts.items()
            for sentence in _bytes_hash_sentences(text)
            if not re.search(r"unsigned|notary", sentence, re.I)
        ]
        assert bad == []

    def test_the_check_finds_an_unqualified_sentence(self):
        text = "The result includes the SHA-256 of the bytes, the data hash."
        assert list(_bytes_hash_sentences(text))
