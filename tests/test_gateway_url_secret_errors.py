"""Request errors never carry the gateway URL's credentials, query or fragment.

requests quotes the request URL in its error text in more than one form: as
written ("No connection adapters were found for '<URL>'"), through repr()
(backslashes, quotes and tabs escaped) and percent-encoded ("Max retries
exceeded with url: /?token=SE%20CRET"). So when the base URL has credentials,
a query or a fragment, the client does not look for them in the text. It
rebuilds the text from safe parts: the exception class, the base URL without
them, the request path, and the known requests and urllib3 phrases the
server's error classifiers read. A base URL without them leaves the text as
it was.
"""

import pytest
import requests
import requests_mock

from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.config import Settings
from swarm_provenance_mcp.gateway_client import SwarmGatewayClient
from tests.test_redact_tool_output import _text, call_tool

STAMP = "a" * 64

# Texts as requests and urllib3 write them for a dropped, stalled or refused
# connection. "{url}" is the request path as urllib3 quotes it.
ABORTED = (
    "('Connection aborted.', RemoteDisconnected('Remote end closed connection "
    "without response'))"
)
STALLED = (
    "HTTPConnectionPool(host='gw.example', port=80): Read timed out. "
    "(read timeout=120)"
)
REFUSED = (
    "HTTPConnectionPool(host='gw.example', port=80): Max retries exceeded with "
    "url: {url} (Caused by NewConnectionError(\"<urllib3.connection."
    "HTTPConnection object>: Failed to establish a new connection: [Errno 111] "
    "Connection refused\"))"
)


def _raised(base_url, call, error):
    """The exception a client call raises when the transport raises ``error``."""
    client = SwarmGatewayClient(base_url)
    with requests_mock.Mocker() as m:
        m.register_uri(requests_mock.ANY, requests_mock.ANY, exc=error)
        with pytest.raises(requests.exceptions.RequestException) as caught:
            call(client)
    return caught.value


def _list(client):
    return client.list_stamps()


# (a) A query token with a space and a quote, which Settings accepts.
ENCODED_URL = 'http://gw.example/?token=SE CRET"Q'


def test_settings_accepts_query_with_space_and_quote():
    assert Settings(swarm_gateway_url=ENCODED_URL).swarm_gateway_url == ENCODED_URL


def test_percent_encoded_query_not_in_error_text():
    url = "/?token=SE%20CRET%22Q/api/v1/stamps/"
    error = requests.exceptions.ConnectionError(REFUSED.format(url=url))
    text = str(_raised(ENCODED_URL, _list, error))
    for secret in ("SE%20CRET", "SE CRET", "CRET", "%22Q", "token"):
        assert secret not in text, text
    assert "Connection refused" in text, text
    assert "http://gw.example/api/v1/stamps/" in text, text


async def test_percent_encoded_query_not_in_tool_result(monkeypatch):
    monkeypatch.setattr(srv.settings, "swarm_gateway_url", ENCODED_URL)
    monkeypatch.setattr(srv.settings, "chain_enabled", False)
    monkeypatch.setattr(srv, "chain_client", None)
    monkeypatch.setattr(srv, "gateway_client", SwarmGatewayClient(ENCODED_URL))
    url = "/?token=SE%20CRET%22Q/api/v1/stamps/"
    error = requests.exceptions.ConnectionError(REFUSED.format(url=url))
    with requests_mock.Mocker() as m:
        m.register_uri(requests_mock.ANY, requests_mock.ANY, exc=error)
        result = await call_tool("list_stamps", {})
    text = _text(result)
    assert result.isError
    assert "CRET" not in text and "token" not in text, text
    assert "retryable: true" in text, text


# (b) Passwords and queries that repr() escapes, with a directly built client.
ESCAPED = {
    "backslash-password": "ftp://user:Pa\\ss@gw.example",
    "quote-password": "ftp://user:it's\"SECRET@gw.example",
    "tab-password": "ftp://user:TAB\tSECRET@gw.example",
    "no-scheme-quote-password": "user:it's\"SECRET@gw.example",
    "backslash-query": "ftp://gw.example/?token=Pa\\ss",
    "quote-query": "ftp://gw.example/?token=it's\"SECRET",
    "tab-query": "ftp://gw.example/?token=TAB\tSECRET",
}


@pytest.mark.parametrize("name", sorted(ESCAPED))
def test_repr_escaped_secret_not_in_error_text(name):
    base_url = ESCAPED[name]
    client = SwarmGatewayClient(base_url)
    with pytest.raises(requests.exceptions.InvalidSchema) as caught:
        client.list_stamps()
    text = str(caught.value)
    for secret in ("Pa\\\\ss", "Pa\\ss", "SECRET", "user", "token"):
        assert secret not in text, text
    assert "gw.example" in text, text
    assert "No connection adapters were found" in text, text
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


# (c) A short password must not change how the error is classified.
SHORT_PASSWORDS = ["out", "1", "a"]
TRANSPORT_ERRORS = {
    "aborted": lambda: requests.exceptions.ConnectionError(ABORTED),
    "stalled": lambda: requests.exceptions.ConnectionError(STALLED),
    "refused": lambda: requests.exceptions.ConnectionError(
        REFUSED.format(url="/api/v1/stamps/")
    ),
    "read-timeout": lambda: requests.exceptions.ReadTimeout(STALLED),
}


def _purchase(client):
    return client.purchase_stamp(24, "small")


@pytest.mark.parametrize("error", sorted(TRANSPORT_ERRORS))
@pytest.mark.parametrize("password", SHORT_PASSWORDS)
def test_short_password_keeps_classification(password, error):
    plain = _raised("http://gw.example", _purchase, TRANSPORT_ERRORS[error]())
    secret = _raised(
        f"http://user:{password}@gw.example", _purchase, TRANSPORT_ERRORS[error]()
    )
    assert type(secret) is type(plain)
    assert srv._is_ambiguous_write_error(secret) == srv._is_ambiguous_write_error(
        plain
    ), str(secret)
    assert srv._is_retryable_error(secret) == srv._is_retryable_error(plain)
    assert srv._recovery_hint(secret) == srv._recovery_hint(plain)
    assert "user:" not in str(secret), str(secret)


WRITES = [
    ("purchase_stamp", {"duration_hours": 24, "size": "small"}),
    ("extend_stamp", {"stamp_id": STAMP, "duration_hours": 24}),
]


@pytest.mark.parametrize("error", ["aborted", "stalled"])
@pytest.mark.parametrize("tool, arguments", WRITES, ids=[w[0] for w in WRITES])
@pytest.mark.parametrize("password", SHORT_PASSWORDS)
async def test_short_password_write_outcome_unknown(
    monkeypatch, password, tool, arguments, error
):
    base_url = f"http://user:{password}@gw.example"
    monkeypatch.setattr(srv.settings, "swarm_gateway_url", base_url)
    monkeypatch.setattr(srv.settings, "chain_enabled", False)
    monkeypatch.setattr(srv, "chain_client", None)
    monkeypatch.setattr(srv, "gateway_client", SwarmGatewayClient(base_url))
    with requests_mock.Mocker() as m:
        m.get(requests_mock.ANY, json={"batchID": STAMP, "usable": True})
        m.post(requests_mock.ANY, exc=TRANSPORT_ERRORS[error]())
        m.patch(requests_mock.ANY, exc=TRANSPORT_ERRORS[error]())
        result = await call_tool(tool, arguments)
    text = _text(result)
    assert result.isError
    assert "outcome unknown" in text, text
    assert "retryable: false" in text, text


# Without credentials, query or fragment, the text is exactly as before.
PLAIN_TEXTS = {
    "aborted": ABORTED,
    "stalled": STALLED,
    "refused": REFUSED.format(url="/base/api/v1/stamps/"),
}


@pytest.mark.parametrize("name", sorted(PLAIN_TEXTS))
def test_text_unchanged_without_url_secrets(name):
    error = requests.exceptions.ConnectionError(PLAIN_TEXTS[name])
    raised = _raised("http://gw.example/base", _list, error)
    assert raised is error
    assert str(raised) == PLAIN_TEXTS[name]
    assert raised.args == (PLAIN_TEXTS[name],)


def test_invalid_schema_text_unchanged_without_url_secrets():
    client = SwarmGatewayClient("ftp://gw.example/base")
    with pytest.raises(requests.exceptions.InvalidSchema) as caught:
        client.list_stamps()
    assert str(caught.value) == (
        "No connection adapters were found for "
        "'ftp://gw.example/base/api/v1/stamps/'"
    )


# The HTTP error path: the original requests HTTPError, which names the URL
# with its credentials and query, is not chained to the error raised.
SECRET_BASE = "http://user:SECRETPW@gw.example/base?token=QSECRET"


def _chain_text(error):
    import traceback

    return "".join(traceback.format_exception(type(error), error, error.__traceback__))


@pytest.mark.parametrize("status", [401, 402, 500])
def test_http_error_chain_has_no_secret(status):
    client = SwarmGatewayClient(SECRET_BASE)
    with requests_mock.Mocker() as m:
        m.register_uri(
            requests_mock.ANY, requests_mock.ANY, status_code=status, json={}
        )
        with pytest.raises(requests.exceptions.HTTPError) as caught:
            client.list_stamps()
    text = _chain_text(caught.value)
    for secret in ("SECRETPW", "QSECRET", "user:"):
        assert secret not in text, text
    assert str(status) in str(caught.value)


def test_http_error_chain_kept_without_url_secrets():
    client = SwarmGatewayClient("http://gw.example")
    with requests_mock.Mocker() as m:
        m.register_uri(requests_mock.ANY, requests_mock.ANY, status_code=500, json={})
        with pytest.raises(requests.exceptions.HTTPError) as caught:
            client.list_stamps()
    assert isinstance(caught.value.__cause__, requests.exceptions.HTTPError)


# A TLS failure keeps its diagnosis.
TLS_FAILURE = (
    "HTTPSConnectionPool(host='gw.example', port=443): Max retries exceeded "
    "with url: /api/v1/stamps/ (Caused by SSLError(SSLCertVerificationError(1, "
    "'[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get "
    "local issuer certificate (_ssl.c:1006)')))"
)


def test_tls_failure_keeps_diagnosis():
    error = requests.exceptions.SSLError(TLS_FAILURE)
    raised = _raised("https://user:SECRETPW@gw.example", _list, error)
    text = str(raised)
    assert "SECRETPW" not in text and "user" not in text, text
    assert "[SSL: CERTIFICATE_VERIFY_FAILED]" in text, text
    assert "certificate verify failed" in text, text
    assert "unable to get local issuer certificate" in text, text


# A password with an unencoded "/", "#" or "?" moves the host for a URL
# parser: the target then names no part of the URL.
@pytest.mark.parametrize("separator", ["/", "#", "?"])
def test_password_with_separator_names_no_url_part(separator):
    base_url = f"http://admin:pa{separator}ss@gw.example"
    error = requests.exceptions.ConnectionError(ABORTED)
    text = str(_raised(base_url, _list, error))
    assert "admin" not in text and "pa" not in text.split("(")[-1], text
    assert "ss@" not in text, text
    assert "(<gateway>/api/v1/stamps/)" in text, text
