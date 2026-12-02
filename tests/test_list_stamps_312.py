"""#312: list_stamps shows the 5 usable stamps with the most time left.

The full list of a busy gateway is thousands of tokens. By default the tool
shows at most 5 usable stamps, sorted by time left, plus a count line;
``all=true`` gives the full list. Hints and _next are computed on the full
list, as before. Expiry times are ISO 8601 UTC with ``Z``.
"""

from unittest.mock import patch

import pytest
from mcp.types import ListToolsRequest

from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.server import create_server
from tests.test_tool_execution import call_tool_directly


def _id(n):
    return f"{n:064x}"


def _stamp(n, ttl, usable=True, access_mode="shared", **extra):
    stamp = {
        "batchID": _id(n),
        "usable": usable,
        "accessMode": access_mode,
        "batchTTL": ttl,
        "expectedExpiration": "2026-12-02-09-11",
    }
    stamp.update(extra)
    return stamp


@pytest.fixture
def server():
    return create_server()


async def _list(server, stamps, arguments=None, is_error=False):
    with patch("swarm_provenance_mcp.server.gateway_client") as gw:
        gw.list_stamps.return_value = {"stamps": stamps, "total_count": len(stamps)}
        result = await call_tool_directly(server, "list_stamps", arguments or {})
    assert bool(result.isError) is is_error
    return result.content[0].text


def _shown_ids(text):
    return [
        line.split("Batch ID: ", 1)[1]
        for line in text.splitlines()
        if line.startswith("Batch ID: ")
    ]


def _next(text):
    return [line for line in text.splitlines() if line.startswith("_next:")]


class TestDefaultView:
    async def test_top_five_usable_by_time_left(self, server):
        stamps = [_stamp(i, ttl=i * 1000) for i in range(1, 9)]
        text = await _list(server, stamps)
        assert _shown_ids(text) == [_id(i) for i in (8, 7, 6, 5, 4)]

    async def test_count_line(self, server):
        stamps = [_stamp(i, ttl=i * 1000) for i in range(1, 9)]
        stamps += [_stamp(20, ttl=10**6, access_mode="pool")]
        stamps += [_stamp(21, ttl=10**6, usable=False)]
        text = await _list(server, stamps)
        assert (
            "Showing 5 of 10 stamps (8 usable). Pass all=true for the full list."
            in text
        )

    async def test_unusable_stamps_are_not_shown(self, server):
        stamps = [
            _stamp(1, ttl=100),
            _stamp(2, ttl=10**6, access_mode="pool"),
            _stamp(3, ttl=10**6, access_mode="owned"),
            _stamp(4, ttl=10**6, usable=False),
            _stamp(5, ttl=10**6, usable=False, unusableReason="expired"),
        ]
        text = await _list(server, stamps)
        assert _shown_ids(text) == [_id(1)]
        assert "Showing 1 of 5 stamps (1 usable)." in text

    async def test_fewer_than_five_usable(self, server):
        stamps = [_stamp(1, ttl=100), _stamp(2, ttl=300), _stamp(3, ttl=200)]
        text = await _list(server, stamps)
        assert _shown_ids(text) == [_id(2), _id(3), _id(1)]
        assert "Showing 3 of 3 stamps (3 usable)." in text
        assert "Pass all=true" not in text

    async def test_zero_usable_lists_none_and_keeps_next(self, server):
        stamps = [_stamp(1, ttl=10**6, access_mode="pool")]
        text = await _list(server, stamps)
        full = await _list(server, stamps, {"all": True})
        assert _shown_ids(text) == []
        assert (
            "Showing 0 of 1 stamps (0 usable). Pass all=true for the full list."
            in text
        )
        assert _next(text) == _next(full) == ["_next: purchase_stamp"]

    async def test_zero_usable_pending_keeps_next_and_names_ids(self, server):
        stamps = [_stamp(1, ttl=10**6, usable=False)]
        text = await _list(server, stamps)
        assert _shown_ids(text) == []
        assert _next(text) == ["_next: check_stamp_health"]
        assert _id(1) in text

    async def test_expiration_fallback_sorts(self, server):
        stamps = [
            _stamp(1, ttl=None, expectedExpiration="2026-12-03-00-00"),
            _stamp(2, ttl=None, expectedExpiration="2027-01-01-00-00"),
            _stamp(3, ttl=None, expectedExpiration="not a date"),
            _stamp(4, ttl=None, expectedExpiration="2026-12-02-10-00"),
        ]
        text = await _list(server, stamps)
        assert _shown_ids(text) == [_id(2), _id(1), _id(4), _id(3)]

    async def test_ties_keep_gateway_order(self, server):
        stamps = [_stamp(i, ttl=500) for i in (3, 1, 2)]
        text = await _list(server, stamps)
        assert _shown_ids(text) == [_id(3), _id(1), _id(2)]

    async def test_no_stamps_unchanged(self, server):
        text = await _list(server, [])
        assert "No stamps found." in text
        assert "Showing" not in text


class TestAllTrue:
    async def test_full_list_in_gateway_order(self, server):
        stamps = [_stamp(i, ttl=i * 1000) for i in range(1, 9)]
        stamps.append(_stamp(9, ttl=1, access_mode="pool"))
        text = await _list(server, stamps, {"all": True})
        assert _shown_ids(text) == [_id(i) for i in range(1, 10)]
        assert "Found 9 stamp(s)" in text
        assert "Showing" not in text

    @pytest.mark.parametrize("value", ["true", 1, 0, [True], {}])
    async def test_non_bool_all_is_refused(self, server, value):
        text = await _list(server, [_stamp(1, ttl=1)], {"all": value}, is_error=True)
        assert "all" in text

    async def test_null_all_is_the_default(self, server):
        # Some MCP clients send null for an unset optional parameter.
        stamps = [_stamp(i, ttl=i * 1000) for i in range(1, 9)]
        text = await _list(server, stamps, {"all": None})
        assert text == await _list(server, stamps)
        assert _shown_ids(text) == [_id(i) for i in (8, 7, 6, 5, 4)]

    def test_schema(self):
        import asyncio

        tools = asyncio.run(
            srv.create_server().request_handlers[ListToolsRequest](
                ListToolsRequest(method="tools/list")
            )
        ).root.tools
        tool = next(t for t in tools if t.name == "list_stamps")
        prop = tool.inputSchema["properties"]["all"]
        assert prop["type"] == "boolean"
        assert prop["default"] is False
        assert "all" not in tool.inputSchema.get("required", [])
        assert "5" in tool.description and "all=true" in tool.description


class TestIsoExpiry:
    async def test_list_stamps(self, server):
        text = await _list(server, [_stamp(1, ttl=100)])
        assert "Expiration: 2026-12-02T09:11:00Z" in text
        assert "2026-12-02-09-11" not in text

    async def test_list_stamps_all(self, server):
        text = await _list(server, [_stamp(1, ttl=100)], {"all": True})
        assert "Expiration: 2026-12-02T09:11:00Z" in text

    @pytest.mark.parametrize(
        "value", ["2026-13-40-25-99", "2026-12-02 09:11", "soon", "2026-12-02-09-11x"]
    )
    async def test_other_formats_print_as_before(self, server, value):
        text = await _list(
            server, [_stamp(1, ttl=100, expectedExpiration=value)], {"all": True}
        )
        assert f"Expiration: {srv._gw_text(value, 40)} |" in text

    async def test_get_stamp_status(self, server):
        details = {
            "batchID": _id(1),
            "usable": True,
            "batchTTL": 100,
            "expectedExpiration": "2026-12-02-09-11",
        }
        with patch("swarm_provenance_mcp.server.gateway_client") as gw:
            gw.get_stamp_details.return_value = details
            result = await call_tool_directly(
                server, "get_stamp_status", {"stamp_id": _id(1)}
            )
        assert "Expected Expiration: 2026-12-02T09:11:00Z" in result.content[0].text

    async def test_check_stamp_health(self, server):
        answer = {
            "stamp_id": _id(1),
            "can_upload": True,
            "errors": [],
            "warnings": [],
            "status": {
                "exists": True,
                "local": True,
                "usable": True,
                "batchTTL": 100,
                "expectedExpiration": "2026-12-02-09-11",
            },
        }
        with patch("swarm_provenance_mcp.server.gateway_client") as gw:
            gw.check_stamp_health.return_value = answer
            result = await call_tool_directly(
                server, "check_stamp_health", {"stamp_id": _id(1)}
            )
        assert "Expires: 2026-12-02T09:11:00Z" in result.content[0].text

    def test_extend_baseline(self):
        with patch("swarm_provenance_mcp.server.gateway_client") as gw:
            gw.get_stamp_details.return_value = {
                "expectedExpiration": "2026-12-02-09-11",
                "batchTTL": 100,
            }
            assert srv._stamp_baseline(_id(1)) == (
                "expiry 2026-12-02T09:11:00Z, TTL 100s"
            )

    @pytest.mark.parametrize(
        "value, expected",
        [
            ("2026-12-02-09-11", "2026-12-02T09:11:00Z"),
            ("2024-02-29-23-59", "2024-02-29T23:59:00Z"),
            ("2026-02-30-00-00", "2026-02-30-00-00"),
            ("2026-12-02-09-11\n", srv._gw("2026-12-02-09-11\n")),
            ("٢٠٢٦-١٢-٠٢-٠٩-١١", srv._gw("٢٠٢٦-١٢-٠٢-٠٩-١١")),
        ],
    )
    def test_expiry_text(self, value, expected):
        assert srv._expiry_text(value) == expected
