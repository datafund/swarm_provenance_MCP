"""#312: the data hash parameter is data_hash; swarm_hash is a deprecated alias.

anchor_hash, verify_hash, get_provenance and get_provenance_chain take
data_hash (the SHA-256 of the data), matching the contract's dataHash and the
SDK. swarm_hash still works. A call with neither is refused, and so is a call
with both when they differ.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest
from mcp.types import CallToolRequest, ListToolsRequest

from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.chain.exceptions import DataNotRegisteredError
from tests.test_tool_execution import call_tool_directly

HASH = "ab" * 32
OTHER = "cd" * 32
TOOLS = ["anchor_hash", "verify_hash", "get_provenance", "get_provenance_chain"]


def _tools(monkeypatch):
    monkeypatch.setattr(srv, "CHAIN_AVAILABLE", True)
    monkeypatch.setattr(srv.settings, "chain_enabled", True)
    handler = srv.create_server().request_handlers[ListToolsRequest]
    listed = asyncio.run(handler(ListToolsRequest(method="tools/list"))).root.tools
    return {t.name: t for t in listed}


class TestSchema:
    @pytest.mark.parametrize("tool", TOOLS)
    def test_both_names_listed(self, monkeypatch, tool):
        schema = _tools(monkeypatch)[tool].inputSchema
        props = schema["properties"]
        assert "data hash" in props["data_hash"]["description"]
        assert "SHA-256" in props["data_hash"]["description"]
        assert props["swarm_hash"]["description"].startswith(
            "Deprecated: old name of data_hash"
        )
        assert props["data_hash"]["pattern"] == props["swarm_hash"]["pattern"]
        # Either name may be given, so the schema requires neither.
        assert "swarm_hash" not in schema["required"]
        assert "data_hash" not in schema["required"]

    def test_no_other_tool_takes_swarm_hash(self, monkeypatch):
        takes = sorted(
            name
            for name, tool in _tools(monkeypatch).items()
            if "swarm_hash" in tool.inputSchema["properties"]
        )
        assert takes == sorted(TOOLS)

    def test_set_storage_ref_is_unchanged(self, monkeypatch):
        schema = _tools(monkeypatch)["set_storage_ref"].inputSchema
        assert "swarm_hash" not in schema["properties"]
        assert {"data_hash", "storage_ref"} <= set(schema["required"])


class TestArgument:
    def test_data_hash(self):
        assert srv.data_hash_argument({"data_hash": HASH}) == HASH

    def test_swarm_hash(self):
        assert srv.data_hash_argument({"swarm_hash": "0x" + HASH}) == HASH

    @pytest.mark.parametrize(
        "args", [{}, {"data_hash": ""}, {"swarm_hash": None}, {"data_hash": None}]
    )
    def test_neither_is_refused(self, args):
        with pytest.raises(ValueError, match="data_hash is required"):
            srv.data_hash_argument(args)

    def test_both_different_are_refused(self):
        with pytest.raises(ValueError, match="different values"):
            srv.data_hash_argument({"data_hash": HASH, "swarm_hash": OTHER})

    @pytest.mark.parametrize("old", [HASH, HASH.upper(), "0x" + HASH])
    def test_both_same_are_accepted(self, old):
        assert srv.data_hash_argument({"data_hash": HASH, "swarm_hash": old}) == HASH

    def test_invalid_value_is_refused(self):
        with pytest.raises(ValueError, match="Invalid hash format"):
            srv.data_hash_argument({"data_hash": "xyz"})


def _anchor_result():
    result = MagicMock()
    result.swarm_hash = HASH
    result.data_type = "swarm-provenance"
    result.owner = "0x1234567890abcdef1234567890abcdef12345678"
    result.tx_hash = "ef" * 32
    result.block_number = 12345678
    result.gas_used = 65000
    result.explorer_url = "https://base-sepolia.blockscout.com/tx/0x" + "ef" * 32
    return result


# One result for every call, so the outputs can be compared as text.
ANCHOR_RESULT = _anchor_result()


def _anchor_client():
    client = MagicMock()
    client.anchor.return_value = ANCHOR_RESULT
    client.balance.side_effect = RuntimeError("not needed")
    return client


class _NotFound:
    def __init__(self):
        self.asked = []

    def get(self, data_hash):
        self.asked.append(data_hash)
        raise DataNotRegisteredError(data_hash)

    def get_provenance_chain(self, data_hash, max_depth=10):
        self.asked.append(data_hash)
        raise DataNotRegisteredError(data_hash)


async def _call(monkeypatch, tool, args):
    monkeypatch.setattr(srv, "CHAIN_AVAILABLE", True)
    reader = _NotFound()
    monkeypatch.setattr(srv, "_chain_reader", lambda: reader)
    client = _anchor_client()
    with patch("swarm_provenance_mcp.server.chain_client", client):
        result = await call_tool_directly(srv.create_server(), tool, args)
    return result, reader, client


class TestHandlers:
    @pytest.mark.parametrize("tool", TOOLS)
    async def test_alias_gives_the_same_output(self, monkeypatch, tool):
        new, reader_new, client_new = await _call(
            monkeypatch, tool, {"data_hash": HASH}
        )
        old, reader_old, client_old = await _call(
            monkeypatch, tool, {"swarm_hash": HASH}
        )
        both, _, _ = await _call(
            monkeypatch, tool, {"data_hash": HASH, "swarm_hash": HASH.upper()}
        )
        assert new.content[0].text == old.content[0].text == both.content[0].text
        assert new.isError == old.isError == both.isError
        assert reader_new.asked == reader_old.asked
        assert client_new.anchor.call_args == client_old.anchor.call_args

    async def test_anchor_hash_sends_the_data_hash(self, monkeypatch):
        result, _, client = await _call(monkeypatch, "anchor_hash", {"data_hash": HASH})
        assert not result.isError
        assert HASH in client.anchor.call_args.args + tuple(
            client.anchor.call_args.kwargs.values()
        )

    @pytest.mark.parametrize("tool", TOOLS)
    async def test_neither_is_refused(self, monkeypatch, tool):
        result, reader, client = await _call(monkeypatch, tool, {})
        assert result.isError
        assert "data_hash is required" in result.content[0].text
        assert reader.asked == []
        client.anchor.assert_not_called()

    @pytest.mark.parametrize("tool", TOOLS)
    async def test_both_different_are_refused(self, monkeypatch, tool):
        result, reader, client = await _call(
            monkeypatch, tool, {"data_hash": HASH, "swarm_hash": OTHER}
        )
        assert result.isError
        assert "Pass only data_hash" in result.content[0].text
        assert reader.asked == []
        client.anchor.assert_not_called()


class TestThroughTheServer:
    """The MCP server validates arguments against the input schema before the
    handler runs: a call with only the old name must pass that check."""

    @pytest.mark.parametrize("name", ["data_hash", "swarm_hash"])
    async def test_schema_validation_accepts_either_name(self, monkeypatch, name):
        monkeypatch.setattr(srv, "CHAIN_AVAILABLE", True)
        monkeypatch.setattr(srv.settings, "chain_enabled", True)
        reader = _NotFound()
        monkeypatch.setattr(srv, "_chain_reader", lambda: reader)
        server = srv.create_server()
        await server.request_handlers[ListToolsRequest](
            ListToolsRequest(method="tools/list")
        )
        request = CallToolRequest(
            method="tools/call",
            params={"name": "verify_hash", "arguments": {name: HASH}},
        )
        result = (await server.request_handlers[CallToolRequest](request)).root
        assert "NOT registered" in result.content[0].text
        assert reader.asked == [HASH]
