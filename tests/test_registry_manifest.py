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

# The manifest format has no field for "registered only in some chain
# modes", so the description of a chain tool ends with one of these sentences:
# the read-only tools are listed unless CHAIN_ENABLED=false, the others only
# with CHAIN_ENABLED=true.
CHAIN_MARKER = "Requires CHAIN_ENABLED=true."
READ_MARKER = "Listed by default; CHAIN_ENABLED=false turns it off."

# A parameter is written as "<type> (required|optional) — <description>".
PARAMETER_FORMAT = re.compile(r"^(\w+) \((required|optional)\) — \S.*$")


def _manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


async def _registered_tools(monkeypatch, chain_enabled):
    """The tools the server lists with CHAIN_ENABLED true, false or unset."""
    monkeypatch.setattr(server_module, "CHAIN_AVAILABLE", chain_enabled is not False)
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
    default = {t.name for t in await _registered_tools(monkeypatch, None)}
    with_chain = {t.name for t in await _registered_tools(monkeypatch, True)}
    read_only = default - always
    chain_only = with_chain - default
    assert always and read_only and chain_only
    assert always < default < with_chain

    def marked(marker):
        return {
            entry["name"]
            for entry in _manifest()
            if entry["description"].endswith(marker)
        }

    assert marked(CHAIN_MARKER) == chain_only
    assert marked(READ_MARKER) == read_only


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


# Settings fields that are not user settings, so server.yaml leaves them out.
# The test checks Settings fields only. SWARM_PROVENANCE_ENV_FILE is read with
# os.environ, not through Settings, and server.yaml leaves it out on purpose:
# it names an env file on the host, and in a container the registry passes
# each setting as its own variable.
NOT_IN_SERVER_YAML = {
    # Identifies the server in the MCP handshake and the User-Agent header.
    "MCP_SERVER_NAME",
    # The server's version, set by the release, not by the user.
    "MCP_SERVER_VERSION",
}


def _settings_env_names():
    """The environment variable of each Settings field (the first alias)."""
    names = set()
    for field_name, field in type(settings).model_fields.items():
        choices = getattr(field.validation_alias, "choices", None)
        names.add(choices[0] if choices else field_name.upper())
    return names


def test_server_yaml_declares_every_settings_field():
    env = _server_yaml_env()
    names = _settings_env_names()

    assert {"CHAIN_ENABLED", "PROVENANCE_WALLET_KEY"} <= names
    assert NOT_IN_SERVER_YAML <= names, "an exclusion is no longer a setting"
    missing = sorted(names - NOT_IN_SERVER_YAML - set(env))
    assert not missing, f"read by the server, not in server.yaml: {missing}"
    unknown = sorted(set(env) - names)
    assert not unknown, f"in server.yaml, not read by the server: {unknown}"


def test_server_yaml_marks_the_wallet_key_secret_with_no_value():
    env = _server_yaml_env()

    assert "secret: true" in env["PROVENANCE_WALLET_KEY"]
    assert not [f for f in env["PROVENANCE_WALLET_KEY"] if f.startswith("default:")]
    secret = {name for name, fields in env.items() if "secret: true" in fields}
    assert secret == {"PROVENANCE_WALLET_KEY"}


def test_server_yaml_leaves_chain_enabled_unset_by_default():
    """Since #312 an unset CHAIN_ENABLED lists the read-only chain tools. A
    default of "false" would be passed by the client and turn them off."""
    fields = _server_yaml_env()["CHAIN_ENABLED"]
    assert not [f for f in fields if f.startswith("default:")]
