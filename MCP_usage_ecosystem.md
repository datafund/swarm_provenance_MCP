# MCP Usage Ecosystem

This document outlines the various AI tools and applications that can use the MCP (Model Context Protocol) server, specifically focusing on our Swarm Provenance MCP implementation.

## 🤖 AI Tools That Support MCP

### **Currently Available:**
- **Claude Desktop** - Primary MCP client, full native support
- **Claude.ai web** - Limited MCP support in some contexts
- **Cline (VS Code Extension)** - AI coding assistant with MCP support
- **Custom applications** - Any app using the MCP SDK

### **Potential Future Support:**
- **OpenAI ChatGPT** - Could add MCP support
- **Google Bard/Gemini** - Potential MCP integration
- **Microsoft Copilot** - Could implement MCP protocol
- **Anthropic API integrations** - Custom apps using Claude API

## 🛠️ Types of Tools/Applications

### **Development Tools:**
- **IDE Extensions** - VS Code, IntelliJ, etc.
- **Code Editors** - Cursor, Zed, etc.
- **CI/CD Systems** - GitHub Actions, GitLab CI
- **Development Workflows** - Automated testing, deployment

### **Business Applications:**
- **Content Management** - Document workflows with provenance
- **Data Analytics** - Research data with verified lineage
- **Compliance Tools** - Audit trails and data governance
- **Supply Chain** - Product authenticity verification

### **Research & Academic:**
- **Research Platforms** - Scientific data with provenance
- **Publishing Tools** - Academic papers with data trails
- **Collaboration Platforms** - Shared research with attribution
- **Educational Tools** - Learning materials with source tracking

## 🌐 Integration Scenarios

### **Web Applications:**
```javascript
// Example: Web app using MCP for data provenance
const mcpClient = new MCPClient('swarm-provenance');
await mcpClient.call('upload_data', {
  data: researchData,
  stamp_id: userStamp
});
```

### **Mobile Apps:**
- **Research Apps** - Field data collection with provenance
- **Journalism Tools** - Source verification and attribution
- **Educational Apps** - Learning content with verified sources

### **Enterprise Systems:**
- **ERP Systems** - Business data with audit trails
- **CRM Platforms** - Customer data with provenance
- **Document Management** - File versioning with blockchain backing
- **Compliance Dashboards** - Regulatory reporting with verified data

## 🔗 Specific Use Cases for Our Swarm Provenance MCP

### **Content Creators:**
- **Journalists** - Record when source documents were stored and maintain attribution chains
- **Researchers** - Track data lineage and ensure reproducibility
- **Artists** - Prove authenticity and ownership of digital works

### **Organizations:**
- **Legal Firms** - Record on-chain when evidence was stored and how it was derived
- **Healthcare** - Patient data with verified provenance
- **Financial Services** - Transaction records with immutable trails
- **Government** - Public records with transparency guarantees

### **Developers:**
- **DApp Builders** - Integrate decentralized storage easily
- **AI Researchers** - Track training data and model provenance
- **Open Source Projects** - Verify contribution authenticity
- **Bug Bounty Platforms** - Immutable vulnerability reports

## 📈 Future Expansion Possibilities

### **Additional MCP Tools We Could Build:**
1. **Identity Verification MCP** - ENS/DID integration
2. **Smart Contract MCP** - Deploy/interact with blockchain
3. **IPFS MCP** - Alternative decentralized storage
4. **Encryption MCP** - E2E encryption for sensitive data

### **Protocol Extensions:**
- **Cross-chain support** - Multiple blockchain networks
- **Advanced metadata** - Rich provenance schemas
- **Collaborative features** - Multi-party data validation
- **Analytics tools** - Usage tracking and insights

## 🚀 Getting Started for Developers

To use our MCP server in their applications, developers would:

1. **Install the MCP SDK** for their platform
2. **Configure connection** to our swarm-provenance-mcp server
3. **Use available tools** (purchase_stamp, upload_data, etc.)
4. **Build workflows** around decentralized data storage

The beauty of MCP is that it provides a **standardized interface** - any MCP-compatible AI tool can immediately use our Swarm provenance functionality without custom integration work.

This makes our server valuable across a wide ecosystem of AI-powered applications, from simple desktop tools to complex enterprise systems.

## 📋 Available MCP Tools

Our Swarm Provenance MCP server provides these 20 tools. The 5 read-only chain tools are listed by default (`CHAIN_ENABLED=false` turns them off); `chain_balance` and the 4 write tools are listed only when `CHAIN_ENABLED=true`:

- `purchase_stamp` - Create new postage stamps for data uploads
- `get_stamp_status` - Check stamp details and utilization
- `list_stamps` - List local stamps with access mode (shared/owned/pool; this server can upload only to shared stamps). By default it shows the 5 usable stamps with the most time left and a count line; `all: true` lists every stamp. Expiry times are ISO 8601 UTC
- `extend_stamp` - Extend an existing stamp's time to live by `duration_hours` (does not add storage capacity)
- `upload_data` - Store data on Swarm network (4KB limit)
- `download_data` - Retrieve data from Swarm by Swarm reference; the result includes the SHA-256 of the bytes (the data hash for content stored by an unsigned `upload_data`; for a notary-signed upload it is the hash of the signed document, not the data hash)
- `check_stamp_health` - Diagnose stamp upload readiness with errors/warnings
- `get_wallet_info` - Node wallet address and BZZ balance (diagnostic)
- `get_notary_info` - Check notary signing service availability
- `health_check` - Verify gateway and network connectivity; says when a newer release is on PyPI (`UPDATE_CHECK=false` turns that check off)
- `chain_balance` - Check on-chain wallet ETH balance with funding guidance *(requires `CHAIN_ENABLED=true` + wallet key)*
- `chain_health` - Test blockchain RPC connectivity *(on by default, read-only)*
- `anchor_hash` - Register a data hash (the SHA-256 of the data) on-chain, optionally linked to its Swarm reference as `storage_ref` *(requires `CHAIN_ENABLED=true` + wallet key, costs gas)*
- `verify_hash` - Check if a data hash is registered on-chain *(on by default, read-only)*
- `get_provenance` - Retrieve the full on-chain provenance record of a data hash *(on by default, read-only)*
- `record_transform` - Record data transformation linking the original data hash to the new data hash *(requires `CHAIN_ENABLED=true` + wallet key, costs gas)*
- `record_merge_transform` - Record an N-to-1 merge of 2 to 50 anchored source data hashes into one new data hash *(requires `CHAIN_ENABLED=true` + wallet key, costs gas)*
- `get_provenance_chain` - Follow transformation lineage tree *(on by default, read-only)*
- `set_storage_ref` - Attach a Swarm reference to an existing on-chain record, set once, owner only *(requires `CHAIN_ENABLED=true` + wallet key, costs gas)*
- `lookup_by_storage_ref` - Find the on-chain record linked to a Swarm reference *(on by default, read-only)*

The tools that cost gas (`anchor_hash`, `record_transform`, `record_merge_transform`, `set_storage_ref`) take `confirm` and `quote_id`. On mainnet, or with `CHAIN_REQUIRE_CONFIRM=true`, the first call sends nothing and returns a quote with a `quote_id`; after the user approves, call the tool again with the same arguments, `confirm: true` and the `quote_id`. See "Confirmed quotes for spending tools" in the README.

## 🧭 Agent Workflow Guidance

The MCP server includes built-in guidance to help AI agents chain operations correctly:

### Response Hints

Every successful tool response includes `_next` and `_related` hints:

```
_next: upload_data                    # Recommended next tool
_related: check_stamp_health, list_stamps  # Other relevant tools
```

Hints are **contextual** — they adapt based on the result:
- `list_stamps` with usable stamps → `_next: upload_data`
- `list_stamps` with no stamps → `_next: purchase_stamp`
- `check_stamp_health` healthy → `_next: upload_data`
- `check_stamp_health` unhealthy → `_next: purchase_stamp`

### Structured Errors

Error responses include recovery guidance:
- `retryable: true` — transient errors (timeouts, rate limits), safe to retry
- `retryable: false` — permanent errors (validation), fix input and try different approach
- `_next: <tool>` — recovery tool suggestion

### Adaptive Health Check

`health_check` proactively checks both gateway connectivity and stamp availability:
- `ready: true` — system is fully ready for uploads
- `ready: false` + `_recommendations` — explains what's needed before uploading

This allows agents to call `health_check` once and immediately know what to do next.

### MCP Prompts (Workflow Templates)

The server registers four prompts that agents can invoke via `prompts/list` and `prompts/get` to get step-by-step workflow instructions:

| Prompt | Use case | Arguments |
|--------|----------|-----------|
| `provenance-upload` | Full upload workflow: health check → stamp → upload → download to confirm | `data`, `content_type` |
| `provenance-verify` | Download and inspect existing data by reference | `reference` |
| `stamp-management` | Review inventory, diagnose issues, extend or purchase | none |
| `provenance-chain-workflow` | Store data on Swarm, anchor it on-chain, and optionally record a transformation | `data`, `transform_description` (optional) |

Prompts are higher-level than individual tools — they describe multi-step workflows so agents know the full sequence without relying on per-tool `_next` hints alone.

## 🔗 Integration Examples

### **Research Workflow:**
1. AI agent uses a usable stamp from `list_stamps`, or buys one after the user approves
2. Uploads research dataset with metadata
3. Shares the Swarm reference so peers can retrieve the dataset and look up its on-chain record
4. Maintains immutable record of data provenance

### **Source Documents:**
1. Journalist uploads source documents and anchors their data hashes on-chain, each linked to its Swarm reference
2. Anyone can call `lookup_by_storage_ref` with a Swarm reference, or `verify_hash` with a data hash, to check that it is registered on-chain, with its owner and time
3. `download_data` reports content as verified only when it is at most 4096 bytes and its single-chunk Swarm address equals the reference. References from `/bzz` uploads name a manifest; references from `upload_data` most likely do too, so they are usually reported as not checked. Checking those needs a raw chunk endpoint on the gateway, tracked in [datafund/swarm_connect#499](https://github.com/datafund/swarm_connect/issues/499)
4. Fact-checkers compare the downloaded documents with the on-chain record

### **Development Pipeline:**
1. CI/CD system stores build artifacts
2. Maintains version history on decentralized storage
3. Provides audit trails for software supply chain
4. Enables reproducible builds with verified dependencies