"""A user:password in SWARM_GATEWAY_URL never reaches a tool result or a log.

requests quotes the full request URL in an HTTP error ("... for url: ...").
With credentials in the gateway URL that text would carry the password, so
each gateway tool is called through the registered call_tool handler while
the gateway answers 401, and the result and the log records are searched.
"""

import logging

import pytest
import requests
import requests_mock

from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.gateway_client import SwarmGatewayClient
from tests.test_redact_tool_output import _text, call_tool

GATEWAY = "https://dummyuser:DUMMYSECRET@gw.invalid"
STAMP = "a" * 64

TOOLS = [
    ("list_stamps", {}),
    ("get_stamp_status", {"stamp_id": STAMP}),
    ("check_stamp_health", {"stamp_id": STAMP}),
    ("get_wallet_info", {}),
    ("get_notary_info", {}),
    ("health_check", {}),
    ("download_data", {"reference": STAMP}),
    ("purchase_stamp", {"duration_hours": 24, "size": "small"}),
    ("extend_stamp", {"stamp_id": STAMP, "duration_hours": 24}),
    ("upload_data", {"data": "hello", "stamp_id": STAMP, "content_type": "text/plain"}),
]


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(srv.settings, "swarm_gateway_url", GATEWAY)
    monkeypatch.setattr(srv.settings, "chain_enabled", False)
    monkeypatch.setattr(srv, "chain_client", None)
    monkeypatch.setattr(srv, "gateway_client", SwarmGatewayClient(GATEWAY))
    with requests_mock.Mocker() as m:
        m.register_uri(
            requests_mock.ANY,
            requests_mock.ANY,
            status_code=401,
            json={"detail": "unauthorized"},
        )
        yield m


@pytest.mark.parametrize("tool, arguments", TOOLS, ids=[t[0] for t in TOOLS])
async def test_gateway_password_not_in_result_or_log(gateway, caplog, tool, arguments):
    caplog.set_level(logging.DEBUG)
    result = await call_tool(tool, arguments)
    text = _text(result)
    assert gateway.called
    assert "DUMMYSECRET" not in text, text
    assert "dummyuser" not in text, text
    # requests_mock logs each mocked request URL itself; that is the test
    # double, not this server.
    logged = "\n".join(
        r.getMessage() for r in caplog.records if not r.name.startswith("requests_mock")
    )
    assert "DUMMYSECRET" not in logged, logged


async def test_credentials_still_sent_as_basic_auth(gateway):
    await call_tool("list_stamps", {})
    assert gateway.last_request.headers["Authorization"].startswith("Basic ")


async def test_error_still_names_status_host_and_path(gateway):
    text = _text(await call_tool("list_stamps", {}))
    assert "401" in text, text
    assert "https://gw.invalid/api/v1/stamps/" in text, text
    assert "unauthorized" in text, text


# A base URL that requests cannot send to. requests then quotes the whole
# URL in its error text ("No connection adapters were found for '<URL>'",
# "Invalid URL '<URL>': No scheme supplied"), before any connection.
UNSENDABLE = {
    "no-scheme-userinfo": (
        "dummyuser:DUMMYSECRET@gw.invalid",
        requests.exceptions.InvalidSchema,
    ),
    "ftp-userinfo": (
        "ftp://dummyuser:DUMMYSECRET@gw.invalid",
        requests.exceptions.InvalidSchema,
    ),
    "no-scheme-query": (
        "gw.invalid?token=DUMMYSECRET",
        requests.exceptions.MissingSchema,
    ),
    "ftp-query": (
        "ftp://gw.invalid/base?token=DUMMYSECRET",
        requests.exceptions.InvalidSchema,
    ),
    "http-userinfo-no-host": (
        "http://dummyuser:DUMMYSECRET@",
        requests.exceptions.InvalidURL,
    ),
}

CLIENT_CALLS = {
    "list_stamps": lambda c: c.list_stamps(),
    "get_stamp_details": lambda c: c.get_stamp_details(STAMP),
    "purchase_stamp": lambda c: c.purchase_stamp(24, "small"),
    "upload_data": lambda c: c.upload_data("hello", STAMP, "text/plain"),
    "download_data": lambda c: c.download_data(STAMP),
}


def _exception_texts(error):
    """The text of an exception and of every exception chained to it."""
    seen = []
    while error is not None and error not in seen:
        seen.append(error)
        error = error.__cause__ or (
            None if error.__suppress_context__ else error.__context__
        )
    return " | ".join(f"{type(e).__name__}: {e}" for e in seen)


@pytest.mark.parametrize("call", sorted(CLIENT_CALLS))
@pytest.mark.parametrize("name", sorted(UNSENDABLE))
def test_client_error_text_has_no_base_url_secret(name, call):
    base_url, error_type = UNSENDABLE[name]
    client = SwarmGatewayClient(base_url)
    with pytest.raises(error_type) as caught:
        CLIENT_CALLS[call](client)
    text = _exception_texts(caught.value)
    assert "DUMMYSECRET" not in text, text
    assert "dummyuser" not in text, text


async def test_tool_result_has_no_base_url_secret(monkeypatch):
    monkeypatch.setattr(srv.settings, "chain_enabled", False)
    monkeypatch.setattr(srv, "chain_client", None)
    monkeypatch.setattr(
        srv, "gateway_client", SwarmGatewayClient("dummyuser:DUMMYSECRET@gw.invalid")
    )
    result = await call_tool("list_stamps", {})
    text = _text(result)
    assert result.isError
    assert "DUMMYSECRET" not in text and "dummyuser" not in text, text
    assert "gw.invalid" in text, text
