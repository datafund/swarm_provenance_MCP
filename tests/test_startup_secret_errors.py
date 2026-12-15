"""Start-up errors never show the value of a setting that can hold a secret.

Settings that can hold a secret: SWARM_GATEWAY_URL (credentials, query,
fragment), CHAIN_RPC_URL and CHAIN_RPC_URLS (API keys in the path or query)
and PROVENANCE_WALLET_KEY (#283).
"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from pydantic_core import ValidationError

from swarm_provenance_mcp import config

REPO_ROOT = str(Path(__file__).resolve().parents[1])

GATEWAY_RULE = (
    "SWARM_GATEWAY_URL must be an http:// or https:// URL with a host and, "
    "if given, a numeric port"
)
# A valid private key that holds nothing; the repeated pattern is easy to find.
TEST_KEY = "0x" + "a1" * 32


def _run(tmp_path, code="import swarm_provenance_mcp.server", **env_vars):
    """Run ``code`` in a clean process, the way start-up imports the server."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "PYTHONPATH": REPO_ROOT,
    }
    env.update(env_vars)
    return subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _validation_error(field, text):
    """A real pydantic ValidationError for ``field`` whose message, input and
    context all quote ``text``."""
    return ValidationError.from_exception_data(
        "Settings",
        [
            {
                "type": "value_error",
                "loc": (field,),
                "input": text,
                "ctx": {"error": ValueError(f"refused {text}")},
            }
        ],
    )


SECRET_URL = "https://user:PWSECRET@gw.example/p?token=QSECRET#FSECRET"
SECRET_PARTS = ("PWSECRET", "QSECRET", "FSECRET", "user:")


class TestGatewayUrlRefusalAtStartup:
    """Regression tests: these pass on the base code too (#167 already keeps
    the value out). They pin the issue's acceptance criteria."""

    @pytest.mark.parametrize(
        "url",
        [
            "https://user:PWSECRET@gw.example:99999/p?token=QSECRET#FSECRET",
            "ftp://user:PWSECRET@gw.example/?token=QSECRET#FSECRET",
            "https://user:PWSECRET@[::1/?token=QSECRET#FSECRET",
            "user:PWSECRET@gw.example/?token=QSECRET#FSECRET",
        ],
    )
    def test_refused_url_is_not_printed(self, tmp_path, url):
        proc = _run(tmp_path, SWARM_GATEWAY_URL=url)
        assert proc.returncode == 1
        assert proc.stderr == (
            f"swarm-provenance-mcp: Invalid configuration. {GATEWAY_RULE}\n"
        )
        for part in SECRET_PARTS:
            assert part not in proc.stderr

    def test_refused_url_in_env_file_is_not_printed(self, tmp_path):
        env_file = tmp_path / "settings.env"
        env_file.write_text(
            "SWARM_GATEWAY_URL=https://user:PWSECRET@h:99999/?token=QSECRET#FSECRET\n"
        )
        proc = _run(tmp_path, SWARM_PROVENANCE_ENV_FILE=str(env_file))
        assert proc.returncode == 1
        assert "SWARM_GATEWAY_URL" in proc.stderr
        for part in SECRET_PARTS:
            assert part not in proc.stderr


class TestRefusalTextForSecretSettings:
    """The refusal text of a setting that can hold a secret comes from this
    module's own rule text, never from pydantic's message or context."""

    @pytest.mark.parametrize(
        "field, name",
        [
            ("swarm_gateway_url", "SWARM_GATEWAY_URL"),
            ("chain_rpc_url", "CHAIN_RPC_URL"),
            ("chain_rpc_urls", "CHAIN_RPC_URLS"),
            ("provenance_wallet_key", "PROVENANCE_WALLET_KEY"),
        ],
    )
    def test_pydantic_message_quoting_the_value_is_not_used(self, field, name):
        message = config._refusal_message(_validation_error(field, SECRET_URL))
        assert message.startswith("Invalid configuration. ")
        assert name in message
        for part in SECRET_PARTS:
            assert part not in message

    def test_gateway_rule_text_is_unchanged(self):
        message = config._refusal_message(
            _validation_error("swarm_gateway_url", SECRET_URL)
        )
        assert message == f"Invalid configuration. {GATEWAY_RULE}"

    def test_other_secret_settings_name_the_variable_and_withhold_the_value(self):
        message = config._refusal_message(
            _validation_error("chain_rpc_url", SECRET_URL)
        )
        assert message == (
            "Invalid configuration. CHAIN_RPC_URL: the value was refused. "
            "It is not shown because it can hold a secret."
        )

    def test_load_settings_does_not_chain_the_error(self, monkeypatch):
        import traceback

        def refuse(**_kwargs):
            raise _validation_error("chain_rpc_url", SECRET_URL)

        monkeypatch.setattr(config, "Settings", refuse)
        monkeypatch.setattr(config, "resolve_env_file", lambda: None)
        with pytest.raises(config.ConfigurationError) as info:
            config.load_settings()
        err = info.value
        printed = "".join(traceback.format_exception(type(err), err, err.__traceback__))
        for part in SECRET_PARTS:
            assert part not in printed


class TestOtherSettingsRefusalTextUnchanged:
    """Golden texts captured from the base code: settings that cannot hold a
    secret keep pydantic's rule text byte for byte."""

    def test_numbers_and_booleans(self, tmp_path):
        proc = _run(
            tmp_path,
            SWARM_GATEWAY_URL="http://127.0.0.1:9",
            CHAIN_GAS_LIMIT="abc",
            CHAIN_MAX_FEE_GWEI="x",
        )
        assert proc.returncode == 1
        assert proc.stderr == (
            "swarm-provenance-mcp: Invalid configuration. CHAIN_GAS_LIMIT: Input "
            "should be a valid integer, unable to parse string as an integer; "
            "CHAIN_MAX_FEE_GWEI: Input should be a valid number, unable to parse "
            "string as a number\n"
        )

    def test_payment_mode(self, tmp_path):
        proc = _run(
            tmp_path, SWARM_GATEWAY_URL="http://127.0.0.1:9", PAYMENT_MODE="paid"
        )
        assert proc.returncode == 1
        assert proc.stderr == (
            "swarm-provenance-mcp: Invalid configuration. PAYMENT_MODE must be "
            "'free' (the gateway's free tier) or empty (no payment header)\n"
        )


class TestSettingsRepr:
    """repr(settings) can reach a log line or a test report."""

    def test_secret_settings_are_not_in_repr(self):
        s = config.Settings(
            swarm_gateway_url=SECRET_URL,
            provenance_wallet_key=TEST_KEY,
            chain_rpc_url="https://rpc.example/v2/RPCSECRET?k=QSECRET",
            chain_rpc_urls="https://fb.example/v2/FBSECRET",
        )
        text = repr(s) + str(s)
        for part in (TEST_KEY[2:], "RPCSECRET", "QSECRET", "FBSECRET"):
            assert part not in text
        for part in SECRET_PARTS:
            assert part not in text
        assert "chain_name='base-sepolia'" in text

    def test_fields_are_still_read(self):
        s = config.Settings(
            swarm_gateway_url="http://127.0.0.1:9",
            provenance_wallet_key=TEST_KEY,
            chain_rpc_url="https://rpc.example/v2/RPCSECRET",
        )
        assert s.provenance_wallet_key == TEST_KEY
        assert s.chain_rpc_url == "https://rpc.example/v2/RPCSECRET"


# ChainClient stand-in: raises ``error`` quoting the configured RPC URL, which
# has no scheme, so no URL pattern finds it.
_PATCHED_INIT = textwrap.dedent(
    """
    import os
    import swarm_provenance_mcp.chain as chain
    from swarm_provenance_mcp.chain.exceptions import ChainIdMismatchError

    def refuse(**kwargs):
        url = kwargs["rpc_url"]
        fallback = kwargs["rpc_fallbacks"][0]
        raise {error}(f"cannot use {{url}} or {{fallback}}")

    chain.ChainClient = refuse
    import swarm_provenance_mcp.server
    """
)

# ChainClient stand-in whose start-up contract check raises ``error``
# quoting the configured RPC URLs.
_PATCHED_PROBE = textwrap.dedent(
    """
    import swarm_provenance_mcp.chain as chain
    from swarm_provenance_mcp.chain.exceptions import ChainConfigurationError

    class Client:
        chain = "localhost"
        contract_address = "0x" + "11" * 20

        def __init__(self, **kwargs):
            self.urls = (kwargs["rpc_url"], kwargs["rpc_fallbacks"][0])

        def probe_contract(self, timeout):
            raise {error}("no answer from %s or %s" % self.urls)

    chain.ChainClient = Client
    import swarm_provenance_mcp.server
    """
)

RPC_URL = "127.0.0.1:9/v2/RPCSECRET?k=QSECRET"
FALLBACK_URL = "127.0.0.1:9/v3/FBSECRET"


def _chain_start(tmp_path, error, template=_PATCHED_INIT):
    return _run(
        tmp_path,
        template.format(error=error),
        SWARM_GATEWAY_URL="http://127.0.0.1:9",
        CHAIN_ENABLED="true",
        CHAIN_NAME="localhost",
        CHAIN_RPC_URL=RPC_URL,
        CHAIN_RPC_URLS=FALLBACK_URL,
        PROVENANCE_WALLET_KEY=TEST_KEY,
    )


def _log_line(stderr, start):
    lines = [line for line in stderr.splitlines() if start in line]
    assert len(lines) == 1, stderr
    return lines[0]


class TestChainInitLogLines:
    def test_init_failure_masks_rpc_urls_without_scheme(self, tmp_path):
        proc = _chain_start(tmp_path, "RuntimeError")
        assert proc.returncode == 0, proc.stderr
        # #338: with a key set the line says writes are unavailable (before:
        # "Chain client init failed: ...").
        line = _log_line(
            proc.stderr,
            "Chain writes unavailable: the write client could not be created",
        )
        assert "127.0.0.1" in line
        for part in ("RPCSECRET", "QSECRET", "FBSECRET"):
            assert part not in proc.stderr

    def test_chain_id_mismatch_log_line_masks_rpc_urls(self, tmp_path):
        # Only the log line is checked: the exception itself still ends
        # start-up with its traceback (exit code 1), as before. That is safe
        # today because the real ChainIdMismatchError message names only the
        # RPC host (provider.py, _host).
        proc = _chain_start(tmp_path, "ChainIdMismatchError")
        assert proc.returncode == 1
        line = _log_line(proc.stderr, "Chain configuration refused:")
        assert "127.0.0.1" in line
        for part in ("RPCSECRET", "QSECRET", "FBSECRET"):
            assert part not in line

    @pytest.mark.parametrize(
        "error, start",
        [
            ("ChainConfigurationError", "Chain writes disabled:"),
            ("RuntimeError", "Could not verify the contract at start-up"),
        ],
    )
    def test_contract_check_log_lines_mask_rpc_urls(self, tmp_path, error, start):
        proc = _chain_start(tmp_path, error, _PATCHED_PROBE)
        assert proc.returncode == 0, proc.stderr
        line = _log_line(proc.stderr, start)
        assert "127.0.0.1" in line
        for part in ("RPCSECRET", "QSECRET", "FBSECRET"):
            assert part not in proc.stderr

    def test_invalid_wallet_key_is_not_printed(self, tmp_path):
        """Regression test: passes on the base code too."""
        proc = _run(
            tmp_path,
            SWARM_GATEWAY_URL="http://127.0.0.1:9",
            CHAIN_ENABLED="true",
            CHAIN_NAME="localhost",
            CHAIN_RPC_URL="http://127.0.0.1:9",
            PROVENANCE_WALLET_KEY="0x" + "notakey" * 4,
        )
        assert proc.returncode == 0, proc.stderr
        assert "PROVENANCE_WALLET_KEY is set but is not a valid private key" in (
            proc.stderr
        )
        assert "notakey" not in proc.stderr


async def test_main_writes_disabled_log_line_masks_rpc_urls(monkeypatch, caplog):
    import contextlib
    import logging
    from unittest.mock import AsyncMock, MagicMock

    from swarm_provenance_mcp import server as srv

    @contextlib.asynccontextmanager
    async def fake_stdio():
        yield None, None

    fake = MagicMock()
    fake.run = AsyncMock()
    monkeypatch.setattr(srv, "create_server", lambda: fake)
    monkeypatch.setattr(srv, "stdio_server", fake_stdio)
    monkeypatch.setattr(srv, "gateway_client", MagicMock())
    monkeypatch.setattr(srv, "chain_client", None)
    monkeypatch.setattr(srv, "CHAIN_AVAILABLE", True)
    monkeypatch.setattr(srv.settings, "chain_enabled", True)
    monkeypatch.setattr(srv.settings, "chain_rpc_url", RPC_URL)
    monkeypatch.setattr(srv.settings, "chain_rpc_urls", FALLBACK_URL)
    monkeypatch.setattr(
        srv, "_chain_init_error", f"no code via {RPC_URL} or {FALLBACK_URL}."
    )
    with caplog.at_level(logging.INFO, logger=srv.logger.name):
        await srv.main()
    line = _log_line(caplog.text, "Chain: writes disabled")
    assert "127.0.0.1" in line
    for part in ("RPCSECRET", "QSECRET", "FBSECRET"):
        assert part not in caplog.text


async def test_contract_recheck_log_line_masks_rpc_urls(monkeypatch, caplog):
    import logging

    from swarm_provenance_mcp import server as srv

    class Client:
        def probe_contract(self, timeout):
            raise RuntimeError(f"no answer from {RPC_URL} or {FALLBACK_URL}")

    monkeypatch.setattr(srv, "chain_client", None)
    monkeypatch.setattr(srv, "_unverified_write_client", Client())
    monkeypatch.setattr(srv.settings, "chain_rpc_url", RPC_URL)
    monkeypatch.setattr(srv.settings, "chain_rpc_urls", FALLBACK_URL)
    with caplog.at_level(logging.WARNING, logger=srv.logger.name):
        await srv._recheck_write_contract()
    line = _log_line(caplog.text, "Contract re-check failed")
    assert "127.0.0.1" in line
    for part in ("RPCSECRET", "QSECRET", "FBSECRET"):
        assert part not in caplog.text


class TestRefusalKeepsNoPydanticError:
    """``raise ... from None`` only hides the pydantic error when printing; it
    stays in ``__context__``, and its repr quotes the refused value."""

    def test_configuration_error_has_no_context(self, monkeypatch, tmp_path):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv(config.ENV_FILE_VAR, raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        monkeypatch.setenv(
            "SWARM_GATEWAY_URL", "https://user:PWSECRET@h:99999/?t=QSECRET"
        )
        with pytest.raises(config.ConfigurationError) as info:
            config.load_settings()
        assert info.value.__context__ is None
        assert info.value.__cause__ is None

    def test_system_exit_has_no_context(self, tmp_path):
        code = textwrap.dedent(
            """
            try:
                import swarm_provenance_mcp.config
            except SystemExit as e:
                chain, error = [], e
                while error is not None and len(chain) < 10:
                    chain.append(repr(error))
                    error = error.__cause__ or error.__context__
                print(len(chain))
                print("\\n".join(chain))
            """
        )
        proc = _run(
            tmp_path,
            code,
            SWARM_GATEWAY_URL="https://user:PWSECRET@h:99999/?t=QSECRET",
        )
        lines = proc.stdout.splitlines()
        # The SystemExit is the only exception in its chain.
        assert lines and lines[0] == "1", proc.stdout + proc.stderr
        for part in ("PWSECRET", "QSECRET"):
            assert part not in proc.stdout
