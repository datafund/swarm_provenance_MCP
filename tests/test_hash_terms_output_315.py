"""#315: tool output uses the two hash terms.

"data hash" is the SHA-256 of the data, the on-chain record key. "Swarm
reference" is the Swarm content address. Each test checks that the new text
is present and the old text is absent. The not-found answers of verify_hash,
get_provenance and get_provenance_chain add a hint for records keyed by a
Swarm reference.
"""

import ast
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tests.test_anchor_owner_storage_ref_167 import (
    HASH,
    OWNER,
    REF,
    REF2,
    WALLET,
    _call,
    _registered,
)
from tests.test_chain_record_values_252 import (
    A,
    C,
    _already_set,
    _get,
    _lookup,
    _record,
    _verify,
)

PKG = Path(__file__).resolve().parents[1] / "swarm_provenance_mcp"

HINT = (
    "\n\n   A record anchored with the Swarm Provenance CLI or an older "
    "workflow may be keyed by its Swarm reference: pass that reference as "
    "data_hash.\n   lookup_by_storage_ref finds a record whose storage_ref "
    "holds the value you pass."
)
HINT_START = "A record anchored with the Swarm Provenance CLI"


def _patched(client):
    return (
        patch("swarm_provenance_mcp.server.CHAIN_AVAILABLE", True),
        patch("swarm_provenance_mcp.server.chain_client", client),
    )


def _not_registered(data_hash=A):
    from swarm_provenance_mcp.chain.exceptions import DataNotRegisteredError

    return DataNotRegisteredError("Data not registered", data_hash=data_hash)


async def _run(handler_name, arguments, client):
    from swarm_provenance_mcp import server

    p1, p2 = _patched(client)
    with p1, p2:
        res = await getattr(server, handler_name)(arguments)
    return res, res.content[0].text


def _wallet_client():
    client = MagicMock()
    client.address = WALLET
    info = MagicMock()
    info.address = WALLET
    info.balance_wei = 10**17
    info.balance_eth = "0.100000"
    info.chain = "base-sepolia"
    client.balance.return_value = info
    return client


# --- anchor_hash ---


class TestAnchorHash:
    async def test_success_with_storage_ref(self):
        result, text, _ = await _call({"swarm_hash": HASH, "storage_ref": REF})
        assert not result.isError, text
        # Old: "⛓️  Hash anchored on-chain" and "   Storage Ref: <ref>"
        assert text.startswith("⛓️  Data hash anchored on-chain\n\n")
        assert f"   Swarm reference: {REF}\n" in text
        assert "Storage Ref" not in text
        assert "Hash anchored" not in text

    async def test_success_without_storage_ref_has_no_reference_line(self):
        result, text, _ = await _call({"swarm_hash": HASH})
        assert not result.isError, text
        assert text.startswith("⛓️  Data hash anchored on-chain\n\n")
        assert "Swarm reference:" not in text
        assert "Storage Ref" not in text

    async def test_already_registered_with_owner_and_ref(self):
        def configure(c):
            c.anchor_for.side_effect = _registered(OWNER, storage_ref=REF)

        result, text, _ = await _call(
            {"swarm_hash": HASH, "owner": OWNER, "storage_ref": REF}, configure
        )
        assert not result.isError, text
        # Old: "⛓️  Hash already registered on-chain", "   Storage Ref: <ref>"
        assert text.startswith("⛓️  Data hash already registered on-chain\n\n")
        assert f"   Swarm reference: {REF}\n" in text
        assert "Storage Ref" not in text

    async def test_already_registered_by_other_owner(self):
        def configure(c):
            c.anchor.side_effect = _registered("0x" + "9" * 40)

        result, text, _ = await _call({"swarm_hash": HASH}, configure)
        assert result.isError
        # Old: "Hash already registered on-chain by a different owner"
        assert "Data hash already registered on-chain by a different owner" in text
        assert "\nHash already registered" not in "\n" + text

    @pytest.mark.parametrize("existing", [None, REF2])
    async def test_ref_not_linked_refusal(self, existing):
        def configure(c):
            c.anchor.side_effect = _registered(WALLET, storage_ref=existing)

        result, text, _ = await _call(
            {"swarm_hash": HASH, "storage_ref": REF}, configure
        )
        assert result.isError
        # Old: "Hash already registered on-chain, but the storage reference
        # was not linked", "Requested storage ref:", "Existing storage ref:",
        # "Only the record owner can set a storage reference"
        assert (
            "Data hash already registered on-chain, but the Swarm reference "
            "was not linked"
        ) in text
        assert f"   Requested Swarm reference: {REF}\n" in text
        assert f"   Existing Swarm reference: {existing or 'none'}\n" in text
        assert "Only the record owner can set a Swarm reference" in text
        assert "storage reference" not in text
        assert "storage ref:" not in text

    async def test_zero_storage_ref_refusal(self):
        result, text, _ = await _call({"swarm_hash": HASH, "storage_ref": "0" * 64})
        assert result.isError
        # Old: "pass a real storage reference."
        assert "Omit storage_ref or pass a real Swarm reference." in text
        assert "storage reference" not in text


# --- set_storage_ref ---


class TestSetStorageRef:
    async def test_success(self):
        client = _wallet_client()
        tx = MagicMock()
        tx.tx_hash = "ab" * 32
        tx.block_number = 1
        tx.gas_used = 2
        tx.explorer_url = None
        client.set_storage_ref.return_value = tx
        res, text = await _run(
            "handle_set_storage_ref", {"data_hash": A, "storage_ref": C}, client
        )
        assert not res.isError, text
        # Old: "⛓️  Storage reference linked" and "   Storage Ref: <ref>"
        assert text.startswith("⛓️  Swarm reference linked\n\n")
        assert f"   Data Hash: {A}\n   Swarm reference: {C}\n" in text
        assert "Storage Ref" not in text
        assert "Storage reference" not in text

    async def test_already_set_with_existing_ref(self):
        text = await _already_set(C)
        # Old: "⛓️  Storage reference already set", "   Existing Ref: <ref>",
        # "Storage references are set-once and cannot be changed."
        assert text.startswith(f"⛓️  Swarm reference already set\n\n   Data Hash: {A}")
        assert f"\n   Existing Swarm reference: {C}" in text
        assert "\n\n   Swarm references are set-once and cannot be changed." in text
        assert "Existing Ref" not in text
        assert "Storage reference" not in text

    async def test_already_set_without_existing_ref(self):
        text = await _already_set(None)
        assert "Existing Swarm reference" not in text
        assert "Swarm references are set-once and cannot be changed." in text

    async def test_not_registered(self):
        client = _wallet_client()
        client.set_storage_ref.side_effect = _not_registered()
        res, text = await _run(
            "handle_set_storage_ref", {"data_hash": A, "storage_ref": C}, client
        )
        assert res.isError
        # Old: "Anchor the hash first with anchor_hash, then set the storage
        # reference."
        assert (
            "Anchor the data hash first with anchor_hash, then set the Swarm "
            "reference."
        ) in text
        assert "storage reference" not in text


# --- lookup_by_storage_ref ---


class TestLookupByStorageRef:
    async def test_found(self):
        text = await _lookup(_record(storage_ref=C))
        # Old: "Found — storage reference is linked to a provenance record",
        # "   Storage Ref: <ref>"
        assert text.startswith(
            "⛓️  Found — Swarm reference is linked to a provenance record\n\n"
            f"   Swarm reference: {C}\n   Data Hash: {A}\n"
        )
        assert "Storage Ref" not in text
        assert "storage reference" not in text
        assert HINT_START not in text

    async def test_not_found(self):
        client = MagicMock()
        client.lookup_by_storage_ref.return_value = None
        res, text = await _run(
            "handle_lookup_by_storage_ref", {"storage_ref": C}, client
        )
        assert not res.isError, text
        # Old: "Not found — no provenance record linked to this storage
        # reference", "   Storage Ref: <ref>"
        assert text.startswith(
            "⛓️  Not found — no provenance record linked to this Swarm "
            f"reference\n\n   Swarm reference: {C}\n"
        )
        assert "Storage Ref" not in text
        assert "storage reference" not in text
        assert HINT_START not in text


# --- record_transform and record_merge_transform ---


class TestLineageNotRegistered:
    async def test_record_transform(self):
        client = _wallet_client()
        client.transform.side_effect = _not_registered(A)
        res, text = await _run(
            "handle_record_transform",
            {"original_hash": A, "new_hash": C, "description": "x"},
            client,
        )
        # Old: "⛓️  Original hash is not registered on-chain", "   Hash: <h>"
        assert text.startswith("⛓️  Original data hash is not registered on-chain\n\n")
        assert f"\n   Data Hash: {A}" in text
        assert "\n   Hash:" not in text

    async def test_record_merge_transform(self):
        client = _wallet_client()
        client.merge_transform.side_effect = _not_registered(A)
        res, text = await _run(
            "handle_record_merge_transform",
            {"source_hashes": [A, "e" * 64], "new_hash": C, "description": "x"},
            client,
        )
        # Old: "⛓️  Source hash is not registered on-chain", "   Hash: <h>"
        assert text.startswith("⛓️  Source data hash is not registered on-chain\n\n")
        assert f"\n   Data Hash: {A}" in text
        assert "\n   Hash:" not in text


# --- not-found hint in the read tools ---


class TestNotFoundHint:
    async def test_verify_hash_not_found(self):
        client = MagicMock()
        client.get.side_effect = _not_registered()
        res, text = await _run("handle_verify_hash", {"data_hash": A}, client)
        assert not res.isError, text
        # Old headline: "⛓️  Not found — hash is NOT registered on-chain"
        assert text.startswith(
            f"⛓️  Not found — data hash is NOT registered on-chain\n\n   Data Hash: {A}"
            + HINT
            + "\n\n_next: anchor_hash\n"
        )
        assert text.count(HINT_START) == 1

    async def test_get_provenance_not_found(self):
        client = MagicMock()
        client.get.side_effect = _not_registered()
        res, text = await _run("handle_get_provenance", {"data_hash": A}, client)
        assert not res.isError, text
        # Old headline: "⛓️  Not found — hash is NOT registered on-chain"
        assert text.startswith(
            f"⛓️  Not found — data hash is NOT registered on-chain\n\n   Data Hash: {A}"
            + HINT
            + "\n\n_next: anchor_hash\n"
        )
        assert text.count(HINT_START) == 1

    async def test_get_provenance_chain_not_found(self):
        client = MagicMock()
        client.get_provenance_chain.return_value = []
        res, text = await _run(
            "handle_get_provenance_chain", {"data_hash": A}, client
        )
        assert not res.isError, text
        # Old: "   The hash is not registered on-chain."
        assert text.startswith(
            f"⛓️  No provenance chain found\n\n   Data Hash: {A}\n"
            "   The data hash is not registered on-chain."
            + HINT
            + "\n\n_next: anchor_hash\n"
        )
        assert "The hash is not registered" not in text

    async def test_verify_hash_found_has_no_hint(self):
        text = await _verify(_record(storage_ref=C))
        # Old headline: "⛓️  Verified — hash IS registered on-chain"
        assert text.startswith("⛓️  Verified — data hash IS registered on-chain\n\n")
        assert HINT_START not in text

    async def test_verify_hash_owner_mismatch_headline(self):
        client = MagicMock()
        client.get.return_value = _record()
        res, text = await _run(
            "handle_verify_hash",
            {"data_hash": A, "expected_owner": "0x" + "9" * 40},
            client,
        )
        # Old: "Owner mismatch: the hash is registered to a different owner"
        assert (
            "Owner mismatch: the data hash is registered to a different owner"
        ) in text
        assert HINT_START not in text

    async def test_get_provenance_found_has_no_hint(self):
        text = await _get(_record(storage_ref=C))
        assert HINT_START not in text

    async def test_get_provenance_chain_found_has_no_hint(self):
        client = MagicMock()
        client.get_provenance_chain.return_value = [_record()]
        res, text = await _run(
            "handle_get_provenance_chain", {"data_hash": A}, client
        )
        assert not res.isError, text
        assert HINT_START not in text


# --- instructions and validation ---


class TestInstructionsAndValidation:
    def test_instructions_use_swarm_reference(self):
        from swarm_provenance_mcp.server import MCP_INSTRUCTIONS

        # Old: "status, storage ref, transformations" (one line) and
        # "CHAIN WORKFLOW — store with storage reference linking:"
        text = MCP_INSTRUCTIONS
        flat = text.replace("\n  ", " ")
        assert "status, Swarm reference (storage_ref), transformations" in flat
        assert "CHAIN WORKFLOW — store and link the Swarm reference:" in text
        assert not re.search(r"storage ref(erence)?\b", MCP_INSTRUCTIONS, re.I)

    def test_empty_value_message(self):
        from swarm_provenance_mcp.server import validate_and_clean_reference_hash

        with pytest.raises(ValueError) as err:
            validate_and_clean_reference_hash("")
        # Old: "Reference hash cannot be empty"
        assert str(err.value) == (
            "Expected a data hash or Swarm reference, got an empty value"
        )


# --- static scans ---

OLD_OUTPUT_TERMS = re.compile(
    r"storage ref(erence)?s?\b|Existing Ref\b|swarm hash|reference hash", re.I
)
# Old headlines (case-sensitive: "data hash is NOT registered" is the new one).
OLD_HEADLINES = re.compile(
    r"(?<!data )hash IS registered|(?<!data )hash is NOT registered"
    r"|Hash anchored on-chain|^(⛓️  )?Hash already registered"
    r"|(Original|Source) hash is not registered"
    r"|Owner mismatch: the hash is registered",
    re.M,
)
OLD_DOC_TERMS = re.compile(
    r"swarm (reference |storage )?hash(es)?\b|storage reference hash"
    r"|swarm storage reference",
    re.I,
)


# The "Storage Ref:" lines of verify_hash and get_provenance belong to #341
# (issue #338), which replaces them with a "Swarm reference:" line. Remove
# this exemption when #341 is merged.
EXEMPT_UNTIL_341 = "\n   Storage Ref: "


def _string_parts(path):
    """Every string constant in a module, f-string parts included."""
    tree = ast.parse(path.read_text("utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value


def _docs_and_descriptions(path):
    """Docstrings and Field(description=...) strings of a module."""
    tree = ast.parse(path.read_text("utf-8"))
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            doc = ast.get_docstring(node)
            if doc:
                yield getattr(node, "lineno", 0), doc
        if isinstance(node, ast.keyword) and node.arg == "description":
            for sub in ast.walk(node.value):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    yield sub.lineno, sub.value


class TestStaticScan:
    def test_server_strings_use_the_two_terms(self):
        bad = [
            (line, text)
            for line, text in _string_parts(PKG / "server.py")
            if text != EXEMPT_UNTIL_341
            and (OLD_OUTPUT_TERMS.search(text) or OLD_HEADLINES.search(text))
        ]
        assert bad == []
        parts = _string_parts(PKG / "server.py")
        exempt = [t for _, t in parts if t == EXEMPT_UNTIL_341]
        assert len(exempt) <= 2

    @pytest.mark.parametrize(
        "name",
        [
            "chain/models.py",
            "chain/client.py",
            "chain/contract.py",
            "chain/exceptions.py",
            "gateway_client.py",
        ],
    )
    def test_docstrings_use_the_two_terms(self, name):
        bad = [
            (line, text)
            for line, text in _docs_and_descriptions(PKG / name)
            if OLD_DOC_TERMS.search(text)
        ]
        assert bad == []
