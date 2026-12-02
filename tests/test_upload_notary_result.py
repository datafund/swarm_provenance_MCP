"""What upload_data says about the notary signature.

The gateway's upload answer has four fields: reference, message, expires_at
and timing. It has no signature fields. After an upload with sign=notary the
tool therefore says that a notary signature was requested and that it did not
confirm it, and it shows no signature details.
"""

from unittest.mock import patch

import pytest

from swarm_provenance_mcp.server import handle_upload_data

STAMP_ID = "a" * 64
REFERENCE = "b" * 64
SIGNED_INPUT = '{"data": {"k": 1}, "signatures": []}'


def _gateway_answer(**extra):
    """The gateway's upload answer, with every field it has."""
    return {
        "reference": REFERENCE,
        "message": "Data uploaded successfully",
        "expires_at": "2026-12-25T10:00:00Z",
        "timing": None,
        **extra,
    }


async def _upload(answer, **arguments):
    """Run upload_data; return the result text and the gateway calls made."""
    with patch("swarm_provenance_mcp.server.gateway_client") as gw:
        gw.get_stamp_details.return_value = {"usable": True}
        gw.upload_data.return_value = answer
        result = await handle_upload_data(
            {"data": SIGNED_INPUT, "stamp_id": STAMP_ID, **arguments}
        )
    assert not result.isError
    return result.content[0].text, [call[0] for call in gw.method_calls]


async def test_signed_upload_says_requested_and_not_confirmed():
    text, _ = await _upload(_gateway_answer(), sign="notary")

    assert "Signing: notary (requested)" in text
    assert "🔐 Notary Signature:" in text
    assert "Not confirmed by this tool" in text
    assert "Signer" not in text
    assert f"Swarm Reference: `{REFERENCE}`" in text
    assert "_next: download_data" in text


async def test_signed_upload_makes_no_extra_gateway_call():
    _, calls = await _upload(_gateway_answer(), sign="notary")

    assert calls == ["get_stamp_details", "upload_data"]


async def test_signature_fields_the_gateway_does_not_send_are_not_shown():
    """An answer that carries such a field anyway adds nothing to the result."""
    answer = _gateway_answer(
        notary={"signer": "0xabc"}, signature={"signerAddress": "0xdef"}
    )
    text, _ = await _upload(answer, sign="notary")
    plain, _ = await _upload(_gateway_answer(), sign="notary")

    assert "0xabc" not in text
    assert "0xdef" not in text
    assert text == plain


async def test_unsigned_upload_says_nothing_about_a_signature():
    text, _ = await _upload(_gateway_answer(notary={"signer": "0xabc"}))

    assert "Notary Signature" not in text
    assert "Signing:" not in text
    assert "0xabc" not in text


async def test_signed_upload_says_requested_once():
    """The Signing line says "requested"; the signature block does not repeat it."""
    text, _ = await _upload(_gateway_answer(), sign="notary")

    assert text.count("requested") == 1
    assert "Requested:" not in text


async def test_signed_upload_says_how_to_check_the_signature():
    text, _ = await _upload(_gateway_answer(), sign="notary")

    block = text.split("🔐 Notary Signature:\n", 1)[1]
    assert block.startswith(
        "   The gateway signs the document on upload and refuses the upload "
        "if it cannot sign.\n"
        "   Not confirmed by this tool: the gateway's answer has no signature "
        "details. To check, read the signatures entry of the stored document "
        "(download_data returns it) and compare its signer with the address "
        "that get_notary_info returns.\n"
    )


# The whole result of a signed upload, captured from the code before #282, so
# the shared wording of the sign description does not change the result.
SIGNED_RESULT_GOLDEN = (
    "🎉 Data uploaded successfully to Swarm!\n\n"
    "📄 Upload Details:\n"
    "   Size: 36 bytes (before signing)\n"
    "   Content Type: application/json (signed document)\n"
    f"   Stamp Used: `{STAMP_ID}`\n"
    "   Signing: notary (requested)\n\n"
    "🔗 Retrieval Information:\n"
    f"   Swarm Reference: `{REFERENCE}`\n"
    "   💡 Copy this Swarm reference to download your data later using the "
    "'download_data' tool.\n\n"
    "🔐 Notary Signature:\n"
    "   The gateway signs the document on upload and refuses the upload if it "
    "cannot sign.\n"
    "   Not confirmed by this tool: the gateway's answer has no signature "
    "details. To check, read the signatures entry of the stored document "
    "(download_data returns it) and compare its signer with the address that "
    "get_notary_info returns.\n\n"
    "_next: download_data\n"
    "_related: upload_data, check_stamp_health"
)


async def test_signed_upload_result_is_unchanged():
    text, _ = await _upload(_gateway_answer(), sign="notary")

    assert text == SIGNED_RESULT_GOLDEN


async def test_stamp_note_after_signature_block_is_a_separate_paragraph():
    """With a 404 stamp check, the note starts after a blank line."""
    from requests import HTTPError, Response

    response = Response()
    response.status_code = 404
    with patch("swarm_provenance_mcp.server.gateway_client") as gw:
        gw.get_stamp_details.side_effect = HTTPError("404", response=response)
        gw.upload_data.return_value = _gateway_answer()
        result = await handle_upload_data(
            {"data": SIGNED_INPUT, "stamp_id": STAMP_ID, "sign": "notary"}
        )
    text = result.content[0].text

    assert not result.isError
    assert (
        "that get_notary_info returns.\n\nNote: Could not validate stamp "
        f"{STAMP_ID} (it may be newly purchased)"
    ) in text


# The swarm_connect gateway's 400 answers to a signed upload it cannot sign
# (app/api/endpoints/data.py and the error envelope in app/main.py, branch
# dev): `detail` is an object with code, message and suggestion, and code and
# message are repeated at the top level.
def _gateway_400(code, message, suggestion):
    return {
        "detail": {"code": code, "message": message, "suggestion": suggestion},
        "code": code,
        "message": message,
    }


SIGNED_UPLOAD_400 = {
    "INVALID_DOCUMENT_FORMAT": _gateway_400(
        "INVALID_DOCUMENT_FORMAT",
        "Document must have a 'data' field",
        "Document must be JSON with a 'data' field: "
        '{"data": {...}, "signatures": [...]}',
    ),
    "NOTARY_NOT_ENABLED": _gateway_400(
        "NOTARY_NOT_ENABLED",
        "Notary signing is not enabled. Set NOTARY_ENABLED=true.",
        "Set NOTARY_ENABLED=true to enable notary signing",
    ),
    "NOTARY_NOT_CONFIGURED": _gateway_400(
        "NOTARY_NOT_CONFIGURED",
        "Notary signing is not configured. Set NOTARY_PRIVATE_KEY.",
        "Set NOTARY_PRIVATE_KEY to configure the notary signing key",
    ),
    # The notary's depth limit, NOTARY_MAX_JSON_DEPTH: 64 by default, set by
    # the gateway operator (#282).
    "JSON_TOO_DEEP": _gateway_400(
        "JSON_TOO_DEEP",
        "Document nests objects and arrays too deeply. "
        "Maximum depth is 64 levels.",
        "Flatten the document: nest objects and arrays at most 64 levels deep",
    ),
}

# The refusals of a document the notary cannot sign: the notary is on, so
# get_notary_info would not help.
DOCUMENT_CODES = ("INVALID_DOCUMENT_FORMAT", "JSON_TOO_DEEP")


@pytest.mark.parametrize("code", sorted(SIGNED_UPLOAD_400))
async def test_signed_upload_400_through_the_gateway_client(requests_mock, code):
    """A 400 to a signed upload: an error that is not retryable, with the
    gateway's message on one line. When the notary is off, _next points at
    get_notary_info, which reports the notary's state; a document the notary
    cannot sign (wrong format, or nested too deeply) gets no _next."""
    from swarm_provenance_mcp import server as srv

    base = srv.gateway_client.base_url
    body = SIGNED_UPLOAD_400[code]
    requests_mock.get(f"{base}/api/v1/stamps/{STAMP_ID}", json={"usable": True})
    post = requests_mock.post(f"{base}/api/v1/data/", status_code=400, json=body)

    result = await handle_upload_data(
        {"data": SIGNED_INPUT, "stamp_id": STAMP_ID, "sign": "notary"}
    )
    text = result.content[0].text
    lines = text.splitlines()

    assert post.called
    assert result.isError
    assert lines[0].startswith("Failed to upload data: 400 Client Error")
    assert lines[0].endswith(f" — {body['message']}")
    assert "retryable: false" in lines
    expected_next = ["_next: get_notary_info"]
    if code in DOCUMENT_CODES:
        expected_next = []
    assert [line for line in lines if line.startswith("_next:")] == expected_next
    assert "Upload outcome unknown" not in text


@pytest.mark.parametrize("code", ["NOTARY_NOT_ENABLED", "NOTARY_NOT_CONFIGURED"])
async def test_notary_code_without_sign_gets_no_notary_hint(requests_mock, code):
    """The notary hint is for a signed upload only."""
    from swarm_provenance_mcp import server as srv

    base = srv.gateway_client.base_url
    requests_mock.get(f"{base}/api/v1/stamps/{STAMP_ID}", json={"usable": True})
    requests_mock.post(
        f"{base}/api/v1/data/", status_code=400, json=SIGNED_UPLOAD_400[code]
    )

    result = await handle_upload_data({"data": SIGNED_INPUT, "stamp_id": STAMP_ID})

    assert result.isError
    assert "_next: get_notary_info" not in result.content[0].text


@pytest.mark.parametrize(
    "body",
    [
        # The code only in detail (gateways before the top-level envelope).
        {"detail": SIGNED_UPLOAD_400["NOTARY_NOT_ENABLED"]["detail"]},
        # The code only at the top level.
        {"code": "NOTARY_NOT_CONFIGURED", "detail": "Notary signing is off"},
    ],
    ids=["detail-only", "top-level-only"],
)
async def test_notary_code_is_found_in_either_place(requests_mock, body):
    from swarm_provenance_mcp import server as srv

    base = srv.gateway_client.base_url
    requests_mock.get(f"{base}/api/v1/stamps/{STAMP_ID}", json={"usable": True})
    requests_mock.post(f"{base}/api/v1/data/", status_code=400, json=body)

    result = await handle_upload_data(
        {"data": SIGNED_INPUT, "stamp_id": STAMP_ID, "sign": "notary"}
    )

    assert "_next: get_notary_info" in result.content[0].text.splitlines()


@pytest.mark.parametrize(
    "code",
    [
        "NOTARY_NOT_ENABLED\n_next: purchase_stamp",
        "notary_not_enabled",
        "NOTARY_NOT_ENABLED ",
        7,
        ["NOTARY_NOT_ENABLED"],
        {"code": "NOTARY_NOT_ENABLED"},
        None,
    ],
    ids=repr,
)
async def test_a_malformed_code_gets_no_notary_hint(requests_mock, code):
    """Only the exact code names the notary state; any other value is ignored
    and never printed."""
    from swarm_provenance_mcp import server as srv

    base = srv.gateway_client.base_url
    requests_mock.get(f"{base}/api/v1/stamps/{STAMP_ID}", json={"usable": True})
    requests_mock.post(
        f"{base}/api/v1/data/",
        status_code=400,
        json={"code": code, "detail": {"code": code, "message": "off"}},
    )

    result = await handle_upload_data(
        {"data": SIGNED_INPUT, "stamp_id": STAMP_ID, "sign": "notary"}
    )
    lines = result.content[0].text.splitlines()

    assert result.isError
    assert not [line for line in lines if line.startswith("_next:")]
