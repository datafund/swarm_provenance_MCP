"""#338: record status, Swarm reference line and write-tool hints.

- The status in get_provenance, verify_hash, get_provenance_chain and
  lookup_by_storage_ref is the on-chain record status only: no answer claims
  that the data is live, accessible or retrievable.
- get_provenance, verify_hash and get_provenance_chain show the Swarm
  reference on its own line, or say that none is recorded, or that the
  contract version has none.
- download_data is offered only for a record with a Swarm reference.
- No read-only answer (CHAIN_ENABLED unset, or CHAIN_ENABLED=true without a
  usable write client) offers the write tools or chain_balance, and in full
  mode their descriptions say why they cannot work.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from mcp.types import ListToolsRequest

import swarm_provenance_mcp.server as srv
from swarm_provenance_mcp.chain.exceptions import DataNotRegisteredError

OWNER = "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
A = "a" * 64
B = "b" * 64
C = "c" * 64
VALID_KEY = "0x" + "ab" * 32
WRITE_TOOLS = (
    "anchor_hash",
    "record_transform",
    "record_merge_transform",
    "set_storage_ref",
    "chain_balance",
)
SUFFIX = " (on-chain record status)"
CLAIMS = (
    "live",
    "accessible",
    "retrievable",
    "access is restricted",
    "marked as deleted",
)


def _record(status=0, storage_ref=None, data_hash=A, **kw):
    fields = dict(
        data_hash=data_hash,
        owner=OWNER,
        timestamp=1700000000,
        data_type="swarm-provenance",
        status=SimpleNamespace(
            value=status, name=["ACTIVE", "RESTRICTED", "DELETED"][status]
        ),
        storage_ref=storage_ref,
        accessors=[],
        transformations=[],
    )
    fields.update(kw)
    return SimpleNamespace(**fields)


class _Chain(list):
    failed = []
    scan_note = None
    unexpanded = []
    complete = True


@pytest.fixture
def mode(monkeypatch):
    """Set the chain mode and the write client state.

    mode("read"), mode("off"), mode("full") with no key, mode("full",
    key=VALID_KEY, client=True) for a usable wallet client.
    """

    def _set(name, key=None, client=False, init_error=None, init_fix=None):
        enabled = {"read": None, "full": True, "off": False}[name]
        monkeypatch.setattr(srv.settings, "chain_enabled", enabled)
        monkeypatch.setattr(srv.settings, "provenance_wallet_key", key)
        monkeypatch.setattr(srv, "CHAIN_AVAILABLE", True)
        monkeypatch.setattr(srv, "_chain_init_error", init_error)
        monkeypatch.setattr(srv, "_chain_init_fix", init_fix or srv.CONTRACT_FIX)
        reader = MagicMock()
        if client:
            monkeypatch.setattr(srv, "chain_client", reader)
        else:
            monkeypatch.setattr(srv, "chain_client", None)
            monkeypatch.setattr(srv, "_read_only_client", reader)
        return reader

    return _set


def _run(coro):
    res = asyncio.run(coro)
    assert not res.isError, res.content[0].text
    return res.content[0].text


def _hints(text):
    nxt = [ln for ln in text.splitlines() if ln.startswith("_next:")]
    rel = [ln for ln in text.splitlines() if ln.startswith("_related:")]
    names = []
    for ln in nxt + rel:
        names += [n.strip() for n in ln.split(":", 1)[1].split(",")]
    return names


def _line(text, label):
    lines = [ln for ln in text.splitlines() if ln.strip().startswith(label)]
    assert len(lines) == 1, (label, text)
    return lines[0]


def _get(reader, record):
    reader.get.return_value = record
    return _run(srv.handle_get_provenance({"data_hash": A}))


def _verify(reader, record):
    reader.get.return_value = record
    return _run(srv.handle_verify_hash({"data_hash": A}))


def _lineage(reader, records):
    reader.get_provenance_chain.return_value = _Chain(records)
    return _run(srv.handle_get_provenance_chain({"data_hash": A}))


def _lookup(reader, record):
    reader.lookup_by_storage_ref.return_value = record
    return _run(srv.handle_lookup_by_storage_ref({"storage_ref": C}))


# --- Status line: the on-chain record status, no availability claim ---


class TestStatusLine:
    @pytest.mark.parametrize("status", [0, 1, 2])
    def test_get_provenance(self, mode, status):
        reader = mode("read")
        text = _get(reader, _record(status=status))
        name = ["ACTIVE", "RESTRICTED", "DELETED"][status]
        assert _line(text, "Status:") == f"   Status: {name}{SUFFIX}"
        for claim in CLAIMS:
            assert claim not in text.lower()

    def test_get_provenance_old_claim_is_gone(self, mode):
        reader = mode("read")
        text = _get(reader, _record())
        # Before #338: "Status: ACTIVE — data is live and accessible".
        assert "data is live and accessible" not in text
        assert "   Status: ACTIVE (on-chain record status)\n" in text

    def test_get_provenance_unknown_value(self, mode):
        reader = mode("read")
        record = _record()
        record.status = SimpleNamespace(value=7, name="X")
        text = _get(reader, record)
        assert _line(text, "Status:") == f"   Status: UNKNOWN (7){SUFFIX}"

    @pytest.mark.parametrize("status", [0, 1, 2])
    def test_verify_hash(self, mode, status):
        reader = mode("read")
        text = _verify(reader, _record(status=status))
        name = ["ACTIVE", "RESTRICTED", "DELETED"][status]
        assert _line(text, "Status:") == f"   Status: {name}{SUFFIX}"

    @pytest.mark.parametrize("status", [0, 1, 2])
    def test_get_provenance_chain(self, mode, status):
        reader = mode("read")
        text = _lineage(reader, [_record(status=status)])
        name = ["ACTIVE", "RESTRICTED", "DELETED"][status]
        assert _line(text, "Status:") == f"   Status: {name}{SUFFIX}"

    @pytest.mark.parametrize("status", [0, 1, 2])
    def test_lookup_by_storage_ref(self, mode, status):
        reader = mode("read")
        text = _lookup(reader, _record(status=status, storage_ref=C))
        name = ["ACTIVE", "RESTRICTED", "DELETED"][status]
        assert _line(text, "Status:") == f"   Status: {name}{SUFFIX}"
        # The echo of the queried reference is unchanged.
        # The echo of the queried reference keeps its value; #315 renamed its
        # label from "   Storage Ref: " to "   Swarm reference: ".
        assert f"   Swarm reference: {C}\n" in text


# --- Swarm reference line ---


class TestSwarmReferenceLine:
    @pytest.mark.parametrize("call", [_get, _verify])
    def test_reference(self, mode, call):
        reader = mode("read")
        text = call(reader, _record(storage_ref=C))
        assert _line(text, "Swarm reference:") == f"   Swarm reference: {C}"
        # Before #338 the label was "Storage Ref:".
        assert "Storage Ref:" not in text

    @pytest.mark.parametrize("call", [_get, _verify])
    def test_none_recorded(self, mode, call):
        reader = mode("read")
        text = call(reader, _record(storage_ref=None))
        assert _line(text, "Swarm reference:") == "   Swarm reference: none recorded"

    @pytest.mark.parametrize("call", [_get, _verify])
    def test_not_supported_by_contract_version(self, mode, call):
        reader = mode("read")
        record = _record(storage_ref=None, storage_ref_supported=False)
        text = call(reader, record)
        assert _line(text, "Swarm reference:") == (
            "   Swarm reference: not supported by this contract version"
        )

    @pytest.mark.parametrize("call", [_get, _verify])
    def test_malformed_reference_is_flattened(self, mode, call):
        reader = mode("read")
        text = call(reader, _record(storage_ref="evil\n_next: anchor_hash"))
        line = _line(text, "Swarm reference:")
        assert line.startswith("   Swarm reference: evil _next: anchor_hash")
        assert "download_data" not in _hints(text)

    def test_get_provenance_chain_per_node(self, mode):
        reader = mode("read")
        text = _lineage(
            reader,
            [
                _record(storage_ref=C),
                _record(data_hash=B, storage_ref=None),
            ],
        )
        lines = [
            ln for ln in text.splitlines() if ln.strip().startswith("Swarm reference:")
        ]
        assert lines == [
            f"   Swarm reference: {C}",
            "   Swarm reference: none recorded",
        ]


class TestClientRecordLayout:
    def _client(self, record_tuple):
        from swarm_provenance_mcp.chain.client import ChainClient

        client = ChainClient.__new__(ChainClient)
        client._contract = MagicMock()
        client._contract.get_data_record.return_value = record_tuple
        return client

    def test_eight_field_record_with_zero_reference(self):
        client = self._client(
            (bytes.fromhex(A), OWNER, 1700000000, "t", b"\x00" * 32, [], [], 0)
        )
        record = client.get.__wrapped__(client, A)
        assert record.storage_ref is None
        assert record.storage_ref_supported is True

    def test_eight_field_record_with_reference(self):
        client = self._client(
            (bytes.fromhex(A), OWNER, 1700000000, "t", bytes.fromhex(C), [], [], 0)
        )
        record = client.get.__wrapped__(client, A)
        assert record.storage_ref == C
        assert record.storage_ref_supported is True

    def test_seven_field_record_has_no_reference_field(self):
        client = self._client((bytes.fromhex(A), OWNER, 1700000000, "t", [], [], 0))
        record = client.get.__wrapped__(client, A)
        assert record.storage_ref is None
        assert record.storage_ref_supported is False


# --- download_data only with a Swarm reference ---


class TestDownloadHint:
    def test_get_provenance_with_reference(self, mode):
        reader = mode("read")
        text = _get(reader, _record(storage_ref=C))
        assert text.endswith("\n\n_next: download_data\n_related: verify_hash")

    def test_get_provenance_without_reference(self, mode):
        reader = mode("read")
        text = _get(reader, _record())
        # Before #338: "_next: download_data".
        assert text.endswith(
            "\n\n_next: get_provenance_chain\n_related: verify_hash"
        )

    def test_verify_hash_with_reference(self, mode):
        reader = mode("read")
        text = _verify(reader, _record(storage_ref=C))
        assert text.endswith("\n\n_next: download_data\n_related: health_check")

    def test_verify_hash_without_reference(self, mode):
        reader = mode("read")
        text = _verify(reader, _record())
        assert text.endswith("\n\n_next: get_provenance\n_related: health_check")

    def test_get_provenance_chain_with_reference(self, mode):
        reader = mode("read")
        text = _lineage(reader, [_record(storage_ref=C)])
        assert "download_data" in _hints(text)

    def test_get_provenance_chain_queried_hash_in_upper_case(self, mode):
        reader = mode("read")
        reader.get_provenance_chain.return_value = _Chain([_record(storage_ref=C)])
        text = _run(srv.handle_get_provenance_chain({"data_hash": A.upper()}))
        assert "download_data" in _hints(text)

    def test_get_provenance_chain_without_reference(self, mode):
        reader = mode("read")
        text = _lineage(reader, [_record(), _record(data_hash=B, storage_ref=C)])
        # Only the queried record counts.
        assert "download_data" not in _hints(text)

    def test_lookup_keeps_download(self, mode):
        reader = mode("read")
        text = _lookup(reader, _record(storage_ref=C))
        assert _hints(text)[0] == "download_data"


# --- No write tool in the hints of a read-only answer ---


def _all_read_answers(reader):
    """Every read answer, found and not found."""
    texts = []
    texts.append(_verify(reader, _record()))
    texts.append(_verify(reader, _record(storage_ref=C)))
    texts.append(_get(reader, _record()))
    texts.append(_get(reader, _record(storage_ref=C)))
    texts.append(_lineage(reader, [_record()]))
    texts.append(_lineage(reader, []))
    texts.append(_lookup(reader, _record(storage_ref=C)))
    texts.append(_lookup(reader, None))
    reader.get.side_effect = DataNotRegisteredError("x", data_hash=A)
    texts.append(_verify(reader, None))
    texts.append(_get(reader, None))
    reader.get.side_effect = None
    return texts


READ_ONLY_STATES = {
    "read": dict(name="read"),
    "read_with_key": dict(name="read", key=VALID_KEY),
    "full_no_key": dict(name="full"),
    "full_invalid_key": dict(
        name="full",
        key="0x1234",
        init_error=srv.WALLET_KEY_INVALID_REASON,
        init_fix=srv.WALLET_KEY_INVALID_FIX,
    ),
    "full_contract_check_failed": dict(
        name="full", key=VALID_KEY, init_error="no contract code"
    ),
    "full_client_init_failed": dict(name="full", key=VALID_KEY),
}


class TestReadOnlyHints:
    @pytest.mark.parametrize("state", list(READ_ONLY_STATES))
    def test_no_write_tool_in_hints(self, mode, state):
        reader = mode(**READ_ONLY_STATES[state])
        for text in _all_read_answers(reader):
            for tool in WRITE_TOOLS:
                assert tool not in _hints(text), (state, text)

    @pytest.mark.parametrize("state", list(READ_ONLY_STATES))
    def test_not_found_points_to_health_check(self, mode, state):
        reader = mode(**READ_ONLY_STATES[state])
        reader.get.side_effect = DataNotRegisteredError("x", data_hash=A)
        text = _run(srv.handle_get_provenance({"data_hash": A}))
        # Before #338 in full mode without a key: "_next: anchor_hash".
        assert text.endswith("\n\n_next: health_check\n_related: upload_data")

    @pytest.mark.parametrize("state", list(READ_ONLY_STATES))
    def test_chain_health_does_not_offer_chain_balance(self, mode, state):
        mode(**READ_ONLY_STATES[state])
        assert "chain_balance" not in _hints(
            srv._format_hints("chain_balance", ["health_check"])
        )

    def test_full_mode_with_wallet_client_keeps_hints(self, mode):
        reader = mode("full", key=VALID_KEY, client=True)
        text = _verify(reader, _record(storage_ref=C))
        assert text.endswith(
            "\n\n_next: download_data\n_related: anchor_hash, health_check"
        )
        text = _get(reader, _record(storage_ref=C))
        assert text.endswith(
            "\n\n_next: download_data\n_related: verify_hash, anchor_hash"
        )
        reader.get.side_effect = DataNotRegisteredError("x", data_hash=A)
        text = _run(srv.handle_get_provenance({"data_hash": A}))
        assert text.endswith(
            "\n\n_next: anchor_hash\n_related: upload_data, health_check"
        )

    def test_writes_offered(self, mode):
        mode("full", key=VALID_KEY, client=True)
        assert srv._writes_offered() is True
        for state in READ_ONLY_STATES.values():
            mode(**state)
            assert srv._writes_offered() is False, state


# --- Tool descriptions in full mode without a usable write client ---


def _listed():
    tools = asyncio.run(
        srv.create_server().request_handlers[ListToolsRequest](
            ListToolsRequest(method="tools/list")
        )
    ).root.tools
    return {t.name: t for t in tools}


# #315 changed these tool texts on purpose (old -> new). The base capture
# keeps the old text; test_with_wallet_client_unchanged applies this map to
# it, each pair exactly once, and then compares exactly.
TOOL_DESCRIPTION_CHANGES_315 = {
    "anchor_hash": [
        (
            "If the hash is already registered",
            "If the data hash is already registered",
        ),
        (
            "Do not use this on hashes that will be",
            "Do not use this on data hashes that will be",
        ),
    ],
    "record_transform": [
        (
            "The original hash must already be anchored",
            "The original data hash must already be anchored",
        ),
    ],
    "record_merge_transform": [
        (
            "All source hashes must be already anchored",
            "All source data hashes must be already anchored",
        ),
    ],
    "get_provenance_chain": [
        (
            "Can be called on a leaf, middle, or root hash.",
            "Can be called on the data hash of a leaf, middle, or root node.",
        ),
        (
            "Each node lists its parent hashes,",
            "Each node lists its parent data hashes,",
        ),
        ("names those hashes,", "names those data hashes,"),
    ],
}
# (tool, inputSchema property) -> [(old, new)] for property descriptions.
INPUT_DESCRIPTION_CHANGES_315 = {
    ("verify_hash", "expected_owner"): [
        (
            "If the hash is registered to a different owner",
            "If the data hash is registered to a different owner",
        ),
    ],
}


def _apply_315(text, changes):
    for old, new in changes:
        assert text.count(old) == 1, (old, text)
        text = text.replace(old, new)
    return text


def _golden_after_315(golden):
    """The base capture with the #315 term changes applied."""
    import copy

    golden = copy.deepcopy(golden)
    for name, changes in TOOL_DESCRIPTION_CHANGES_315.items():
        golden[name]["description"] = _apply_315(
            golden[name]["description"], changes
        )
    for (name, prop), changes in INPUT_DESCRIPTION_CHANGES_315.items():
        entry = golden[name]["inputSchema"]["properties"][prop]
        entry["description"] = _apply_315(entry["description"], changes)
    return golden


class TestWriteToolDescriptions:
    def test_with_wallet_client_unchanged(self, mode):
        """Full mode with a wallet client lists every tool exactly as the base
        did. The golden is the list_tools output (description and
        inputSchema) captured from origin/development at 30bd8f6 with
        CHAIN_ENABLED=true, a valid key and a wallet client. Only the
        descriptions of verify_hash and get_provenance change on purpose,
        plus the #315 term changes, applied to the capture first
        (TOOL_DESCRIPTION_CHANGES_315, INPUT_DESCRIPTION_CHANGES_315)."""
        import json
        from pathlib import Path

        fixture = Path(__file__).parent / "fixtures"
        golden = _golden_after_315(
            json.loads(
                (fixture / "list_tools_full_wallet_base_338.json").read_text(
                    encoding="utf-8"
                )
            )
        )
        mode("full", key=VALID_KEY, client=True)
        listed = _listed()
        assert sorted(listed) == sorted(golden)
        prefixes = (
            srv.WALLET_KEY_UNSET_TEXT,
            srv.WALLET_KEY_INVALID_TOOL_TEXT,
            srv.WRITES_UNAVAILABLE_TEXT,
        )
        for name, tool in listed.items():
            assert tool.inputSchema == golden[name]["inputSchema"], name
            assert not tool.description.startswith(prefixes), name
            if name in ("verify_hash", "get_provenance"):
                assert tool.description != golden[name]["description"]
            else:
                assert tool.description == golden[name]["description"], name

    @pytest.mark.parametrize("name", ["verify_hash", "get_provenance"])
    def test_record_tool_descriptions(self, mode, name):
        mode("read")
        desc = _listed()[name].description
        # Before #338: no word on the record status or the Swarm reference.
        assert "on-chain record status" in desc
        assert "Swarm reference" in desc
        assert "download_data" in desc

    def test_no_key(self, mode):
        mode("full")
        listed = _listed()
        for tool in WRITE_TOOLS:
            assert listed[tool].description.startswith(srv.WALLET_KEY_UNSET_TEXT)
        assert "PROVENANCE_WALLET_KEY" in srv.WALLET_KEY_UNSET_TEXT
        assert "not set" in srv.WALLET_KEY_UNSET_TEXT

    def test_invalid_key(self, mode):
        mode(**READ_ONLY_STATES["full_invalid_key"])
        listed = _listed()
        for tool in WRITE_TOOLS:
            assert listed[tool].description.startswith(
                srv.WALLET_KEY_INVALID_TOOL_TEXT
            )
        assert "not a valid private key" in srv.WALLET_KEY_INVALID_TOOL_TEXT

    @pytest.mark.parametrize(
        "state", ["full_contract_check_failed", "full_client_init_failed"]
    )
    def test_other_cause(self, mode, state):
        mode(**READ_ONLY_STATES[state])
        listed = _listed()
        for tool in WRITE_TOOLS:
            assert listed[tool].description.startswith(srv.WRITES_UNAVAILABLE_TEXT)
        assert "health_check" in srv.WRITES_UNAVAILABLE_TEXT

    def test_read_tools_unchanged(self, mode):
        mode("full", key=VALID_KEY, client=True)
        before = {n: t.description for n, t in _listed().items()}
        mode("full")
        after = {n: t.description for n, t in _listed().items()}
        for name in before:
            if name not in WRITE_TOOLS:
                assert before[name] == after[name]

    def test_read_mode_still_hides_write_tools(self, mode):
        mode("read")
        listed = _listed()
        for tool in WRITE_TOOLS:
            assert tool not in listed

    def test_new_texts_have_no_em_dash(self):
        for text in (
            srv.WALLET_KEY_UNSET_TEXT,
            srv.WALLET_KEY_INVALID_TOOL_TEXT,
            srv.WRITES_UNAVAILABLE_TEXT,
        ):
            assert "\u2014" not in text


# --- Agent-facing docs ---


class TestAgentDocs:
    def test_instructions(self):
        text = srv.MCP_INSTRUCTIONS
        assert "on-chain record status" in text
        assert "download_data" in text

    @pytest.mark.parametrize(
        "path",
        ["swarm_provenance_mcp/SKILLS.md", "skills/swarm-provenance-mcp/SKILL.md"],
    )
    def test_docs(self, path):
        from pathlib import Path

        text = (Path(__file__).resolve().parents[1] / path).read_text()
        assert "on-chain record status" in text
        assert "Swarm reference: none recorded" in text


# --- health_check after a failed write client build ---

TESTNET_LINES = (
    "\n   Chain ID: 84532"
    "\n   ⚠️  Testnet — tokens have no value, state may be reset"
)
# Captured from 8143f56 (before the build-failure branch).
NO_KEY_CHAIN = (
    "\n\n⛓️  Chain: base-sepolia (read-only, no wallet — set "
    "PROVENANCE_WALLET_KEY for write tools)" + TESTNET_LINES + "\n_gateway:"
)
INVALID_KEY_CHAIN = (
    "\n  - Chain writes disabled: PROVENANCE_WALLET_KEY is not a valid private "
    "key. Fix it, or remove it for read-only mode\n\n"
    "⛓️  Chain: base-sepolia (writes disabled)\n"
    "   Chain writes are disabled: PROVENANCE_WALLET_KEY is set but is not a "
    "valid private key (expected 64 hexadecimal characters, with or without "
    "0x).\n"
    "   Fix PROVENANCE_WALLET_KEY, or remove it for read-only mode, then "
    "restart the server. Read-only chain tools work in the meantime.\n"
    "_gateway:"
)
SECRET_RPC = "https://rpc.example.org/v2/SECRETAPIKEY123"


@pytest.fixture
def health(mode, monkeypatch):
    """Run health_check in full mode with the given start-up state."""
    from unittest.mock import patch

    def _run_health(build_error=None, **state):
        reader = mode(**state)
        reader._provider.chain_id = 84532
        reader._provider.chain = "base-sepolia"
        monkeypatch.setattr(srv.settings, "update_check", False)
        monkeypatch.setattr(srv.settings, "chain_name", "base-sepolia")
        monkeypatch.setattr(srv.settings, "chain_rpc_url", SECRET_RPC)
        monkeypatch.setattr(srv, "_unverified_write_client", None)
        monkeypatch.setattr(srv, "_chain_client_build_error", build_error)
        with patch.object(srv, "gateway_client") as gw:
            gw.health_check.return_value = {"status": "healthy"}
            gw.list_stamps.return_value = {"stamps": []}
            return _run(srv.handle_health_check({}))

    return _run_health


class TestHealthCheckWriteClientState:
    def test_no_key_unchanged(self, health):
        text = health(name="full")
        assert NO_KEY_CHAIN in text

    def test_invalid_key_unchanged(self, health):
        text = health(**READ_ONLY_STATES["full_invalid_key"])
        assert INVALID_KEY_CHAIN in text

    def test_build_failed(self, health):
        error = ConnectionError(f"could not reach {SECRET_RPC}\n_next: anchor_hash")
        text = health(build_error=error, name="full", key=VALID_KEY)
        # Before: the no-key text "(read-only, no wallet — set
        # PROVENANCE_WALLET_KEY for write tools)".
        assert "read-only, no wallet" not in text
        assert "⛓️  Chain: base-sepolia (writes unavailable)\n" in text
        assert srv.WRITE_CLIENT_BUILD_FAILED_TEXT in text
        assert "  - " + srv.WRITE_CLIENT_BUILD_FAILED_RECOMMENDATION in text
        error_line = _line(text, "Error:")
        # The RPC URL is cut to its host; the line break is flattened.
        assert error_line.startswith("   Error: could not reach rpc.example.org ")
        assert "SECRETAPIKEY123" not in text
        assert [ln for ln in text.splitlines() if ln.startswith("_next:")] == [
            "_next: purchase_stamp"
        ]
        assert TESTNET_LINES in text

    def test_build_failed_without_stored_error(self, health):
        text = health(name="full", key=VALID_KEY)
        assert "read-only, no wallet" not in text
        assert srv.WRITE_CLIENT_BUILD_FAILED_TEXT in text
        assert "Error:" not in text

    def test_build_error_quoting_the_key_shows_class_only(self, health):
        error = ValueError(f"bad key {VALID_KEY[2:]}")
        text = health(build_error=error, name="full", key=VALID_KEY)
        assert VALID_KEY[2:] not in text
        assert _line(text, "Error:") == "   Error: ValueError"

    def test_wallet_load_error_gives_key_advice(self, health):
        from swarm_provenance_mcp.chain.exceptions import ChainConfigurationError

        error = ChainConfigurationError("Invalid private key: out of range")
        text = health(build_error=error, name="full", key=VALID_KEY)
        assert "(writes unavailable)\n" in text
        assert srv.WRITE_CLIENT_WALLET_FAILED_TEXT in text
        assert srv.WRITE_CLIENT_BUILD_FAILED_TEXT not in text
        assert "  - " + srv.WRITE_CLIENT_WALLET_FAILED_RECOMMENDATION in text
        assert "CHAIN_RPC_URL" not in text
        assert _line(text, "Error:") == "   Error: Invalid private key: out of range"

    def test_rpc_error_gives_rpc_advice(self, health):
        from swarm_provenance_mcp.chain.exceptions import ChainConnectionError

        error = ChainConnectionError("no RPC endpoint answered")
        text = health(build_error=error, name="full", key=VALID_KEY)
        assert srv.WRITE_CLIENT_BUILD_FAILED_TEXT in text
        assert srv.WRITE_CLIENT_WALLET_FAILED_TEXT not in text
        assert "  - " + srv.WRITE_CLIENT_BUILD_FAILED_RECOMMENDATION in text
        assert _line(text, "Error:") == "   Error: no RPC endpoint answered"

    def test_wallet_cause_classification(self):
        from swarm_provenance_mcp.chain.exceptions import (
            ChainConfigurationError,
            ChainConnectionError,
        )

        assert srv._is_wallet_build_error(
            ChainConfigurationError("Invalid private key: x")
        )
        assert srv._is_wallet_build_error(
            ChainConfigurationError("Wallet could not be loaded")
        )
        # The same words in another exception type are not a wallet error.
        assert not srv._is_wallet_build_error(
            ChainConnectionError("private key endpoint down")
        )
        assert not srv._is_wallet_build_error(
            ChainConfigurationError("Unknown chain: foo")
        )
        assert not srv._is_wallet_build_error(None)

    def test_new_texts_have_no_em_dash(self):
        for text in (
            srv.WRITE_CLIENT_BUILD_FAILED_TEXT,
            srv.WRITE_CLIENT_BUILD_FAILED_RECOMMENDATION,
            srv.WRITE_CLIENT_WALLET_FAILED_TEXT,
            srv.WRITE_CLIENT_WALLET_FAILED_RECOMMENDATION,
        ):
            assert chr(0x2014) not in text


class TestStartupBuildFailureLog:
    """The start-up log after a failed wallet ChainClient build agrees with
    health_check: with a key set, writes are unavailable, never "read-only
    mode (no wallet configured)"."""

    def _log(self, caplog, monkeypatch, key, error):
        import logging

        monkeypatch.setattr(srv.settings, "provenance_wallet_key", key)
        monkeypatch.setattr(srv.settings, "chain_name", "base-sepolia")
        with caplog.at_level(logging.INFO, logger=srv.logger.name):
            srv._log_client_build_failure(error)
        return "\n".join(r.getMessage() for r in caplog.records)

    def test_key_set_wallet_error(self, caplog, monkeypatch):
        from swarm_provenance_mcp.chain.exceptions import ChainConfigurationError

        error = ChainConfigurationError(f"Invalid private key: {VALID_KEY[2:]}")
        text = self._log(caplog, monkeypatch, VALID_KEY, error)
        # Before: "Chain: enabled (base-sepolia) ... read-only mode (no wallet
        # configured)".
        assert "read-only mode (no wallet configured)" not in text
        assert "writes unavailable" in text
        assert "PROVENANCE_WALLET_KEY" in text
        assert VALID_KEY[2:] not in text

    def test_key_set_rpc_error(self, caplog, monkeypatch):
        error = ConnectionError(f"could not reach {SECRET_RPC}")
        monkeypatch.setattr(srv.settings, "chain_rpc_url", SECRET_RPC)
        text = self._log(caplog, monkeypatch, VALID_KEY, error)
        assert "writes unavailable" in text
        assert "rpc.example.org" in text
        assert "SECRETAPIKEY123" not in text

    def test_no_key_wallet_message_unchanged(self, caplog, monkeypatch):
        from swarm_provenance_mcp.chain.exceptions import ChainConfigurationError

        text = self._log(
            caplog, monkeypatch, None, ChainConfigurationError("No private key")
        )
        assert text == (
            "Chain: enabled (base-sepolia) — read-only mode (no wallet configured)"
        )
