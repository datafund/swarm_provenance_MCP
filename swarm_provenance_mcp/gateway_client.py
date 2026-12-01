"""Client for communicating with the swarm_connect FastAPI gateway."""

import base64
import binascii
import json
import re
import unicodedata
from typing import Dict, List, Any, Optional
from urllib.parse import urlsplit
import requests
from requests.exceptions import RequestException

from .config import settings
from .redact import rpc_host, url_without_userinfo
from .untrusted import MAX_ERROR_DETAIL_CHARS, flatten, one_line

# Longest gateway string value passed on to the server, in characters.
MAX_GATEWAY_STRING_CHARS = 1000


def _clean_strings(value: Any) -> Any:
    """Flatten and cap every string in a decoded gateway JSON body.

    The server prints many gateway fields into tool results. Cleaning them
    here means no field, including ones added later, can carry a line break
    (and so forge a hint line) or a huge value. Hidden characters are left
    for the printing site (``quote``/``one_line``) to escape, once.
    """
    if isinstance(value, str):
        return flatten(value, MAX_GATEWAY_STRING_CHARS)
    if isinstance(value, dict):
        return {_clean_strings(k): _clean_strings(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_strings(v) for v in value]
    return value


# Unicode categories refused in content_type: control characters (Cc) and
# the line and paragraph separators (Zl, Zp).
_REFUSED_CATEGORIES = frozenset({"Cc", "Zl", "Zp"})


def check_content_type(content_type: Any) -> str:
    """``content_type`` if it is text with no control character, else
    ValueError. It becomes a part header of the upload: a line break would
    add headers or move its own text into the file content. Control
    characters (C0, DEL and C1) and the Unicode line and paragraph
    separators are refused."""
    if not isinstance(content_type, str) or any(
        unicodedata.category(c) in _REFUSED_CATEGORIES for c in content_type
    ):
        raise ValueError(
            "content_type must be a MIME type such as application/json, "
            "without control characters or line breaks"
        )
    return content_type


class GatewayAnswerUnreadable(requests.exceptions.InvalidJSONError):
    """The gateway answered, but the body could not be read or parsed.

    The only exception the client raises for a body that arrived and cannot
    be used, whatever the cause: not JSON, an integer over Python's
    4,300-digit limit, nesting too deep, a corrupt Content-Encoding, or a
    body cut off while it was read. ``response`` is the response when the
    body failed to parse, and None when it failed while it was received
    (requests then gives no status). It is never raised before a request
    is sent, so a write tool treats it as "outcome unknown". The message
    names only the cause, never the body.
    """


_UNREADABLE = "The gateway's answer could not be read"

# Readable causes, by exception class. Any other cause reads "it is in an
# unexpected form" (or, for a plain ValueError, "it holds a number too long
# to convert").
_UNREADABLE_CAUSES = {
    RecursionError: "it is nested too deeply",
    requests.exceptions.JSONDecodeError: "it is not valid JSON",
    requests.exceptions.ContentDecodingError: "its content encoding is corrupt",
    requests.exceptions.ChunkedEncodingError: "the body is incomplete",
}


def _unreadable(error: BaseException, response=None) -> GatewayAnswerUnreadable:
    """A GatewayAnswerUnreadable that names the cause of ``error``."""
    cause = next(
        (text for cls, text in _UNREADABLE_CAUSES.items() if isinstance(error, cls)),
        None,
    )
    if cause is None:
        # A ValueError here is an integer over the 4,300-digit limit.
        cause = (
            "it holds a number too long to convert"
            if type(error) is ValueError
            else "it is in an unexpected form"
        )
    return GatewayAnswerUnreadable(f"{_UNREADABLE}: {cause}", response=response)


def _json(response) -> Any:
    """The response body as JSON, with its strings cleaned.

    Any failure to parse or clean the body raises GatewayAnswerUnreadable.
    Depending on the Python version, nesting that is too deep raises
    RecursionError in json decoding (3.10's scanner) or in the cleaner."""
    try:
        return _clean_strings(response.json())
    except Exception as e:  # noqa: BLE001 - every cause means the same here
        raise _unreadable(e, response) from None


# Longest PAYMENT-REQUIRED header the client decodes, in characters.
MAX_PAYMENT_HEADER_CHARS = 8192
# Longest snippet of a non-JSON 402 body kept in ``payment_info["raw"]``.
MAX_RAW_402_CHARS = 300
# Highest x402Version accepted from the gateway; anything else is ignored.
MAX_X402_VERSION = 99


class PaymentRequiredError(requests.HTTPError):
    """The gateway answered HTTP 402 Payment Required (x402).

    A subclass of ``requests.HTTPError``, so code that handles any gateway
    error keeps working. ``payment_info`` is a normalised dict from
    ``parse_payment_required()``.
    """

    def __init__(self, message: str, payment_info: Dict[str, Any], response=None):
        super().__init__(message, response=response)
        self.payment_info = payment_info


def _payment_header(response) -> Optional[Dict[str, Any]]:
    """The decoded PAYMENT-REQUIRED header (base64 JSON), if any.

    x402 v2 sends the payment request in this header, and v2 clients read it
    before the body; parse_payment_required does the same. Anything that does
    not decode to a JSON object, or a value over MAX_PAYMENT_HEADER_CHARS, is
    ignored, so the body is used.
    """
    value = response.headers.get("PAYMENT-REQUIRED") if response is not None else None
    if not value or len(value) > MAX_PAYMENT_HEADER_CHARS:
        return None
    try:
        decoded = json.loads(base64.b64decode(value.strip(), validate=True))
        if not isinstance(decoded, dict):
            return None
        return _clean_strings(decoded)
    except (binascii.Error, ValueError, RecursionError):
        return None


def _x402_version(value: Any) -> Optional[int]:
    """An x402Version from the gateway if it is a plausible one, else None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= MAX_X402_VERSION else None


def _payment_options(src: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The object entries of one part's ``accepts`` list, normalised.

    An x402 v2 entry has no description of its own: v2 moves it to the
    top-level ``resource`` object, which is copied into entries without one.
    """
    accepts = src.get("accepts")
    if not isinstance(accepts, list):
        return []
    options = [a for a in accepts if isinstance(a, dict)]
    resource = src.get("resource")
    if _x402_version(src.get("x402Version")) == 2 and isinstance(resource, dict):
        description = resource.get("description")
        if isinstance(description, str) and description:
            options = [
                o if o.get("description") else {**o, "description": description}
                for o in options
            ]
    return options


def parse_payment_required(response) -> Dict[str, Any]:
    """Normalise a 402 response into a payment_info dict. Never raises.

    The gateway sends several shapes:

    - the x402 v1 body at the top level (``x402Version``, ``error``,
      ``accepts``, optional ``freeTier``), with ``code``/``message`` and a
      deprecated copy under ``detail``;
    - older gateways: the same body only under ``detail``;
    - gateway-specific bodies without ``accepts``, such as
      ``{"code": "PAYMENT_SETTLEMENT_FAILED", "message": ...}``;
    - an empty or non-JSON body (a proxy page, for example);
    - with x402 v2: a ``PAYMENT-REQUIRED`` header (base64 JSON with
      ``x402Version``, ``error``, ``resource``, ``accepts``), alone or next
      to a v1 body (dual mode), or a v2 copy of it in the body.

    The payment request (``x402Version``, ``accepts``, ``error``) is taken
    from the header first, as x402 v2 clients do, then from the top level,
    then from ``detail``. A header without payment options does not count
    as a payment request: it is only the last fallback, after the body.
    ``code`` and ``freeTier`` are the gateway's own fields, which the header
    does not carry: they come from the body first.

    Returns a dict with ``x402_version`` (the version of the ``accepts``
    shown), ``x402_versions`` (sorted versions of every part that offers
    payment options, e.g. ``[1, 2]`` in dual mode), ``error``, ``code``,
    ``accepts`` (a list of dicts), ``free_tier`` (dict or None) and ``raw``
    (a capped snippet of a non-JSON body, else "").
    """
    info: Dict[str, Any] = {
        "x402_version": None,
        "x402_versions": [],
        "error": "",
        "code": "",
        "accepts": [],
        "free_tier": None,
        "raw": "",
    }
    body: Any = None
    try:
        body = _json(response)
    except (ValueError, requests.exceptions.InvalidJSONError):
        # Empty or not JSON (a proxy page, for example): keep the start.
        info["raw"] = flatten(getattr(response, "text", "") or "", MAX_RAW_402_CHARS)

    body_parts: List[Dict[str, Any]] = []
    if isinstance(body, dict):
        body_parts.append(body)
        if isinstance(body.get("detail"), dict):
            body_parts.append(body["detail"])
    header = _payment_header(response)
    header_parts = [header] if header is not None else []

    # The payment request: header first, but only a header that offers
    # payment options. Any other header stays the last fallback, as before.
    header_offers = header is not None and bool(_payment_options(header))
    if header_offers:
        _merge_payment_request(info, header)
    if isinstance(body, str) and not info["error"]:
        info["error"] = body
    for src in body_parts:
        _merge_payment_request(info, src)
    if header is not None and not header_offers:
        _merge_payment_request(info, header)
    # The gateway's own fields: body first.
    for src in body_parts + header_parts:
        _merge_gateway_fields(info, src)
    info["x402_versions"] = sorted(
        {
            v
            for v in (
                _x402_version(src.get("x402Version"))
                for src in header_parts + body_parts
                if _payment_options(src)
            )
            if v is not None
        }
    )
    return info


def _merge_payment_request(info: Dict[str, Any], src: Dict[str, Any]) -> None:
    """Fill the x402 payment-request fields of ``info`` still empty.

    Parts are merged in order (PAYMENT-REQUIRED header if it offers payment
    options, top level, ``detail``, then any other header), so the first
    part that has a field wins. ``x402_version``
    belongs to the part whose ``accepts`` are kept.
    """
    version = _x402_version(src.get("x402Version"))
    options = _payment_options(src)
    if not info["accepts"] and options:
        info["accepts"] = options
        info["x402_version"] = version
    elif info["x402_version"] is None and not info["accepts"]:
        info["x402_version"] = version
    if not info["error"]:
        texts = [src.get(k) for k in ("error", "message", "detail")]
        info["error"] = next((t for t in texts if isinstance(t, str) and t), "")


def _merge_gateway_fields(info: Dict[str, Any], src: Dict[str, Any]) -> None:
    """Fill ``code`` and ``free_tier`` of ``info`` from one part of a 402."""
    if not info["code"] and isinstance(src.get("code"), str):
        info["code"] = src["code"]
    free = src.get("freeTier")
    if info["free_tier"] is None and isinstance(free, dict):
        info["free_tier"] = free


# Headers this client adds that must not reach another origin on a redirect.
# requests already drops Authorization there, but not custom headers.
ORIGIN_BOUND_HEADERS = ("X-Payment-Mode",)


# Phrases from requests and urllib3 error text that are kept when the text is
# rebuilt without the gateway URL. They include every phrase the server's
# error classifiers read (_is_ambiguous_write_error, _is_retryable_error,
# _is_insufficient_funds_error), so a rebuilt text is classified the same.
_KNOWN_ERROR_PHRASES = (
    "Read timed out",
    "Connection aborted",
    "RemoteDisconnected",
    "Connection refused",
    "Connection reset",
    "Max retries exceeded",
    "Failed to establish a new connection",
    "Failed to resolve",
    "Name or service not known",
    "nodename nor servname provided",
    "Temporary failure in name resolution",
    "timed out",
    "No connection adapters were found",
    "No scheme supplied",
    "No host supplied",
    "Failed to parse",
    "Exceeded 30 redirects",
    "insufficient funds",
    "insufficient balance",
    # TLS failures (from the ssl module, inside urllib3's text).
    "certificate verify failed",
    "unable to get local issuer certificate",
    "self-signed certificate",
    "self signed certificate",
    "certificate has expired",
    "Hostname mismatch",
    "hostname mismatch",
    "wrong version number",
)

# The ssl module's reason in brackets, such as "[SSL: WRONG_VERSION_NUMBER]".
# Only capital letters, digits and underscores, so it cannot carry a URL.
_SSL_REASON = re.compile(r"\[SSL: [A-Z0-9_]{1,64}\]")

# Words _is_retryable_error looks for, without regard to case, in the text of
# a request error that is not a ConnectionError or Timeout.
_RETRYABLE_WORDS = ("timeout", "connection", "connect")


def _url_has_secret(url: str) -> bool:
    """Whether ``url`` can hold credentials, a query or a fragment. Any "@",
    "?" or "#" counts, wherever it is."""
    return any(c in url for c in "@?#")


def _safe_base_url(url: str) -> str:
    """The base URL without credentials, query or fragment, for error text.
    The host alone when it has no scheme; "<gateway>" when neither can be
    read safely."""
    safe = url_without_userinfo(url, "") or rpc_host(url) or ""
    safe = one_line(safe, 200).rstrip("/")
    if not safe or "@" in safe:
        return "<gateway>"
    if "@" in url and _host_of(safe) != _host_after_last_at(url):
        # A "/", "?" or "#" in the password moves the host for a URL parser,
        # so the parsed host would be part of the credentials.
        return "<gateway>"
    return safe


def _host_of(safe: str) -> str:
    """The host of a safe base URL (with or without a scheme), lower case."""
    if "://" not in safe:
        return safe.lower()
    try:
        return (urlsplit(safe).hostname or "").lower()
    except ValueError:
        return ""


def _host_after_last_at(url: str) -> str:
    """The host as written after the last "@" in ``url``, lower case."""
    tail = url.rsplit("@", 1)[1]
    if tail.startswith("["):
        return tail[1 : tail.find("]")].lower() if "]" in tail else ""
    return re.split(r"[:/?#]", tail, maxsplit=1)[0].lower()


def _rebuilt_error_text(error: Exception, text: str, base_url: str, url: str) -> str:
    """Error text built only from safe parts: the exception class, the known
    phrases found in ``text``, and the request URL without credentials,
    query or fragment.

    ``text`` is not searched for the secret: requests can quote the URL as
    written, through repr() or percent-encoded.
    """
    found = [p for p in _KNOWN_ERROR_PHRASES if p in text]
    found += list(dict.fromkeys(_SSL_REASON.findall(text)))
    phrases = [p for p in found if not any(p != q and p in q for q in found)]
    rebuilt_lower = " ".join(phrases).lower()
    for word in _RETRYABLE_WORDS:
        if word in text.lower() and word not in rebuilt_lower:
            phrases.append(word)
            rebuilt_lower += " " + word
    description = "; ".join(phrases) or "request failed"
    path = ""
    if isinstance(url, str) and url.startswith(base_url):
        path = url[len(base_url) :]
    target = _safe_base_url(base_url) + one_line(path, 200)
    return f"{type(error).__name__}: {description} ({target})"


class _GatewaySession(requests.Session):
    """Session that drops ORIGIN_BOUND_HEADERS on a cross-origin redirect.

    Uses requests' own test for dropping Authorization
    (``should_strip_auth``): another host, port or scheme counts as another
    origin, except an http to https upgrade on the same host.

    When ``base_url`` has credentials, a query or a fragment, the text of a
    request error is rebuilt from safe parts (``_rebuilt_error_text``):
    requests quotes the URL in its error text, as written, through repr() or
    percent-encoded. Otherwise the text is left as it is.
    """

    def __init__(self, base_url: str = ""):
        super().__init__()
        self.base_url = base_url

    def request(self, method, url, *args, **kwargs):
        try:
            return super().request(method, url, *args, **kwargs)
        except RequestException as e:
            # GatewayAnswerUnreadable carries only this module's own text.
            if _url_has_secret(self.base_url) and not isinstance(
                e, GatewayAnswerUnreadable
            ):
                # Same exception, same type: only its text changes. The
                # chained cause can quote the URL as well, so drop it.
                e.args = (_rebuilt_error_text(e, str(e), self.base_url, url),)
                e.__cause__ = None
                e.__suppress_context__ = True
            raise

    def send(self, request, **kwargs):
        """Send, and turn a failure to receive the body into
        GatewayAnswerUnreadable. requests reads the body inside send, so
        these errors carry no response; the request was already sent."""
        try:
            return super().send(request, **kwargs)
        except (
            requests.exceptions.ContentDecodingError,
            requests.exceptions.ChunkedEncodingError,
        ) as e:
            raise _unreadable(e) from None

    def rebuild_auth(self, prepared_request, response):
        super().rebuild_auth(prepared_request, response)
        if self.should_strip_auth(response.request.url, prepared_request.url):
            for name in ORIGIN_BOUND_HEADERS:
                prepared_request.headers.pop(name, None)


# A gateway error code, such as NOTARY_NOT_ENABLED.
_ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


def _error_code(body: Any) -> Optional[str]:
    """The error code of a gateway error body, or None.

    The gateway puts it at the top level and, in older versions, only in
    ``detail``. A value that is not an upper-case code is ignored.
    """
    if not isinstance(body, dict):
        return None
    detail = body.get("detail")
    candidates = [body.get("code")]
    if isinstance(detail, dict):
        candidates.append(detail.get("code"))
    for value in candidates:
        if isinstance(value, str) and _ERROR_CODE.fullmatch(value):
            return value
    return None


class SwarmGatewayClient:
    """Client for interacting with the Swarm gateway API."""

    def __init__(self, base_url: Optional[str] = None):
        """Initialize the gateway client.

        Args:
            base_url: Override the default gateway URL from settings
        """
        self.base_url = (base_url or settings.swarm_gateway_url).rstrip("/")
        self.session = _GatewaySession(self.base_url)
        self.session.headers.update(
            {
                "Content-Type": "application/json",
                "User-Agent": f"{settings.mcp_server_name}/{settings.mcp_server_version}",
            }
        )

        # Add payment mode header for x402 gateway access
        if settings.payment_mode:
            self.session.headers["X-Payment-Mode"] = settings.payment_mode

    def _raise_with_detail(self, response):
        """Raise HTTPError enriched with gateway error details."""
        if response.ok:
            return
        detail = ""
        code = None
        try:
            body = response.json()
            code = _error_code(body)
            d = body.get("detail", body)
            if isinstance(d, dict):
                detail = d.get("message", "") or d.get("error", "") or str(d)
            elif isinstance(d, list):
                detail = "; ".join(
                    item.get("msg", str(item)) if isinstance(item, dict) else str(item)
                    for item in d
                )
            elif isinstance(d, str):
                detail = d
        except Exception:
            detail = response.text or ""
        # The detail can echo request content or come from a misbehaving
        # proxy: keep it to one short line so it cannot flood the result or
        # pass for a hint line.
        detail = one_line(detail, MAX_ERROR_DETAIL_CHARS)
        try:
            response.raise_for_status()
        except requests.HTTPError as e:
            # requests ends the text with the full URL, including
            # user:password. Name the URL without credentials or query.
            text = str(e).rsplit(" for url: ", 1)[0]
            text += f" for url: {url_without_userinfo(response.url)}"
            # The original names the URL with its credentials and query: do
            # not chain it when the base URL can hold them.
            cause = None if _url_has_secret(self.base_url) else e
            # The reason phrase comes from the status line: cap it as well.
            message = one_line(text, 2 * MAX_ERROR_DETAIL_CHARS)
            if response.status_code == 402:
                info = parse_payment_required(response)
                if info["error"]:
                    message += f" — {one_line(info['error'], MAX_ERROR_DETAIL_CHARS)}"
                raise PaymentRequiredError(message, info, response=response) from cause
            if detail:
                message += f" — {detail}"
            error = requests.HTTPError(message, response=response)
            # The gateway's error code, for branching only; never printed.
            error.gateway_code = code
            raise error from cause

    def purchase_stamp(
        self,
        duration_hours: int,
        size: str = "small",
        depth: Optional[int] = None,
        label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Purchase a new postage stamp.

        Args:
            duration_hours: Duration in hours (minimum 24)
            size: Size preset ("small", "medium", "large")
            depth: Optional explicit depth override (sent instead of size)
            label: Optional label for the stamp

        Returns:
            Response containing batchID and message

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/api/v1/stamps/"
        if depth is not None:
            payload: Dict[str, Any] = {"duration_hours": duration_hours, "depth": depth}
        else:
            payload = {"duration_hours": duration_hours, "size": size}
        if label:
            payload["label"] = label

        # A purchase waits for an on-chain batch; giving up early turns a
        # success into an apparent failure that invites a second purchase.
        response = self.session.post(url, json=payload, timeout=120)
        self._raise_with_detail(response)
        return _json(response)

    def get_stamp_details(self, stamp_id: str) -> Dict[str, Any]:
        """Get details for a specific stamp.

        Args:
            stamp_id: The batch ID of the stamp

        Returns:
            Stamp details including expiration and usage info

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/api/v1/stamps/{stamp_id}"
        response = self.session.get(url, timeout=30)
        self._raise_with_detail(response)
        return _json(response)

    def list_stamps(self) -> Dict[str, Any]:
        """List local stamps available on the gateway.

        Returns:
            Response containing list of stamps and total count

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/api/v1/stamps/"
        response = self.session.get(url, timeout=30)
        self._raise_with_detail(response)
        return _json(response)

    def extend_stamp(self, stamp_id: str, duration_hours: int) -> Dict[str, Any]:
        """Extend an existing stamp's TTL.

        Args:
            stamp_id: The batch ID of the stamp to extend
            duration_hours: Additional duration in hours (minimum 24)

        Returns:
            Response containing batchID and message

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/api/v1/stamps/{stamp_id}/extend"
        payload = {"duration_hours": duration_hours}

        # Like a purchase, a top-up waits on chain; a short timeout turns a
        # success into an "outcome unknown" the agent has to resolve.
        response = self.session.patch(url, json=payload, timeout=120)
        self._raise_with_detail(response)
        return _json(response)

    def upload_data(
        self,
        data: str,
        stamp_id: str,
        content_type: str = "application/json",
        sign: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Upload data to Swarm network.

        Args:
            data: Data content as string (max 4096 bytes)
            stamp_id: Postage stamp ID to use for upload
            content_type: MIME type of the content (default: application/json)
            sign: Signing method for provenance. Use 'notary' to have the gateway
                  cryptographically sign the data at upload time.

        Returns:
            Upload response with reference hash

        Raises:
            RequestException: If the request fails
            ValueError: If data exceeds size limit
        """
        # Check size limit (4KB = 4096 bytes)
        data_bytes = data.encode("utf-8")
        if len(data_bytes) > 4096:
            raise ValueError(
                f"Data size {len(data_bytes)} bytes exceeds 4KB limit (4096 bytes). Larger uploads are not currently supported."
            )
        check_content_type(content_type)

        url = f"{self.base_url}/api/v1/data/"

        # Prepare multipart form data
        files = {"file": ("data", data_bytes, content_type)}

        params = {"stamp_id": stamp_id, "content_type": content_type}
        if sign:
            params["sign"] = sign

        # For file uploads, temporarily remove Content-Type from session to let requests set multipart/form-data
        original_content_type = self.session.headers.pop("Content-Type", None)
        try:
            response = self.session.post(url, files=files, params=params, timeout=30)
        finally:
            # Restore the Content-Type header
            if original_content_type:
                self.session.headers["Content-Type"] = original_content_type
        self._raise_with_detail(response)
        return _json(response)

    def download_data(self, reference: str) -> bytes:
        """Download data from Swarm network.

        Args:
            reference: Swarm reference hash of the data

        Returns:
            Raw data bytes

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/api/v1/data/{reference}"
        response = self.session.get(url, timeout=30)
        self._raise_with_detail(response)
        return response.content

    def health_check(self) -> Dict[str, Any]:
        """Check gateway and Swarm connectivity.

        Returns:
            Health status information

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/"
        response = self.session.get(url, timeout=10)
        self._raise_with_detail(response)

        # Create meaningful health status
        health_data = _json(response) if response.content else {}
        return {
            "status": "healthy",
            # Printed by health_check: no user:password from the URL.
            "gateway_url": url_without_userinfo(self.base_url),
            "response_time_ms": response.elapsed.total_seconds() * 1000,
            "gateway_response": health_data,
        }

    def check_stamp_health(self, stamp_id: str) -> Dict[str, Any]:
        """Check health of a specific stamp for upload readiness.

        Args:
            stamp_id: The batch ID of the stamp to check

        Returns:
            Health check with can_upload, errors, warnings, and status

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/api/v1/stamps/{stamp_id}/check"
        response = self.session.get(url, timeout=30)
        self._raise_with_detail(response)
        return _json(response)

    def get_wallet_info(self) -> Dict[str, Any]:
        """Get wallet address and BZZ balance.

        Returns:
            Response containing walletAddress and bzzBalance

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/api/v1/wallet"
        response = self.session.get(url, timeout=30)
        self._raise_with_detail(response)
        return _json(response)

    def get_notary_info(self) -> Dict[str, Any]:
        """Get notary service status and configuration.

        Returns:
            Response containing enabled, available, address, and message

        Raises:
            RequestException: If the request fails
        """
        url = f"{self.base_url}/api/v1/notary/info"
        response = self.session.get(url, timeout=30)
        self._raise_with_detail(response)
        return _json(response)

    def close(self):
        """Close the HTTP session."""
        self.session.close()
