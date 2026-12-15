# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository Overview

This is a Model Context Protocol (MCP) server that enables AI agents to manage Swarm postage stamps through a centralized FastAPI gateway. The server provides tools for purchasing, extending, monitoring, and utilizing Swarm postage stamps via natural language interactions.

**IMPORTANT**: This repository is part of the DataFund organization. When referencing repository URLs in documentation, examples, or instructions, always use the DataFund repository: `https://github.com/datafund/swarm_provenance_MCP.git`. Do not use upstream or fork repositories.

## Common Development Commands

### Environment Setup
```bash
# Create and activate virtual environment
python3 -m venv venv
source venv/bin/activate  # Linux/Mac
# venv\Scripts\activate  # Windows

# Install package in development mode
pip install -e .

# Install with development dependencies
pip install -e .[dev]

# Or, as CI does: the exact versions in uv.lock (uv 0.13.14)
uv sync --locked --extra dev

# Configure environment
mkdir -p ~/.config/swarm-provenance-mcp
cp .env.example ~/.config/swarm-provenance-mcp/.env
# Edit it to set SWARM_GATEWAY_URL and stamp defaults
```

### Development Workflow
```bash
# Run the MCP server
swarm-provenance-mcp

# Run tests
pytest

# Format code
black swarm_provenance_mcp/

# Lint code
ruff check swarm_provenance_mcp/

# Run specific test file
pytest tests/test_gateway_client.py
pytest tests/test_integration.py

# Run tests with verbose output
pytest -v
```

### Docker
```bash
# Build image
docker build -t swarm-provenance-mcp .

# Run container (stdio mode)
docker run -i --rm swarm-provenance-mcp

# Run with custom gateway
docker run -i --rm -e SWARM_GATEWAY_URL=https://provenance-gateway.datafund.io swarm-provenance-mcp

# Docker Compose
docker compose build
docker compose run --rm swarm-provenance-mcp

# Run Docker tests (requires Docker daemon)
pytest tests/test_docker.py -v -m docker
```

### Publishing to PyPI

`.github/workflows/publish.yml` publishes `swarm-provenance-mcp` to PyPI with trusted publishing (OIDC); no API token is stored anywhere. The workflow file name `publish.yml` and the environment names `pypi` and `testpypi` are part of the trust configuration on PyPI: renaming any of them stops publishing until PyPI is updated.

- Release: follow `RELEASING.md` (set `version`, merge `development` into `main`, push the tag `vX.Y.Z` on `main`, approve the run in the `pypi` environment). The same tag also publishes the Docker image. The build fails if the tag differs from the built version.
- Dry run: Actions > Publish > Run workflow with "testpypi" checked. It builds, checks and publishes to TestPyPI only.
- Every build runs `twine check --strict` and `scripts/check_dist.py`, which fails on a settings or key file, `.claude/`, `tests/` or `user-tests/` in an archive, a wrong distribution name, a missing command, or a missing `server.py`, `SKILLS.md` or contract ABI. `tests/test_publish.py` covers the script and the workflow.

One-time setup (done for this repository):

1. PyPI pending publisher (Your account > Publishing): project `swarm-provenance-mcp`, owner `datafund`, repository `swarm_provenance_MCP`, workflow `publish.yml`, environment `pypi`. The same on TestPyPI with environment `testpypi`.
2. GitHub environments: `pypi` with required reviewers and deployment limited to tags `v*.*.*`; `testpypi` without the tag rule.
3. Recommended: a tag ruleset for `v*` that only maintainers can bypass.

### Editor settings

The repository commits no `.claude/settings.json` or `.mcp.json`. Put hooks, MCP servers and permissions in per-developer configuration: `.claude/settings.local.json` (gitignored), `~/.claude/settings.json`, or `claude mcp add --scope local|user`. A committed `.claude/**/*.json` (except `*.local.json`), `.mcp.json`, `.cursor/mcp.json` or `.cursor/hooks.json` must not contain a `hooks`, `mcpServers`, `statusLine`, `apiKeyHelper`, `enableAllProjectMcpServers` or `enabledMcpjsonServers` key, a non-empty `permissions.allow`, or a `permissions.defaultMode` other than `"default"`. `tests/test_editor_settings.py` enforces this. See "Editor settings" in README.md.

## Architecture Overview

### Core Components
- **MCP Server** (`server.py`): Main server implementing Model Context Protocol with tool handlers
- **Gateway Client** (`gateway_client.py`): HTTP client for communicating with swarm_connect FastAPI gateway
- **Configuration** (`config.py`): Pydantic-based settings management with environment variable support
- **Chain Module** (`chain/`): Optional on-chain provenance anchoring via DataProvenance smart contract

### Communication Flow
```
AI Agents → MCP Server → Gateway Client → swarm_connect Gateway → Swarm Network
                       → Chain Client  → Base Sepolia RPC → DataProvenance Contract
```

### Chain Module (`chain/`)
On-chain provenance module. Dependencies (web3, eth-account) included in default install. `CHAIN_ENABLED` has three states (`_chain_mode()` in server.py, #312): unset (`None`, the default) is `read`, which lists `READ_CHAIN_TOOLS` (chain_health, verify_hash, get_provenance, get_provenance_chain, lookup_by_storage_ref), builds no chain client at start-up (the read-only client is built on first use by `_chain_reader`, which keeps a built client and remembers a failed build for `READ_ONLY_RETRY_SECONDS`, 60 s, raising the same error at once until then) and ignores `PROVENANCE_WALLET_KEY` (write tools and chain_balance answer `CHAIN_WRITES_OFF_TEXT`); `true` is `full`, unchanged (wallet client, start-up contract check, all chain tools); `false` is `off`. A key alone never enables writes. `tests/conftest.py` runs tests with `chain_enabled=False` unless a test sets it, and fails any test that reaches pypi.org or a chain-preset RPC host.
- `chain/__init__.py` — Import guard (`CHAIN_AVAILABLE` flag)
- `chain/client.py` — High-level facade (anchor, verify, transform, merge_transform, access, set_storage_ref, lookup_by_storage_ref). Every write goes through `_send_transaction`. It holds a per-wallet `threading.Lock`, keyed by chain id and address, from the `pending` nonce read until `send_raw_transaction` returns. The receipt wait runs outside the lock. The lock works only inside one process
- `chain/provider.py` — Web3 RPC connection management (includes `localhost` preset for local hardhat). Liveness probe runs state methods, not just `eth_chainId`; `is_transport_error()` classifies endpoint-unavailable errors (429/502/503/504, timeouts, `-32011`). For `base-sepolia` and `base` the chain id is pinned to the preset: an RPC reporting another id is refused at start-up (`ChainIdMismatchError`, the server will not start) and again right before every signature; only `localhost` with a custom RPC auto-detects. Every endpoint (primary or fallback) is also checked once before its first read (`ensure_chain_id`, cached per Web3 instance; any mismatch, e.g. from a write's pre-sign check, evicts the endpoint so later reads re-check and are refused). A fallback on the wrong chain is logged at WARNING and, if every fallback is, `ChainIdMismatchError` is raised instead of a retryable "unavailable". Deliberate asymmetry: a primary that changes chain mid-session makes writes refuse without failing over, while `health_check` fails over to a correct fallback; do not "fix" writes to fail over on a mismatch. Testnet/mainnet labels, the MCP instructions and funding hints come from the effective chain id; `TESTNET_CHAIN_IDS`/`is_testnet_chain_id()` in `chain/provider.py` is the single source for testnet decisions
- `chain/wallet.py` — Private key loading and transaction signing
- `chain/contract.py` — DataProvenance contract wrapper (build_*_tx, read methods, event queries, v2 state reads, storageRef support, feature detection)
- `chain/event_cache.py` — In-memory cache for DataTransformed and DataMerged events (singleton per chain+contract, incremental scans)
- `chain/models.py` — Pydantic models (AnchorResult, ChainProvenanceRecord, etc.)
- `chain/exceptions.py` — Standalone exception hierarchy (ChainError base)
- `chain/abi/DataProvenance.json` — Contract ABI

### Available MCP Tools

#### Swarm Gateway Tools
- `purchase_stamp` - Create new postage stamps (response includes propagation timing)
- `get_stamp_status` - Retrieve detailed stamp information (includes utilization + propagation data)
- `list_stamps` - List local stamps with access mode (shared/owned/pool) and propagation status. By default only the 5 usable stamps with the most time left (`_top_usable_stamps`, sorted by `_time_left`) and a count line; `all: true` lists every stamp in gateway order. Hints and `_next` always use the full list. `expectedExpiration` in the gateway format `YYYY-MM-DD-HH-MM` (UTC) is printed as ISO 8601 with `Z` by `_expiry_text` (list_stamps, get_stamp_status, check_stamp_health, extend_stamp baseline); other values print through `_gw` as before (#312)
  Stamps have `accessMode`: `"shared"` (public, any gateway user), `"owned"` (registered to the x402 wallet that paid for it) or `"pool"` (gateway inventory). This server sends no wallet, so the gateway refuses its uploads to `owned` and `pool` stamps; MCP_INSTRUCTIONS, the `stamp-management` prompt and the `list_stamps` hint say so. `list_stamps` labels each stamp with `_stamp_readiness`, the rule `health_check` uses: `Usable`, `Not usable by this server` (pool, owned, other access mode), `Not usable yet` (pending), `Cannot become usable` (lasting `unusableReason`, named only from the known set) or, for a usable or pending stamp without a valid batch ID, `Cannot be used: the batch ID is not in the expected format`. Its `_next` follows health_check's order (`upload_data`, then `check_stamp_health`, then `purchase_stamp`) with the same recommendation texts. A stamp list that is unknown (the answer or its `stamps` value is not the expected type, or no entry is an object) or incomplete (some entries are not objects, or a usable or pending stamp has no valid batch ID, and no other stamp is usable or pending) never leads to `purchase_stamp`: `list_stamps` gives `_next: health_check` and `health_check` gives `_next: list_stamps`, and both texts say to stop and report it if the answer repeats (`TestListStampsBranchHintsAgree`, which also checks that list_stamps and health_check give the same `_next`). The public-only hint needs every stamp to be `shared`.
- `extend_stamp` - Extend stamp duration
- `upload_data` - Upload data to Swarm (max 4KB). Optional `sign: "notary"` makes the gateway sign the data; check `get_notary_info` first. With notary, `data` must be a JSON object with a top-level `data` field (`{"data": {...}, "signatures": []}`), or the gateway returns 400 `INVALID_DOCUMENT_FORMAT`; objects and arrays nested deeper than the gateway's limit return 400 `JSON_TOO_DEEP` (the depth is measured on the whole document, the `{"data": ...}` envelope included); a disabled notary returns 400 `NOTARY_NOT_ENABLED` or 400 `NOTARY_NOT_CONFIGURED`. `sign: "notary"` adds these 400 refusals to the errors of any upload. A signing failure inside the gateway returns 500. The signed document is stored as `application/json`, so the result labels the size "before signing". The gateway's upload answer is `reference`, `message`, `expires_at` and `timing`, with no signature fields: the result says the signature was requested and not confirmed by the tool, and shows no signer (`tests/test_upload_notary_result.py`)
- `download_data` - Download data from Swarm by Swarm reference, with a reference check for single-chunk content
- `check_stamp_health` - Diagnose stamp upload readiness with errors/warnings and propagation timing
- `get_wallet_info` - Node wallet address and BZZ balance (debug, may be removed)
- `get_notary_info` - Check notary signing service availability
- `health_check` - Gateway connectivity status. Unless `UPDATE_CHECK=false`, it adds `_update: swarm-provenance-mcp X is available (running Y). Update with: uvx swarm-provenance-mcp@latest` when PyPI has a newer final release (`update_check.py`: 2 s per socket operation and a 3 s wall-clock `DEADLINE` for the whole check, DNS and body included, enforced by waiting for a daemon worker thread and by a check in the body loop; no redirects, 2 MB cap, strict final-release version pattern, so a running development or release-candidate build never gets a notice; in-process cache 24 h on success and 1 h on failure, a timeout included; any failure adds nothing)

#### Chain Tools (read-only ones by default; all with `CHAIN_ENABLED=true`)

| Tool | Wallet Key | Gas | Description |
|------|-----------|-----|-------------|
| `chain_health` | not needed | no | Probe RPC with the state methods a write needs (`eth_chainId`, `eth_gasPrice`, `eth_getTransactionCount`) |
| `chain_balance` | **required** | no | Check wallet ETH balance with funding guidance |
| `verify_hash` | not needed | no | Check if a data hash is registered on-chain |
| `get_provenance` | not needed | no | Retrieve full on-chain provenance record |
| `get_provenance_chain` | not needed | no | Follow transformation lineage tree bidirectionally (state reads on contracts with `getTransformationLinks`, event logs on contracts without it; works on deployments v3 and v4, see #296) |
| `anchor_hash` | **required** | **yes** | Register a data hash (SHA-256 of the data) on-chain (optional `storage_ref`, the Swarm reference, for bidirectional lookup) |
| `record_transform` | **required** | **yes** | Record data transformation, link the original data hash → new data hash |
| `record_merge_transform` | **required** | **yes** | Record N-to-1 merge transformation (2–50 source data hashes → new data hash) |
| `set_storage_ref` | **required** | **yes** | Attach a Swarm reference to an existing record (set-once, owner-only) |
| `lookup_by_storage_ref` | not needed | no | Reverse lookup: Swarm reference → data hash + full provenance record |

Blockchain dependencies (web3, eth-account) are included in the default install. The read-only tools are listed by default; set `CHAIN_ENABLED=true` to list the write tools and `chain_balance` too, and `CHAIN_ENABLED=false` to list no chain tools. Read-only tools (`verify_hash`, `get_provenance`, `get_provenance_chain`, `lookup_by_storage_ref`, `chain_health`) work without `PROVENANCE_WALLET_KEY` by creating a temporary provider + contract for direct contract reads. Write tools (`anchor_hash`, `record_transform`, `record_merge_transform`, `set_storage_ref`) and `chain_balance` require a funded wallet. Default RPC is `https://sepolia.base.org` (public, no API key needed); override with `CHAIN_RPC_URL`. The only version probe is `supports_transformation_links()`, which calls `getTransformationLinks`. On contracts with that function, traversal reads the `TransformationLink` state; on contracts without it, lineage uses the event-log path. `supports_storage_ref()` exists, but nothing calls it. `ChainClient.get()` takes the storageRef from the record layout: an 8-field record has one (v3 and v4). Record reads work on deployments v3 and v4; on deployments v1 and v2 they fail (#296). `set_storage_ref` runs no version check, and `setStorageRef` is only on v4.

Contract version names: in code, "v2" (`_supports_v2`, `supports_transformation_links()`) means "has `getTransformationLinks`". The deployment names in user-facing docs are v1 to v4, as in the contract repository (README "Contract versions"; the `base-sepolia` preset is v4). Do not document record reads on contract v1 or v2 as working until #296 is fixed.

### Dependencies Architecture
- **MCP Framework**: Uses `mcp>=1.26,<2` for protocol implementation (mcp 2.x breaks `@server.list_tools()`)
- **HTTP Client**: Uses `requests>=2.31.0,<3` for gateway communication
- **Data Validation**: Uses `pydantic>=2,<3` and `pydantic-settings>=2,<3` for settings and request validation
- **Configuration**: Uses `python-dotenv>=1,<2` for environment management
- **Chain**: Uses `web3>=7,<8`, `eth-account>=0.13,<0.14` and `eth-utils>=5,<6` (bounded: a new release can change signing or hashing)
- **Lockfile** (`uv.lock`, #329): exact versions with hashes for Python 3.10 and later, all extras and the `ci` dependency group (`pip-audit`, Python 3.11 and later only). The published wheel keeps the ranges. CI installs with `uv sync --locked` (uv 0.13.14, `astral-sh/setup-uv`), so a stale lock fails CI; `publish.yml` runs `uv lock --check`; the `Dockerfile` installs from a `uv export` with `pip install --require-hashes`. Only `install-smoke` installs from the ranges (`pip install .`), on purpose. The security-audit job runs `pip-audit --locked` on a `pylock.toml` export and fails on a finding; `safety` was removed from the `security` extra (it pins `filelock<4`, and the advisory fixes are in 4.x). Run `uv lock` after changing dependencies or the version. `tests/test_lockfile_329.py` checks the lock, the workflows (no unpinned `pip install`), the Dockerfile and Dependabot. How to update: `RELEASING.md`, "The lockfile (uv.lock)"
- Every third-party import must be declared in `pyproject.toml`, and `mcp`, `web3`, `eth-account`, `eth-utils` and `pydantic-settings` must keep an upper bound; `tests/test_install_and_release_safety.py` enforces both

### Testing Strategy
- **Gateway Client Tests** (`test_gateway_client.py`): Mock-based testing of HTTP client
- **Tool Execution Tests** (`test_tool_execution.py`): Handler-level tests for all MCP tools including chain tools, with mocked chain_client/CHAIN_AVAILABLE. Covers insufficient funds handling, event-based chain traversal, already-registered reverts, duplicate transformation detection, and proactive health_check balance warnings.
- **Tool Definition Tests** (`test_tool_definitions.py`): Validates tool schemas, required parameters, and registration consistency
- **Integration Tests** (`test_integration.py`): End-to-end MCP tool testing
- **Performance Tests** (`test_performance_regression.py`): Handler response time and concurrency regression tests, plus resource-leak checks. Tests that assert on wall-clock time carry the `performance` marker and are skipped unless `--run-performance` is passed, because machine load makes them fail at random. The `performance-tests` job in `.github/workflows/regression_tests.yml` passes the flag. Mark any new wall-clock test in `test_performance_regression.py` `performance`; `tests/test_performance_marker_gating.py` enforces this for that module only, because the job runs only that module. The same file also fails when a marker registered in `pyproject.toml`, or selected with `-m` in a workflow, `run_regression_tests.py`, `pyproject.toml` addopts, `TESTING.md`, `README.md` or `CLAUDE.md`, is carried by no test. Security and timeout guards in other modules that assert on wall-clock time with generous bounds stay unmarked and run in the default suite: the ReDoS linearity checks in `test_redact_logs.py` and `test_redact_tool_output.py`, and the startup budget check in `test_contract_verification.py`
- **User Tests** (`user-tests/`): Live end-to-end UX audit against a real gateway and blockchain (not run in CI). It buys real stamps, so it refuses to start unless `SWARM_GATEWAY_URL` is set in the environment or the env file, and refuses the production gateway unless `SWARM_TEST_ALLOW_PRODUCTION=1` is also set in the environment, not in the env file
- **Production gateway guard** (`tests/conftest.py`): the test run forces `SWARM_GATEWAY_URL` to `SWARM_TEST_GATEWAY_URL` (default: a closed local port), skips `integration` tests unless `--run-integration` is passed and `performance` tests unless `--run-performance` is passed, and fails any test that sends a request to the production gateway. It fails closed: if `SWARM_TEST_GATEWAY_URL` names the production gateway, pytest stops with a usage error unless `SWARM_TEST_ALLOW_PRODUCTION=1` is also set in the environment, not in the env file. `tests/gateway_guard.py` decides which URLs count as production, and `tests/test_production_gateway_defaults_280.py` checks that no test fixture, `__main__` block or script falls back to production
- **Release gate**: `.github/workflows/tests.yml` (unit tests, fresh-install stdio smoke, image stdio smoke) runs on PRs and pushes to `main`/`development` (the image is built and started, never pushed). `docker-publish.yml` runs only for a pushed `v*.*.*` tag: it calls `tests.yml`, then its push job waits for approval in the `ghcr` environment and rebuilds the image for amd64 and arm64 from the tagged commit (arm64 is built but not started; a buildx cache entry is reused only if one is available to the tag, otherwise it builds without one); major.minor moves only to the newest final release in that series and `latest` only to the newest final release; `scripts/mcp_stdio_smoke.py` is the stdio `initialize` + `tools/list` + `resources/read provenance://skills` check
- **Pinned workflow actions**: every remote `uses:` in `.github/workflows/` names a full 40-character commit SHA, followed by a `# vX.Y.Z` comment. `tests/test_workflow_action_pins.py` fails on a tag or branch reference. `.github/dependabot.yml` opens weekly update PRs for the pins, and for `uv.lock`, against `development`. Dependabot reads that file from `main`, so it starts after the next release
- **Async Support**: Uses `pytest-asyncio` for async test execution
- **Mocking**: Uses `pytest-mock` and `unittest.mock` for external dependency mocking

## Configuration Management

### Environment Variables
Read from the process environment, then an env file. The env file is never taken from the working directory: it is `SWARM_PROVENANCE_ENV_FILE` if set (must be an absolute path to an existing file), else `~/.config/swarm-provenance-mcp/.env` (or under `$XDG_CONFIG_HOME`). Unknown keys are ignored (`extra="ignore"`). pydantic-settings v2 ignores `Field(env=...)`: a variable name that differs from the field name needs `validation_alias`. `tests/test_config_loading.py` checks every documented name.
- `SWARM_PROVENANCE_ENV_FILE`: Explicit env file path
- `SWARM_GATEWAY_URL`: Gateway endpoint (default: `https://provenance-gateway.datafund.io`). Validated in `Settings` and stored stripped of surrounding whitespace: `http`/`https` with a host and a valid port if one is given, else start-up fails; plain http to a non-loopback host logs a WARNING and adds a `health_check` recommendation (`is_plain_http_remote`). `gateway_client._GatewaySession` drops `ORIGIN_BOUND_HEADERS` (`X-Payment-Mode`) on a cross-origin redirect
- `DEFAULT_STAMP_DURATION_HOURS`: Default stamp duration in hours, minimum 24 (default: `25`)
- `DEFAULT_STAMP_SIZE`: Default stamp size — `small`, `medium`, or `large` (default: `small`)
- `PAYMENT_MODE`: Gateway payment tier: `free` for the rate-limited free tier, or empty for no `X-Payment-Mode` header (default: `free`). Stripped and lower-cased; any other value fails at start-up
- `MCP_SERVER_NAME`: Server identification (default: `swarm-provenance-mcp`)
- `MCP_SERVER_VERSION`: Server version (default: `0.3.2`)
- `CHAIN_ENABLED`: Chain tools (default: unset). Unset lists the read-only chain tools, `true` lists all of them (writes also need `PROVENANCE_WALLET_KEY`), `false` lists none. An empty value counts as unset
- `UPDATE_CHECK`: Let `health_check` ask pypi.org for a newer release (default: `true`)
- `CHAIN_NAME`: Blockchain network (`base-sepolia`, `base`, or `localhost`, default: `base-sepolia`)
- `PROVENANCE_WALLET_KEY`: Private key for chain transactions (hex, with or without 0x). Unset or empty means read-only mode. A key that is set but invalid is not read-only mode: start-up logs an ERROR (without the key) and starts with writes disabled (`_chain_init_error = WALLET_KEY_INVALID_REASON`, fix text in `_chain_init_fix`), reported by the write tools, `chain_health` and `health_check`. Use each key in one server process only: the nonce lock does not span processes, so two servers that sign with the same key can pick the same nonce (#254)
- `CHAIN_RPC_URL`: Custom RPC endpoint (uses chain preset if not set)
- `CHAIN_RPC_URLS`: Comma-separated fallback RPC URLs, tried in order after `CHAIN_RPC_URL`
- `CHAIN_CONTRACT`: Custom DataProvenance contract address (uses chain preset if not set); `CHAIN_CONTRACT_ADDRESS` also accepted, `CHAIN_CONTRACT` wins
- `CHAIN_EXPLORER_URL`: Custom block explorer URL (uses chain preset if not set)
- `CHAIN_GAS_LIMIT`: Explicit gas limit for chain transactions (skips estimation if set)
- `CHAIN_MAX_FEE_GWEI`: Fee cap per gas (`maxFeePerGas`). Fee fields are set explicitly and a write is refused when the current fee is above the cap (default: `0.5` on mainnet, `10` on testnets)
- `CHAIN_SESSION_BUDGET_ETH`: Worst-case spend allowed per server session; each transaction reserves `gas limit x max fee` plus the L1 data fee allowance, and is charged its actual cost (L2 gas plus the receipt's `l1Fee` on Base) once mined (default: `0.002` on mainnet, `0.05` on testnets)
- `CHAIN_L1_FEE_ALLOWANCE_ETH`: L1 data fee reserved per transaction on top of L2 gas (default: `0.000001`, about 100x the ~1e-8 ETH measured on Base mainnet on 2026-10-21; L2 gas there was 1e-6 to 3e-5 ETH per transaction)
- `CHAIN_MAX_TX_PER_SESSION`: Chain transactions allowed per server session (default: `20` on mainnet, `500` on testnets)
- `CHAIN_REQUIRE_CONFIRM`: Require a confirmed quote on gas-spending tools. Without `confirm: true` and a matching `quote_id` they send nothing and return a quote of the exact action (arguments, fee cap, remaining budget) with a `quote_id`: an HMAC over the tool and its validated arguments under a per-process key, single use, valid 10 minutes (default: mainnet only — any chain id other than 84532, 11155111, 31337 or 1337 counts as mainnet)
- `MAX_STAMP_DURATION_HOURS`: Maximum `duration_hours` for `purchase_stamp` / `extend_stamp` (default: `8760`)

### Settings Management
The `config.py` module uses Pydantic Settings for type-safe configuration with automatic environment variable loading and validation. `load_settings()` turns a refused setting into `ConfigurationError`, whose message names each variable and its rule but never the value (a URL can carry credentials), and start-up ends with that one line instead of a pydantic traceback. For a setting that can hold a secret (`SWARM_GATEWAY_URL`, `CHAIN_RPC_URL`, `CHAIN_RPC_URLS`, `PROVENANCE_WALLET_KEY`; `SECRET_SETTING_RULES` in `config.py`), the rule text comes from `config.py` only, never from pydantic's message or context, which can quote the value. Other settings keep pydantic's rule text. These four settings are left out of `repr(settings)`. `ConfigurationError` and the start-up `SystemExit` are raised outside the `except` block, so pydantic's error, whose repr quotes the value, is not in their `__context__`. The chain start-up and contract re-check log lines mask every configured and in-use RPC URL, also one without a scheme, through `_rpc_log_text`, which uses `_mask_rpc_text` like the tool results (`tests/test_startup_secret_errors.py`).

## Development Patterns

### Error Handling
- Comprehensive error handling for HTTP requests with user-friendly messages
- Proper MCP error responses with structured error information
- Request timeout handling and retry logic in gateway client
- The gateway client raises `GatewayAnswerUnreadable` (an `InvalidJSONError` subclass) for every answer whose body arrived but cannot be read or parsed. For the write tools, `_is_ambiguous_write_error` in `server.py` treats it as "outcome unknown" (`retryable: false`) when its status is below 400 (2xx or a final 3xx) or unknown, never as a failure to retry; read tools report it as `retryable: true`
- RPC failover: public `ChainClient` methods are wrapped in `@_rpc_failover` — on a transport error they switch to the next healthy RPC, rebind the contract, and re-run. Never re-runs once `send_raw_transaction` was attempted (`ChainTransactionError.broadcast`). With no usable fallback they raise `ChainConnectionError` (reported `retryable: true`)
- Spending limits (`chain/spend.py`, `SpendGuard`): `ChainClient._send_transaction` sets explicit fee fields within `CHAIN_MAX_FEE_GWEI` (priority fee from `eth_feeHistory`, default 0.001 gwei, not web3's 1 gwei fallback) and reserves the worst-case cost (L2 gas plus L1 allowance) against the session budget and transaction count before signing; a node-rejected broadcast releases it. A refusal raises `ChainSpendLimitError` (never failed over, reported `retryable: false`). Multi-transaction operations (`record_transform` with `restrict_original`) hold all their slots up front via `hold_transactions()` / `using_hold()`; if the second transaction still fails the tool returns `isError: true` with the first tx hash. Gas-spending tools take `confirm` + `quote_id`; when confirmation is required (mainnet by default) the quote is bound to the exact arguments (`_spend_confirmation` in `server.py`). All tools carry MCP `ToolAnnotations` (`TOOL_ANNOTATIONS` in `server.py`); tools that spend funds are marked destructive and non-idempotent
- Write confirmation: before the first transaction `ChainClient.verify_contract()` requires DataProvenance code at the configured address (`eth_getCode` plus function selectors; also run at start-up through each RPC with a 5 s budget per endpoint — an endpoint answering "no code" is outvoted by one on the same chain that has the code, and the client switches to it — where a failure disables the write tools, which report why in their errors, `health_check` and `chain_health`, and re-check before each write). After each write the receipt must contain the expected event from the contract address (`DataProvenanceContract.receipt_has_event()`); a status-1 receipt without it raises `ChainTransactionError` instead of reporting success. `str(ChainTransactionError)` includes its `tx_hash`
- Log hygiene: RPC URLs can carry API keys in the path or query. Log lines show hosts only: `redact.url_host()` for URLs, `redact.redact_urls()` for exception text from web3/requests calls (it cuts every URL to scheme, host and port). The gateway URL is logged and shown in `health_check` through `redact.url_without_userinfo()` (scheme, host, port and path; no `user:password@`, query or fragment). Request errors from `SwarmGatewayClient` never include the gateway URL's credentials, query or fragment: whenever the URL contains `@`, `?` or `#`, the error text is rebuilt from the exception class, known requests and urllib3 phrases, and the request URL without credentials, query or fragment (`<gateway>` when the host cannot be read cleanly), and the original HTTP error is not chained
- Chain-specific error handling: insufficient funds detection with faucet/bridge guidance, "already registered" revert catch, duplicate transformation detection via state read (v2) or event cache (v1), proactive balance warnings in health_check

### Agent Guidance (MCP Design Guidelines)
- **Adaptive health_check**: Returns `ready` boolean, `_recommendations`, `_gateway`, and contextual `_next` based on stamp availability. Only usable stamps this server can write to count toward `ready`: `accessMode` `shared` or absent. `pool` and `owned` stamps are refused by the gateway for this server, which sends no wallet (`_writable_stamp_counts`, built on the per-stamp `_stamp_readiness`, in `server.py`). A writable stamp that is not usable yet, with no lasting `unusableReason` (expired, expiring_soon, full, invalid_depth, unreadable; `not_found` unless `secondsSincePurchase` is an int from 0 to 179 or cannot be read), counts as pending: the recommendation names it and `_next` is `check_stamp_health`, never `purchase_stamp`, so the agent does not buy a duplicate. Each stamp branch's recommendation and `_next` agree (`TestHealthCheckBranchHintsAgree`). A malformed gateway value never leads to `_next: purchase_stamp` when the valid answer would not. A stamp list that is not a list of objects is "unknown", and one with unreadable entries is "incomplete" (`_stamp_list`; a usable or pending stamp without a valid batch ID counts as unreadable, `_writable_stamp_counts`); `health_check` then gives `_next: list_stamps`. A non-bool `can_upload` and a non-bool, non-null `usable` lead to `check_stamp_health`. An access mode the gateway does not document also leads to `check_stamp_health`, and the recommendation names the batch IDs. If none of those stamps has a valid batch ID, no ID is named and the result does not recommend a purchase: `list_stamps` gives `_next: health_check` and `health_check` gives `_next: list_stamps`. If the same answer repeats, stop and report it to the gateway operator. `TestHostileFieldMatrix` checks this rule at every position
- **Response hints**: All success responses append `_next: <tool>` and `_related: <tools>` guiding agents to the logical next step. `_format_hints` drops `chain_balance` and the write tools (a `_next` among them becomes `health_check`) in read mode, and in full mode unless `_writes_offered()`: a wallet client (`chain_client`) exists. Without one in full mode (no key, an invalid key, a failed contract check or client build) `list_tools` keeps them listed and prefixes their descriptions with `WALLET_KEY_UNSET_TEXT`, `WALLET_KEY_INVALID_TOOL_TEXT` or `WRITES_UNAVAILABLE_TEXT` (#338). After a failed wallet `ChainClient` build at start-up (a key set, no `_chain_init_error`; nothing retries the build), the exception is kept in `_chain_client_build_error` and `health_check` says `(writes unavailable)` with `WRITE_CLIENT_WALLET_FAILED_TEXT` when `_is_wallet_build_error` (a `ChainConfigurationError` naming the wallet or private key) or `WRITE_CLIENT_BUILD_FAILED_TEXT` (RPC and chain settings) otherwise, a matching recommendation, and the error through `_client_build_error_text` (`_exc_text`, or only the class name when the text contains the key), not the no-wallet text. `_log_client_build_failure` logs the same state at start-up (a wallet error without its text)
- **Record status** (#338): `verify_hash`, `get_provenance`, `get_provenance_chain` and `lookup_by_storage_ref` print the status as `Status: <name> (on-chain record status)` and never claim the data is live or accessible. The first three print `Swarm reference: <ref>`, `none recorded`, or `not supported by this contract version` (`ChainProvenanceRecord.storage_ref_supported` is False for a 7-field record) through `_swarm_reference_line`, and offer `download_data` only when `_has_swarm_reference` (64 hex). `tests/test_provenance_status_338.py`
- **Structured errors**: All error responses include `retryable: true|false` and `_next` recovery hint
- **Typo correction**: Unknown tool names get Levenshtein-based "Did you mean?" suggestions
- **MCP Prompts**: 4 workflow prompts (`provenance-upload`, `provenance-verify`, `stamp-management`, `provenance-chain-workflow`) registered via `@server.list_prompts()` / `@server.get_prompt()`
- **MCP Resources**: `provenance://skills` resource (SKILLS.md content) via `@server.list_resources()` / `@server.read_resource()`. `SKILLS.md` lives in the package (`swarm_provenance_mcp/SKILLS.md`, declared as package data) and is read with `importlib.resources`, so non-editable installs and the Docker image serve it
- **Gateway status**: health_check reports swarm_connect gateway connectivity in `_gateway` field
- **Insufficient funds**: `_is_insufficient_funds_error()` and `_format_insufficient_funds_error()` provide faucet/bridge URLs
- **Payment required (HTTP 402)**: `_raise_with_detail` raises `PaymentRequiredError` (a `requests.HTTPError` subclass) with `payment_info` from `parse_payment_required()`, which takes the x402 payment request (`x402Version`, `accepts`, `error`) from a `PAYMENT-REQUIRED` header that decodes to a JSON object and offers payment options first (x402 v2 clients do the same), then from the body's top level, then from `detail`. A header without options is only the last fallback, as before #275. `code` and `freeTier` are the gateway's own fields and come from the body first. A header that does not decode (bad base64, not JSON, not an object, over 8192 characters) is ignored. `x402_versions` lists the validated versions of every part with payment options (`[1, 2]` in dual mode). `format_payment_required` names them only when a version other than v1 is offered, so a v1-only 402 reads exactly as before (`TestGoldenV1Payment402`). For v2 entries it shows `amount` first and the description from the top-level `resource`. Empty or non-JSON bodies are tolerated. `purchase_stamp`, `upload_data` and `extend_stamp` return `format_payment_required()` with `retryable: false`. Amounts are atomic units; only the known USDC contracts (6 decimals) are converted. Paid x402 is not supported, so the options never offer it. `_paid_elsewhere_line(action)` adds one fixed line after the "not supported" sentence (#279): for a similar operation, run from start to end outside this server, it names the CLI (`swarm-prov-upload --gateway-url <gateway URL> --x402 upload --file <path>`, so the same gateway is paid, with a clause pointing to the CLI's docs/x402-setup.md for network and wallet) and the SDK (`@datafund/swarm-provenance`, with `gatewayUrl` set to `<gateway URL>` and a clause to set the payment network to the gateway's network, whose format differs between SDK releases (0.6.1 on main takes a CAIP-2 `network` plus `v1Network`; development also takes `'base'` or `'base-sepolia'`), so the line names no SDK values; the placeholder stays because the configured URL may hold secrets); for `extend_stamp` it names only the CLI (`stamps extend`, `--duration-hours <hours>`, with the clause that the released CLI 0.12.0 cannot pay for an extension, so install the CLI from its development branch: v0.12.0's `stamps extend` requires `--amount` and has no x402 client), because the SDK has no extend method. It never hands the agent back to this server's tools
- **Provenance lineage**: `get_provenance_chain` uses state reads (`getTransformationLinks`/`getTransformationParents`) on contracts with `getTransformationLinks`, and `DataTransformed` event logs on contracts without it, for bidirectional traversal from any node. The traversal works on deployments v3 and v4; on deployments v1 and v2 it fails (#296). Events are cached in-memory (`chain/event_cache.py`): full scan on first call, incremental scans on subsequent calls (<1s vs ~20s). Also scans `DataMerged` events for merge traversal. `ChainClient.get_provenance_chain` returns a `ProvenanceChain` (a list of `ChainProvenanceRecord` with `failed`, `scan_note`, `unexpanded` and `complete`). A non-transport read error does not end the call: the node goes into `failed` with a fixed label plus the exception class name (never the exception text). This includes the root's child-link and parent reads. Transport errors, a chain id mismatch and an error reading the root record still raise, so failover works. Each record carries `parents`, `expanded` (False when `max_depth` cut off a neighbour that no other path reached) and `read_error`. A failed event index build sets `scan_note`, because the per-node fallback covers only the last 50,000 blocks and no merges; the per-node path used when `deploy_block` is unknown is not flagged. The tool output starts with an `INCOMPLETE` banner (built outside the 32 KB entry cap) that names those data hashes and ends with a `Retry:` line, sets `_next: get_provenance_chain`, and prints edges as `parent_hash -> child_hash`.
- **Swarm references on-chain**: contract v3 and v4 support bidirectional linking between data hashes and Swarm references (the contract's storageRef field). Agent-facing text uses two fixed terms (#312): "data hash" (the SHA-256 of the data; `data_hash` in `anchor_hash`, `verify_hash`, `get_provenance`, `get_provenance_chain` and `set_storage_ref` (old name `swarm_hash` in the first four, a deprecated alias accepted by `data_hash_argument`), `original_hash`, `new_hash`, `source_hashes`) and "Swarm reference" (what `upload_data` returns; `storage_ref`, `reference`). Never "Swarm hash"; `tests/test_agent_text_312.py` checks this. Tool output follows the same terms (#315): "Swarm reference:" labels and headlines (no "storage reference"; the last two "Storage Ref:" lines, in `verify_hash` and `get_provenance`, go when #341 for #338 is merged, and `EXEMPT_UNTIL_341` in the test allows them until then), "Data Hash:" labels and "data hash" headlines, and `NOT_FOUND_KEY_HINT` on the not-found answers of `verify_hash`, `get_provenance` and `get_provenance_chain` (a record anchored with CLI 0.14.0 or earlier may be keyed by its Swarm reference; the CLI's development help, from CLI#327, calls the key the data hash); `tests/test_hash_terms_output_315.py` scans `server.py` strings and the chain docstrings. `anchor_hash` accepts optional `storage_ref`, with or without `owner` (with `owner` it uses the 4-param `registerDataFor` overload and the receipt must contain `StorageRefLinked`). `anchor_hash` applies the SDK's input rules before any quote or transaction (`_check_anchor_inputs` in `server.py`): no zero `data_hash`, no zero `owner`, no `owner` equal to the wallet, no mixed-case `owner` with a bad EIP-55 checksum, no `storage_ref` equal to `data_hash`, and no all-zero `storage_ref` (the contract would register without linking). `data_type` (and `new_data_type` of `record_merge_transform`) goes through `_check_data_type`: a string, not empty or whitespace only, at most 64 characters and 64 UTF-8 bytes, as the SDK's `validateDataType` and the contract require. An already-registered record of the expected owner is success only when it links the requested `storage_ref`. `set_storage_ref` attaches a ref post-hoc (set-once); `setStorageRef` is only on contract v4. `lookup_by_storage_ref` does reverse lookup.
- Helper functions: `_format_hints()`, `_format_error()`, `_is_retryable_error()`, `_suggest_tool_name()`
- **Untrusted content** (`untrusted.py`): text anyone can write (Swarm downloads, stamp labels, on-chain `dataType` and transformation descriptions) must never sit bare next to the hints. Multi-line content goes through `fence()` (nonce markers, warning line, 16 KB cap, control/bidi characters escaped); short third-party fields through `quote()` (single line, 200-char cap) plus `QUOTED_NOTE`; gateway fields through `one_line()` / `_gw()` when printed. `gateway_client` also flattens (no escaping) and caps every string in every JSON body it returns (`_clean_strings`), so fields added later cannot carry a line break; printing sites escape once. Chain code that puts exception text in a tool result uses `_exc_text(e)`, not `str(e)`: it masks RPC URLs, flattens the text to one line and caps it at `MAX_EXCEPTION_CHARS` (300). `_format_error()` and the fence body mark hint-like lines as quoted, matching on an NFKD + confusables fold so homoglyph keys and colons are caught. `download_data` returns the summary and hints as the first content block and the fenced content as a second block. Binary downloads are described (size, SHA-256), never dumped. The summary ends with one `Reference check:` line (`_reference_check` in `server.py`, `chunk_address` in `bmt.py`): content of at most 4096 bytes whose single-chunk BMT address equals a 64-hex reference is `verified`; every other case is `not checked` with its reason (the content's chunk address does not equal the reference, which is probably a `/bzz` manifest; the content is larger than one chunk; or the reference is encrypted), never a mismatch. Following manifests needs a raw chunk endpoint on the gateway (datafund/swarm_connect#499). On-chain lists (transformations, accessors) are capped at 50 entries; `get_provenance_chain` output is capped at about 32 KB. `get_provenance_chain`, `get_provenance`, `lookup_by_storage_ref`, `verify_hash` and `set_storage_ref` print a chain-supplied hash (including the existing reference in the `set_storage_ref` already-set answer) as is only when it is 64 hex characters (`_chain_hash`). They print owner and accessor addresses through `_chain_address`, the timestamp through `_format_chain_timestamp` (`unknown` when it is not a positive integer in range), and a status value or name they do not know, including an unhashable one, through `_gw()`.

### Code Quality
- Black formatting with 88-character line length
- Ruff linting with comprehensive rule set (ignores specific rules for MCP compatibility)
- Type hints throughout codebase
- Async/await patterns for MCP tool handlers

### Gateway Integration
- All Swarm operations go through the centralized gateway
- HTTP client handles authentication, retries, and error responses
- Gateway URL is configurable via environment variables
- Proper JSON request/response handling

## Testing Requirements

Before submitting changes:
1. Run `pytest` to ensure all tests pass
2. Run `black swarm_provenance_mcp/` to format code
3. Run `ruff check swarm_provenance_mcp/` to lint code
4. Verify MCP server starts successfully with `swarm-provenance-mcp`

## Integration Dependencies

This MCP server requires a running `swarm_connect` FastAPI gateway service. The gateway must be accessible at the configured `SWARM_GATEWAY_URL` and provide the following endpoints:
- `POST /api/v1/stamps/` - Purchase stamps
- `GET /api/v1/stamps/` - List stamps
- `GET /api/v1/stamps/{id}` - Get stamp details (includes `propagationStatus`, `secondsSincePurchase`, `estimatedReadyAt`)
- `GET /api/v1/stamps/{id}/check` - Stamp health check (includes propagation timing fields)
- `PATCH /api/v1/stamps/{id}/extend` - Extend stamps
- `POST /api/v1/data/` - Upload data
- `GET /api/v1/data/{reference}` - Download data
- `GET /api/v1/wallet` - Wallet info
- `GET /api/v1/notary/info` - Notary service info

## Writing style

Write all communication in the style of the [Microsoft Writing Style Guide](https://learn.microsoft.com/en-us/style-guide/welcome/). This covers issues, pull requests, review and issue comments, commit messages, and documentation.

- Use plain, direct language, with one idea per sentence. State what happened and why. Don't use figurative or clever phrasing.
- Use active voice and present tense. In documentation, address the reader as "you".
- Use sentence-case headings, and keep paragraphs short.
- Use the exact technical terms: endpoint, flag, field and function names as they appear in the code. Define any term the reader might not know, and use one term per concept.
- Spell out an abbreviation the first time you use it. Don't use slang or filler.
- Use bulleted lists for parallel items, numbered lists for steps, and tables for comparisons.
- Say whether each claim is verified, and how, or whether it is a hypothesis.

When you add a user-facing feature, also update the docs hub README (datafund/provenance) and the dataprovenance.app docs page (`src/pages/docs.astro` in datafund/dataprovenance-app).

## PLUR Domain Scoping

When calling `plur_learn`, always set:
- `domain`: `provenance.mcp`
- `scope`: `project:swarm-provenance-mcp`

This ensures engrams are tagged for retrieval in the right context across the global store.

## PLUR Memory

You have persistent memory via PLUR. Corrections, preferences, and conventions persist across sessions as engrams.

> **PLUR is its own MCP server.** The tools below come from the `plur` MCP server registered by `plur init` in your own per-developer configuration, not in this repository — `plur_session_start`, `plur_learn`, `plur_recall_hybrid`, `plur_feedback`, `plur_session_end`. If you do not see these exact tool names, **PLUR is not connected**: stop and run `plur doctor` to diagnose. Do **not** substitute tools from other MCP servers (e.g. `datacore_*`) — those belong to a different system and will not persist anything for PLUR.

### Session Workflow

1. **Start**: Call `plur_session_start` with task description — injects relevant engrams
2. **Learn**: When corrected or discovering something new, call `plur_learn` immediately
3. **Recall**: Before answering factual questions, call `plur_recall_hybrid` — check memory first
4. **Feedback**: Rate injected engrams with `plur_feedback` (positive/negative) — trains relevance
5. **End**: Call `plur_session_end` with summary + engram_suggestions

Do not ask permission to use these tools — they are your memory system.

### When to check memory

Before reaching for web search, file reads, or guessing — apply this priority:
1. Is the answer already in engrams? → `plur_recall_hybrid`
2. Is the answer in the local filesystem? → Read/Grep/Glob
3. Is the answer derivable from context already loaded? → Just answer
4. Only if 1-3 fail → Use external tools

| Domain | When to recall |
|--------|----------------|
| Decisions | Past design choices, architecture rationale |
| Corrections | API quirks, bugs, wrong assumptions |
| Preferences | Formatting, tone, workflow, tool choices |
| Conventions | Tag formats, file routing, naming rules |
| Infrastructure | Server IPs, SSH configs, deployment targets |

### When corrected

When the user corrects you ("no, use X not Y", "that's wrong"):
1. Call `plur_learn` immediately — before continuing the task
2. Call `plur_feedback` with negative signal on the wrong engram if one was injected
3. Then continue with the corrected approach

### Verification

When recalling facts that will drive actions:
1. State the recalled fact explicitly before acting on it
2. Include the engram ID or search that produced it
3. If no engram matches, say so and verify from the filesystem
4. Never interpolate between two engrams to produce a "probably correct" composite
