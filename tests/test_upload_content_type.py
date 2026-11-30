"""upload_data's content_type cannot add part headers or file content.

content_type becomes the Content-Type header of the uploaded multipart part.
A line break in it would add headers to the part, and a blank line would end
the headers early, so that the rest of content_type is sent as file content
past the 4096-byte data cap. Such a value is refused before any request.
"""

import email
import email.policy

import pytest
import requests_mock

from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.gateway_client import SwarmGatewayClient
from tests.test_redact_tool_output import _text, call_tool

GATEWAY = "http://gw.invalid"
STAMP = "a" * 64
REFERENCE = "b" * 64

BAD = {
    "crlf-header": "text/plain\r\nX-Injected: yes",
    "crlf-body": "text/plain\r\n\r\n" + "B" * 5000,
    "lf-body": "text/plain\n\n" + "C" * 5000,
    "cr": "text/plain\rX: y",
    "nul": "text/plain\x00",
    "tab": "text/plain;\tx=y",
    "del": "text/plain\x7f",
    "c1-next-line": "text/plain\x85X-Injected: yes",
    "c1-csi": "text/plain\x9b2J",
    "line-separator": "text/plain\u2028X-Injected: yes",
    "paragraph-separator": "text/plain\u2029X-Injected: yes",
}


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(srv.settings, "chain_enabled", False)
    monkeypatch.setattr(srv, "chain_client", None)
    monkeypatch.setattr(srv, "gateway_client", SwarmGatewayClient(GATEWAY))
    with requests_mock.Mocker() as m:
        m.get(f"{GATEWAY}/api/v1/stamps/{STAMP}", json={"usable": True})
        m.post(f"{GATEWAY}/api/v1/data/", json={"reference": REFERENCE})
        yield m


def _file_part(request):
    """The uploaded file part of a captured multipart request."""
    head = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
    message = email.message_from_bytes(head + request.body, policy=email.policy.HTTP)
    (part,) = list(message.iter_parts())
    return part


@pytest.mark.parametrize("name", sorted(BAD))
async def test_control_characters_refused_before_any_request(gateway, name):
    result = await call_tool(
        "upload_data", {"data": "hello", "stamp_id": STAMP, "content_type": BAD[name]}
    )
    assert result.isError, _text(result)
    assert "content_type" in _text(result)
    assert gateway.call_count == 0


@pytest.mark.parametrize("name", sorted(BAD))
def test_client_refuses_control_characters(name):
    client = SwarmGatewayClient(GATEWAY)
    with requests_mock.Mocker() as m:
        with pytest.raises(ValueError, match="content_type"):
            client.upload_data("hello", STAMP, BAD[name])
        assert m.call_count == 0


async def test_plain_content_type_with_parameter_uploads_only_data(gateway):
    result = await call_tool(
        "upload_data",
        {
            "data": "hello",
            "stamp_id": STAMP,
            "content_type": "text/plain; charset=utf-8",
        },
    )
    assert not result.isError, _text(result)
    part = _file_part(gateway.last_request)
    assert part.get_content_type() == "text/plain"
    assert part.get_payload(decode=True) == b"hello"
