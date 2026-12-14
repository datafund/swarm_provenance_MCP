"""#315: tool output uses the two hash terms.

"data hash" is the SHA-256 of the data, the on-chain record key. "Swarm
reference" is the Swarm content address. Each test checks that the new text
is present and the old text is absent. The not-found answers of verify_hash,
get_provenance and get_provenance_chain add a hint for records keyed by a
Swarm reference.
"""

import ast
import io
import re
import tokenize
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

# Round 4 of #345: was "A record anchored with the Swarm Provenance CLI or an
# older workflow may be keyed ..."; CLI#327 (development) calls the key the
# data hash, so the hint names CLI 0.14.0 or earlier.
HINT = (
    "\n\n   A record anchored with Swarm Provenance CLI 0.14.0 or earlier, or "
    "an older workflow, may be keyed by its Swarm reference: pass that "
    "reference as data_hash.\n   lookup_by_storage_ref finds a record whose "
    "storage_ref holds the value you pass."
)
HINT_START = "A record anchored with Swarm Provenance CLI"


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
        # Old: "owner-only tools for this hash fail" and "anchor the new hash."
        assert "owner-only tools for this data hash fail for the expected owner" in (
            " ".join(text.split())
        )
        assert "upload it again, and anchor the new data hash." in text
        assert "anchor the new hash" not in text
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
        # Old: "... and anchor the new hash."
        assert "upload it again, and anchor the new data hash." in text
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
        # Old: "All source hashes must be anchored before recording a merge ..."
        assert "   All source data hashes must be anchored before recording a " in text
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
        # Old: "NEVER call anchor_hash\n   on a hash that will be the new_hash",
        # "linking original to new hash", "lineage for a hash"
        words = " ".join(text.split())
        assert "on a data hash that will be the new_hash" in words
        assert "linking the original data hash to the new one" in words
        assert "lineage for a data hash" in words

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
    r"|Owner mismatch: the hash is registered"
    # Round 1 of #345: ambiguous "hash" in instructions and descriptions.
    r"|If the hash is registered|lineage for a hash\b"
    r"|(?<!data )hash for its full record"
    # Round 2 of #345: bare "hash" for the record key in refusals,
    # descriptions, instructions and prompts.
    r"|tools for this hash\b|anchor the new hash\b|If the hash is\b"
    r"|(?<!data )hashes that will be|on a hash that will be|on the new hash\b"
    r"|original hash must|source hashes must|child hash not recorded"
    r"|original to new hash"
    # Round 3 of #345: the get_provenance_chain description.
    r"|or root hash|(?<!data )parent hashes|names those hashes",
    re.M,
)
OLD_DOC_TERMS = re.compile(
    r"swarm (reference |storage )?hash(es)?\b|storage reference hash"
    r"|swarm storage reference|storage ref(erence)?s?\b",
    re.I,
)
CHAIN_MODULES = [
    "chain/models.py",
    "chain/client.py",
    "chain/contract.py",
    "chain/exceptions.py",
    "gateway_client.py",
]
# Names of record-key parameters and fields.
KEY_NAMES = {
    "data_hash",
    "swarm_hash",
    "data_hashes",
    "swarm_hashes",
    "original_hash",
    "new_hash",
    "source_hashes",
    "new_data_hash",
    "parents",
}
# One Args entry for a record key: the "name:" line and its deeper-indented
# continuation lines.
KEY_ARG_ENTRY = re.compile(
    r"^(?P<ind>[ \t]*)(?:" + "|".join(sorted(KEY_NAMES)) + r")\s*:.*"
    r"(?:\n(?P=ind)[ \t]+\S.*)*",
    re.M,
)
# client.py matches the contract's revert text with this exact string; it is
# not prose about the Swarm reference.
EXEMPT_REVERT_MATCH = "storage ref"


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

    @pytest.mark.parametrize("name", CHAIN_MODULES)
    def test_docstrings_use_the_two_terms(self, name):
        bad = [
            (line, text)
            for line, text in _docs_and_descriptions(PKG / name)
            if OLD_DOC_TERMS.search(text)
        ]
        assert bad == []

    @pytest.mark.parametrize("name", CHAIN_MODULES)
    def test_chain_strings_and_comments_use_the_two_terms(self, name):
        """Every string (log and exception text too) and every comment."""
        path = PKG / name
        bad = [
            (line, text)
            for line, text in _string_parts(path)
            if text != EXEMPT_REVERT_MATCH and OLD_DOC_TERMS.search(text)
        ]
        source = io.StringIO(path.read_text("utf-8"))
        tokens = tokenize.generate_tokens(source.readline)
        bad += [
            (tok.start[0], tok.string)
            for tok in tokens
            if tok.type == tokenize.COMMENT and OLD_DOC_TERMS.search(tok.string)
        ]
        assert bad == []

    @pytest.mark.parametrize("name", CHAIN_MODULES)
    def test_record_key_is_never_called_a_swarm_reference(self, name):
        """Round 4 of #345: an Args entry or Field description of a record
        key (data_hash, swarm_hash, their lists, original_hash, new_hash,
        source_hashes, new_data_hash, parents) must not say "Swarm
        reference"."""
        bad = []
        for line, doc in _docs_and_descriptions(PKG / name):
            for m in KEY_ARG_ENTRY.finditer(doc):
                if "swarm reference" in m.group(0).lower():
                    bad.append((line, m.group(0)))
        tree = ast.parse((PKG / name).read_text("utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id in KEY_NAMES
                and isinstance(node.value, ast.Call)
            ):
                for kw in node.value.keywords:
                    if kw.arg != "description":
                        continue
                    text = "".join(
                        c.value
                        for c in ast.walk(kw.value)
                        if isinstance(c, ast.Constant) and isinstance(c.value, str)
                    )
                    if "swarm reference" in text.lower():
                        bad.append((node.lineno, text))
        assert bad == []

    def test_key_arg_scan_catches_the_old_docstring(self):
        old = "    data_hash: 64-char hex hash of the data (Swarm reference).\n"
        assert any(
            "swarm reference" in m.group(0).lower()
            for m in KEY_ARG_ENTRY.finditer(old)
        )

    def test_revert_match_is_still_there(self):
        # The exemption above must not hide a removed revert match.
        parts = [t for _, t in _string_parts(PKG / "chain/client.py")]
        assert parts.count(EXEMPT_REVERT_MATCH) == 1

    def test_record_key_fields_are_called_data_hash(self):
        from swarm_provenance_mcp.chain.models import (
            AnchorResult,
            ChainProvenanceRecord,
        )

        fields = ChainProvenanceRecord.model_fields
        assert fields["data_hash"].description.startswith("Data hash")
        assert fields["storage_ref"].description.startswith("Swarm reference")
        assert "data hash" in AnchorResult.model_fields["swarm_hash"].description


# --- agent docs ---

ROOT = PKG.parent
AGENT_DOCS = [
    PKG / "SKILLS.md",
    ROOT / "skills" / "swarm-provenance-mcp" / "SKILL.md",
    ROOT / "README.md",
    ROOT / "MCP_usage_ecosystem.md",
]
# "storage ref" as prose; "storage_ref" (the parameter) does not match.
# The CLI flag "--storage-ref" does not match either.
STORAGE_REF_PROSE = re.compile(r"(?<!-)storage[ -]ref(erence)?s?(?![_\w])", re.I)


class TestAgentDocs:
    @pytest.mark.parametrize("path", AGENT_DOCS, ids=lambda p: p.name)
    def test_docs_have_no_storage_reference_prose(self, path):
        text = path.read_text("utf-8")
        assert [m.group(0) for m in STORAGE_REF_PROSE.finditer(text)] == []

    def test_cli_chain_anchor_guidance(self):
        """True for CLI 0.14.0 and the CLI's development branch: both take
        any 64-hex key. The 0.14.0 help calls it a "Swarm reference hash";
        the development help (CLI#327) calls it the data hash."""
        text = (PKG / "SKILLS.md").read_text("utf-8")
        assert "takes a Swarm reference as its key" not in text
        assert "`chain anchor` accepts any 64-hex value as its key" in text
        assert (
            "pass it the data hash, and pass the Swarm reference as "
            "`--storage-ref`"
        ) in text
        assert 'The help of CLI 0.14.0 and earlier calls the key a "Swarm' in text
        assert "development branch, for the next release, calls the key the data" in (
            " ".join(text.split())
        )

    @pytest.mark.parametrize(
        "path",
        [PKG / "SKILLS.md", ROOT / "skills" / "swarm-provenance-mcp" / "SKILL.md"],
        ids=lambda p: p.name,
    )
    def test_not_found_advice(self, path):
        text = path.read_text("utf-8")
        assert "may be keyed by its Swarm reference" in text
        expected = "anchored with Swarm Provenance CLI 0.14.0 or earlier, or an older"
        assert expected in text
        assert "anchored with the Swarm Provenance CLI or an older" not in text
        assert "Swarm reference as `data_hash`" in text


# --- everything list_tools and the prompts return ---

# "hash" or "hashes" not preceded by "data" (or Tx/SHA-256): a bare "hash"
# for the record key.
BARE_HASH = re.compile(
    r"(?<!data )(?<!Data )(?<!Tx )(?<!SHA-256 )\b[Hh]ash(es)?\b(?![_\w])"
)
# Documented exceptions, where "hash" names something other than the record
# key: the notary-signed document, the zero value, the input format and the
# Swarm content address.
BARE_HASH_EXCEPTIONS = re.compile(
    r"the hash of the (stored )?signed document|zero hash|hash format"
    r"|content by its hash"
)


def _schema_descriptions(prefix, schema):
    if isinstance(schema, dict):
        if isinstance(schema.get("description"), str):
            yield prefix, schema["description"]
        for key, value in schema.items():
            yield from _schema_descriptions(f"{prefix}.{key}", value)
    elif isinstance(schema, list):
        for i, value in enumerate(schema):
            yield from _schema_descriptions(f"{prefix}[{i}]", value)


PROMPT_ARGUMENTS = {
    "provenance-upload": {"data": "x", "content_type": "text/plain"},
    "provenance-verify": {"reference": "a" * 64},
    "stamp-management": {},
    "provenance-chain-workflow": {"data": "x", "transform_description": "y"},
}


async def _agent_texts(chain_enabled):
    from mcp.types import GetPromptRequest, ListPromptsRequest, ListToolsRequest

    from swarm_provenance_mcp import server

    texts = []
    with patch.object(server.settings, "chain_enabled", chain_enabled):
        srv = server.create_server()
        res = await srv.request_handlers[ListToolsRequest](
            ListToolsRequest(method="tools/list")
        )
        tools = (res.root if hasattr(res, "root") else res).tools
        for tool in tools:
            texts.append((f"{tool.name}.description", tool.description))
            texts += list(_schema_descriptions(tool.name, tool.inputSchema))
        res = await srv.request_handlers[ListPromptsRequest](
            ListPromptsRequest(method="prompts/list")
        )
        prompts = (res.root if hasattr(res, "root") else res).prompts
        assert {p.name for p in prompts} == set(PROMPT_ARGUMENTS)
        for prompt in prompts:
            texts.append((f"prompt {prompt.name}", prompt.description or ""))
            res = await srv.request_handlers[GetPromptRequest](
                GetPromptRequest(
                    method="prompts/get",
                    params={
                        "name": prompt.name,
                        "arguments": PROMPT_ARGUMENTS[prompt.name],
                    },
                )
            )
            messages = (res.root if hasattr(res, "root") else res).messages
            for i, message in enumerate(messages):
                texts.append((f"prompt {prompt.name} [{i}]", message.content.text))
    return texts


class TestToolAndPromptTexts:
    @pytest.mark.parametrize("chain_enabled", [None, True, False])
    async def test_no_bare_hash_for_the_record_key(self, chain_enabled):
        texts = await _agent_texts(chain_enabled)
        assert len(texts) > 20
        bad = [
            (where, text[max(0, m.start() - 40) : m.end() + 20])
            for where, text in texts
            for m in BARE_HASH.finditer(BARE_HASH_EXCEPTIONS.sub("", text))
        ]
        assert bad == []

    async def test_chain_tools_are_scanned(self):
        names = {w.split(".")[0] for w, _ in await _agent_texts(True)}
        assert {"get_provenance_chain", "record_merge_transform"} <= names
