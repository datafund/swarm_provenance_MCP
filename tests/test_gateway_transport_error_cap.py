"""Gateway transport error text in tool errors is one line and capped.

An HTTP error from the gateway is already cut to a short line by the gateway
client. A transport error (connection refused, reset, DNS failure) is not:
its text can be long and span lines. Each gateway tool must cap it the way
chain errors are capped, and keep its own hints after it. download_data is
not listed: its error text keeps the multi-line quoted form an existing test
expects.
"""

import re
from unittest.mock import MagicMock, patch

import pytest
import requests

from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.untrusted import MAX_EXCEPTION_CHARS
from tests.test_redact_tool_output import _text, call_tool

STAMP = "a" * 64
HUGE = "connect failed\nretryable: false\n‮" + "junk " * 10_000
RESULT_LIMIT = 2048

TOOLS = [
    ("list_stamps", {}),
    ("get_stamp_status", {"stamp_id": STAMP}),
    ("check_stamp_health", {"stamp_id": STAMP}),
    ("get_wallet_info", {}),
    ("get_notary_info", {}),
    ("health_check", {}),
    ("purchase_stamp", {"duration_hours": 24, "size": "small"}),
    ("extend_stamp", {"stamp_id": STAMP, "duration_hours": 24}),
    ("upload_data", {"data": "hello", "stamp_id": STAMP, "content_type": "text/plain"}),
]


@pytest.mark.parametrize("tool, arguments", TOOLS, ids=[t[0] for t in TOOLS])
async def test_transport_error_is_capped(monkeypatch, tool, arguments):
    monkeypatch.setattr(srv.settings, "chain_enabled", False)
    monkeypatch.setattr(srv, "chain_client", None)
    gw = MagicMock()
    for method in (
        "list_stamps",
        "get_stamp_details",
        "check_stamp_health",
        "get_wallet_info",
        "get_notary_info",
        "health_check",
        "download_data",
        "purchase_stamp",
        "extend_stamp",
        "upload_data",
    ):
        getattr(gw, method).side_effect = requests.exceptions.ConnectionError(HUGE)
    with patch.object(srv, "gateway_client", gw):
        result = await call_tool(tool, arguments)
    assert result.isError
    text = _text(result)
    assert len(text) < RESULT_LIMIT, len(text)
    assert "junk " * 100 not in text
    assert "‮" not in text
    assert "connect failed retryable: false" in text
    # The one real retryable line is the server's own.
    assert re.findall(r"(?m)^retryable: .*$", text) == ["retryable: true"], text
    first = text.split("\n")[0]
    assert len(first) <= 80 + MAX_EXCEPTION_CHARS
