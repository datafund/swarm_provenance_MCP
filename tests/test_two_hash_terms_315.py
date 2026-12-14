"""#315: the remaining "storage reference" output and chain docstrings use
the two fixed terms of #312/#314.

- Tool output says "Swarm reference" for what storage_ref holds. The
  parameter and tool names (storage_ref, set_storage_ref,
  lookup_by_storage_ref) and the "Storage Ref:" label stay.
- The chain docstrings and Field descriptions call the record key the data
  hash, and never say "Swarm hash", "Swarm reference hash" or "storage
  reference".
- SKILLS.md describes the CLI's `chain anchor` in a way that holds for CLI
  0.14.0 (help: "Swarm reference hash") and for the CLI's development
  branch (help: "Data hash"): it accepts any 64-hex key.
"""

import ast
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from swarm_provenance_mcp.server import create_server
from tests.test_tool_execution import call_tool_directly

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "swarm_provenance_mcp"
SKILLS = PKG / "SKILLS.md"
AGENT_DOCS = [
    SKILLS,
    ROOT / "skills" / "swarm-provenance-mcp" / "SKILL.md",
    ROOT / "README.md",
]
CHAIN_MODULES = [
    PKG / "chain" / "models.py",
    PKG / "chain" / "client.py",
    PKG / "chain" / "contract.py",
    PKG / "chain" / "exceptions.py",
    PKG / "gateway_client.py",
]

WALLET = "0x1234567890abcdef1234567890abcdef12345678"
A = "a" * 64
C = "c" * 64
D = "d" * 64

# "storage ref" as prose. "storage_ref" (the parameter) does not match, and
# the "Storage Ref:" output label is removed before the check.
STORAGE_REF_PROSE = re.compile(r"storage[ -]ref(?![_\w])", re.I)
OLD_CHAIN_TERMS = re.compile(
    r"storage reference|swarm reference hash|swarm[ -]hash(?![_\w])", re.I
)


def _no_storage_ref_prose(text):
    plain = text.replace("Storage Ref:", "")
    assert "storage reference" not in plain.lower(), text
    assert not STORAGE_REF_PROSE.search(plain), text


def _client():
    client = MagicMock()
    client.address = WALLET
    info = MagicMock()
    info.address = WALLET
    info.balance_wei = 10**17
    info.balance_eth = "0.100000"
    info.chain = "base-sepolia"
    client.balance.return_value = info
    return client


async def _call(tool, arguments, configure):
    client = _client()
    configure(client)
    with (
        patch("swarm_provenance_mcp.server.CHAIN_AVAILABLE", True),
        patch("swarm_provenance_mcp.server.chain_client", client),
    ):
        result = await call_tool_directly(create_server(), tool, arguments)
    return result, result.content[0].text


def _record():
    from swarm_provenance_mcp.chain.models import ChainProvenanceRecord

    return ChainProvenanceRecord(
        data_hash=A,
        owner=WALLET,
        timestamp=1700000000,
        data_type="swarm-provenance",
        status=0,
        storage_ref=C,
    )


def _tx_result():
    result = MagicMock()
    result.swarm_hash = A
    result.data_type = "swarm-provenance"
    result.owner = WALLET
    result.storage_ref = C
    result.tx_hash = "ab" * 32
    result.block_number = 12345678
    result.gas_used = 55000
    result.explorer_url = "https://base-sepolia.blockscout.com/tx/0x" + "ab" * 32
    return result


class TestLookupByStorageRefOutput:
    async def test_found_line_says_swarm_reference(self):
        def configure(c):
            c.lookup_by_storage_ref.return_value = _record()

        result, text = await _call(
            "lookup_by_storage_ref", {"storage_ref": C}, configure
        )
        assert not result.isError, text
        assert text.startswith(
            "⛓️  Found — Swarm reference is linked to a provenance record\n\n"
        ), text
        assert f"   Storage Ref: {C}\n" in text
        _no_storage_ref_prose(text)

    async def test_not_found_line_says_swarm_reference(self):
        def configure(c):
            c.lookup_by_storage_ref.return_value = None

        result, text = await _call(
            "lookup_by_storage_ref", {"storage_ref": C}, configure
        )
        assert not result.isError, text
        assert text.startswith(
            "⛓️  Not found — no provenance record linked to this Swarm "
            "reference\n\n"
        ), text
        _no_storage_ref_prose(text)


class TestSetStorageRefOutput:
    async def test_success_says_swarm_reference_linked(self):
        def configure(c):
            c.set_storage_ref.return_value = _tx_result()

        result, text = await _call(
            "set_storage_ref", {"data_hash": A, "storage_ref": C}, configure
        )
        assert not result.isError, text
        assert text.startswith("⛓️  Swarm reference linked\n\n"), text
        _no_storage_ref_prose(text)

    async def test_already_set_says_swarm_reference(self):
        from swarm_provenance_mcp.chain.exceptions import (
            StorageRefAlreadySetError,
        )

        def configure(c):
            c.set_storage_ref.side_effect = StorageRefAlreadySetError(
                "Already set", data_hash=A, existing_storage_ref=D
            )

        result, text = await _call(
            "set_storage_ref", {"data_hash": A, "storage_ref": C}, configure
        )
        assert text.startswith("⛓️  Swarm reference already set\n\n"), text
        assert (
            "\n\n   A linked Swarm reference is set-once and cannot be changed."
            in text
        )
        _no_storage_ref_prose(text)

    async def test_not_registered_hint_says_swarm_reference(self):
        from swarm_provenance_mcp.chain.exceptions import DataNotRegisteredError

        def configure(c):
            c.set_storage_ref.side_effect = DataNotRegisteredError(
                "not registered", data_hash=A
            )

        result, text = await _call(
            "set_storage_ref", {"data_hash": A, "storage_ref": C}, configure
        )
        assert result.isError
        assert (
            "Anchor the hash first with anchor_hash, then set the Swarm "
            "reference." in text
        )
        _no_storage_ref_prose(text)


class TestAnchorHashOutput:
    @pytest.mark.parametrize("existing", [None, D])
    async def test_unlinked_ref_text_says_swarm_reference(self, existing):
        from swarm_provenance_mcp.chain.exceptions import (
            DataAlreadyRegisteredError,
        )

        def configure(c):
            e = DataAlreadyRegisteredError(
                "Already registered",
                data_hash=A,
                owner=WALLET,
                timestamp=1700000000,
                data_type="swarm-provenance",
            )
            e.storage_ref = existing
            c.anchor.side_effect = e

        result, text = await _call(
            "anchor_hash", {"data_hash": A, "storage_ref": C}, configure
        )
        assert result.isError
        assert (
            "Hash already registered on-chain, but the Swarm reference was "
            "not linked\n\n" in text
        )
        assert f"   Requested Swarm reference: {C}\n" in text
        assert f"   Existing Swarm reference: {existing or 'none'}\n" in text
        assert "can set a Swarm reference, and only once." in text
        _no_storage_ref_prose(text)

    async def test_zero_storage_ref_error_says_swarm_reference(self):
        result, text = await _call(
            "anchor_hash",
            {"data_hash": A, "storage_ref": "0" * 64},
            lambda c: None,
        )
        assert result.isError
        assert "Omit storage_ref or pass a real Swarm reference." in text
        _no_storage_ref_prose(text)


def _string_literals(path):
    """Every string constant in a module: docstrings, messages and the
    literal parts of f-strings."""
    tree = ast.parse(path.read_text("utf-8"))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


class TestNoOldTermsInSource:
    def test_server_strings_have_no_storage_reference_prose(self):
        offenders = []
        for text in _string_literals(PKG / "server.py"):
            plain = text.replace("Storage Ref:", "")
            if "storage reference" in plain.lower() or STORAGE_REF_PROSE.search(
                plain
            ):
                offenders.append(text)
        assert offenders == []

    def test_mcp_instructions_have_no_storage_reference_prose(self):
        from swarm_provenance_mcp.server import MCP_INSTRUCTIONS

        _no_storage_ref_prose(MCP_INSTRUCTIONS)
        assert "CHAIN WORKFLOW — store with Swarm reference linking:" in (
            MCP_INSTRUCTIONS
        )

    @pytest.mark.parametrize("path", CHAIN_MODULES, ids=lambda p: p.name)
    def test_chain_docstrings_use_the_two_terms(self, path):
        offenders = [
            text for text in _string_literals(path) if OLD_CHAIN_TERMS.search(text)
        ]
        assert offenders == []

    def test_record_key_fields_are_called_data_hash(self):
        from swarm_provenance_mcp.chain.models import (
            AnchorResult,
            ChainProvenanceRecord,
        )

        key = ChainProvenanceRecord.model_fields["data_hash"].description
        anchored = AnchorResult.model_fields["swarm_hash"].description
        assert key.startswith("Data hash")
        assert "data hash" in anchored
        ref = ChainProvenanceRecord.model_fields["storage_ref"].description
        assert ref.startswith("Swarm reference")


class TestAgentDocs:
    @pytest.mark.parametrize("path", AGENT_DOCS, ids=lambda p: p.name)
    def test_docs_have_no_storage_reference(self, path):
        text = path.read_text("utf-8")
        assert "storage reference" not in text.lower()

    def test_cli_chain_anchor_text_holds_for_both_cli_versions(self):
        text = SKILLS.read_text("utf-8")
        assert "takes a Swarm reference as its key" not in text
        assert "`chain anchor` accepts any 64-hex value as its key" in text
        assert (
            "pass it the data hash, and pass the Swarm reference as "
            "`--storage-ref`" in text
        )
        assert 'The help of CLI 0.14.0 calls that key a "Swarm reference hash"' in text
