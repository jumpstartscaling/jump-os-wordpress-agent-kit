# jump-os-wordpress-agent-kit source dossier

[Source revision](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/commit/da2778f832f13301d2f9346166b56a1be1f6b485) · GitHub ID 1429844096

This dossier describes the pinned source revision. Runtime behavior requires separate verification.

The [coverage ledger](coverage.json) maps 77 tracked paths at the checked commit. It contains 2 manifest or entry-point matches. Inventory groups describe file types. Behavioral review covers only the operations below.

- [Reject duplicate JSON keys](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/blob/da2778f832f13301d2f9346166b56a1be1f6b485/gateway/mcp_gateway.py#L51-L51) — Detect repeated keys when converting JSON object pairs to a dictionary.

## Review path

Start with the [Harris Matrix](HARRIS.md). Follow the [subsystem traces](SUBSYSTEMS.md) for context and the [Atlas](atlas.json) for structured evidence. Check the pinned source before citing a line. Refresh the ledger and anchors together when updating the revision.

## Source review and commands

The [machine-readable review](atlas.json) records the same links and commands under `source_review`. The links below open the source directories at the reviewed commit.

- [Reject duplicate JSON keys](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/tree/da2778f832f13301d2f9346166b56a1be1f6b485/gateway) · [line 51](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/blob/da2778f832f13301d2f9346166b56a1be1f6b485/gateway/mcp_gateway.py#L51-L51)

### Verification skills

Repository identification, Git tree reconciliation, Dossier verification, Exact-line source review, Harris evidence tracing. Run the following read-only checks from the repository root with the source revision available. Compare the tree with `01daedc04a0af423d44e9b5ed252d54720673833` and the count with 77 tracked entries.

```sh
# Confirm the reviewed tree
git rev-parse da2778f832f13301d2f9346166b56a1be1f6b485^{tree}
# Count tracked entries
git ls-tree -r -z --name-only da2778f832f13301d2f9346166b56a1be1f6b485 | python3 -c "import sys; print(sys.stdin.buffer.read().count(bytes([0])))"
# Read reject duplicate json keys
git show da2778f832f13301d2f9346166b56a1be1f6b485:gateway/mcp_gateway.py | nl -ba | sed -n '49,53p'
# Check the dossier JSON
python3 -m json.tool docs/dossier/atlas.json >/dev/null && python3 -m json.tool docs/dossier/coverage.json >/dev/null
```
