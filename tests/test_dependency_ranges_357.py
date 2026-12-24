"""Dependency ranges and the Dependabot rules that keep them (#357).

- Dependabot must not propose mcp 2.x until the server is ported (#359).
- README.md and CLAUDE.md state the ranges of the bounded dependencies.
  Agents and users read those files, so they must match pyproject.toml.
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DEPENDABOT = REPO_ROOT / ".github" / "dependabot.yml"

BOUNDED = ["mcp", "web3", "eth-account", "eth-utils"]


def _declared():
    tomllib = pytest.importorskip("tomllib")
    with open(REPO_ROOT / "pyproject.toml", "rb") as fh:
        deps = tomllib.load(fh)["project"]["dependencies"]
    out = {}
    for spec in deps:
        m = re.match(r"\s*([A-Za-z0-9_.\-]+)\s*(.*)", spec)
        out[m.group(1).lower()] = m.group(2).replace(" ", "")
    return out


def _uv_entry():
    text = DEPENDABOT.read_text()
    m = re.search(r'(?ms)^  - package-ecosystem:\s*"uv"\s*$(.*?)(?=^  - |\Z)', text)
    assert m, "dependabot.yml has no uv entry"
    return m.group(1)


def test_dependabot_ignores_mcp_major_updates():
    entry = _uv_entry()
    m = re.search(
        r'(?m)^      - dependency-name:\s*"mcp"\s*\n\s+update-types:\s*\[([^\]]*)\]',
        entry,
    )
    assert m, "the uv entry has no ignore rule for mcp"
    assert '"version-update:semver-major"' in m.group(1)


def test_mcp_ignore_rule_names_the_port_issue():
    text = _uv_entry()
    m = re.search(r'(?ms)^    ignore:\s*$(.*?)dependency-name:\s*"mcp"', text)
    assert m, "the mcp ignore rule is missing"
    assert "#359" in m.group(1), "say why mcp 2.x is ignored and name #359"


def test_mcp_stays_below_2_while_ignored():
    assert re.search(r"<2(\D|$)", _declared()["mcp"]), _declared()["mcp"]


@pytest.mark.parametrize("doc", ["README.md", "CLAUDE.md"])
@pytest.mark.parametrize("name", BOUNDED)
def test_docs_state_the_declared_range(doc, name):
    spec = _declared()[name]
    text = (REPO_ROOT / doc).read_text()
    stated = re.findall(rf"`{re.escape(name)}([<>=!~][^`]*)`", text)
    assert stated, f"{doc} does not state the {name} range"
    assert all(
        s.replace(" ", "") == spec for s in stated
    ), f"{doc} states {name}{stated}, pyproject.toml declares {name}{spec}"
