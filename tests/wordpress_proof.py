"""Run only against fresh WordPress/SQLite archives in a private temporary directory."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import shutil
import ssl
import subprocess
import tempfile
import zipfile
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mcp_fixture import Fixture, REPO, THEME, fixture_acl, reviewed, rollback, sha

PLUGIN = "plugin-example-activate"
SITE_CONFIG = """<?php
define('DB_NAME', 'fixture');
define('DB_USER', '');
define('DB_PASSWORD', '');
define('DB_HOST', 'localhost');
define('DB_CHARSET', 'utf8mb4');
define('DB_COLLATE', '');
define('WP_HOME', 'https://fixture.invalid');
define('WP_SITEURL', WP_HOME);
define('DISABLE_WP_CRON', true);
define('WP_HTTP_BLOCK_EXTERNAL', true);
define('WP_DISABLE_FATAL_ERROR_HANDLER', true);
define('AUTOMATIC_UPDATER_DISABLED', true);
define('JUMP_OS_MANAGED_SITE', [
    'site_url' => WP_HOME, 'environment' => 'staging', 'tenant_id' => 'fixture-staging',
    'operations' => ['plugin-example-activate' => ['kind' => 'plugin-activate', 'target' => 'example/example.php']],
]);
$table_prefix = 'wp_';
if (!defined('ABSPATH')) define('ABSPATH', __DIR__ . '/');
require_once ABSPATH . 'wp-settings.php';
"""
REQUEST = """
$_SERVER['HTTP_HOST'] = 'fixture.invalid';
$_SERVER['HTTPS'] = 'on';
$_SERVER['REQUEST_URI'] = '/';
$_SERVER['SERVER_PROTOCOL'] = 'HTTP/1.1';
$_SERVER['REQUEST_METHOD'] = 'GET';
$_SERVER['SERVER_PORT'] = '443';
require 'index.php';
"""


def run(*command, cwd=None):
    result = subprocess.run(command, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError("Fixture command failed: " + Path(command[0]).name)
    return result.stdout.strip()


def install(root, archives, bridge_zip=None):
    for name, dest in (("wordpress.zip", root), ("sqlite.zip", root / "wordpress/wp-content/plugins")):
        with zipfile.ZipFile(archives / name) as archive:
            archive.extractall(dest)
    f = Fixture(root)
    content = f.site / "wp-content"
    shutil.copy(content / "plugins/sqlite-database-integration/db.copy", content / "db.php")
    if bridge_zip is None:
        shutil.copytree(REPO / "wordpress-plugin", content / "plugins", dirs_exist_ok=True)
    shutil.copytree(REPO / "tests/fixtures/wp-content/themes/workshop", f.theme, dirs_exist_ok=True)
    (f.site / "wp-config.php").write_text(SITE_CONFIG)
    (f.plugin / "example.php").write_text("<?php\n/* Plugin Name: Fixture only */\n")
    mu = content / "mu-plugins"
    mu.mkdir(exist_ok=True)
    (mu / "offline.php").write_text("""<?php
add_filter('pre_http_request', static function(){return new WP_Error('offline');});
add_filter('pre_wp_mail', '__return_true');
""")
    wp = [shutil.which("php"), str(archives / "wp-cli.phar"), "--path=" + str(f.site), "--no-color"]
    run(*wp, "core", "install", "--url=https://fixture.invalid", "--title=Workshop", "--admin_user=fixture",
        "--admin_password=" + secrets.token_urlsafe(32), "--admin_email=fixture@example.invalid", "--skip-email")
    if bridge_zip:
        run(*wp, "plugin", "install", str(bridge_zip), "--activate")
    else:
        run(*wp, "plugin", "activate", "jump-os-wordpress-agent-bridge")
    run(*wp, "theme", "activate", "workshop")
    print("WordPress", run(*wp, "core", "version"), "SQLite", run(*wp, "eval", "echo DB_ENGINE;"))
    f.mcp["lifecycle"] = {PLUGIN: {"target": "example/example.php", **{
        k: "/fixture/" + k for k in ("state", "snapshot", "apply", "restore")
    }}}
    f.mcp["grants"]["operator"].extend([PLUGIN, PLUGIN + "-rollback"])
    return f, wp


def tls_pair(root):
    cert, key = root / "loopback.crt", root / "loopback.key"
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
        "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", key, "-out", cert)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    return server, ssl.create_default_context(cafile=cert)


def render(site, broken=False):
    request = subprocess.run(["php", "-d", "display_errors=1", "-r", REQUEST], cwd=site,
                             text=True, capture_output=True, timeout=20)
    if broken:
        assert request.returncode != 0 and "controlled fixture failure" in request.stderr + request.stdout
        return None
    assert request.returncode == 0, request.stderr
    assert "<h1>Workshop</h1>" in request.stdout, request.stdout[:200]
    return request.stdout


async def prove(f, wp, evidence, acl=False):
    server, client = tls_pair(f.root)
    url = f"https://127.0.0.1:{f.policy['port']}/mcp"
    before = (f.theme / "front-page.php").read_text().replace("Book a service visit", "Request service")
    (f.theme / "front-page.php").write_text(before)
    after = before.replace("Request service", "Book a service visit")
    functions = (f.theme / "functions.php").read_text()
    failure = functions + "throw new RuntimeException( 'controlled fixture failure' );\n"
    metadata = {}
    if acl:
        f.mcp["preserve_access_acl"] = True
        for file in ("front-page.php", "functions.php"):
            path = f.theme / file
            access = fixture_acl(path, named_permissions=4)
            metadata[file] = (access, path.stat())

    def verify_metadata(file, restored=False):
        if acl:
            access, baseline = metadata[file]
            path = f.theme / file
            assert os.listxattr(path) == ["system.posix_acl_access"]
            assert os.getxattr(path, "system.posix_acl_access") == access
            st = path.stat()
            assert (st.st_uid, st.st_gid, st.st_mode) == (baseline.st_uid, baseline.st_gid, baseline.st_mode)
            if restored:
                assert st.st_mtime_ns == baseline.st_mtime_ns
            print("Exact POSIX ACL, owner, group and mode", file, "restored" if restored else "edited")
    initial = render(f.site)
    assert "Request service" in initial
    proof = {}
    for phase in ("preview", "apply", "recover"):
        f.start(server)
        # Test harness only. Substitute four fixed local commands for private sudo wrappers.
        lifecycle = f.config.mcp.handlers[PLUGIN].args[0]
        lifecycle.check_wrapper = lambda _: None  # Only fixture subprocesses, no sudo.
        for verb in ("snapshot", "state", "restore"):
            lifecycle.commands[verb] = (os.sys.executable, str(REPO / "tests/fixtures/sqlite_backup.py"),
                                         str(f.root), verb)
        lifecycle.commands["apply"] = (*wp, "jump-os", "lifecycle", PLUGIN)
        async with httpx.AsyncClient(verify=client, trust_env=False, headers={
            "Authorization": "Bearer " + f.tokens["operator"]
        }) as http, streamable_http_client(url, http_client=http) as (read, write, _), ClientSession(read, write) as session:
            init = await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
            assert {THEME + name for name in ["diff", "read", "edit", "restore"]} <= names
            assert PLUGIN in names
            print("SDK HTTPS", phase, init.protocolVersion, len(names), "tools")

            async def call(name, **args):
                response = await session.call_tool(name, args)
                assert not response.isError, response.content
                return json.loads(response.content[0].text)

            if phase == "preview":
                for file, source in (("front-page.php", after), ("functions.php", failure)):
                    original = await call(THEME + "read", file=file)
                    assert original["content"] == (before if file == "front-page.php" else functions)
                    preview = await call(THEME + "diff", file=file, content=source)
                    assert preview["before_sha256"] == original["sha256"]
                    # Simulate a private host review by approving only these two known PHP changes.
                    f.mcp["approved_php_diffs"].append(preview["approval_sha256"])
                    proof[file] = reviewed(preview, source)
                print("Before", initial.strip())
            elif phase == "apply":
                receipt = await call(THEME + "edit", **proof["front-page.php"])
                verify_metadata("front-page.php")
                actual = render(f.site)
                assert actual == initial.replace("Request service", "Book a service visit")
                assert (f.theme / "front-page.php").read_text() == after
                subprocess.run(["git", "apply", "--check", "--reverse", "-"], cwd=f.site, check=True,
                               text=True, input=receipt["diff"])
                print("After", actual.strip(), "\n", receipt["diff"], sep="\n")
                print("SHA-256 before", receipt["before_sha256"], "after", receipt["after_sha256"],
                      "diff", receipt["diff_sha256"])
                if evidence:
                    (evidence / "front-page.php").write_bytes((f.theme / "front-page.php").read_bytes())
                    (evidence / "render.diff").write_text(receipt["diff"])
                    (evidence / "before.html").write_text(initial)
                    (evidence / "after.html").write_text(actual)
                restored = await call(THEME + "restore", **rollback(receipt))
                verify_metadata("front-page.php", restored=True)
                assert restored["sha256"] == sha(before) and render(f.site) == initial
                print("Exact theme source and rendered output restored")
                # Snapshot a quiescent SQLite-backed site and run the real bridge command.
                activation = await call(PLUGIN)
                assert activation["before_sha256"] != activation["after_sha256"]
                restored = await call(PLUGIN + "-rollback", **activation_args(activation))
                assert restored["sha256"] == activation["before_sha256"]
                print("Managed WP-CLI activation and offline filesystem + SQLite rollback verified")
                bad = await call(THEME + "edit", **proof["functions.php"])
                verify_metadata("functions.php")
                render(f.site, broken=True)
                print("Controlled functions.php failure reproduced")
            else:
                render(f.site, broken=True)
                restored = await call(THEME + "restore", **rollback(bad))
                verify_metadata("functions.php", restored=True)
                assert restored["sha256"] == sha(functions)
                assert (f.theme / "functions.php").read_bytes() == functions.encode()
                assert render(f.site) == initial
                if evidence:
                    (evidence / "restored.html").write_text(render(f.site))
                print("Cold gateway restart, host-only recovery and exact re-render verified")


def activation_args(receipt):
    return {k: receipt[k] for k in ("snapshot_id", "after_sha256")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, help="local wordpress.zip, sqlite.zip and wp-cli.phar")
    parser.add_argument("--evidence", type=Path, help="new output directory for the synthetic render and patch")
    parser.add_argument("--acl", action="store_true", help="apply and verify Linux access ACLs on both templates")
    args = parser.parse_args()
    if args.evidence:
        args.evidence.mkdir()
    with tempfile.TemporaryDirectory(prefix="jump-wp-proof-") as temp:
        f, wp = install(Path(temp), args.archives.resolve())
        try:
            asyncio.run(prove(f, wp, args.evidence, args.acl))
        finally:
            f.close()


if __name__ == "__main__":
    main()
