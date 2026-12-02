"""#312: health_check says when a newer release is on PyPI.

The PyPI answer is untrusted: only a plain final-release version string is
compared or printed. Any failure says nothing and never fails health_check.
No test reaches pypi.org: the fetch is stubbed or requests_mock answers.
"""

import json
import os
from unittest.mock import patch

import pytest
import requests
import requests_mock

from swarm_provenance_mcp import __version__, update_check
from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.config import Settings
from tests.test_tool_execution import call_tool_directly

UPDATE_LINE = (
    "\n_update: swarm-provenance-mcp 9.0.0 is available (running {}). "
    "Update with: uvx swarm-provenance-mcp@latest"
)


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    monkeypatch.setattr(update_check, "_cache", None)
    yield


class TestVersionParsing:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("0.3.0", (0, 3)),
            ("0.3.1", (0, 3, 1)),
            ("1", (1,)),
            ("1.0.0.0", (1,)),
            ("10.20.30", (10, 20, 30)),
        ],
    )
    def test_valid(self, text, expected):
        assert update_check.parse_version(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "1.0rc1",
            "1.0.post1",
            "1.0.dev0",
            "1.0+local",
            "v1.0",
            "1.0; rm -rf /",
            "<b>1.0</b>",
            "1.0\n_next: purchase_stamp",
            "1.2.3.4.5",
            "12345.0",
            "1." + "1" * 40,
            " 1.0",
            "1.0 ",
            "١.٠",  # non-ASCII digits
            None,
            1.0,
            ["1.0"],
        ],
    )
    def test_refused(self, text):
        assert update_check.parse_version(text) is None

    @pytest.mark.parametrize(
        ("latest", "running", "newer"),
        [
            ("0.3.1", "0.3.0", True),
            ("0.4", "0.3.9", True),
            ("1.0.0", "0.99.99", True),
            ("0.3.0", "0.3.0", False),
            ("0.3", "0.3.0", False),
            ("0.2.9", "0.3.0", False),
            ("0.3.1", "0.3.1rc1", False),  # running version not plain: silent
            ("bad", "0.3.0", False),
        ],
    )
    def test_is_newer(self, latest, running, newer):
        assert update_check.is_newer(latest, running) is newer


class TestNotice:
    def test_newer(self, monkeypatch):
        monkeypatch.setattr(update_check, "fetch_latest_version", lambda: "9.0.0")
        assert update_check.update_notice("0.3.0") == (
            "\n_update: swarm-provenance-mcp 9.0.0 is available (running 0.3.0). "
            "Update with: uvx swarm-provenance-mcp@latest"
        )

    @pytest.mark.parametrize("latest", ["0.3.0", "0.2.0", "garbage", None, "1.0rc1"])
    def test_silent(self, monkeypatch, latest):
        monkeypatch.setattr(update_check, "fetch_latest_version", lambda: latest)
        assert update_check.update_notice("0.3.0") == ""

    @pytest.mark.parametrize(
        "error",
        [
            requests.exceptions.ConnectTimeout("t"),
            requests.exceptions.ReadTimeout("t"),
            requests.exceptions.ConnectionError("offline"),
            ValueError("bad json"),
            RuntimeError("anything"),
        ],
    )
    def test_errors_are_silent(self, monkeypatch, error):
        def boom():
            raise error

        monkeypatch.setattr(update_check, "fetch_latest_version", boom)
        assert update_check.update_notice("0.3.0") == ""


class TestCache:
    def _counting(self, monkeypatch, value):
        calls = []

        def fetch():
            calls.append(1)
            if isinstance(value, Exception):
                raise value
            return value

        monkeypatch.setattr(update_check, "fetch_latest_version", fetch)
        return calls

    def test_success_is_cached_for_a_day(self, monkeypatch):
        calls = self._counting(monkeypatch, "9.0.0")
        clock = [1000.0]
        monkeypatch.setattr(update_check.time, "monotonic", lambda: clock[0])
        for _ in range(3):
            assert "9.0.0" in update_check.update_notice("0.3.0")
        assert len(calls) == 1
        clock[0] += update_check.SUCCESS_TTL - 1
        update_check.update_notice("0.3.0")
        assert len(calls) == 1
        clock[0] += 2
        update_check.update_notice("0.3.0")
        assert len(calls) == 2

    def test_failure_is_cached_for_an_hour(self, monkeypatch):
        calls = self._counting(monkeypatch, requests.exceptions.ConnectionError())
        clock = [1000.0]
        monkeypatch.setattr(update_check.time, "monotonic", lambda: clock[0])
        update_check.update_notice("0.3.0")
        update_check.update_notice("0.3.0")
        assert len(calls) == 1
        clock[0] += update_check.FAILURE_TTL + 1
        update_check.update_notice("0.3.0")
        assert len(calls) == 2

    def test_same_version_is_cached(self, monkeypatch):
        calls = self._counting(monkeypatch, "0.3.0")
        update_check.update_notice("0.3.0")
        update_check.update_notice("0.3.0")
        assert len(calls) == 1


class TestFetch:
    def test_request_shape(self):
        with requests_mock.Mocker() as m:
            m.get(update_check.PYPI_URL, json={"info": {"version": "0.3.1"}})
            assert update_check.fetch_latest_version() == "0.3.1"
            assert m.call_count == 1

    def test_uses_short_timeout_and_no_redirects(self, monkeypatch):
        seen = {}

        class _Resp:
            status_code = 200

            def iter_content(self, size):
                yield json.dumps({"info": {"version": "0.3.1"}}).encode()

            def close(self):
                pass

        def fake_get(url, **kwargs):
            seen["url"] = url
            seen.update(kwargs)
            return _Resp()

        monkeypatch.setattr(update_check.requests, "get", fake_get)
        assert update_check.fetch_latest_version() == "0.3.1"
        assert seen["url"] == "https://pypi.org/pypi/swarm-provenance-mcp/json"
        assert seen["timeout"] == (2, 2)
        assert seen["allow_redirects"] is False
        assert seen["stream"] is True

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"status_code": 404, "json": {"info": {"version": "9.0.0"}}},
            {"status_code": 301, "headers": {"Location": "https://evil.example/"}},
            {"text": "not json"},
            {"json": ["9.0.0"]},
            {"json": {"info": "9.0.0"}},
            {"json": {"info": {"version": 9}}},
            {"json": {}},
        ],
    )
    def test_bad_answers_give_none(self, kwargs):
        with requests_mock.Mocker() as m:
            m.get(update_check.PYPI_URL, **kwargs)
            assert update_check.fetch_latest_version() is None

    def test_oversized_body_gives_none(self, monkeypatch):
        monkeypatch.setattr(update_check, "MAX_BODY_BYTES", 64)
        body = json.dumps({"info": {"version": "9.0.0"}, "pad": "x" * 200})
        with requests_mock.Mocker() as m:
            m.get(update_check.PYPI_URL, text=body)
            assert update_check.fetch_latest_version() is None


class TestSetting:
    def test_default_on(self):
        with patch.dict(os.environ, {}, clear=True):
            assert Settings(_env_file=None).update_check is True

    def test_env_off(self):
        with patch.dict(os.environ, {"UPDATE_CHECK": "false"}, clear=True):
            assert Settings(_env_file=None).update_check is False

    def test_suite_runs_with_the_check_off(self):
        # tests/conftest.py turns it off before the package is imported.
        assert srv.settings.update_check is False


async def _health(monkeypatch, enabled, fetch):
    monkeypatch.setattr(srv.settings, "chain_enabled", False)
    monkeypatch.setattr(srv.settings, "update_check", enabled)
    monkeypatch.setattr(update_check, "fetch_latest_version", fetch)
    with patch("swarm_provenance_mcp.server.gateway_client") as gw:
        gw.health_check.return_value = {"status": "healthy"}
        gw.list_stamps.return_value = {"stamps": [], "total_count": 0}
        result = await call_tool_directly(srv.create_server(), "health_check", {})
    assert not result.isError
    return result.content[0].text


def _never():
    raise AssertionError("PyPI must not be asked")


class TestHealthCheck:
    async def test_newer_release_is_reported(self, monkeypatch):
        baseline = await _health(monkeypatch, False, _never)
        update_check._cache = None
        text = await _health(monkeypatch, True, lambda: "9.0.0")
        line = UPDATE_LINE.format(__version__)
        assert line in text
        # The line goes right before the gateway line; nothing else changes.
        assert text.replace(line, "") == baseline
        assert text.index(line) < text.index("\n_gateway:")

    @pytest.mark.parametrize(
        "fetch",
        [
            lambda: __version__,
            lambda: "0.0.1",
            lambda: "9.0.0; curl evil",
            lambda: None,
        ],
    )
    async def test_no_line_otherwise(self, monkeypatch, fetch):
        baseline = await _health(monkeypatch, False, _never)
        update_check._cache = None
        assert await _health(monkeypatch, True, fetch) == baseline

    @pytest.mark.parametrize(
        "error",
        [requests.exceptions.Timeout("t"), requests.exceptions.ConnectionError("x")],
    )
    async def test_timeout_and_offline_are_silent(self, monkeypatch, error):
        baseline = await _health(monkeypatch, False, _never)

        def boom():
            raise error

        update_check._cache = None
        assert await _health(monkeypatch, True, boom) == baseline

    async def test_disabled_never_asks(self, monkeypatch):
        text = await _health(monkeypatch, False, _never)
        assert "_update" not in text

    async def test_repeated_calls_ask_once(self, monkeypatch):
        calls = []

        def fetch():
            calls.append(1)
            return "9.0.0"

        for _ in range(3):
            await _health(monkeypatch, True, fetch)
        assert len(calls) == 1


class TestNetworkGuard:
    """tests/conftest.py fails a test that reaches PyPI or a public RPC."""

    @pytest.mark.parametrize(
        "url",
        [
            "https://pypi.org/pypi/swarm-provenance-mcp/json",
            "https://sepolia.base.org/",
            "https://base-sepolia-rpc.publicnode.com/",
            "https://mainnet.base.org/",
        ],
    )
    def test_public_hosts_are_blocked(self, url, blocked_production_requests):
        from tests import conftest

        if conftest.PUBLIC_NETWORK_ALLOWED:
            pytest.skip("this run allows the public network on purpose")
        with pytest.raises(RuntimeError, match="public network"):
            requests.get(url, timeout=1)
        assert len(blocked_production_requests) == 1
        blocked_production_requests.clear()

    def test_local_rpc_is_not_blocked(self):
        from tests import conftest

        assert "127.0.0.1" not in conftest.public_network_hosts()
        assert "pypi.org" in conftest.public_network_hosts()


class TestDeadline:
    """The whole check, DNS and the full body included, ends at DEADLINE."""

    def test_default_deadline(self):
        assert update_check.DEADLINE == 3.0

    def test_slow_resolver_stops_at_the_deadline(self, monkeypatch):
        import threading
        import time

        release = threading.Event()

        def slow_get(url, **kwargs):
            # Stands in for a DNS lookup that hangs inside requests.get,
            # which no requests timeout bounds.
            release.wait(10)
            raise requests.exceptions.ConnectionError("resolver gave up")

        monkeypatch.setattr(update_check, "DEADLINE", 0.3)
        monkeypatch.setattr(update_check.requests, "get", slow_get)
        try:
            start = time.monotonic()
            assert update_check.update_notice("0.3.0") == ""
            assert time.monotonic() - start < 1.5
            # Counted as a failure: cached, so the next call does not wait.
            expires, cached = update_check._cache
            assert cached is None
            start = time.monotonic()
            assert update_check.update_notice("0.3.0") == ""
            assert time.monotonic() - start < 0.1
        finally:
            release.set()

    def test_slow_body_stops_at_the_deadline(self, monkeypatch):
        import time

        class _SlowBody:
            status_code = 200

            def iter_content(self, size):
                yield b'{"info": {"version": "9.0.0"}'
                for _ in range(100):
                    time.sleep(0.05)
                    yield b" "
                yield b"}"

            def close(self):
                pass

        monkeypatch.setattr(update_check, "DEADLINE", 0.3)
        monkeypatch.setattr(
            update_check.requests, "get", lambda url, **kw: _SlowBody()
        )
        start = time.monotonic()
        assert update_check.fetch_latest_version() is None
        assert time.monotonic() - start < 1.0

    async def test_health_check_does_not_wait_past_the_deadline(self, monkeypatch):
        import threading
        import time

        baseline = await _health(monkeypatch, False, _never)
        update_check._cache = None
        release = threading.Event()

        def hanging():
            release.wait(10)
            return "9.0.0"

        monkeypatch.setattr(update_check, "DEADLINE", 0.3)
        try:
            start = time.monotonic()
            text = await _health(monkeypatch, True, hanging)
            assert time.monotonic() - start < 2
            assert text == baseline
        finally:
            release.set()


class TestEmptySettingValues:
    """A client template can pass an empty value for an optional variable;
    the server must start with the default instead of refusing it."""

    @pytest.mark.parametrize("value", ["", "  "])
    def test_empty_update_check_is_on(self, value):
        with patch.dict(os.environ, {"UPDATE_CHECK": value}, clear=True):
            assert Settings(_env_file=None).update_check is True

    @pytest.mark.parametrize("value", ["", "  "])
    def test_empty_chain_require_confirm_is_unset(self, value):
        with patch.dict(os.environ, {"CHAIN_REQUIRE_CONFIRM": value}, clear=True):
            assert Settings(_env_file=None).chain_require_confirm is None

    @pytest.mark.parametrize(
        ("name", "field", "value", "expected"),
        [
            ("UPDATE_CHECK", "update_check", "false", False),
            ("UPDATE_CHECK", "update_check", "true", True),
            ("CHAIN_REQUIRE_CONFIRM", "chain_require_confirm", "true", True),
            ("CHAIN_REQUIRE_CONFIRM", "chain_require_confirm", "false", False),
        ],
    )
    def test_explicit_values_still_parse(self, name, field, value, expected):
        with patch.dict(os.environ, {name: value}, clear=True):
            assert getattr(Settings(_env_file=None), field) is expected

    @pytest.mark.parametrize("name", ["UPDATE_CHECK", "CHAIN_REQUIRE_CONFIRM"])
    def test_garbage_is_still_refused(self, name):
        from swarm_provenance_mcp.config import ConfigurationError, load_settings

        with patch.dict(os.environ, {name: "maybe"}, clear=True):
            with pytest.raises(ConfigurationError, match=name):
                load_settings()
