"""Host setup in the README, and no wallet key in a host configuration (#337).

Host configurations (claude_desktop_config.json, ~/.claude.json, .mcp.json,
.cursor/mcp.json) are often committed, synced or pasted into a conversation,
so no document may show PROVENANCE_WALLET_KEY with a value in a JSON example
or in a ``-e``/``--env`` argument. The key goes in the server's env file.
"""

import re
import subprocess
from pathlib import Path

import pytest

from swarm_provenance_mcp import config

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"

DOC_SUFFIXES = {".md", ".json", ".yaml", ".yml"}
# Test code holds the bad examples on purpose. The others only matter for the
# filesystem walk used when git is not available.
SKIP_DIRS = {"tests", ".git", ".venv", "venv", "node_modules"}
# Must stay covered: a missed file would make the scan pass vacuously.
REQUIRED_DOCS = {
    "README.md",
    "CLAUDE.md",
    "AGENTS.md",
    "RELEASING.md",
    "TESTING.md",
    "MCP_usage_ecosystem.md",
    "swarm_provenance_mcp/SKILLS.md",
    "skills/swarm-provenance-mcp/SKILL.md",
    "docker/mcp-registry/readme.md",
    "docker/mcp-registry/server.yaml",
    "docker/mcp-registry/tools.json",
    "docker-compose.yml",
    "claude_desktop_config.json",
    "server.json",
    "user-tests/README.md",
}


def _doc_files():
    """Tracked documentation and config files, or a filesystem walk without git."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout.decode("utf-8")
        paths = [p for p in out.split("\0") if p]
    except (OSError, subprocess.SubprocessError):
        paths = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file()]
    docs = []
    for rel in paths:
        path = Path(rel)
        if path.suffix.lower() not in DOC_SUFFIXES:
            continue
        if set(path.parts[:-1]) & SKIP_DIRS:
            continue
        if (ROOT / path).is_file():
            docs.append(path.as_posix())
    return sorted(docs)


DOCS = _doc_files()

# A JSON member that gives the key a value: "PROVENANCE_WALLET_KEY": "0x..."
_JSON_MEMBER = re.compile(r'"PROVENANCE_WALLET_KEY"\s*:\s*"[^"]+"')
# A JSON string that assigns it, e.g. in a docker "args" list.
_JSON_ASSIGN = re.compile(r'"PROVENANCE_WALLET_KEY=[^"]*"')
# A -e/--env argument with a value, in a shell command or a JSON args list:
#   -e PROVENANCE_WALLET_KEY=0x..., "--env", "PROVENANCE_WALLET_KEY=0x..."
_FLAG_ASSIGN = re.compile(
    r"""(?<![\w-])(?:-e|--env)(?:=|["',\s]+)["']?PROVENANCE_WALLET_KEY="""
)


def inline_key_findings(text):
    """Return the lines that put a wallet key value in a host config or flag."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for pattern in (_JSON_MEMBER, _JSON_ASSIGN, _FLAG_ASSIGN):
            if pattern.search(line):
                found.append((number, line.strip()))
                break
    return found


def _section(text, heading):
    """Body of the Markdown section that starts with ``heading``."""
    start = text.index(heading + "\n")
    rest = text[start + len(heading) :]
    end = re.search(r"\n#{1,4} ", rest)
    return rest[: end.start()] if end else rest


class TestRule:
    @pytest.mark.parametrize(
        "line",
        [
            '        "PROVENANCE_WALLET_KEY": "0x...your_private_key_here..."',
            '        "-e", "PROVENANCE_WALLET_KEY=0x...your_private_key_here...",',
            '"--env", "PROVENANCE_WALLET_KEY=abc"',
            "claude mcp add -e PROVENANCE_WALLET_KEY=0xabc --transport stdio x",
            "docker run -i --rm -e PROVENANCE_WALLET_KEY=$KEY image",
            "docker run --env=PROVENANCE_WALLET_KEY=0x1 image",
            '"args": ["PROVENANCE_WALLET_KEY=0x1"]',
        ],
    )
    def test_inline_keys_are_caught(self, line):
        assert inline_key_findings(line)

    @pytest.mark.parametrize(
        "line",
        [
            "PROVENANCE_WALLET_KEY=<your key, typed into this file only>",
            "#   PROVENANCE_WALLET_KEY=0x...  (funded on Base Sepolia)",
            "docker run -i --rm -e PROVENANCE_WALLET_KEY image",
            '        "-e", "PROVENANCE_WALLET_KEY",',
            '          "name": "PROVENANCE_WALLET_KEY",',
            "  PROVENANCE_WALLET_KEY:",
            "need `CHAIN_ENABLED=true` and `PROVENANCE_WALLET_KEY`",
        ],
    )
    def test_allowed_forms_pass(self, line):
        assert not inline_key_findings(line)


def test_scan_covers_the_known_docs():
    missing = REQUIRED_DOCS - set(DOCS)
    assert not missing, missing
    assert not [d for d in DOCS if d.startswith("tests/") or d == "uv.lock"]


@pytest.mark.parametrize("doc", DOCS)
def test_no_doc_puts_a_wallet_key_in_a_host_config(doc):
    text = (ROOT / doc).read_text(encoding="utf-8")
    assert not inline_key_findings(text), (doc, inline_key_findings(text))


class TestReadmeHostSetup:
    def setup_method(self):
        self.text = README.read_text(encoding="utf-8")

    def test_claude_code_section(self):
        body = _section(self.text, "#### Claude Code")
        assert (
            "claude mcp add --scope user swarm-provenance -- uvx swarm-provenance-mcp"
            in body
        )
        assert "PROVENANCE_WALLET_KEY" not in body

    def test_cursor_section(self):
        body = _section(self.text, "#### Cursor")
        assert "~/.cursor/mcp.json" in body
        block = body.split("```json", 1)[1].split("```", 1)[0]
        assert '"command": "uvx"' in block
        assert '"args": ["swarm-provenance-mcp"]' in block
        assert "env" not in block

    def test_generic_stdio_section(self):
        body = _section(self.text, "#### Other MCP hosts (stdio)")
        assert "`uvx`" in body
        assert "`swarm-provenance-mcp`" in body

    def test_write_step_uses_the_env_file(self, monkeypatch, tmp_path):
        body = _section(self.text, "#### Enable chain writes")
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        expected = config.default_env_file().relative_to(tmp_path)
        assert f"`~/{expected.as_posix()}`" in body
        assert config.ENV_FILE_VAR in body
        for name in (
            "CHAIN_ENABLED=true",
            "PROVENANCE_WALLET_KEY=",
            "CHAIN_SESSION_BUDGET_ETH=",
            "CHAIN_MAX_TX_PER_SESSION=",
            "CHAIN_MAX_FEE_GWEI=",
        ):
            assert name in body, name
        assert "committed, synced or pasted" in body
