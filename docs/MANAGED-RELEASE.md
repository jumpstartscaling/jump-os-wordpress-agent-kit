# Managed release operator guide

The numbered kit includes an installable WordPress bridge ZIP and an independent Python gateway. The gateway owns MCP over HTTPS, file snapshots and recovery. The bridge executes approved WordPress lifecycle operations. A PHP failure can prevent the bridge from loading. Keep the gateway service, its HTTPS route and recovery storage independent of PHP and WordPress.

## 1. Verify one archive

This build targets a single-site Linux installation with a canonical WordPress tree, Python 3.11 or later, procfs, PHP 7.4 or later, WordPress 6.0 or later and HTTPS. WP-CLI is required for lifecycle operations. Check the actual host, database engine, backup capability and extension editions before using it. No host paths, credentials, provider code or WordPress data belong in the archive.

A maintainer builds from an exact reviewed Git commit. Use a fresh output directory.

```sh
python3 scripts/build_managed_release.py --commit "$COMMIT" --output "$OUT"
```

Transfer the same numbered archive to each authorized installation. Obtain its SHA-256 from the reviewed release receipt independently of the download. In the commands below, KIT is the absolute path to the archive, PIN is the expected SHA-256, and SITE is the absolute, canonical path to a private release directory outside the served tree. Use a different SITE on each installation.

```sh
set -eu
umask 077
printf '%s  %s\n' "$PIN" "$KIT" | sha256sum -c -
python3 -IB "$KIT" verify --sha256 "$PIN"
```

Verify the outside hash **before running the ZIP as Python**. The second command checks its internal manifest and reports the source commit. Extract the archive in a new private review directory with `unzip "$KIT" -d "$REVIEW"`. The inner `jump-os-wordpress-agent-bridge-0.4.0-rc.2.zip` is the installable plugin. Keep the outer ZIP intact as the gateway executable. Never serve the review directory.

## 2. Pin the local installation

- Confirm the virtual host, WordPress Address, canonical directory, mount and bind sources, device/inode, installed theme and active parent, plugins, shared uploads, cache keys, database endpoint/schema, table prefix, grants and backup boundaries. Compare the two installations using approved operator records. Verify a restorable backup on a separate clone. A distinct directory or volume alone cannot prove database isolation.
- Keep a restricted, non-login service account separate from web and interactive identities. Give it a dedicated 0700 snapshot directory and private writable audit log outside SITE and every web root. Unix permissions must isolate the sibling site. Preserve all original owners, groups, modes and ACLs. Check ACL inheritance and O_TMPFILE for additions. Do not widen permissions to satisfy preflight.
- The release administrator controls SITE and its ancestors. The service can read code and policy but cannot write to SITE. Create SITE, its policies subdirectory and revisions subdirectory as trusted, non-symlink directories with owner write and service traversal. Use mode 0750 or an equivalent owner-controlled layout. The operator maintains `site.json` and immutable `policies/<policy-sha256>.json` files, owner-admin and read-only for the service group, mode 0640. The group must contain only the dedicated service identity. Reject extended attributes on control files, including inherited named ACLs. Keep approved receipts private. The release administrator and stage operator are trusted parties. Protect the live reviewer key pin and private policy independently of the release input.
- Independently author `site.json` as a flat JSON object with exactly these keys. Use the actual service namespace. Never obtain these values by copying another site's policy.

| Identity fields | Source |
| --- | --- |
| tenant_id, environment, site_url | Unique tenant, staging or live, independently verified HTTPS WordPress Address |
| installation, installation_id | Canonical document root and decimal device:inode from `stat -Lc '%d:%i' -- "$INSTALLATION"` |
| snapshots, audit_log | Canonical private vault directory and absolute log file |
| host, port | Local loopback listener and dedicated unprivileged port |
| review_key_sha256 (live only) | SHA-256 of the designated reviewer's independently authenticated public PEM file at SITE/reviewer.pem, restricted to the operator and service group. Live requires /usr/bin/openssl and an approved signing process. The private signing key stays off-host. |

Start private policies from the matching examples. Use only inventory-confirmed slugs and relative filenames. Initially a root can be an empty object, with both grant arrays empty. Match the identity fields exactly. Both examples enable preservation of POSIX access ACLs. Live accepts read and diff on expressly read-only roots. It rejects PHP approvals, lifecycle bindings, mutation scopes and active operator credentials under this launcher. Live inspection requires proof of its own metadata layout. The shared code provides no standing live mutation channel.

## 3. Issue credentials privately

Use a fresh high-entropy random viewer bearer for each installation. Retain an existing verified viewer for an in-place upgrade. To keep the operator disabled set both `token_hashes.operator` and `mcp.grants.operator` to empty arrays. Only a staging operator needs a second, independent bearer for the approved staging scope. Never issue a live operator credential under this release.

Perform issuance only in an authorized private secret manager or on a trusted operator workstation. A local example below exclusively creates a new file in a pre-existing private directory. Set NEW_SECRET_FILE to a fresh, non-served path. Only the lowercase SHA-256 of the raw token is printed.

```sh
python3 -I - "$NEW_SECRET_FILE" <<'PY'
import hashlib, os, secrets, sys
token = secrets.token_urlsafe(48).encode("ascii")
with os.fdopen(os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as out:
    out.write(token)
    out.flush()
    os.fsync(out.fileno())
print(hashlib.sha256(token).hexdigest())
PY
```

Store the raw value in the intended client's protected secret field. Store only its digest in the selected role's token_hashes array. Never enter a token in a prompt, URL, ticket, source file, command argument or log. Keep session IDs private. This connector uses HTTPS MCP bearer authentication. It needs no SFTP credential or WordPress application password. Revoke retired grants through a new private policy. Rollback must never re-enable a retired token.

## 4. Inventory, preflight and select

Use the actual SHA-256 of the local policy bytes as POLICY. A configuration change creates a new pinned policy, even for the same release. PROOF is a fresh private file outside SITE. Run inventory and check as the gateway service user under the actual confinement. Use the same view of the installation for administrative selection.

```sh
python3 -IB "$KIT" inventory --home "$SITE" --sha256 "$PIN" --policy "$POLICY"
python3 -IB "$KIT" check --home "$SITE" --sha256 "$PIN" --policy "$POLICY" > "$PROOF"
python3 -IB "$KIT" status --home "$SITE" --sha256 "$PIN"
```

Inventory is an offline operator command. It lists installed theme and plugin entry candidates, eligible files only under configured roots, ACL presence, capability grants and ownership checks. It omits source and secret values. Protected files, links and unsupported layouts are excluded. Review single-file, must-use, network, proprietary and custom-root extensions separately. Confirm active state, version, edition, update source, license, template routing and pending updates against WordPress under authorized access. Inventory grants nothing.

Check validates the policy, installation pin, vault, file metadata, directory write access and configured wrapper paths. A zero exit cannot establish actual sudo permissions, rendering, backup fidelity or safe database grants. A proposed add must be absent, with its existing parent already in scope. Refuse any failed check. Securely pass the exact check result to the release administrator. The proof must be owned by the vault owner or root. Its purpose is to catch a wrong configuration. A trusted operator must confirm its origin and accuracy. It is not independent proof of host or database state.

For an existing endpoint preserve its previous service definition, code, matching local configuration and bridge state before first migration. Keep its approved route, listener and read scope. Do not start a second listener. Stop the old process in a maintenance window after reconciling outstanding operations. Use the current revision returned by status as EXPECT, or the literal `none` for the first managed selection.

```sh
python3 -IB "$KIT" select --home "$SITE" --sha256 "$PIN" --policy "$POLICY" --preflight "$PROOF" --expect "$EXPECT"
```

Select checks the supplied pins under a lock, copies only the verified archive and a local selection receipt into an immutable revision, and atomically changes the current symlink. The private policy stays local. A repeated selection of the same archive and policy returns changed=false. A stale predecessor, changed identity, changed policy or damaged revision stops the operation. Save the returned current revision ID. Service selection and WordPress activation are separate operations.

Configure the existing process supervisor to run the following command with the site's fixed absolute paths. Configure the launcher path literally in systemd. Keep Python isolated, prevent code writes, and allow only the necessary state and site paths. A file-only service requires no sudo. A privileged lifecycle adapter requires an independently verified wrapper boundary.

```sh
/usr/bin/python3 -IB "$SITE/current/kit.zip" serve --home "$SITE"
```

Restart only the intended instance when selection changed or service health requires it. Follow the [HTTPS route and ACL rules](MANAGED-MCP.md). Test an externally trusted certificate, unauthenticated 401, foreign Origin 403, session initialization, tool discovery, exact site identity, an independently checked file read, an unlisted-file rejection and viewer write denial. Stop if the host, installation or environment is wrong.

## 5. Install and activate the matching WordPress plugin

Require a site-specific database and filesystem backup and an offline restoration test first. Save prior plugin files, active state, managed constant and settings. Set the private `JUMP_OS_MANAGED_SITE` constant as described in [the managed bridge instructions](MANAGED-MCP.md#3-configure-the-wordpress-bridge) before activating. Start with an empty operations array. For live always use the independent live tenant and URL, environment live and empty operations. This prevents exposing standalone activation through the WordPress REST adapter.

Extract the nested plugin ZIP into a clean local review directory and compare its single PHP file hash with the installed plugin. The plugin slug is `jump-os-wordpress-agent-bridge`. When the exact file is already present, skip installation. If already active, skip activation too. Otherwise use **Plugins → Add Plugin → Upload Plugin**, select the nested ZIP and activate it on the verified installation. For WP-CLI use the site user and a fixed installation and URL after checking them. Stop on unexpected installed files, an unexpected version or network activation.

```sh
wp --path="$INSTALLATION" --url="$SITE_URL" plugin install "$BRIDGE_ZIP"
wp --path="$INSTALLATION" --url="$SITE_URL" plugin activate jump-os-wordpress-agent-bridge
wp --path="$INSTALLATION" --url="$SITE_URL" plugin is-active jump-os-wordpress-agent-bridge
wp --path="$INSTALLATION" --url="$SITE_URL" plugin get jump-os-wordpress-agent-bridge --field=version
```

The first two commands apply only when absent and inactive respectively. For an existing different approved version, review the saved baseline and use the native replacement flow with that exact ZIP. Verify the PHP file hash, version, activation, managed constant, disabled direct mutations and site health afterward. An activated bridge alone cannot serve MCP or recover from failed PHP.

## 6. Stage and accept

Connect the intended Grok account to the verified public staging URL ending in `/mcp`. Use the secure bearer field or a protected custom Authorization header. [Grok Bot](https://docs.grok.com/grok-bot/mcp) documents this transport. [Consumer Grok](https://docs.grok.com/grok/connectors#custom-mcp-connectors) describes a generic authentication flow. If the intended client cannot securely attach the header, stop and decide whether to use the documented Bot connector. This release has no OAuth implementation. Verify actual account discovery, calls and denials.

- Review the actual PHP template and uncached output for every target route. Use the same diff, metadata and exact PHP approval flow in [the file procedure](MANAGED-MCP.md#4-connect-and-prove-a-file-change). For each edit record before/after source and render hashes, ACL, ownership, mode, modification time, snapshot and exact restore. Check an unchanged control page. Test a separate scoped file addition and exact removal. Keep deliberate outages on a clone.
- For every authorized plugin and theme issue separate activate, deactivate and update grants plus their matching rollback grants. Bind each action to one installed target, exact bridge operation and four distinct provider wrappers. Theme deactivation requires an installed fallback. Verify versions, licensing, intended activation state, update source and hooks. Use the [wrapper contract](MANAGED-MCP.md#5-enable-lifecycle-actions-separately). Verify actual snapshot, state, apply and offline recovery including database and all affected files, ACLs and other side effects. Refuse unknown drift. File snapshots cannot reverse a database operation. No generic provider wrappers are bundled.
- Keep the final private staging policy fixed for acceptance. Rehearse previews and record proposed approvals before selecting this revision. Re-run affected checks if policy changes. After review, keep the acceptance receipt and remove temporary staging authority through a new local policy.

The `accept` command packages operator-reviewed evidence. It cannot authenticate a Grok session or establish that an assertion is true by itself. In a private EVIDENCE directory record a JSON attestation for each check using the filename `<check>.json` and fields `check`, `revision`, `passed` (true), and `evidence_sha256` (hash of the corresponding verified private receipt). Save the corresponding nonempty private evidence as `<check>.receipt` in the same directory. Acceptance recomputes each receipt hash. The check names are `isolation`, `backup_restore`, `bridge_active`, `https_permissions`, `grok`, `theme_render_edit_restore`, `file_add_restore`, `host_recovery` and each exact granted lifecycle operation ID with `-rollback` appended. Require all six lifecycle kinds on approved test targets. Do not fabricate evidence for unavailable updates or wrappers.

```sh
python3 -IB "$KIT" accept --home "$SITE" --sha256 "$PIN" --evidence "$EVIDENCE" > "$ACCEPTANCE"
sha256sum "$ACCEPTANCE"
```

## 7. Promote and revert

Only after a distinct live deployment decision, the designated reviewer verifies the actual private staging receipts and independently approves the acceptance digest. Transfer the original release ZIP and minimal acceptance record through approved channels. It contains hashes only. Keep all configuration, grant lists, raw evidence, credentials, snapshots and site data on their originating installation. The operator must authenticate the digest out of band. It is not a digital signature.

Build the live site identity and policy from independent live evidence. Require a restorable live backup, fresh viewer credential, explicit read-only grants, empty operator arrays, no PHP approvals and no lifecycle operations. Run the same inventory and preflight. Never relabel staging as live. Prepare a review request on the live host with its own SITE, EXPECT, POLICY and PROOF and the independently approved acceptance digest. This step creates no service selection.

```sh
python3 -IB "$KIT" review --home "$SITE" --sha256 "$PIN" --policy "$POLICY" --preflight "$PROOF" --acceptance "$ACCEPTANCE" --acceptance-sha256 "$APPROVED_DIGEST" > "$REQUEST"
```

The designated reviewer verifies the five hashes in REQUEST against the release, local policy, site.json, approved staging record and actual preflight. Use an independently trusted public key for the reviewer. With an authorized offline signing key the reviewer signs the exact request bytes, for example with `openssl dgst -sha256 -sign "$REVIEWER_KEY" -out "$SIGNATURE" "$REQUEST"`. The operator installs the unmodified request and detached signature as `SITE/approvals/<release-sha256>-<policy-sha256>.json` and the matching `.sig`, mode 0640 with the same trusted group. The administrator controls this directory separately from the runtime service. The release archive never contains signing credentials. A missing or wrong signature blocks live selection. Reviewer identity depends on independent enrollment of the public key. This signature authorizes a read-only release selection only.

With this independent approval in place, select the live release.

```sh
python3 -IB "$KIT" select --home "$SITE" --sha256 "$PIN" --policy "$POLICY" --preflight "$PROOF" --expect "$EXPECT" --acceptance "$ACCEPTANCE" --acceptance-sha256 "$APPROVED_DIGEST"
```

Install the exact same nested bridge when authorized. Recheck health and denials. Each future live mutation requires the designated reviewer's direct approval and a separate verified execution path. This release does not implement live writes, an approval UI or unattended production operations.

For rollback, pause traffic and reconcile writes before changing code. Use the active receipt to restore each exact file or matched provider transition first. For a failed plugin installation restore the prior bridge files, approved managed configuration and original activation/database state from the same installation's verified backup. If WordPress is down use offline provider recovery. Verify the prior hashes and database state. Keep the vault and audit history intact. Do not roll back to a policy with revoked secrets. Stop the service, verify the registered predecessor and use the outer archive matching the failed revision.

```sh
python3 -IB "$KIT" rollback --home "$SITE" --sha256 "$PIN" --expect "$FAILED_REVISION"
```

Rollback revalidates the selected revision and its predecessor, including their prior signatures on live. A damaged or revoked approval requires offline operator reconciliation. Rollback restores the recorded prior code and matching local policy pointer. Repeated rollback is a no-op. With no managed predecessor it removes the current selection. Keep the service stopped or restore the separately recorded original unit and configuration. Restart only the correct version and recheck TLS, identity, grants, denied operations, actual source and rendered pages. No gateway switch restores WordPress data automatically.
