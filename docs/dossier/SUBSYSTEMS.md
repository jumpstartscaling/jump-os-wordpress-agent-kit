# Subsystem traces  /  jump-os-wordpress-agent-kit

## Reject duplicate JSON keys

Detect repeated keys when converting JSON object pairs to a dictionary.

[Source at line 51](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/blob/da2778f832f13301d2f9346166b56a1be1f6b485/gateway/mcp_gateway.py#L51-L51) · [Machine evidence](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/blob/da2778f832f13301d2f9346166b56a1be1f6b485/gateway/mcp_gateway.py#L49) · [Explanation basis](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/blob/da2778f832f13301d2f9346166b56a1be1f6b485/gateway/mcp_gateway.py#L50)

A difference between the dictionary size and input pair count raises ValueError with duplicate key.

The source establishes a candidate operation. Its running consumer and revision have not been verified.

