# Upgrading safely

## Before any upgrade

1. Record the installed tag/commit, active adapter, canonical tenant URL, and current `tenantctl.py capabilities` response.
2. Copy the private policy and recipient package to a protected rollback location. Do not commit either artifact.
3. For a host gateway, validate the policy with the new code before restarting the existing service.
4. For a WordPress Bridge, test the new ZIP on provider staging when available, then verify anonymous `401`, viewer read-only behavior, and the operator’s exact allowlist.

## Managed 0.4.0-rc.1 to 0.4.0-rc.2

Follow [the single-release guide](MANAGED-RELEASE.md). Preserve the original unit, gateway, private policy and any plugin state as the first fallback. Resolve outstanding writes using the matching old gateway before switching. Keep the original route. Test the new code with the original staging read scope first. Review every duplicate policy key and remove dormant live lifecycle and PHP approvals. Those configurations now fail closed. When enabling ACL preservation, refresh discovery and previews. Edit and add require the returned metadata hash. Live requires read-only roots. Empty operator token and grant arrays explicitly disable operator authentication.

To revert, first restore any changed files and provider state using the matching revision. Stop the listener and use the exact recorded predecessor. For the first migration restore the saved unit and its local policy. Never re-enable legacy grants or retired credentials.

## v0.3.x to v0.4.0-rc.1

Standalone policies and plugin settings keep their existing behavior. Install the full gateway directory as one unit. The candidate adds a separate [managed MCP profile](MANAGED-MCP.md) with a new listener, explicit per-file/role grants and separate tokens. Start with read-only staging, a verified installation identity and a private backup location. Defining `JUMP_OS_MANAGED_SITE` disables standalone bridge writes, including previously configured activations. Record existing grants before switching.

Prove the upgrade and restoration in staging. To back out, disable the MCP proxy route and service first, reconcile pending changes against the recorded hashes, then restore the previously verified plugin and policy. Preserve snapshot files and the matching gateway version for recovery. Review old standalone grants before removing the managed constant or reverting the bridge, since doing so can re-enable direct activation.

## v0.1 host gateway to v0.3+

The original policy used an `actions` object. The current gateway accepts it and translates only these legacy names:

```json
"actions": {
  "status": ["/usr/bin/sudo", "/usr/local/libexec/tenant-status"],
  "elementor_update": ["/usr/bin/sudo", "/usr/local/libexec/tenant-elementor-update"],
  "elementor_activate": ["/usr/bin/sudo", "/usr/local/libexec/tenant-elementor-activate"]
}
```

The canonical replacement is `status` plus `operations`, as shown in `examples/private-policy.template.json`. Translation does not add a command, plugin, or permission. A legacy running host may continue to use its existing client. A new client can reach that unmodified host only with:

```bash
export TENANT_GATEWAY_API_STYLE=host-gateway-v1
python3 tenantctl.py run plugin-elementor-update
```

After proving the canonical policy on staging, change the access mode to `host-gateway`. Keep the old policy backup until the public site and the authorization tests pass.

## Rollback

Rollback is the prior verified program/plugin version plus the prior private policy. Do not roll back by widening sudoers, disabling token checks, granting WordPress Administrator, or making a Drive link public.
