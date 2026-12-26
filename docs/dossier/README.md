# jump-os-wordpress-agent-kit source dossier

[Source revision](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/commit/da2778f832f13301d2f9346166b56a1be1f6b485) · GitHub ID 1429844096

This dossier describes the pinned source revision. Runtime behavior requires separate verification.

The [coverage ledger](coverage.json) maps 77 tracked paths at the checked commit. It contains 2 manifest or entry-point matches. Inventory groups describe file types. Behavioral review covers only the operations below.

- [Reject duplicate JSON keys](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/blob/da2778f832f13301d2f9346166b56a1be1f6b485/gateway/mcp_gateway.py#L51-L51) — Detect repeated keys when converting JSON object pairs to a dictionary.

## Review path

Start with the [Harris Matrix](HARRIS.md). Follow the [subsystem traces](SUBSYSTEMS.md) for context and the [Atlas](atlas.json) for structured evidence. Check the pinned source before citing a line. Refresh the ledger and anchors together when updating the revision.
