"""Tell health_check callers when a newer release is on PyPI.

The PyPI answer is untrusted. Only a plain final-release version (digits and
dots, at most 4 parts, at most 32 characters) is compared or printed. Any
failure (offline, timeout, HTTP error, unreadable or oversized answer, a
version that does not parse) gives no notice. The result is kept in memory,
so repeated health_check calls do not ask PyPI each time.

The whole check, DNS resolution, connect and the full body included, is
bounded by DEADLINE: health_check stops waiting for it after that time.

Only final releases are compared. A running pre-release, dev or local build
(for example 0.4.0rc1 or 0.4.0.dev0) never gets a notice: its version does
not parse, and comparing it would need full PEP 440 ordering.
"""

import json
import re
import threading
import time
from typing import Optional, Tuple

import requests

PYPI_URL = "https://pypi.org/pypi/swarm-provenance-mcp/json"
# (connect, read) timeouts in seconds, for each socket operation.
TIMEOUT = (2, 2)
# Wall-clock limit of the whole check in seconds: DNS, connect and the full
# body. health_check stops waiting at this point and counts a failure.
DEADLINE = 3.0
MAX_BODY_BYTES = 2_000_000
MAX_VERSION_LENGTH = 32
# Final releases only: PyPI's info.version is the newest final release, and a
# pre-release or local version is never offered as an update.
VERSION_PATTERN = re.compile(r"\d{1,4}(?:\.\d{1,6}){0,3}", re.ASCII)
SUCCESS_TTL = 24 * 3600
FAILURE_TTL = 3600
UPDATE_COMMAND = "uvx swarm-provenance-mcp@latest"

# (expires at, on time.monotonic(); latest version or None)
_cache: Optional[Tuple[float, Optional[str]]] = None
_lock = threading.Lock()


def parse_version(text) -> Optional[Tuple[int, ...]]:
    """Release parts of a plain final-release version, trailing zeros removed
    (as in PEP 440, 1.0 == 1.0.0). None for anything else, on purpose also
    for pre-releases, dev and local builds: only final releases are compared,
    so a running pre-release never gets a notice."""
    if not isinstance(text, str) or len(text) > MAX_VERSION_LENGTH:
        return None
    if not VERSION_PATTERN.fullmatch(text):
        return None
    parts = [int(p) for p in text.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(latest, running) -> bool:
    """Whether ``latest`` is a newer final release than ``running``. False
    when either does not parse."""
    new, old = parse_version(latest), parse_version(running)
    if new is None or old is None:
        return False
    return new > old


def fetch_latest_version() -> Optional[str]:
    """``info.version`` from PyPI's JSON API, or None for an unusable answer
    or a body that is still arriving at DEADLINE.

    Network errors are raised. The caller treats them as "no notice".
    """
    end = time.monotonic() + DEADLINE
    response = requests.get(
        PYPI_URL,
        timeout=TIMEOUT,
        allow_redirects=False,
        stream=True,
        headers={"Accept": "application/json"},
    )
    try:
        if response.status_code != 200:
            return None
        body = b""
        for chunk in response.iter_content(65536):
            body += chunk
            if len(body) > MAX_BODY_BYTES or time.monotonic() > end:
                return None
    finally:
        response.close()
    try:
        data = json.loads(body)
    except ValueError:  # includes UnicodeDecodeError
        return None
    info = data.get("info") if isinstance(data, dict) else None
    version = info.get("version") if isinstance(info, dict) else None
    return version if isinstance(version, str) else None


def _fetch_within_deadline() -> Optional[str]:
    """fetch_latest_version in a worker thread, waited for at most DEADLINE.

    requests has no limit for DNS resolution or for the whole body, so the
    caller stops waiting instead. A late fetch is a failure; its thread is a
    daemon and its result is dropped.
    """
    result = []

    def run():
        try:
            result.append(fetch_latest_version())
        except Exception:
            result.append(None)

    worker = threading.Thread(target=run, name="update-check", daemon=True)
    worker.start()
    worker.join(DEADLINE)
    return result[0] if result else None


def latest_version() -> Optional[str]:
    """The validated newest release, from the cache when it is fresh."""
    global _cache
    now = time.monotonic()
    with _lock:
        if _cache is not None and now < _cache[0]:
            return _cache[1]
    version = _fetch_within_deadline()
    if parse_version(version) is None:
        version = None
    ttl = SUCCESS_TTL if version is not None else FAILURE_TTL
    with _lock:
        _cache = (now + ttl, version)
    return version


def update_notice(running: str) -> str:
    """The health_check line about a newer release, or "" when there is none
    or the check failed."""
    latest = latest_version()
    if latest is None or not is_newer(latest, running):
        return ""
    return (
        f"\n_update: swarm-provenance-mcp {latest} is available "
        f"(running {running}). Update with: {UPDATE_COMMAND}"
    )
