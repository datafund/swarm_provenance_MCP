# Swarm Provenance MCP — Docker MCP Registry

Reference files for submission to the [Docker MCP Registry](https://github.com/docker/mcp-registry).

## Files

| File | Purpose |
|------|---------|
| `server.yaml` | Server metadata: title, description, category, env vars |
| `tools.json` | Pre-populated tool definitions for registry listing |
| `readme.md` | This file |

`tools.json` lists every tool the server registers. The format has no field for a tool that is registered only when chain features are enabled, so the description of each such tool ends with `Requires CHAIN_ENABLED=true.` `tests/test_registry_manifest.py` fails when the file and the server's tools differ.

## Chain features

The 10 chain tools are registered only when `CHAIN_ENABLED=true`. `server.yaml` lists `CHAIN_ENABLED` and the other chain settings the server reads; the README's Chain Anchoring section describes each one. The write tools and `chain_balance` also need `PROVENANCE_WALLET_KEY`, the private key of a funded wallet. It is the only entry marked `secret: true`. If the registry's format has a separate section for secrets, move `PROVENANCE_WALLET_KEY` there when you submit. Never put a real key in either file. `tests/test_registry_manifest.py` fails when a field of the server's `Settings` is missing from `server.yaml`.

## Submission

To submit this server to the Docker MCP Registry:

1. Fork https://github.com/docker/mcp-registry
2. Copy `server.yaml` and `tools.json` to `mcp-registry/servers/swarm-provenance-mcp/`
3. Open a PR against the upstream repo

## Prerequisites

The Docker image must be published to GHCR first. The image is **automatically rebuilt** on every push to `main` and on version tags:

| Trigger | Tags produced |
|---------|---------------|
| Push to `main` | `latest`, `sha-<7char>` |
| Tag `v1.2.3` | `1.2.3`, `1.2`, `latest`, `sha-<7char>` |

```bash
# Force a publish via version tag
git tag v0.2.0
git push origin v0.2.0
```

The image is available at `ghcr.io/datafund/swarm-provenance-mcp:latest`.
Pin a specific build with `ghcr.io/datafund/swarm-provenance-mcp:sha-<commit>`.
