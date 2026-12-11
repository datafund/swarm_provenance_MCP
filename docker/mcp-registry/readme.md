# Swarm Provenance MCP — Docker MCP Registry

Reference files for submission to the [Docker MCP Registry](https://github.com/docker/mcp-registry).

## Files

| File | Purpose |
|------|---------|
| `server.yaml` | Server metadata: title, description, category, env vars |
| `tools.json` | Pre-populated tool definitions for registry listing |
| `readme.md` | This file |

`tools.json` lists every tool the server registers. The format has no field for a tool that is registered only in some chain modes, so the description of each read-only chain tool ends with `Listed by default; CHAIN_ENABLED=false turns it off.` and the description of each other chain tool ends with `Requires CHAIN_ENABLED=true.` `tests/test_registry_manifest.py` fails when the file and the server's tools differ.

## Chain features

With `CHAIN_ENABLED` unset (the default), the server registers the 5 read-only chain tools: `chain_health`, `verify_hash`, `get_provenance`, `get_provenance_chain` and `lookup_by_storage_ref`. They need no wallet. `CHAIN_ENABLED=true` registers all 10 chain tools, and `CHAIN_ENABLED=false` none. `server.yaml` gives `CHAIN_ENABLED` no default on purpose: a default of `false` would turn the read-only tools off. It lists `CHAIN_ENABLED` and the other chain settings the server reads; the README's Chain Anchoring section describes each one. The write tools and `chain_balance` also need `PROVENANCE_WALLET_KEY`, the private key of a funded wallet. It is the only entry marked `secret: true`. If the registry's format has a separate section for secrets, move `PROVENANCE_WALLET_KEY` there when you submit. Never put a real key in either file. `tests/test_registry_manifest.py` fails when a field of the server's `Settings` is missing from `server.yaml`.

## Submission

To submit this server to the Docker MCP Registry:

1. Fork https://github.com/docker/mcp-registry
2. Copy `server.yaml` and `tools.json` to `mcp-registry/servers/swarm-provenance-mcp/`
3. Open a PR against the upstream repo

## Prerequisites

The Docker image must be published to GHCR first. It is published only from a release tag, after a maintainer approves the push in the `ghcr` environment (see `RELEASING.md`). Pushes to `main` build and test the image but do not publish it.

| Tag pushed | Image tags produced |
|------------|---------------------|
| `v1.2.3` (final release) | `1.2.3`; `1.2` if no higher `1.2.x` final release exists; `latest` if no higher final release exists |
| `v1.3.0rc1` (pre-release) | `1.3.0rc1` only |

The image is available at `ghcr.io/datafund/swarm-provenance-mcp:latest`.
Pin a release with its version, `ghcr.io/datafund/swarm-provenance-mcp:<version>`, for example `:0.3.2`.
