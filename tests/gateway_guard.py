"""Which gateway URLs count as production, and the opt-in needed to use one.

This module has no side effects. ``tests/conftest.py`` and the live audit in
``user-tests/`` both import it, so one rule decides what counts as production.
"""

import os
from typing import Mapping, Optional
from urllib.parse import urlsplit

PRODUCTION_GATEWAY_HOSTS = frozenset({"provenance-gateway.datafund.io"})
ALLOW_PRODUCTION_ENV = "SWARM_TEST_ALLOW_PRODUCTION"


def gateway_host(url: str) -> Optional[str]:
    """Lower-case host of ``url`` without a trailing dot, or None."""
    try:
        host = urlsplit(url.strip()).hostname
    except (AttributeError, ValueError):
        return None
    if not host:
        return None
    return host.rstrip(".") or None


def is_production_gateway(url: str) -> bool:
    """Whether ``url`` points at the production gateway."""
    return gateway_host(url) in PRODUCTION_GATEWAY_HOSTS


def production_allowed(environ: Optional[Mapping[str, str]] = None) -> bool:
    """Whether the production opt-in is set to exactly 1."""
    environ = os.environ if environ is None else environ
    return (environ.get(ALLOW_PRODUCTION_ENV) or "").strip() == "1"


def production_refusal(
    name: str, url: str, environ: Optional[Mapping[str, str]] = None
) -> Optional[str]:
    """Why ``url`` (read from setting ``name``) may not be used, or None.

    The message does not repeat the URL, which can hold credentials.
    """
    if not is_production_gateway(url) or production_allowed(environ):
        return None
    return (
        f"{name} names the production gateway. Tests and test scripts do not "
        f"use it unless you also set {ALLOW_PRODUCTION_ENV}=1. Each run can buy "
        "real stamps."
    )
