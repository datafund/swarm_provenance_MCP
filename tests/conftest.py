"""Shared test setup.

By default the test run never reaches the production gateway: several tests
create stamps or upload data through the default ``SWARM_GATEWAY_URL``.

* ``SWARM_GATEWAY_URL`` is forced to ``SWARM_TEST_GATEWAY_URL`` if set, else
  to a closed local port. This runs before the package is imported, so the
  module-level settings and gateway client pick it up.
* Tests marked ``integration`` are skipped unless ``--run-integration`` is
  given (point them at a local gateway with ``SWARM_TEST_GATEWAY_URL``).
* Tests marked ``performance`` assert on wall-clock time, which depends on
  machine load. They are skipped unless ``--run-performance`` is given.
* Any HTTP request to the production gateway host fails the test that made
  it, even if the test swallows the exception, unless
  ``SWARM_TEST_ALLOW_PRODUCTION=1`` is set (see the next point).
* The run fails closed: if ``SWARM_TEST_GATEWAY_URL`` names the production
  gateway, pytest stops with a usage error unless
  ``SWARM_TEST_ALLOW_PRODUCTION=1`` is also set in the environment (not in
  the env file). Only both together let requests reach production.
  ``tests/gateway_guard.py`` decides which URLs count as production.
"""

import os

import pytest
import requests.adapters

from tests.gateway_guard import (
    is_production_gateway,
    production_refusal,
    url_label,
)

LOCAL_TEST_GATEWAY_URL = "http://127.0.0.1:9"

TEST_GATEWAY_URL = os.environ.get("SWARM_TEST_GATEWAY_URL") or LOCAL_TEST_GATEWAY_URL
# Set when SWARM_TEST_GATEWAY_URL names production without the opt-in.
# pytest_configure turns it into a usage error before any test runs.
_PRODUCTION_REFUSAL = production_refusal("SWARM_TEST_GATEWAY_URL", TEST_GATEWAY_URL)
if _PRODUCTION_REFUSAL:
    TEST_GATEWAY_URL = LOCAL_TEST_GATEWAY_URL
os.environ["SWARM_GATEWAY_URL"] = TEST_GATEWAY_URL

PRODUCTION_REQUESTS_ALLOWED = is_production_gateway(TEST_GATEWAY_URL)


class ProductionGatewayBlocked(RuntimeError):
    """A test tried to send a request to the production gateway."""


_blocked_requests = []
_original_send = requests.adapters.HTTPAdapter.send


def _guarded_send(self, request, *args, **kwargs):
    if is_production_gateway(request.url) and not PRODUCTION_REQUESTS_ALLOWED:
        # The prepared URL keeps userinfo and the query; report neither.
        attempt = f"{request.method} {url_label(request.url)}"
        _blocked_requests.append(attempt)
        raise ProductionGatewayBlocked(
            f"test tried to reach the production gateway: {attempt}"
        )
    return _original_send(self, request, *args, **kwargs)


_guarded_send.blocks_production_gateway = True
requests.adapters.HTTPAdapter.send = _guarded_send


def pytest_addoption(parser):
    parser.addoption(
        "--run-integration",
        action="store_true",
        default=False,
        help="run tests marked 'integration' against SWARM_TEST_GATEWAY_URL",
    )
    parser.addoption(
        "--run-performance",
        action="store_true",
        default=False,
        help="run tests marked 'performance' (wall-clock timing checks)",
    )


def skip_if_production_run():
    """Skip a test that checks the guard when this run may reach production.

    In such a run the guard is off on purpose, so a test that sends a request
    to production to see it blocked would really send it.
    """
    if PRODUCTION_REQUESTS_ALLOWED:
        pytest.skip("this run targets the production gateway on purpose")


def pytest_configure(config):
    if _PRODUCTION_REFUSAL:
        raise pytest.UsageError(_PRODUCTION_REFUSAL)


_OPT_IN_MARKERS = {
    "integration": "--run-integration",
    "performance": "--run-performance",
}


def pytest_collection_modifyitems(config, items):
    for marker, option in _OPT_IN_MARKERS.items():
        if config.getoption(option):
            continue
        skip = pytest.mark.skip(reason=f"{marker} test: pass {option}")
        for item in items:
            if marker in item.keywords:
                item.add_marker(skip)


@pytest.fixture(autouse=True)
def _no_production_gateway_requests():
    """Fail any test that tried to reach the production gateway."""
    _blocked_requests.clear()
    yield
    attempted = list(_blocked_requests)
    _blocked_requests.clear()
    if attempted:
        pytest.fail(
            "test sent requests to the production gateway: " + "; ".join(attempted)
        )


@pytest.fixture
def blocked_production_requests():
    """The guard's record of blocked requests, for tests of the guard itself."""
    return _blocked_requests


@pytest.fixture(autouse=True)
def _fresh_read_only_chain_client():
    """The server caches its read-only ChainClient; tests must not share it."""
    import swarm_provenance_mcp.server as server

    server._read_only_client = None
    yield
    server._read_only_client = None


@pytest.fixture(autouse=True)
def _confirmed_chain_writes(monkeypatch):
    """Handler tests use MagicMock chain clients and exercise what happens
    after a write is confirmed. The confirmation step itself (and its
    mainnet-only default) is tested in test_spend_limits.py, which resets
    this setting."""
    from swarm_provenance_mcp.config import settings

    monkeypatch.setattr(settings, "chain_require_confirm", False)
