# Reproducing the managed connector checks

Run from a clean checkout on Linux. Use Python 3.11+, Git, OpenSSL, Caddy, unzip, PHP CLI with Phar and PDO SQLite, and a private temporary directory on a filesystem with Linux POSIX ACLs and O_TMPFILE support. The gateway itself uses only the Python standard library. The optional HTTPS proof uses the official MCP Python client.

## Fast regression suite

```sh
python3 -m py_compile gateway/*.py client/*.py scripts/*.py tests/*.py tests/fixtures/*.py
php -l wordpress-plugin/jump-os-wordpress-agent-bridge/jump-os-wordpress-agent-bridge.php
python3 -m unittest discover -s tests -v
git diff --check
```

PHP must be available for the bridge fixtures to run. The PHP unit tests substitute WordPress APIs. The gateway tests create local listeners, tokens and directories, and exercise authorization, protocol negotiation, configured file names, isolation, failure receipts, concurrent requests and rollback.

## Disposable HTTPS and WordPress proof

Download the three public dependencies to an empty directory. The hashes below identify the archives used for this candidate. Verify them before executing or extracting anything. Do not point these scripts at an existing site.

```sh
set -eu
work="$(mktemp -d)"
curl -fLsS https://wordpress.org/wordpress-7.2.zip -o "$work/wordpress.zip"
curl -fLsS https://downloads.wordpress.org/plugin/sqlite-database-integration.3.2.1.zip -o "$work/sqlite.zip"
curl -fLsS https://github.com/wp-cli/wp-cli/releases/download/v3.0.1/wp-cli-3.0.1.phar -o "$work/wp-cli.phar"
(cd "$work" && sha256sum -c - <<'CHECKSUMS'
1c2cc8b25bf47aedc0bf5efcdd3188280cadab326ef40f2f90f84940517889a7  wordpress.zip
931fb6767b8296e69eb6e681725f4b194cc7faabb9b0976150553d14277bf798  sqlite.zip
9fa301a5a49818abc77f5a0c70656978487cefc53150c1abc3ac2562d733a161  wp-cli.phar
CHECKSUMS
)
python3 -m venv "$work/sdk"
"$work/sdk/bin/python" -m pip install 'mcp==1.30.0'
"$work/sdk/bin/python" tests/caddy_proof.py
"$work/sdk/bin/python" tests/wordpress_proof.py "$work" --acl --evidence "$work/evidence"
php tests/fixtures/wp_updates.php "$work/wordpress.zip" "$work/sqlite.zip" "$work/wp-cli.phar"
cmp "$work/evidence/before.html" "$work/evidence/restored.html"
cmp "$work/evidence/front-page.php" tests/fixtures/wp-content/themes/workshop/front-page.php
sha256sum "$work/evidence/"*
```

| Check | Local evidence |
| --- | --- |
| Caddy | The repository snippet exposes the exact HTTPS path on loopback. Anonymous requests receive 401, an unexpected origin receives 403, and the viewer discovers only three tools. |
| SDK | A temporary trusted loopback certificate exercises initialize, initialized, list and calls with protocol 2025-11-25. The operator fixture exposes 13 tools. |
| Render | A fresh WordPress 7.2 installation with SQLite Integration 3.2.1 boots via a simulated homepage request. The theme’s PHP template changes “Request service” to “Book a service visit”. Only that text changes in HTML. |
| Access ACLs | The `--acl` fixture verifies exact POSIX ACL bytes, owner, group and mode after edits to both PHP files, plus original modification times after restore. Omit the flag to exercise the default policy. |
| Exact diff | The [single-file commit](https://github.com/jumpstartscaling/jump-os-wordpress-agent-kit/commit/d0e0450c78b4aec5af0955416bd86df5a14b0a79) contains the edited fixture. The gateway patch passes reverse `git apply --check` at the WordPress root. Its SHA-256 is `6898ebe271a23f3f990c4b91de25625052cf2d247a3d46feb467e2783e309670`. |
| Lifecycle | The host harness substitutes four local commands for private sudo wrappers. WP-CLI 3.0.1 runs the bridge against WordPress. A quiescent fixture backup and offline SQLite rollback restore the measured site hash after plugin activation. |
| Recovery | The fixture adds a controlled exception to `functions.php`, observes WordPress fail, recreates the gateway and client, confirms WordPress still fails, restores through MCP, and checks the original source and rendered HTML. |
| Updates | The separate PHP smoke test supplies local synthetic packages through WordPress download hooks. Core upgraders update an active plugin and theme from 1.0.0 to 2.0.0 and preserve activation. No commercial updater or provider backup is exercised. |

These results establish local interoperability and fail-closed behavior. A real account, external TLS routing, host permissions, actual mounts, database isolation, cache invalidation, provider backup adapters, licenses and live operations require separate evidence. Follow the [operator guide](MANAGED-MCP.md).
