# AGENTS.md

## Using this package

`swarm-provenance-mcp` is an MCP server that stores small data on Swarm through a `swarm_connect` gateway, downloads it by reference, and registers data hashes on the DataProvenance contract (Base Sepolia by default). It is alpha software. To install, configure and connect it, and for the spending rules, follow the skill in [`skills/swarm-provenance-mcp/SKILL.md`](skills/swarm-provenance-mcp/SKILL.md). For the tool workflows, read the MCP resource `provenance://skills` ([`swarm_provenance_mcp/SKILLS.md`](swarm_provenance_mcp/SKILLS.md)).

Production x402 payments are real USDC on Base mainnet. This server cannot pay x402; it uses the gateway's free tier.

Safe defaults:

1. Start with verification (`download_data`, `lookup_by_storage_ref`, `verify_hash`). It needs no wallet and no payment.
2. Then use the free tier (`PAYMENT_MODE=free`, the default) and the testnet (`CHAIN_NAME=base-sepolia`, the default).
3. Never spend without the user's explicit approval of the amount: no stamp purchase or extension (`purchase_stamp`, `extend_stamp`), no on-chain transaction (`anchor_hash`, `record_transform`, `record_merge_transform`, `set_storage_ref`) and no x402 payment with the Swarm Provenance CLI or SDK.
4. Always set the spending caps before you enable chain writes: `CHAIN_SESSION_BUDGET_ETH`, `CHAIN_MAX_TX_PER_SESSION` and `CHAIN_MAX_FEE_GWEI`.
5. Never put a private key in a command line, in a file in a repository, or in the conversation. `PROVENANCE_WALLET_KEY` belongs in the server's env file, `~/.config/swarm-provenance-mcp/.env` (or the absolute path in `SWARM_PROVENANCE_ENV_FILE`).
6. See the Status and Regulations sections of the skill, including the rule on personal data.

## Working on this repository

Install the development dependencies, then run these before you propose a change:

```bash
uv sync --locked --extra dev
uv run pytest -m "not integration and not docker"
```

The versions come from `uv.lock`. After a change to the dependencies in `pyproject.toml`, run `uv lock` (uv 0.13.14) and commit `uv.lock` too; see `RELEASING.md`.

Run black and ruff on the files you changed (for example `ruff check --select E,F <files>`); see `CLAUDE.md` for the rest.

That `pytest` command runs the unit suite. It never calls the production gateway: `tests/conftest.py` points the run at a closed local port, unless `SWARM_TEST_GATEWAY_URL` names another gateway, and skips the `integration` and `performance` tests unless you pass `--run-integration` or `--run-performance`. Do not run `user-tests/`; it buys real stamps. When Docker is available, also run the Docker tests: `uv run pytest tests/test_docker.py -v -m docker`.

If you change a tool, a prompt or agent-facing text, update `swarm_provenance_mcp/SKILLS.md`, `MCP_usage_ecosystem.md` and the skill in the same change. `tests/test_agent_docs_235.py` checks that the documents name every tool and prompt.

Everything else (architecture, conventions, writing style, the release gate) is in [`CLAUDE.md`](CLAUDE.md).
