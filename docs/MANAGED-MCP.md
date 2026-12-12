# Managed WordPress MCP connector

This optional Host Gateway mode serves one installation. Python handles the MCP handshake, file changes and file recovery even when WordPress cannot start. The bridge runs lifecycle operations through a fixed host wrapper and WP-CLI. Installing only the plugin leaves the MCP endpoint unavailable.

**Evidence level** — disposable Linux, HTTPS and WordPress fixtures. Each provider, actual client account and plugin edition needs its own verification. This candidate only accepts mutations in staging.

## 1. Establish isolation before installation

1. Record the exact WordPress Address, environment, active child and parent themes, the template rendering each target section, extension versions, editions, license/update sources and cache layers. Compare the rendered page with the PHP template. Page content alone can miss hard-coded markup.
2. Independently map each virtual host to its real installation, container, mount source, device and inode, database server, database name, table prefix, DB grants, uploads, object cache and backup scope. Check for aliases, bind mounts, shared writable trees and shared database credentials. Stop at read-only if separation is uncertain. Verify a restorable site-specific backup, including a restore drill outside both sites.
3. Use a separate service user, gateway process, port, root-owned policy, audit log, private snapshot directory and random credentials for each installation. Block access to sibling installations at the OS and database layers. Keep policy, receipts and all secrets outside the document root. Never issue sudo or a WordPress administrator account to the connector user.

## 2. Configure the host

Start from [managed staging](../examples/managed-staging.template.json) or [read-only live](../examples/managed-live.template.json). Both templates start with read-only grants and an empty operator token list. An empty operator list requires empty operator grants. Substitute only verified values in a private copy. Do not combine this policy with legacy `status`, `actions` or `operations` keys. Existing gateway instances can keep their unchanged policies on separate listeners.

- For the numbered bundle use [the release launcher](MANAGED-RELEASE.md). Run Python 3.11+ on Linux with procfs and local filesystems supporting directory descriptors, flock, rename, hard links and fsync. Use the [Host installation](INSTALL-HOST.md) service identity and token-generation procedure. Give the gateway account read access to its policy (root owned, mode 0640). The policy contains distinct SHA-256 token hashes. Raw tokens belong only in secret storage.
- Use the canonical absolute WordPress directory for `installation`. Set `installation_id` to the output of `stat -Lc '%d:%i' -- "$INSTALLATION"` in the service namespace. Recheck identity after any move, redeploy or restore. This pin detects a changed directory. It cannot establish which database is attached.
- Create `snapshots` outside all served directories, owned by the gateway account with mode 0700. Keep it on durable storage with monitored capacity and a protected retention policy. Test the audit log for appendability. The web process must have no access to this storage or the gateway policy.
- Each key `theme-<slug>` or `plugin-<slug>` identifies exactly one existing directory under the installation’s `wp-content/themes` or `wp-content/plugins`. Use the actual folder slug. Allow only specific UTF-8 source filenames, including the names of proposed additions. Remove sample entries. There is no directory listing. The bridge itself, dotfiles, sensitive names, links, special files and nested mounts are excluded. By default, only an explicitly granted read accepts a file whose sole extended attribute is a POSIX access ACL (`system.posix_acl_access`). The kernel still enforces that ACL. Diff, edit, add, snapshots and restore retain the strict extended-attribute checks. Keep existing ACLs intact. A nested mount or custom content directory needs a separate verified adapter.
- Start from [the systemd example](../deploy/systemd/jump-tenant-gateway.service). Keep the service code and its containing directories root-owned. Adjust `ReadWritePaths` for the private log and snapshots. For staging writes, expose a **single isolated installation mount** to the service and use Unix ownership to limit writes to approved extension directories. Individual systemd bind mounts inside the installation trip the mount guard. Keep the remaining tree read-only. Check `ProtectHome` against actual paths. The gateway must be able to preserve the original owner and group without broad privileges. Use an exclusive maintenance window for changes. The gateway serializes its own writes and checks state again just before publication. Uncoordinated writers outside this lock are unsupported.
- Start the dedicated service with `python3 gateway/tenant_gateway.py --config "$PRIVATE_POLICY"`. Route exactly `/mcp` through [the Caddy snippet](../deploy/caddy/managed-mcp.caddyfile.example) ahead of PHP, on a publicly reachable HTTPS hostname with a valid certificate. Match the port to the private policy. Keep health, legacy routes and the loopback listener private. Forward Authorization, Accept, Content-Type, MCP-Session-Id and MCP-Protocol-Version unchanged. Disable body/header logging and request retries. Set an edge request rate limit and a timeout suitable for the configured wrappers.
- By default an absent Origin is accepted for server-to-server calls. If the client sends an Origin, explicitly allow its exact verified HTTPS origin in `origins`. Never allow a wildcard.

### Linux access ACLs on both profiles

Grok connects to the HTTPS gateway. The gateway uses local filesystem calls under its own OS identity. SFTP credentials play no role in this flow.

When an allowlisted source file has an existing POSIX access control list, set `mcp.preserve_access_acl` to the JSON boolean `true` in each independently prepared private policy after verifying isolation and the service identity. Both examples explicitly opt in. Omission preserves the strict default. This grants no tools. Live accepts ACL-aware reads and previews only with explicitly read-only roots and no lifecycle bindings or PHP approvals. File replacement, creation and recovery by MCP are staging-only. Verify backup and service ownership before enabling them. Keep the same root, file, role and PHP approval restrictions. Reconnect to refresh tool schemas after a policy change.

- Review the diff and pass its `metadata_sha256` unchanged to edit or add along with the ordinary file and patch hashes. Approval of a PHP change also binds this value. A changed owner, group, mode, access ACL or proposed addition’s directory default ACL invalidates the corresponding preview.
- Before publication the gateway holds the proposed bytes under a service-owned directory with mode 0700 on the same mount. Keep the gateway identity separate from the web server and interactive accounts. On replacement it copies the original file’s ACL to the temporary inode and checks the exact bytes, owner, group and mode before publication. The connector cannot specify an ACL. Restore verifies the saved postimage including ACL before replacing or removing anything, then rechecks the result. Keep the original policy active through rollback.
- For additions in directories with default ACLs, the approved add asks Linux for the inherited permissions on an empty unnamed inode using `O_TMPFILE` and a requested mode of 0644. The real addition must inherit those exact permissions. An unsupported probe or unexpected inheritance blocks the addition. Diff never creates a file.
- Snapshot files must remain private and free of extended attributes. Additional file attributes, including security labels, are unsupported. If the service cannot preserve ownership or metadata, keep the site read-only. Do not clear ACLs, run the service as root, or give it broad ownership privileges.
- Use the [disposable WordPress proof](MCP-VERIFICATION.md) with `--acl` before an installation test. Confirm a real uncached render and exact rollback separately on the intended staging installation.

## 3. Configure the WordPress bridge

Before activating the candidate ZIP, define `JUMP_OS_MANAGED_SITE` in the **private** WordPress configuration. Use the same tenant ID, environment and WordPress Address as the host. For a read-only installation start with an empty operations array. Managed mode disables direct REST mutations, including any previously listed plugin activations. Keep the constant defined even if a connector is disconnected.

```php
define( 'JUMP_OS_MANAGED_SITE', [
    'tenant_id' => 'sample-staging',
    'environment' => 'staging',
    'site_url' => 'https://staging.example.invalid/',
    'operations' => [
        'plugin-example-activate' => [ 'kind' => 'plugin-activate', 'target' => 'example/example.php' ],
        'theme-workshop-deactivate' => [
            'kind' => 'theme-deactivate', 'target' => 'workshop', 'fallback' => 'fallback-theme',
        ],
    ],
] );
```

## 4. Connect and prove a file change

Follow [Grok’s custom MCP connector instructions](https://docs.grok.com/grok/connectors#custom-mcp-connectors). In the intended account choose **New Connector → Custom** and the staging HTTPS URL ending in `/mcp`. Use its secure authentication settings to send `Authorization: Bearer <viewer token>`. If that account lacks custom connectors or cannot supply the header, stop. This build has no OAuth flow. Never put a credential in a URL, chat or tool argument.

1. Verify an unauthenticated request gets 401, a foreign Origin gets 403 and a wrong path gets 404. Use [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) with JSON and event-stream in Accept and a length-delimited JSON body up to 1 MiB. The gateway returns JSON, 202 for accepted notifications and 405 for GET. It negotiates 2025-11-25, 2025-06-18 or 2025-03-26. Send the returned session ID and negotiated version on subsequent calls. Sessions expire after one hour or service restart. Reinitialize after 404.
2. Confirm `initialize`, `notifications/initialized`, `tools/list` and `site-info`. Match the exact environment and URL. Confirm that the viewer cannot invoke an edit. Discovery and execution enforce the same grants.
3. In staging only, grant the operator the exact named actions, for example `theme-workshop-read`, `theme-workshop-diff`, `theme-workshop-edit`, `theme-workshop-add` and `theme-workshop-restore`. A name must also be enabled on the specific file. A diff can reveal source. Treat read and diff access as confidential. Use separate plugin grants. Reload the service and reconnect using the staging operator credential.
4. Call read with `file`. Call diff with `file` and proposed full `content` (1–131072 UTF-8 bytes). Review every hunk. PHP has the power of the site’s web user. A trusted reviewer must independently validate the file, full pre/post hashes and patch before placing the returned `approval_sha256` in the private `approved_php_diffs` list. Reload and reinitialize. This digest binds site, path, both file images and patch. Remove the grant after the window. Never let the connector modify the policy.
5. Call edit or add with the identical file and content plus `before_sha256` and `diff_sha256`. With ACL preservation enabled, include `metadata_sha256` from the same diff. Add requires `before_sha256` of `missing` and an existing parent. Save the returned patch, hashes and `snapshot_id` privately. Compare the actual Git diff and uncached rendered output, including the intended section and an unchanged control page. Check logs and caches.
6. Call the same root’s restore with only `file`, `snapshot_id` and `after_sha256`. It verifies site, original parent, snapshot integrity, current hash, owner, group and mode. It restores bytes, mode, owner, group and modification time or removes an unchanged addition. Inode and ctime can change. Recheck the source hash and rendered page. A changed target or consumed receipt is refused. If a response is lost, reconcile private audit and snapshot records before retrying. Keep destructive failure drills confined to disposable clones.

## 5. Enable lifecycle actions separately

Each action has its own `<root>-activate`, `<root>-deactivate` or `<root>-update` ID. The host and bridge must agree on the exact ID, kind and target. Theme deactivation switches to a distinct installed fallback. Updates use WordPress pending metadata and the direct filesystem method. Verify the package source, edition and license before enabling an update.

For each approved action add a private entry under `mcp.lifecycle` and grant the operator both that name and the corresponding `-rollback` tool. The first operation above would use this entry.

```json
{
  "plugin-example-activate": {
    "target": "example/example.php",
    "snapshot": "/usr/local/libexec/sample-activate-snapshot",
    "state": "/usr/local/libexec/sample-activate-state",
    "apply": "/usr/local/libexec/sample-activate-apply",
    "restore": "/usr/local/libexec/sample-activate-restore"
  }
}
```

The provider must supply four distinct root-owned fixed executables per action. Check ownership, no writable ancestors, and no symlinks. Authorize only these exact no-argument commands with sudoers. Bind each wrapper privately to the verified installation, DB, target and action. Do not pass network arguments or invoke WordPress as root. Use a quiescent site and hold the provider maintenance lock throughout. Each wrapper must return one JSON object (≤8192 bytes), exit zero on success and limit its own runtime. The local SQLite test helper is for disposable fixtures only.

| Phase | Required behavior |
| --- | --- |
| snapshot | Capture and verify a restorable backup of the database and affected filesystem including updater/hook side effects. Return `verified: true`, immutable `snapshot_sha256` and deterministic `state_sha256`. |
| state | Compute the same complete state hash offline. It must match the verified backup immediately before apply. |
| apply | As the site user, run the bridge command `wp jump-os lifecycle plugin-example-activate` with a fixed installation and ID. Forward only its JSON receipt. |
| restore | Without WP or PHP, accept only the gateway’s saved `snapshot_sha256`, `before_sha256` and `after_sha256` on stdin. Recheck current state and archive identity under lock, restore that exact transition, then return `snapshot_sha256` and `state_sha256`. |

All phases must return `ok: true`, `tenant_id`, `operation`, `kind`, `target` and, for theme deactivation, `fallback`. The three host-only phases must also echo `site_url` and `environment`. The gateway records the pre-state before apply and the measured post-state afterward. Lifecycle rollback accepts only the resulting `snapshot_id` and `after_sha256`. It verifies the restored state independently. On an unknown outcome, stop and inspect the prepared receipt and backup offline. Never substitute a recent backup for a matching one. If an updater replaces the root directory, verify and re-pin the intended root before further edits.

## Rollout boundary

Keep the live service separate, with no mutating grants. After staging proof, a later installation decision can use the same verified bridge ZIP with the live policy. Each future live change needs the designated site reviewer’s direct approval of the exact proposal, target, backup and rollback. This candidate has no live write route. Do not relabel a live site as staging.

See [local verification](MCP-VERIFICATION.md) for the reproducible proof and its limits.
