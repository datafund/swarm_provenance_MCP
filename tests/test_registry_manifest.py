"""The Docker MCP Registry manifest lists the tools the server registers.

docker/mcp-registry/tools.json is written by hand. These tests fail when it
and the server's tool registration differ, so the manifest cannot drift.
"""

import json
import re
from pathlib import Path

from mcp.types import ListToolsRequest

import swarm_provenance_mcp.server as server_module
from swarm_provenance_mcp.config import settings

MANIFEST_PATH = (
    Path(__file__).parent.parent / "docker" / "mcp-registry" / "tools.json"
)

# The manifest format has no field for "registered only when chain features
# are enabled", so the description of such a tool ends with this sentence.
CHAIN_MARKER = "Requires CHAIN_ENABLED=true."

# A parameter is written as "<type> (required|optional) — <description>".
PARAMETER_FORMAT = re.compile(r"^(\w+) \((required|optional)\) — \S.*$")


def _manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


async def _registered_tools(monkeypatch, chain_enabled):
    """The tools the server lists, with chain features on or off."""
    monkeypatch.setattr(server_module, "CHAIN_AVAILABLE", chain_enabled)
    monkeypatch.setattr(settings, "chain_enabled", chain_enabled)
    server = server_module.create_server()
    handler = server.request_handlers[ListToolsRequest]
    result = await handler(ListToolsRequest(method="tools/list"))
    return result.root.tools


async def test_manifest_lists_every_registered_tool(monkeypatch):
    registered = [t.name for t in await _registered_tools(monkeypatch, True)]
    listed = [entry["name"] for entry in _manifest()]

    assert len(listed) == len(set(listed)), "a tool is listed twice"
    missing = sorted(set(registered) - set(listed))
    unknown = sorted(set(listed) - set(registered))
    assert not missing, f"registered by the server, not in tools.json: {missing}"
    assert not unknown, f"in tools.json, not registered by the server: {unknown}"


async def test_manifest_marks_the_tools_that_need_chain_features(monkeypatch):
    always = {t.name for t in await _registered_tools(monkeypatch, False)}
    with_chain = {t.name for t in await _registered_tools(monkeypatch, True)}
    chain_only = with_chain - always
    assert always and chain_only

    marked = {
        entry["name"]
        for entry in _manifest()
        if entry["description"].endswith(CHAIN_MARKER)
    }
    assert marked == chain_only


async def test_manifest_parameters_match_the_input_schemas(monkeypatch):
    schemas = {
        t.name: t.inputSchema for t in await _registered_tools(monkeypatch, True)
    }

    for entry in _manifest():
        schema = schemas.get(entry["name"])
        if schema is None:
            continue  # reported by test_manifest_lists_every_registered_tool
        properties = schema["properties"]
        required = set(schema.get("required", []))
        parameters = entry["parameters"]

        assert sorted(parameters) == sorted(properties), entry["name"]
        for name, text in parameters.items():
            where = f"{entry['name']}.{name}"
            match = PARAMETER_FORMAT.match(text)
            assert match, f"{where}: {text!r}"
            assert match.group(1) == properties[name]["type"], where
            assert (match.group(2) == "required") == (name in required), where


SERVER_YAML_PATH = MANIFEST_PATH.parent / "server.yaml"


def _server_yaml_env():
    """The env entries of server.yaml: {name: [lines of the entry]}.

    The file is read line by line: an entry is a two-space indented
    "NAME:" line under "env:", followed by its four-space indented fields.
    """
    entries = {}
    current = None
    in_env = False
    for line in SERVER_YAML_PATH.read_text(encoding="utf-8").splitlines():
        if not line.startswith(" "):
            in_env = line.strip() == "env:"
            current = None
            continue
        if not in_env:
            continue
        match = re.match(r"^  ([A-Z0-9_]+):\s*$", line)
        if match:
            current = match.group(1)
            entries[current] = []
        elif current and line.startswith("    "):
            entries[current].append(line.strip())
    return entries


def _chain_env_names():
    """The environment variable of each setting the chain features read."""
    names = set()
    for field_name, field in type(settings).model_fields.items():
        chain = field_name.startswith("chain_")
        if not (chain or field_name == "provenance_wallet_key"):
            continue
        alias = field.validation_alias
        choices = getattr(alias, "choices", None)
        names.add(choices[0] if choices else field_name.upper())
    return names


def test_server_yaml_declares_the_chain_settings():
    env = _server_yaml_env()
    names = _chain_env_names()

    assert "CHAIN_ENABLED" in names and "PROVENANCE_WALLET_KEY" in names
    missing = sorted(names - set(env))
    assert not missing, f"read by the server, not in server.yaml: {missing}"


def test_server_yaml_marks_the_wallet_key_secret_with_no_value():
    env = _server_yaml_env()

    assert "secret: true" in env["PROVENANCE_WALLET_KEY"]
    assert not [f for f in env["PROVENANCE_WALLET_KEY"] if f.startswith("default:")]
    secret = {name for name, fields in env.items() if "secret: true" in fields}
    assert secret == {"PROVENANCE_WALLET_KEY"}


def test_server_yaml_chain_features_are_off_by_default():
    assert 'default: "false"' in _server_yaml_env()["CHAIN_ENABLED"]
