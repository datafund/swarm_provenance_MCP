"""What upload_data says about the notary signature.

The gateway's upload answer has four fields: reference, message, expires_at
and timing. It has no signature fields. After an upload with sign=notary the
tool therefore says that a notary signature was requested and that it did not
confirm it, and it shows no signature details.
"""

from unittest.mock import patch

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
    assert "Requested: the gateway signs the document on upload." in text
    assert "Not confirmed by this tool" in text
    assert "Signer" not in text
    assert f"Reference Hash: `{REFERENCE}`" in text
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
