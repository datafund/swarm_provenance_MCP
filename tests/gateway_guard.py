"""Which gateway URLs count as production, and the opt-in needed to use one.

This module has no side effects. ``tests/conftest.py`` and the live audit in
``user-tests/`` both import it, so one rule decides what counts as production.
"""

import os
from typing import Mapping, Optional
from urllib.parse import urlsplit

from urllib3.util import parse_url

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


def _urllib3_host(url: str) -> Optional[str]:
    """Host as urllib3, which sends the request, reads it."""
    try:
        host = parse_url(url.strip()).host
    except Exception:  # urllib3 raises its own LocationParseError
        return None
    if not host:
        return None
    return host.rstrip(".").lower() or None


def is_production_gateway(url: str) -> bool:
    """Whether ``url`` points at the production gateway.

    A URL with a backslash counts as production: urlsplit and urllib3 read
    its host differently, so the check fails closed.
    """
    if not isinstance(url, str):
        return False
    if "\\" in url:
        return True
    return bool(
        {gateway_host(url), _urllib3_host(url)} & PRODUCTION_GATEWAY_HOSTS
    )


def url_label(url: str) -> str:
    """``url`` as scheme, host and path only: no userinfo, port, ``;params``,
    query or fragment, which can hold credentials."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return "<unparsable URL>"
    if ":" in host:  # IPv6: keep the brackets the URL needs
        host = f"[{host}]"
    path = parts.path.split(";", 1)[0]
    return f"{parts.scheme}://{host}{path}"


def production_allowed(environ: Optional[Mapping[str, str]] = None) -> bool:
    """Whether the production opt-in is set to 1, ignoring surrounding spaces.

    It is read from the environment only, never from the env file.
    """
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
    # A backslash URL counts as production even when its host does not.
    what = "the production gateway"
    if "\\" in url:
        what += " or is not a valid URL"
    return (
        f"{name} names {what}. Tests and test scripts do not "
        f"use it unless you also set {ALLOW_PRODUCTION_ENV}=1 in the environment, "
        "not in the env file. Each run can buy real stamps."
    )
