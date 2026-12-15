# Provenance Skills Guide

A practical guide for AI agents and developers working with the Swarm Provenance MCP server. Covers concepts, workflows, critical rules, and error recovery for decentralized data provenance.

> **Testnet notice:** On-chain features use Base Sepolia (testnet) by default. Testnet tokens have no monetary value and state may be reset. This software is alpha, with no warranties.

---

## What is Data Provenance?

Data provenance tracks the **origin, ownership, and transformation history** of data. This system implements provenance across three layers:

| Layer | What it does | Where |
|-------|-------------|-------|
| **Swarm Storage** | Content-addressed decentralized storage | Swarm network |
| **On-Chain Anchoring** | Ownership + timestamp record that these tools cannot edit (the default chain is a testnet; see the Status section of the agent skill) | Base Sepolia (DataProvenance contract) |
| **Transformation Lineage** | Links between original and derived data | On-chain state (contract v2 to v4; reads work on v3 and v4, see the note below) |
| **Swarm Reference Links** | Bidirectional data hash ↔ Swarm reference linking | On-chain state: read on contract v3 and v4; `set_storage_ref` needs contract v4 |

**Why it matters:** Anyone can verify who stored data, when, and how it was transformed — without trusting a central authority.

---

## Capability Modes

Not every setup has all features. What you can do depends on your configuration:

| Mode | Requirements | Available Tools |
|------|-------------|-----------------|
| **Storage Only** | Gateway URL + `CHAIN_ENABLED=false` | `purchase_stamp`, `upload_data`, `download_data`, `check_stamp_health`, `get_stamp_status`, `list_stamps`, `extend_stamp`, `health_check`, `get_wallet_info`, `get_notary_info` |
| **Read-Only Chain** (default) | Gateway URL, `CHAIN_ENABLED` unset | All storage tools + `chain_health`, `verify_hash`, `get_provenance`, `get_provenance_chain`, `lookup_by_storage_ref` |
| **Full Provenance** | + `CHAIN_ENABLED=true` and `PROVENANCE_WALLET_KEY` (funded) | All tools including `anchor_hash`, `record_transform`, `record_merge_transform`, `set_storage_ref`, `chain_balance` |

With `CHAIN_ENABLED=true` and no usable wallet (`PROVENANCE_WALLET_KEY` unset or not a valid private key, or a failed start-up check), `chain_balance` and the write tools stay listed. Their descriptions start with what is missing, and no `_next` or `_related` hint offers them. With `CHAIN_ENABLED` unset they are not listed and hints never name them.

Check your mode: run `health_check` — it reports both gateway and chain status. With `CHAIN_ENABLED` unset it says that the write tools need `CHAIN_ENABLED=true` and `PROVENANCE_WALLET_KEY`; a wallet key alone does not turn them on. When a newer release is on PyPI, `health_check` adds an `_update:` line with `uvx swarm-provenance-mcp@latest` (`UPDATE_CHECK=false` turns the check off).

> **Note:** The DataProvenance contract has four deployments on Base Sepolia, named v1 to v4 in deployment order: v1 `0x9a3c6F47B69211F05891CCb7aD33596290b9fE64`, v2 `0xD4a724CD7f5C4458cD2d884C2af6f011aC3Af80a`, v3 `0xb309dDe00819668ac74075813108659d4332D2cC` and v4 `0x3945aDfd5Df9ab2F5cB4Ca0eb3D4384CC3650322`. The `base-sepolia` default is v4. Use contract v3 or v4 with this server. `set_storage_ref` needs contract v4. On contract v1 and v2, the tools that read a record do not work: `anchor_hash`, `verify_hash`, `get_provenance`, `get_provenance_chain`, `set_storage_ref` and `lookup_by_storage_ref` ([#296](https://github.com/datafund/swarm_provenance_MCP/issues/296)).

---

## Critical Rules

These rules prevent broken on-chain records. Violating them creates on-chain records that these tools cannot edit or correct. The default chain, Base Sepolia, is a testnet with no guarantee that it or its records will last; see the Status section of the agent skill (`skills/swarm-provenance-mcp/SKILL.md` in the repository).

### 1. `record_transform` auto-registers the new data hash

`record_transform` registers `new_hash` on-chain automatically as part of the transformation. **Never call `anchor_hash` on a data hash that will be used as `new_hash` in `record_transform`** — doing so creates a standalone record instead of a proper transformation link.

### 2. The original must be anchored first

`record_transform` requires `original_hash` to already be registered on-chain. Always `anchor_hash` the original data before recording any transformations from it.

### 3. Only the owner can record transformations

Only the wallet that owns the original's record can call `record_transform` on it, and the original must be `ACTIVE`. A record registered with `owner` belongs to that address, not to the wallet that sent the transaction. Other wallets will get a revert.

### 4. Stamps and gas are separate payment systems

- **Stamps** (BZZ tokens) pay for Swarm storage — purchased via `purchase_stamp`
- **Gas** (ETH) pays for blockchain transactions: `anchor_hash`, `record_transform`, `record_merge_transform` and `set_storage_ref` need it

These are independent. Having stamps does not help with gas, and vice versa. Check both: `check_stamp_health` for stamps, `chain_balance` for ETH.

### 5. Lineage is a DAG, not a chain

One original data hash can have **multiple transformations** (branching). Each transformation creates a new leaf. The structure is a directed acyclic graph (DAG), not a linear chain. Use `get_provenance_chain` to traverse the full tree.

### 6. Restricting the original is permanent for this server

When `restrict_original=true` is passed to `record_transform`, the original data status changes to RESTRICTED. This server has no tool to undo it; the owner wallet (or a contract operator) can change the status back with a direct contract call (`setDataStatus`, or `operatorSetDataStatus` for an operator). Treat it as permanent unless the user plans that call. While the original is RESTRICTED, a further `record_transform` or `record_merge_transform` that uses it reverts ("Data is not active" or "Source data is not active") until the owner sets it back to ACTIVE. Only restrict when you are certain the original should no longer be directly accessed.

### 7. Swarm references are set-once

When a Swarm reference is attached to a data hash as its `storage_ref` (via `anchor_hash` with `storage_ref` or `set_storage_ref`), it **cannot be changed or removed**. This creates an immutable bidirectional link between the data hash and its Swarm reference. Verify the reference is correct before setting it.

### 8. Get the user's approval before anything is spent

These tools spend funds:

| Tool | What it spends |
|------|----------------|
| `purchase_stamp`, `extend_stamp` | On the free tier, the gateway operator's funds. A gateway that requires x402 answers HTTP 402 instead, which this server cannot pay |
| `anchor_hash`, `record_transform`, `record_merge_transform`, `set_storage_ref` | Gas (ETH) from the wallet in `PROVENANCE_WALLET_KEY`. `record_transform` with `restrict_original=true` sends two transactions |

Before a stamp purchase or extension, tell the user the duration and size and get approval. Before a chain write, get approval of the cost. The spending caps `CHAIN_MAX_FEE_GWEI`, `CHAIN_SESSION_BUDGET_ETH` and `CHAIN_MAX_TX_PER_SESSION` bound each server session; a write that a cap refuses returns `retryable: false`. Do not change a cap yourself.

**The quote flow.** On mainnet (any chain ID other than 84532, 11155111, 31337 or 1337), or on any chain with `CHAIN_REQUIRE_CONFIRM=true`, a chain write first sends nothing. It returns `Confirmation required: nothing was sent.` with the action, the number of transactions, the fee cap, the current fee, the remaining session budget and a `quote_id`. Then:

1. Show the quote to the user and get approval.
2. Call the same tool again with the same arguments plus `confirm: true` and the `quote_id`.

A `quote_id` works once, for 10 minutes, only for the same tool and arguments, and only in the server process that issued it. With `confirm: true` and a missing, expired, used or different `quote_id`, the tool sends nothing and returns a new quote. On the testnet default there is no quote step: the call sends the transaction directly, so get approval before the call. In the workflows below, "quote flow" marks each call where this applies.

---

## Workflows

### Two hashes

The tools use two different 64-character hex values. Do not mix them up.

- **Data hash**: the SHA-256 of the data. It is the key of an on-chain record. `anchor_hash` registers it as `data_hash`. `verify_hash`, `get_provenance`, `get_provenance_chain` and `set_storage_ref` take it as `data_hash`, `record_transform` as `original_hash` and `new_hash`, and `record_merge_transform` as `source_hashes` and `new_hash`. `swarm_hash` is the deprecated old name of `data_hash` in `anchor_hash`, `verify_hash`, `get_provenance` and `get_provenance_chain`: it still works, but pass `data_hash`.
- **Swarm reference**: the Swarm address that `upload_data` returns (128 characters when encrypted). `download_data` takes it, and so do `storage_ref` in `anchor_hash` and `set_storage_ref`, and `lookup_by_storage_ref`. A `storage_ref` must be 64 characters.

Worked example: `upload_data` returns a Swarm reference. For an unsigned upload, the data hash is the SHA-256 of the bytes you uploaded (the UTF-8 bytes of `data`). `upload_data` does not return it: compute it, or call `download_data` on the Swarm reference and use its `SHA-256 of the original bytes` line, which is the SHA-256 of the stored bytes; for an unsigned upload those are the bytes you uploaded. Then call `anchor_hash(data_hash=<data hash>, storage_ref=<Swarm reference>)`. The SDK and the dataprovenance app anchor the same way: the SHA-256 of the user's original data, never of a wrapper or a signed document.

A notary-signed upload is different. The gateway stores a signed document (your document plus a `signatures` entry), so the `download_data` line is the hash of that stored document, not the data hash. The data hash of a notary-signed upload is the SHA-256 of the `data` field as canonical JSON: Python `json.dumps(data, sort_keys=True, separators=(',', ':'))`, encoded as UTF-8. This is the value the notary signs (its signature entry records it as `data_hash`) and the value the SDK records as `content_hash` for raw documents. This server does not compute it or check the signature entry: compute it yourself, or use the SDK or CLI. The same holds for a document uploaded by the SDK or CLI: its data hash is the document's `content_hash`, not the `download_data` line. A record whose key is a Swarm reference can be checked by passing that Swarm reference to `verify_hash`, `get_provenance` or `get_provenance_chain`. Older workflows anchored such records, and so does the Swarm Provenance CLI's `chain anchor` when it is used as the help of CLI 0.14.0 and earlier describes: that help calls the key a "Swarm reference hash". The help on the CLI's development branch, for the next release, calls the key the data hash (the SHA-256 of the content).

### A: Store and Anchor (Basic Provenance)

Register data on Swarm with an on-chain ownership record that these tools cannot edit.

```
1. health_check              → verify gateway + chain connectivity
2. chain_balance              → confirm wallet has ETH for gas
3. list_stamps                → use a stamp with Status "Usable" if there is one (it shows the 5
                                usable stamps with the most time left; all=true lists every stamp)
4. purchase_stamp             → get a stamp for Swarm storage (check propagationStatus in response)
                                (only if list_stamps has no usable stamp; get the user's approval first)
5. check_stamp_health         → poll until can_upload: true (uses propagationStatus + estimatedReadyAt)
6. upload_data                → store data, receive the Swarm reference
7. take the data hash         → for an unsigned upload, the SHA-256 of the uploaded bytes
                                (notary-signed: see Two hashes)
8. anchor_hash(               → register the data hash on-chain with the
     data_hash=<data hash>,     Swarm reference linked (quote flow)
     storage_ref=<Swarm reference>)
9. verify_hash(<data hash>)   → confirm registration succeeded
```

### B: Record a Transformation

Link transformed data to its original, creating verifiable lineage.

**Prerequisite:** The original data hash must already be anchored (Workflow A).

```
1. upload_data                → upload the transformed data, get its Swarm reference
2. take the data hash         → SHA-256 of the transformed data: this is new_hash
3. record_transform           → link original_hash → new_hash with description (quote flow)
   (original_hash, new_hash, description)
4. set_storage_ref            → link new_hash to its Swarm reference (quote flow; see Workflow F)
5. get_provenance_chain       → verify the lineage is recorded correctly
```

**Remember:** Do NOT call `anchor_hash` on `new_hash` — `record_transform` handles registration.

### C: Multi-Step Pipeline

Chain multiple transformations (e.g., raw → cleaned → anonymized → aggregated).

```
1. Anchor the root data       → Workflow A for the original dataset
2. Transform step 1           → upload cleaned data, record_transform(original, cleaned, "Cleaned"),
                                 then set_storage_ref(data_hash=cleaned, storage_ref=<its Swarm reference>)
3. Transform step 2           → upload anonymized data, record_transform(cleaned, anonymized, "Anonymized PII"),
                                 then set_storage_ref(data_hash=anonymized, storage_ref=<its Swarm reference>)
4. Transform step 3           → upload aggregated data, record_transform(anonymized, aggregated, "Aggregated by region"),
                                 then set_storage_ref(data_hash=aggregated, storage_ref=<its Swarm reference>)
5. get_provenance_chain       → verify the full lineage tree
```

Each argument of `record_transform` and `data_hash` of `set_storage_ref` is the data hash of that version, and each `storage_ref` is the Swarm reference that `upload_data` returned for it. Each `record_transform` and each `set_storage_ref` is a separate chain write with its own quote flow (Workflow F). Each step's `new_hash` becomes the next step's `original_hash`. The auto-registration in `record_transform` ensures each intermediate data hash is properly linked.

### D: Merge Multiple Sources

Combine multiple datasets into one with verifiable provenance linking all sources. Use contract v3 or v4 for this workflow. `record_merge_transform` itself needs contract v2 or later, but steps 1 and 5 use `anchor_hash` and `get_provenance_chain`, which need v3 or v4, and step 4 uses `set_storage_ref`, which needs v4.

```
1. Anchor all source datasets    → Workflow A for each source data hash
2. Upload merged data            → upload_data with the combined result; its SHA-256 is merged_hash
3. record_merge_transform        → link [source_1, source_2, ...] → merged_hash (quote flow)
   (source_hashes, new_hash, description, new_data_type)
4. set_storage_ref               → link merged_hash to its Swarm reference (quote flow)
   (data_hash=merged_hash, storage_ref=<Swarm reference from step 2>)
5. get_provenance_chain          → verify merge is recorded (all sources linked to merged)
```

**Note:** All source data hashes must be anchored, owned by the wallet and `ACTIVE` before calling `record_merge_transform`. Do not anchor the merged data hash first: the contract refuses a new data hash that is already registered. The merge supports 2–50 sources. The merged data hash is auto-registered with the specified `new_data_type`.

### E: Store and Anchor with a Swarm Reference

Register data on Swarm and link both the data hash and the Swarm reference on-chain for bidirectional lookup. This is Workflow A with the reverse lookup checked.

The two values are different hashes (see [Two hashes](#two-hashes)). `data_hash` is the data hash you anchor: the SHA-256 of the data. The SDK anchors such a data hash. The Swarm Provenance CLI's `chain anchor` accepts any 64-hex value as its key: pass it the data hash, and pass the Swarm reference as `--storage-ref`. The help of CLI 0.14.0 and earlier calls the key a "Swarm reference hash", so records anchored by following that help have a Swarm reference as their key; pass that Swarm reference as `data_hash` to read them. The help on the CLI's development branch, for the next release, calls the key the data hash (the SHA-256 of the content). `upload_data` does not return the data hash. `storage_ref` is the Swarm reference that `upload_data` returns. It must differ from `data_hash`: `anchor_hash` refuses a `storage_ref` equal to `data_hash`, and so does the contract.

```
1. health_check              → verify gateway + chain connectivity
2. chain_balance              → confirm wallet has ETH for gas
3. list_stamps                → use a stamp with Status "Usable" if there is one
4. purchase_stamp             → get a stamp for Swarm storage
                                (only if list_stamps has no usable stamp; get the user's approval first)
5. check_stamp_health         → poll until can_upload: true
6. upload_data                → store data, receive the Swarm reference
7. anchor_hash(               → register the data hash on-chain with the
     data_hash=<data hash>,     Swarm reference linked
     storage_ref=<Swarm reference>)   (quote flow)
8. lookup_by_storage_ref      → verify reverse lookup works
```

### F: Link the Swarm Reference After Transformation

After recording a transformation, link the transformed data's Swarm reference to its record. `new_hash` is the data hash (SHA-256) of the transformed data, so it differs from its Swarm reference.

```
1. record_transform           → link original_hash → new_hash (new_hash auto-registered; quote flow)
2. upload_data                → upload the transformed data to Swarm, get its Swarm reference
                                (skip if Workflow B already uploaded it)
3. set_storage_ref            → permanently link new_hash to its Swarm reference (quote flow)
   (data_hash=new_hash, storage_ref=<Swarm reference>)
4. lookup_by_storage_ref      → verify the link works
```

**Remember:** `set_storage_ref` is set-once. Once linked, it cannot be changed.

### G: Verify Existing Provenance (Read-Only)

Inspect provenance records without a wallet.

```
1. verify_hash(<data hash>, expected_owner?) → check if the data hash is registered, get basic info; fails if expected_owner differs
2. get_provenance(<data hash>)    → full record: owner, timestamp, on-chain record status, Swarm reference, transformations
3. lookup_by_storage_ref(<Swarm reference>) → reverse lookup: the linked data hash and record
4. get_provenance_chain(<data hash>) → follow transformation lineage tree
5. download_data(<Swarm reference>) → retrieve the actual data from Swarm; read its "Reference check" line,
                                      and compare its SHA-256 with the data hash
                                      (they match for an unsigned upload_data; not for a
                                      notary-signed or SDK/CLI document, see Two hashes)
```

A record's `Status` (`ACTIVE`, `RESTRICTED`, `DELETED`) is the on-chain record status only, shown as, for example, `Status: ACTIVE (on-chain record status)`. It does not say whether the data can be downloaded: only `download_data` checks that. `get_provenance`, `verify_hash` and `get_provenance_chain` show the linked Swarm reference on its own line: `Swarm reference: <reference>`, `Swarm reference: none recorded` when the record has none, or `Swarm reference: not supported by this contract version` for a record from a contract without the storageRef field. They offer `download_data` in `_next` or `_related` only when the record has a Swarm reference.

`download_data` reports content as verified only when it is at most 4096 bytes and its single-chunk Swarm address equals the reference. A reference from `upload_data` most likely names a `/bzz` manifest, so its check usually says "not checked": nothing proves the bytes belong to the reference. Following manifests needs a raw chunk endpoint on the gateway (datafund/swarm_connect#499).

### Workflow prompts

The server also registers four prompts (`prompts/list`, `prompts/get`) with step-by-step instructions:

| Prompt | Use | Arguments |
|--------|-----|-----------|
| `provenance-upload` | Health check, stamp selection or purchase, upload, and a download to confirm | `data`, `content_type` (optional) |
| `provenance-verify` | Download data by reference, inspect it, and report what the reference check covered | `reference` |
| `stamp-management` | List stamps, check their health, extend or purchase | none |
| `provenance-chain-workflow` | Store on Swarm, anchor on-chain, and optionally record a transformation | `data`, `transform_description` (optional) |

---

## Data Flow

```
                    ┌─────────────────────────────────────────────┐
                    │              AI Agent / User                │
                    └──────────────────┬──────────────────────────┘
                                       │
                                  MCP Protocol
                                       │
                    ┌──────────────────▼──────────────────────────┐
                    │         Swarm Provenance MCP Server         │
                    │                                             │
                    │  ┌─────────────┐    ┌───────────────────┐   │
                    │  │   Gateway    │    │   Chain Client     │   │
                    │  │   Client     │    │   (optional)       │   │
                    │  └──────┬──────┘    └────────┬──────────┘   │
                    └─────────┼────────────────────┼──────────────┘
                              │                    │
                   ┌──────────▼─────────┐ ┌───────▼──────────────┐
                   │  swarm_connect     │ │  Base Sepolia RPC    │
                   │  FastAPI Gateway   │ │                      │
                   └──────────┬─────────┘ │  DataProvenance      │
                              │           │  Smart Contract      │
                   ┌──────────▼─────────┐ └──────────────────────┘
                   │   Swarm Network    │
                   │   (Bee nodes)      │
                   └────────────────────┘
```

## Transformation Chain

```
  ┌───────────────────┐     record_transform      ┌───────────────────┐
  │  hash_0 (original)│ ──────────────────────────▶│  hash_1 (cleaned) │
  │                   │   "Removed duplicates"     │                   │
  │  owner: 0xABC...  │                            │  owner: 0xABC...  │
  │  status: ACTIVE   │                            │  status: ACTIVE   │
  │  anchored: block N│                            │  anchored: block M│
  └───────────────────┘                            └─────────┬─────────┘
                                                             │
                                                   record_transform
                                                   "Anonymized PII"
                                                             │
                                                   ┌─────────▼─────────┐
                                                   │  hash_2 (anon)    │
                                                   │                   │
                                                   │  owner: 0xABC...  │
                                                   │  status: ACTIVE   │
                                                   │  anchored: block P│
                                                   └───────────────────┘

  get_provenance_chain on hash_0, hash_1 or hash_2 returns all three nodes,
  because it walks both directions. The first entry is the data hash you queried.
  The output shows the same parents and edges in each case:

    hash_0   Parents: none
             Edge: hash_0 -> hash_1: "Removed duplicates"
    hash_1   Parents: hash_0
             Edge: hash_1 -> hash_2: "Anonymized PII"
    hash_2   Parents: hash_1
```

Each node lists its parent data hashes, and each edge prints as `Edge: <parent_hash> -> <child_hash>: "<description>"`.

If the output starts with `INCOMPLETE`, the lineage is partial. Do not treat it as the full provenance. The banner names each node that could not be read and each node that `max_depth` stopped at ("not expanded"). Follow its `Retry:` line: call `get_provenance_chain` on the named data hash, or with a larger `max_depth`.

---

## Error Recovery

| Error | Cause | Recovery |
|-------|-------|----------|
| "Not usable" / "NOT_FOUND" | Stamp not yet propagated | Check `propagationStatus` and `estimatedReadyAt` in the response. Poll `check_stamp_health` every 15s until `propagationStatus: "ready"` |
| `list_stamps` Status "Not usable by this server" | The stamp is a `pool` or `owned` stamp, or has another access mode. This server sends no wallet, so the gateway refuses its uploads | Use a stamp marked "Usable", or `purchase_stamp`, only after the user approves its duration and size. `list_stamps` gives `_next: purchase_stamp` when no stamp is usable or pending and the list is complete. A stamp with an access mode the gateway does not document gives `_next: check_stamp_health` and names its batch ID: check it before you buy. If none of those stamps has a valid batch ID, no ID is named and the result does not recommend a purchase: `list_stamps` gives `_next: health_check` and `health_check` gives `_next: list_stamps`. If the same answer repeats, stop and report it to the gateway operator. |
| `list_stamps` Status "Cannot be used: the batch ID is not in the expected format" | The gateway reports the stamp usable or pending, but its batch ID is not 64 hexadecimal characters, so this server cannot name it for `upload_data` | Do not use it. If no other stamp is usable or pending, the list is incomplete: follow `_next` and do not buy a stamp. If the same answer repeats, stop and report it to the gateway operator |
| `list_stamps` Status "Cannot become usable" | The gateway reports one of: expired, about to expire, full, invalid depth, unreadable on the node, or not found on the node | `purchase_stamp`, only after the user approves its duration and size. Waiting does not help |
| "insufficient funds" | Wallet ETH too low for gas | Run `chain_balance` for funding guidance (faucet/bridge URLs) |
| "already registered" | The data hash was already anchored | Not an error when the record owner is the expected owner: `anchor_hash` returns the existing record. With `storage_ref`, the record must already link the same reference; otherwise it is an error, and only the owner can link one with `set_storage_ref` when the record has none. An error when another address owns it: change the content, upload it again, and anchor the new data hash |
| "already exists" / "already registered" revert on `record_transform` | `new_hash` was pre-anchored via `anchor_hash` | Do NOT anchor `new_hash` before `record_transform` — it auto-registers. Re-upload the data to get a fresh data hash. |
| "Transformation already recorded" on `record_transform` | Same `(original → new)` pair was already recorded | Not an error — `record_transform` returns the existing link without spending gas. Use `get_provenance_chain` to verify. |
| `get_provenance_chain` output starts with `INCOMPLETE` | A node's record or links could not be read, `max_depth` stopped the walk, or the event index could not be built | Follow the `Retry:` line in the banner: call `get_provenance_chain` on the named data hash, or with a larger `max_depth` |
| "data not registered" | `original_hash` not anchored | Call `anchor_hash` on the original first, then retry `record_transform` |
| "too few sources" on `record_merge_transform` | Fewer than 2 source data hashes provided | Provide at least 2 source data hashes |
| "too many sources" on `record_merge_transform` | More than 50 source data hashes provided | Split into multiple merge operations |
| "Swarm reference already set" on `set_storage_ref` | A Swarm reference is already linked to this data hash | Swarm references are set-once. Use `get_provenance` to see the existing reference |
| "Not found — data hash is NOT registered" on `verify_hash` or `get_provenance`, or "No provenance chain found" on `get_provenance_chain` | No record uses this value as its key. A record anchored with Swarm Provenance CLI 0.14.0 or earlier, or an older workflow, may be keyed by its Swarm reference | Pass the Swarm reference as `data_hash`. `lookup_by_storage_ref` finds a record whose `storage_ref` holds the value you pass |
| "not owner" / "unauthorized" | Wrong wallet for this data | Only the wallet that owns the record can transform it |
| Size exceeded (4KB) | Upload payload too large | Split or compress data before upload |
| Gateway unreachable | Network or gateway issue | Run `health_check`, check `SWARM_GATEWAY_URL` config |
| "outcome unknown" on `purchase_stamp`, `extend_stamp` or `upload_data` | The request reached the gateway, but no usable answer came back. The write may already have happened (`retryable: false`) | Do not repeat the write. Follow `_next`: `list_stamps` for a purchase, `get_stamp_status` for an extension, `check_stamp_health` for an upload. For an unsigned upload, the same data normally gets the same reference; never repeat a signed upload |
| "Gateway answer unreadable" on `health_check` | The gateway answered, but this server cannot read the answer | Call `health_check` again later. If it repeats, report it to the gateway operator |
| "The stamp list is unknown" or "The stamp list is incomplete" on `list_stamps` or `health_check` | The gateway's stamp list, or some of its entries, is not in the expected format. An entry that cannot be read may be a usable or pending stamp | Do not buy a stamp. Follow `_next`: `health_check` from `list_stamps`, `list_stamps` from `health_check`. If the same answer repeats, stop and report it to the gateway operator |
| "upload readiness is unknown" on `check_stamp_health` | The gateway's `can_upload` is missing or not true or false | Follow `_next: check_stamp_health` and retry in 15 seconds. If the same answer repeats, call `get_stamp_status` to see the stamp's state |
| "usable value is not in the expected format" on `get_stamp_status` | The gateway's `usable` is not true, false or null | Follow `_next: check_stamp_health`. Do not buy a stamp because of this answer |
| "Payment required" (HTTP 402) on `purchase_stamp`, `upload_data` or `extend_stamp` | The gateway asks for x402 payment, and this server cannot pay (`retryable: false`) | Do not retry unchanged. Follow the options in the error. For paid use, run a similar operation from start to end with the Swarm Provenance CLI (`swarm-prov-upload --gateway-url <gateway URL> --x402 upload --file <path>`) or the SDK (`@datafund/swarm-provenance`, `ProvenanceClient` with `gatewayUrl` set to `<gateway URL>` and the `payment` option; set the payment network to the gateway's network; its format differs between SDK releases) instead of this server. To extend a stamp, use `swarm-prov-upload --gateway-url <gateway URL> --x402 stamps extend <stamp_id> --duration-hours <hours>`; the released CLI 0.12.0 cannot pay for an extension, so install the CLI from its development branch. Set the CLI's network and wallet as its docs/x402-setup.md says |
| RPC timeout | Blockchain node unresponsive | Run `chain_health`, try again or check `CHAIN_RPC_URL` |

---

## Glossary

| Term | Definition |
|------|-----------|
| **Data hash** | The SHA-256 of the data, 64 hex characters. The key of an on-chain record: `data_hash` in `anchor_hash`, `verify_hash`, `get_provenance`, `get_provenance_chain` and `set_storage_ref` (`swarm_hash` is its deprecated old name in the first four), and the data hashes in `record_transform` and `record_merge_transform` |
| **Swarm reference** | The Swarm content address that `upload_data` returns, 64 hex characters (128 when encrypted). Taken by `download_data`, `storage_ref` and `lookup_by_storage_ref` |
| **Stamp** | Prepaid storage ticket (BZZ) — configured by duration (hours) and size (small/medium/large) |
| **Anchor** | Registering a data hash on the blockchain via `anchor_hash` |
| **Linked Swarm reference** | The Swarm reference linked to an on-chain data hash, stored in the contract's storageRef field (`storage_ref`), 64 hex characters. Set via `anchor_hash` (with `storage_ref`) or `set_storage_ref`. Set-once, immutable. Enables `lookup_by_storage_ref` reverse lookup |
| **Transformation** | On-chain link between an original data hash and a derived data hash, recorded via `record_transform` |
| **Merge transformation** | On-chain N-to-1 link combining multiple source data hashes into one, recorded via `record_merge_transform` |
| **Lineage / Provenance chain** | The full tree of transformations reachable from any data hash (walks both directions), retrieved via `get_provenance_chain` |
| **DAG** | Directed Acyclic Graph — the structure of transformation lineage (branching, no cycles) |
| **Gas** | ETH spent to execute blockchain transactions (`anchor_hash`, `record_transform`, `record_merge_transform`, `set_storage_ref`) |
| **Quote** | The answer of a chain write when confirmation is required: the action and its cost, with a single-use `quote_id`. Nothing is sent until the tool is called again with `confirm: true` and that `quote_id` |
| **Base Sepolia** | Testnet for the Base L2 chain — where the DataProvenance contract is deployed |
| **localhost** | Local hardhat node (chain 31337) — for development/testing |
| **DataProvenance contract** | Smart contract that stores provenance records and emits `DataTransformed` events |
| **Owner** | The address that owns the record: the wallet that anchored it, or the address given in `owner`. Only the owner can record transformations. |
| **RESTRICTED status** | Status set via `restrict_original=true`; signals data should not be accessed directly. This server cannot undo it; the owner wallet (or a contract operator) can change it back with a direct contract call (`setDataStatus`, or `operatorSetDataStatus` for an operator) |
| **Owned stamp** | A stamp registered to the x402 wallet that paid for it (accessMode: "owned" in API). This server sends no wallet, so the gateway refuses its uploads to owned stamps |
| **Pool stamp** | Gateway inventory (accessMode: "pool" in API). The gateway refuses uploads to it until someone acquires it, so this server cannot use it |
| **Public stamp** | A stamp available to all gateway users (accessMode: "shared" in API), and the kind this server buys and uploads to. Other users can fill it, so utilization is unpredictable. For predictable capacity, run your own Bee node or gateway |
