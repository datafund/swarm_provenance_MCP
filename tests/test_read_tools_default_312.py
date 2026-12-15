"""#312: the read-only chain tools are on by default.

CHAIN_ENABLED has three states:

* unset (the default): the read-only chain tools (chain_health, verify_hash,
  get_provenance, get_provenance_chain, lookup_by_storage_ref) are listed.
  chain_balance and the spending tools are not, also when a wallet key is
  set: writes need CHAIN_ENABLED=true and PROVENANCE_WALLET_KEY, as before.
* true: unchanged, all chain tools.
* false: no chain tools.
"""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from mcp.types import ListToolsRequest

from swarm_provenance_mcp import server as srv
from swarm_provenance_mcp.config import Settings
from tests.test_tool_execution import call_tool_directly

REPO_ROOT = str(Path(__file__).resolve().parents[1])

STORAGE_TOOLS = [
    "purchase_stamp",
    "get_stamp_status",
    "list_stamps",
    "extend_stamp",
    "upload_data",
    "download_data",
    "check_stamp_health",
    "get_wallet_info",
    "get_notary_info",
    "health_check",
]
READ_TOOLS = [
    "chain_health",
    "verify_hash",
    "get_provenance",
    "get_provenance_chain",
    "lookup_by_storage_ref",
]
WRITE_TOOLS = {
    "chain_balance",
    "anchor_hash",
    "record_transform",
    "record_merge_transform",
    "set_storage_ref",
}
VALID_KEY = "0x" + "11" * 32


def _listed(monkeypatch, chain_enabled, key=None):
    monkeypatch.setattr(srv, "CHAIN_AVAILABLE", True)
    monkeypatch.setattr(srv.settings, "chain_enabled", chain_enabled)
    monkeypatch.setattr(srv.settings, "provenance_wallet_key", key)
    handler = srv.create_server().request_handlers[ListToolsRequest]
    result = asyncio.run(handler(ListToolsRequest(method="tools/list")))
    return [t.name for t in result.root.tools]


class TestSetting:
    def test_unset_is_none(self):
        with patch.dict(os.environ, {}, clear=True):
            s = Settings(_env_file=None)
        assert s.chain_enabled is None

    @pytest.mark.parametrize("value", ["", "  "])
    def test_empty_is_unset(self, value):
        with patch.dict(os.environ, {"CHAIN_ENABLED": value}, clear=True):
            s = Settings(_env_file=None)
        assert s.chain_enabled is None

    @pytest.mark.parametrize(
        ("value", "expected"), [("true", True), ("false", False), ("0", False)]
    )
    def test_explicit_values(self, value, expected):
        with patch.dict(os.environ, {"CHAIN_ENABLED": value}, clear=True):
            s = Settings(_env_file=None)
        assert s.chain_enabled is expected

    @pytest.mark.parametrize(
        ("value", "mode"), [(None, "read"), (True, "full"), (False, "off")]
    )
    def test_mode(self, monkeypatch, value, mode):
        monkeypatch.setattr(srv.settings, "chain_enabled", value)
        assert srv._chain_mode() == mode


class TestToolList:
    def test_default_lists_the_read_tools(self, monkeypatch):
        assert _listed(monkeypatch, None) == STORAGE_TOOLS + READ_TOOLS

    def test_default_with_a_key_still_lists_no_write_tools(self, monkeypatch):
        assert _listed(monkeypatch, None, VALID_KEY) == STORAGE_TOOLS + READ_TOOLS

    def test_false_lists_no_chain_tools(self, monkeypatch):
        assert _listed(monkeypatch, False) == STORAGE_TOOLS
        assert _listed(monkeypatch, False, VALID_KEY) == STORAGE_TOOLS

    @pytest.mark.parametrize("key", [None, VALID_KEY])
    def test_true_is_unchanged(self, monkeypatch, key):
        listed = _listed(monkeypatch, True, key)
        assert listed == STORAGE_TOOLS + [
            "chain_balance",
            "chain_health",
            "anchor_hash",
            "verify_hash",
            "get_provenance",
            "record_transform",
            "record_merge_transform",
            "get_provenance_chain",
            "set_storage_ref",
            "lookup_by_storage_ref",
        ]

    def test_read_tools_are_read_only(self, monkeypatch):
        assert not WRITE_TOOLS & set(READ_TOOLS)
        for name in READ_TOOLS:
            assert srv.TOOL_ANNOTATIONS[name].readOnlyHint is True
            assert name not in srv.SPENDING_CHAIN_TOOLS


@pytest.fixture
def read_mode(monkeypatch):
    monkeypatch.setattr(srv, "CHAIN_AVAILABLE", True)
    monkeypatch.setattr(srv, "chain_client", None)
    monkeypatch.setattr(srv, "_unverified_write_client", None)
    monkeypatch.setattr(srv, "_chain_init_error", None)
    monkeypatch.setattr(srv.settings, "chain_enabled", None)
    monkeypatch.setattr(srv.settings, "provenance_wallet_key", None)
    return srv


class _Provider:
    chain_id = 84532
    is_testnet = True


class _Reader:
    _provider = _Provider()


async def _health_text(server_obj, monkeypatch):
    monkeypatch.setattr(srv, "_chain_reader", lambda: _Reader())
    with patch("swarm_provenance_mcp.server.gateway_client") as gw:
        gw.health_check.return_value = {"status": "healthy"}
        gw.list_stamps.return_value = {"stamps": [], "total_count": 0}
        result = await call_tool_directly(server_obj, "health_check", {})
    return result.content[0].text


class TestDefaultModeTexts:
    async def test_health_check_says_how_to_enable_writes(self, read_mode, monkeypatch):
        text = await _health_text(srv.create_server(), monkeypatch)
        assert "⛓️  Chain: base-sepolia (read-only by default)" in text
        assert "need CHAIN_ENABLED=true and PROVENANCE_WALLET_KEY" in text
        assert "Chain ID: 84532" in text

    async def test_health_check_names_an_unused_key(self, read_mode, monkeypatch):
        monkeypatch.setattr(srv.settings, "provenance_wallet_key", VALID_KEY)
        text = await _health_text(srv.create_server(), monkeypatch)
        assert "PROVENANCE_WALLET_KEY is set but not used" in text
        assert VALID_KEY[2:] not in text

    async def test_false_has_no_chain_text(self, read_mode, monkeypatch):
        monkeypatch.setattr(srv.settings, "chain_enabled", False)
        text = await _health_text(srv.create_server(), monkeypatch)
        assert "Chain" not in text

    @pytest.mark.parametrize("tool", sorted(WRITE_TOOLS))
    async def test_unlisted_write_tool_says_chain_enabled(self, read_mode, tool):
        args = {
            "swarm_hash": "c" * 64,
            "original_hash": "c" * 64,
            "new_hash": "d" * 64,
            "source_hashes": ["c" * 64, "e" * 64],
            "data_hash": "c" * 64,
            "storage_ref": "f" * 64,
            "description": "x",
        }
        result = await call_tool_directly(srv.create_server(), tool, args)
        text = result.content[0].text
        assert result.isError
        assert "CHAIN_ENABLED=true" in text
        assert "PROVENANCE_WALLET_KEY" in text

    def test_instructions_name_the_default(self):
        text = srv.MCP_INSTRUCTIONS
        assert "When chain_enabled=true, on-chain provenance tools" not in text
        assert "CHAIN_ENABLED=false" in text
        assert "CHAIN_ENABLED=true and PROVENANCE_WALLET_KEY" in text


def _start(tmp_path, code, extra_env=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("CHAIN_")
        and k
        not in ("PROVENANCE_WALLET_KEY", "SWARM_PROVENANCE_ENV_FILE", "XDG_CONFIG_HOME")
    }
    env.update(
        HOME=str(tmp_path),
        SWARM_GATEWAY_URL="http://127.0.0.1:9",
        UPDATE_CHECK="false",
        PYTHONPATH=os.pathsep.join(
            p for p in (REPO_ROOT, env.get("PYTHONPATH")) if p
        ),
    )
    env.update(extra_env or {})
    return subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
    )


_STARTUP_CODE = """
import asyncio, sys, time
t = time.monotonic()
import swarm_provenance_mcp.server as s
from mcp.types import ListToolsRequest
h = s.create_server().request_handlers[ListToolsRequest]
listed = asyncio.run(h(ListToolsRequest(method="tools/list"))).root.tools
names = [x.name for x in listed]
print("STARTUP", round(time.monotonic() - t, 2))
print("CLIENTS", s.chain_client is None and s._read_only_client is None)
print("TOOLS", ",".join(names))
t = time.monotonic()
r = asyncio.run(s.handle_verify_hash({"swarm_hash": "c" * 64}))
print("CALL", round(time.monotonic() - t, 2), r.isError)
print("TEXT", r.content[0].text.replace(chr(10), " | "))
"""


class TestDefaultStartup:
    def test_unreachable_rpc_starts_fast_and_reads_fail_clearly(self, tmp_path):
        proc = _start(
            tmp_path,
            _STARTUP_CODE,
            {"CHAIN_RPC_URL": "http://127.0.0.1:9/secret-path"},
        )
        assert proc.returncode == 0, proc.stderr[-2000:]
        lines = dict(
            line.split(" ", 1) for line in proc.stdout.splitlines() if " " in line
        )
        assert float(lines["STARTUP"]) < 10
        # No chain client and no RPC call at start-up: the read-only client
        # is built on the first read call.
        assert lines["CLIENTS"] == "True"
        assert lines["TOOLS"].split(",") == STORAGE_TOOLS + READ_TOOLS
        seconds, is_error = lines["CALL"].split()
        assert is_error == "True"
        assert float(seconds) < 30
        text = lines["TEXT"]
        assert "127.0.0.1" in text
        assert "secret-path" not in text
        assert "Traceback" not in text
        assert "Traceback" not in proc.stderr

    def test_false_starts_without_chain_tools(self, tmp_path):
        code = (
            "import asyncio, swarm_provenance_mcp.server as s\n"
            "from mcp.types import ListToolsRequest\n"
            "h = s.create_server().request_handlers[ListToolsRequest]\n"
            "print('TOOLS', ','.join(x.name for x in asyncio.run("
            "h(ListToolsRequest(method='tools/list'))).root.tools))\n"
        )
        proc = _start(tmp_path, code, {"CHAIN_ENABLED": "false"})
        assert proc.returncode == 0, proc.stderr[-2000:]
        tools = proc.stdout.split("TOOLS ", 1)[1].strip().split(",")
        assert tools == STORAGE_TOOLS

    def test_default_start_logs_the_mode(self, tmp_path):
        code = (
            "import asyncio, contextlib, logging\n"
            "from unittest.mock import AsyncMock, MagicMock\n"
            "import swarm_provenance_mcp.server as s\n"
            "@contextlib.asynccontextmanager\n"
            "async def fake():\n"
            "    yield (None, None)\n"
            "srv = MagicMock(); srv.run = AsyncMock()\n"
            "s.stdio_server = fake; s.create_server = lambda: srv\n"
            "asyncio.run(s.main())\n"
        )
        proc = _start(tmp_path, code, {"PROVENANCE_WALLET_KEY": VALID_KEY})
        assert proc.returncode == 0, proc.stderr[-2000:]
        assert "read-only tools on by default" in proc.stderr
        assert "CHAIN_ENABLED=true" in proc.stderr
        assert VALID_KEY[2:] not in proc.stderr


class TestHintsInDefaultMode:
    """With CHAIN_ENABLED unset no hint names a tool that is not listed."""

    @pytest.mark.parametrize(
        ("args", "expected"),
        [
            (("chain_balance", ["health_check"]), "\n\n_next: health_check"),
            (
                ("anchor_hash", ["upload_data", "health_check"]),
                "\n\n_next: health_check\n_related: upload_data",
            ),
            (
                ("download_data", ["verify_hash", "anchor_hash"]),
                "\n\n_next: download_data\n_related: verify_hash",
            ),
            (
                ("download_data", ["chain_balance", "health_check"]),
                "\n\n_next: download_data\n_related: health_check",
            ),
        ],
    )
    def test_hidden_tools_are_not_named(self, read_mode, args, expected):
        assert srv._format_hints(*args) == expected

    @pytest.mark.parametrize("value", [True, False])
    def test_other_modes_are_unchanged(self, monkeypatch, value):
        monkeypatch.setattr(srv.settings, "chain_enabled", value)
        # #338: full mode keeps the write hints only with a wallet client.
        monkeypatch.setattr(srv, "chain_client", MagicMock() if value else None)
        assert srv._format_hints("anchor_hash", ["upload_data", "health_check"]) == (
            "\n\n_next: anchor_hash\n_related: upload_data, health_check"
        )

    def test_full_mode_without_wallet_client_hides_write_tools(self, monkeypatch):
        # #338: before, full mode without a wallet client gave
        # "_next: anchor_hash\n_related: upload_data, health_check".
        monkeypatch.setattr(srv.settings, "chain_enabled", True)
        monkeypatch.setattr(srv, "chain_client", None)
        assert srv._format_hints("anchor_hash", ["upload_data", "health_check"]) == (
            "\n\n_next: health_check\n_related: upload_data"
        )

    async def test_verify_hash_not_found_points_to_health_check(
        self, read_mode, monkeypatch
    ):
        from swarm_provenance_mcp.chain.exceptions import DataNotRegisteredError

        class _NotFound:
            def get(self, data_hash):
                raise DataNotRegisteredError(data_hash)

        monkeypatch.setattr(srv, "_chain_reader", lambda: _NotFound())
        result = await call_tool_directly(
            srv.create_server(), "verify_hash", {"swarm_hash": "c" * 64}
        )
        text = result.content[0].text
        assert "NOT registered" in text
        assert "_next: health_check" in text
        for hidden in WRITE_TOOLS:
            assert f"_next: {hidden}" not in text
            related = [x for x in text.splitlines() if x.startswith("_related")]
            assert not any(hidden in line for line in related)


class TestChainToolCalledWhileUnavailable:
    """A chain tool called by name while the chain module is not loaded."""

    TOOL_ARGS = {
        "verify_hash": {"data_hash": "c" * 64},
        "get_provenance": {"data_hash": "c" * 64},
        "get_provenance_chain": {"data_hash": "c" * 64},
        "lookup_by_storage_ref": {"storage_ref": "f" * 64},
        "chain_health": {},
        "anchor_hash": {"data_hash": "c" * 64},
        "chain_balance": {},
    }

    @pytest.mark.parametrize("tool", sorted(TOOL_ARGS))
    async def test_false_says_chain_enabled_turned_them_off(self, monkeypatch, tool):
        monkeypatch.setattr(srv, "CHAIN_AVAILABLE", False)
        monkeypatch.setattr(srv.settings, "chain_enabled", False)
        result = await call_tool_directly(
            srv.create_server(), tool, self.TOOL_ARGS[tool]
        )
        text = result.content[0].text
        assert result.isError
        assert "CHAIN_ENABLED=false turned them off" in text
        assert "remove CHAIN_ENABLED" in text
        assert "CHAIN_ENABLED=true" in text
        assert "pip install" not in text

    @pytest.mark.parametrize("mode", [None, True])
    @pytest.mark.parametrize("tool", sorted(TOOL_ARGS))
    async def test_missing_module_keeps_the_reinstall_text(
        self, monkeypatch, tool, mode
    ):
        monkeypatch.setattr(srv, "CHAIN_AVAILABLE", False)
        monkeypatch.setattr(srv.settings, "chain_enabled", mode)
        result = await call_tool_directly(
            srv.create_server(), tool, self.TOOL_ARGS[tool]
        )
        text = result.content[0].text
        assert result.isError
        assert "Chain module not available. Reinstall with: pip install -e ." in text
        assert "turned them off" not in text


class TestReadOnlyClientFailureIsRemembered:
    """A failed build of the read-only client is remembered for
    READ_ONLY_RETRY_SECONDS, so repeated calls do not ask the RPC again."""

    @pytest.fixture
    def builds(self, monkeypatch):
        import types

        import swarm_provenance_mcp.chain.client as chain_client_module

        clock = [1000.0]
        attempts = []
        outcome = {"fail": True}

        class _Client:
            def __init__(self, **kwargs):
                attempts.append(kwargs)
                if outcome["fail"]:
                    raise RuntimeError("RPC refused the chain id check")
                self._provider = _Provider()

        monkeypatch.setattr(chain_client_module, "ChainClient", _Client)
        monkeypatch.setattr(
            srv, "time", types.SimpleNamespace(monotonic=lambda: clock[0])
        )
        monkeypatch.setattr(srv, "chain_client", None)
        return clock, attempts, outcome

    def test_failure_is_cached_within_the_window(self, builds):
        clock, attempts, _ = builds
        for _ in range(3):
            with pytest.raises(RuntimeError, match="chain id check"):
                srv._chain_reader()
        assert len(attempts) == 1
        clock[0] += srv.READ_ONLY_RETRY_SECONDS - 1
        with pytest.raises(RuntimeError):
            srv._chain_reader()
        assert len(attempts) == 1

    def test_retried_after_the_window(self, builds):
        clock, attempts, outcome = builds
        with pytest.raises(RuntimeError):
            srv._chain_reader()
        clock[0] += srv.READ_ONLY_RETRY_SECONDS + 1
        outcome["fail"] = False
        reader = srv._chain_reader()
        assert len(attempts) == 2
        # A client that was built is kept, as before.
        assert srv._chain_reader() is reader
        assert len(attempts) == 2

    async def test_health_check_asks_once(self, builds, read_mode, monkeypatch):
        _, attempts, _ = builds
        texts = []
        for _ in range(2):
            with patch("swarm_provenance_mcp.server.gateway_client") as gw:
                gw.health_check.return_value = {"status": "healthy"}
                gw.list_stamps.return_value = {"stamps": [], "total_count": 0}
                result = await call_tool_directly(
                    srv.create_server(), "health_check", {}
                )
            texts.append(result.content[0].text)
        assert len(attempts) == 1
        assert texts[0] == texts[1]
        assert "Chain error: RPC refused the chain id check" in texts[1]
