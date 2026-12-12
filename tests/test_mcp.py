import concurrent.futures
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp_fixture import (Fixture, REPO, PLUGIN, THEME, VERSIONS, fixture_acl, reviewed,
                         rollback, sha, tenant_gateway)
import managed_files
from managed_lifecycle import Lifecycle


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.f = f = Fixture(Path(temp.name))
        self.addCleanup(f.close)
        self.style = f.theme / "style.css"
        self.style.write_bytes(b"body {}\r\n/* no newline */")
        self.style.chmod(0o640)
        (f.theme / "parts").mkdir()
        f.start()

    def test_handshake_versions_notifications_and_session_binding(self):
        f = self.f
        msg = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "tools/list"})
        self.assertEqual(f.send(msg)[0], 400)
        for requested in [*VERSIONS, "unknown"]:
            h = f.handshake(version=requested)
            self.assertEqual(f.connection_header, "close")
            self.assertTrue(h["MCP-Session-Id"])
            self.assertEqual(h["MCP-Protocol-Version"], requested if requested in VERSIONS else VERSIONS[0])
            self.assertEqual(f.send(msg, headers=h)[0], 200)
            self.assertEqual(f.send(msg, "viewer", h)[0], 404)
            self.assertEqual(f.send(msg, headers={**h, "MCP-Protocol-Version": "future"})[0], 400)
            self.assertEqual(f.send("", method="DELETE", headers=h), (200, None))
            self.assertEqual(f.send(msg, headers=h)[0], 404)
        init = {"jsonrpc": "2.0", "id": "test", "method": "initialize", "params": {
            "protocolVersion": VERSIONS[0], "capabilities": {}, "clientInfo": {"name": "fixture", "version": "1"}}}
        self.assertEqual(f.send(json.dumps(init))[0], 200)
        h = {"MCP-Session-Id": f.session_id, "MCP-Protocol-Version": VERSIONS[0]}
        self.assertEqual(f.send(msg, headers=h)[0], 400)
        self.assertEqual(f.send('{"jsonrpc":"2.0","method":"notifications/initialized"}', headers=h), (202, None))
        self.assertEqual(f.send(msg, headers={**h, "MCP-Protocol-Version": VERSIONS[1]})[0], 400)
        self.assertEqual(f.send(msg, headers={"MCP-Session-Id": h["MCP-Session-Id"]})[0], 400)
        self.assertEqual(f.send(msg, headers=h)[0], 200)

    def test_transport_rejects_unauthorized_origin_content_type_size_and_unknowns(self):
        f = self.f
        self.assertEqual(f.send("{}", role=None)[0], 401)
        self.assertEqual(f.send("{}", headers={"Authorization": "Bearer invalid"})[0], 401)
        self.assertEqual(f.send("", method="GET")[0], 405)
        self.assertEqual(f.send("{}", path="/mcp?token=bad")[0], 404)
        self.assertEqual(f.send("{}", path="/v1/operations/anything")[0], 404)
        for origin in ("https://untrusted.invalid", "https://client.invalid:99999", "null"):
            self.assertEqual(f.send("{}", headers={"Origin": origin})[0], 403)
        for key, val, expected in (("Content-Type", "text/plain", 415), ("Accept", "text/html", 406),
                                   ("Content-Length", "-1", 400), ("Content-Length", "1048577", 413)):
            self.assertEqual(f.send("{}", headers={key: val})[0], expected)
        for raw, code in (("{", -32700), ("[]", -32600), ('{"a":0,"a":1}', -32700)):
            self.assertEqual(f.send(raw)[1]["error"]["code"], code)
        self.assertEqual(f.rpc("ping", headers={"Origin": "https://client.invalid"})[1]["result"], {})
        self.assertEqual(f.rpc("resources/list")[1]["error"]["code"], -32601)
        self.assertEqual(f.rpc("tools/call", {"name": "shell"})[1]["error"]["code"], -32602)

    def test_discovery_call_permissions_and_audit_redaction(self):
        f = self.f
        tools = f.rpc("tools/list", role="viewer")[1]["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, {"site-info", THEME + "read", THEME + "diff"})
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))
        self.assertTrue(all(not t["inputSchema"]["additionalProperties"] for t in tools))
        self.assertEqual(f.call(PLUGIN + "read", role="viewer", file="main.js")["code"], -32602)
        secret = "source-only-string"
        args = reviewed(f.call(THEME + "diff", "viewer", file="style.css", content=secret), secret)
        self.assertEqual(f.call(THEME + "edit", "viewer", **args)["code"], -32602)
        for extra in ("site_url", "path", "command", "tenant_id", "root", "plugin"):
            self.assertEqual(f.call(THEME + "edit", **args, **{extra: "evil"})["code"], -32602)
        notification = {"jsonrpc": "2.0", "method": "tools/call",
                        "params": {"name": THEME + "edit", "arguments": args}}
        self.assertEqual(f.send(json.dumps(notification), headers=f.sessions["operator"])[0], 400)
        self.assertNotEqual(self.style.read_text(), secret)
        self.assertIn("snapshot_id", f.call(THEME + "edit", **args))
        log = f.audit.read_text()
        for value in (secret, *f.tokens.values(), str(f.site)):
            self.assertNotIn(value, log)

    def test_live_refuses_write_policy_and_cross_site_restore(self):
        f = self.f
        receipt = self.edit()
        f.mcp["environment"] = "live"
        with self.assertRaises(tenant_gateway.PolicyError):
            f.load()
        f.mcp["grants"]["operator"] = [THEME + "read", THEME + "diff"]
        f.start()
        self.assertEqual(f.call("site-info")["environment"], "live")
        self.assertEqual(f.call(THEME + "restore", **rollback(receipt))["code"], -32602)
        f.mcp["environment"] = "staging"
        f.mcp["grants"]["operator"] += [THEME + "restore"]
        f.policy["tenant_id"] = "another-site"
        f.start()
        self.assertEqual(f.call(THEME + "restore", **rollback(receipt))["error"], "wrong_site")
        self.assertEqual(sha(self.style.read_text()), receipt["after_sha256"])

    def test_reject_escapes_protected_files_and_noncanonical_roots(self):
        f = self.f
        for name in ("../wp-config.php", "/etc/passwd", "a/../../b.js", "a//c.php", "%2e%2e/style.css",
                     "wp-config.php", ".env", ".htaccess", "config.php", "private/key.php", "x\\y.php",
                     "vendor/lib.php", "style.css\0.js", "credentials.txt", "data.sql", ".git/index.php", "backdoor.php.css", "wp-load.php"):
            with self.subTest(name=name):
                self.assertEqual(f.call(THEME + "read", file=name)["code"], -32602)
                self.assertFalse(managed_files.safe_file(name))
        files = f.mcp["roots"]["theme-workshop"]
        files["wp-config.php"] = ["read"]
        with self.assertRaises(tenant_gateway.PolicyError):
            f.load()
        del files["wp-config.php"]
        for field, invalid in (("installation_id", "0:0"), ("installation", str(f.site) + "/../wordpress"),
                               ("snapshots", str(f.site / "wp-content"))):
            old = f.mcp[field]
            f.mcp[field] = invalid
            with self.assertRaises(tenant_gateway.PolicyError):
                f.load()
            f.mcp[field] = old
        f.mcp["roots"]["plugin-jump-os-wordpress-agent-bridge"] = {}
        with self.assertRaises(tenant_gateway.PolicyError):
            f.load()

    def test_symlink_hardlink_fifo_and_directory_substitution(self):
        f = self.f
        outside = f.root / "outside"
        outside.write_text("private site")
        self.style.unlink()
        for create in (lambda: self.style.symlink_to(outside), lambda: self.style.hardlink_to(outside),
                       lambda: os.mkfifo(self.style)):
            create()
            self.assertIn("error", f.call(THEME + "read", file="style.css"))
            self.style.unlink()
        (f.theme / "parts").rmdir()
        (f.theme / "parts").symlink_to(f.root)
        self.assertIn("error", f.call(THEME + "diff", file="parts/new.css", content="new"))
        f.theme.rename(f.root / "detached")
        f.theme.mkdir()
        self.style.write_text("sibling")
        self.assertEqual(f.call(THEME + "read", file="style.css")["error"], "root_changed")
        self.assertEqual(outside.read_text(), "private site")

    def edit(self, new="changed\n"):
        f = self.f
        preview = f.call(THEME + "diff", file="style.css", content=new)
        receipt = f.call(THEME + "edit", **reviewed(preview, new))
        self.assertEqual(receipt["diff"], preview["diff"])
        self.assertEqual(receipt["diff_sha256"], sha(preview["diff"]))
        return receipt

    def test_exact_diff_preconditions_restore_mode_bytes_and_replay(self):
        f = self.f
        original = self.style.read_bytes()
        mtime = self.style.stat().st_mtime_ns
        new = "body {color: green;}\n"
        preview = f.call(THEME + "diff", file="style.css", content=new)
        self.assertIn("\\ No newline at end of file", preview["diff"])
        for field in ("diff_sha256", "before_sha256"):
            args = reviewed(preview, new)
            args[field] = "0" * 64
            self.assertEqual(f.call(THEME + "edit", **args)["error"], "preview_mismatch")
        receipt = self.edit(new)
        self.assertEqual(self.style.read_text(), new)
        self.assertEqual(self.style.stat().st_mode & 0o777, 0o640)
        self.style.write_text("other change")
        self.assertIn("error", f.call(THEME + "restore", **rollback(receipt)))
        self.assertEqual(self.style.read_text(), "other change")
        self.style.write_text(new)
        f.start()
        self.assertTrue(f.call(THEME + "restore", **rollback(receipt))["restored"])
        self.assertEqual(self.style.read_bytes(), original)
        self.assertEqual(self.style.stat().st_mtime_ns, mtime)
        self.assertEqual(self.style.stat().st_mode & 0o777, 0o640)
        self.assertIn("error", f.call(THEME + "restore", **rollback(receipt)))

    def test_add_is_exclusive_and_rollback_removes_only_exact_addition(self):
        for prefix, target, path in ((THEME, self.f.theme, "parts/new.css"), (PLUGIN, self.f.plugin, "main.js")):
            f = self.f
            text = "/* fixture */\n"
            preview = f.call(prefix + "diff", file=path, content=text)
            self.assertEqual(preview["before_sha256"], "missing")
            receipt = f.call(prefix + "add", **reviewed(preview, text))
            self.assertEqual((target / path).read_text(), text)
            self.assertIn("error", f.call(prefix + "add", **reviewed(preview, text)))
            self.assertTrue(f.call(prefix + "restore", **rollback(receipt))["restored"])
            self.assertFalse((target / path).exists())

    def test_unapproved_php_and_corrupt_snapshot_do_not_write(self):
        f = self.f
        source = f.theme / "functions.php"
        source.write_text("<?php\n")
        proposed = "<?php\n// fixture\n"
        preview = f.call(THEME + "diff", file=source.name, content=proposed)
        args = reviewed(preview, proposed)
        self.assertEqual(f.call(THEME + "edit", **args)["error"], "php_diff_not_approved")
        f.mcp["approved_php_diffs"].append(preview["approval_sha256"])
        f.start()
        receipt = f.call(THEME + "edit", **args)
        (f.vault / receipt["snapshot_id"]).write_text("{}")
        self.assertEqual(f.call(THEME + "restore", **rollback(receipt))["error"], "snapshot_corrupted")
        self.assertEqual(source.read_text(), proposed)

    def test_failure_before_snapshot_and_after_publication(self):
        f = self.f
        original = self.style.read_bytes()
        args = reviewed(f.call(THEME + "diff", file="style.css", content="change"), "change")
        with patch.object(managed_files.Store, "save", side_effect=OSError):
            self.assertIn("error", f.call(THEME + "edit", **args))
        self.assertEqual(original, self.style.read_bytes())
        publish = managed_files.persist

        def fail_after_write(parent, name, *args):
            publish(parent, name, *args)
            if name == "style.css":
                raise OSError

        with patch.object(managed_files, "persist", fail_after_write):
            receipt = f.call(THEME + "edit", **args)
        self.assertEqual(receipt["error"], "verify_change_before_retry")
        self.assertTrue(f.call(THEME + "restore", file="style.css", snapshot_id=receipt["snapshot_id"],
                               after_sha256=receipt["after_sha256"])["restored"])
        self.assertEqual(original, self.style.read_bytes())

    def test_template_profiles_default_to_read_only_and_reject_mixed_authority(self):
        f = self.f
        urls = set()
        for environment in ("staging", "live"):
            example = json.loads((REPO / f"examples/managed-{environment}.template.json").read_text())
            urls.add(example["mcp"]["site_url"])
            for key in ("installation", "installation_id", "snapshots"):
                example["mcp"][key] = f.mcp[key]
            for key in ("audit_log", "token_hashes"):
                example[key] = f.policy[key]
            f.policy = example
            config = f.load()
            self.assertEqual(config.mcp.environment, environment)
            for names in config.mcp.grants.values():
                self.assertTrue(all(config.mcp.tools[n]["annotations"]["readOnlyHint"] for n in names))
            f.policy["operations"] = {}
            with self.assertRaises(tenant_gateway.PolicyError):
                f.load()
        self.assertEqual(len(urls), 2)

    def test_only_explicit_read_accepts_a_real_posix_access_acl(self):
        f = self.f
        original = self.style.read_bytes().decode()
        edit = reviewed(f.call(THEME + "diff", file="style.css", content="changed"), "changed")
        acl = fixture_acl(self.style)
        result = f.call(THEME + "read", "viewer", file="style.css")
        self.assertEqual(result, {"file": "style.css", "content": original, "sha256": sha(original)})
        self.assertEqual(f.call(THEME + "diff", file="style.css", content="changed")["error"], "unsafe_file")
        self.assertEqual(f.call(THEME + "edit", **edit)["error"], "unsafe_file")
        self.assertEqual(os.getxattr(self.style, "system.posix_acl_access"), acl)
        self.assertEqual(self.style.read_bytes().decode(), original)
        self.assertEqual(list(f.vault.iterdir()), [])
        os.setxattr(self.style, "user.fixture", b"unsupported")
        self.assertEqual(f.call(THEME + "read", file="style.css")["error"], "unsafe_file")

    def test_preservation_policy_rejects_non_boolean_and_writable_live_roots(self):
        f = self.f
        for invalid in ("true", 1, None):
            f.mcp["preserve_access_acl"] = invalid
            with self.assertRaises(tenant_gateway.PolicyError):
                f.load()
        f.mcp.update(environment="live", preserve_access_acl=True)
        f.mcp["grants"]["operator"] = [THEME + "read"]
        with self.assertRaises(tenant_gateway.PolicyError):
            f.load()

    def test_live_acl_review_has_no_mutation_routes_or_operator(self):
        f = self.f
        f.mcp.update(environment="live", preserve_access_acl=True,
                     roots={"theme-workshop": {"style.css": ["read", "diff"]}})
        f.mcp["grants"]["operator"] = []
        f.policy["token_hashes"]["operator"] = []
        acl = fixture_acl(self.style, named_permissions=4)
        original = self.style.read_bytes()
        f.start()
        self.assertEqual(f.send("{}", role="operator")[0], 401)
        self.assertEqual(set(f.config.mcp.tools), {"site-info", THEME+"read", THEME+"diff"})
        self.assertEqual(f.call(THEME+"read", "viewer", file="style.css")["content"], original.decode())
        preview = f.call(THEME+"diff", "viewer", file="style.css", content="new")
        self.assertIn("metadata_sha256", preview)
        self.assertEqual(f.call(THEME+"edit", "viewer", **reviewed(preview, "new"))["code"], -32602)
        self.assertEqual(self.style.read_bytes(), original)
        self.assertEqual(os.getxattr(self.style, "system.posix_acl_access"), acl)
        self.assertEqual(list(f.vault.iterdir()), [])
        f.mcp["approved_php_diffs"] = ["a"*64]
        with self.assertRaises(tenant_gateway.PolicyError):
            f.load()
        f.mcp["approved_php_diffs"] = []
        f.mcp["grants"]["operator"] = [THEME+"read"]
        with self.assertRaises(tenant_gateway.PolicyError):
            f.load()

    def test_staging_acl_roundtrip_preserves_metadata_and_checks_receipt(self):
        f = self.f
        f.mcp["preserve_access_acl"] = True
        f.start()
        acl = fixture_acl(self.style)
        # Inherited entries on the new inode may differ from those on the original.
        fixture_acl(f.theme, "system.posix_acl_default", named_permissions=4)
        original = self.style.read_bytes()
        baseline = self.style.stat()
        preview = f.call(THEME + "diff", file="style.css", content="new")
        self.assertEqual(len(preview["metadata_sha256"]), 64)
        self.assertNotIn("access_acl", preview)
        args = reviewed(preview, "new")
        self.assertEqual(f.call(THEME + "edit", "viewer", **args)["code"], -32602)
        self.assertEqual(f.call(THEME + "edit", **args, access_acl=acl.hex())["code"], -32602)
        self.assertEqual(f.call(THEME + "edit", **{**args, "metadata_sha256": "0"*64})["error"],
                         "preview_mismatch")
        receipt = f.call(THEME + "edit", **args)
        self.assertEqual(self.style.read_bytes(), b"new")
        self.assertEqual(os.getxattr(self.style, "system.posix_acl_access"), acl)
        self.assertEqual(os.listxattr(f.vault / receipt["snapshot_id"]), [])
        f.start()
        self.assertTrue(f.call(THEME + "restore", **rollback(receipt))["restored"])
        self.assertEqual(self.style.read_bytes(), original)
        self.assertEqual(os.getxattr(self.style, "system.posix_acl_access"), acl)
        restored = self.style.stat()
        for key in ("st_uid", "st_gid", "st_mode", "st_mtime_ns"):
            self.assertEqual(getattr(restored, key), getattr(baseline, key))
        self.assertNotIn(acl.hex(), f.audit.read_text())

    def test_stale_acl_refuses_preview_approval_and_restore_even_with_same_mode(self):
        f = self.f
        f.mcp["preserve_access_acl"] = True
        f.start()
        file = f.theme / "functions.php"
        file.write_text("<?php\n")
        fixture_acl(file)
        mode = file.stat().st_mode
        proposed = "<?php\n// proposed\n"
        old = f.call(THEME + "diff", file=file.name, content=proposed)
        f.mcp["approved_php_diffs"] = [old["approval_sha256"]]
        f.start()
        fixture_acl(file, named_permissions=4)
        self.assertEqual(file.stat().st_mode, mode)
        self.assertEqual(f.call(THEME + "edit", **reviewed(old, proposed))["error"], "preview_mismatch")
        current = f.call(THEME + "diff", file=file.name, content=proposed)
        self.assertNotEqual(old["approval_sha256"], current["approval_sha256"])
        args = reviewed(current, proposed)
        self.assertEqual(f.call(THEME + "edit", **args)["error"], "php_diff_not_approved")
        self.assertEqual(list(f.vault.iterdir()), [])
        f.mcp["approved_php_diffs"] = [current["approval_sha256"]]
        f.start()
        receipt = f.call(THEME + "edit", **args)
        fixture_acl(file)
        self.assertEqual(f.call(THEME + "restore", **rollback(receipt))["error"], "snapshot_mismatch")
        self.assertEqual(file.read_text(), proposed)
        self.assertTrue((f.vault / receipt["snapshot_id"]).exists())

    def test_staging_rechecks_unpublished_file_after_guard(self):
        f = self.f
        f.mcp["preserve_access_acl"] = True
        f.start()
        acl = fixture_acl(self.style)
        original = self.style.read_bytes()
        args = reviewed(f.call(THEME + "diff", file=self.style.name, content="new"), "new")
        check = managed_files.Root.check

        def changed_temporary(root, *params):
            check(root, *params)
            for temporary in f.theme.glob(".jump-*/payload"):
                fixture_acl(temporary, named_permissions=4)

        with patch.object(managed_files.Root, "check", changed_temporary):
            self.assertEqual(f.call(THEME + "edit", **args)["error"], "verify_change_before_retry")
        self.assertEqual(self.style.read_bytes(), original)
        self.assertEqual(os.getxattr(self.style, "system.posix_acl_access"), acl)
        self.assertFalse(list(f.theme.glob(".jump-*")))

    def test_unpublished_contents_are_inside_a_private_directory(self):
        f = self.f
        f.mcp["preserve_access_acl"] = True
        f.start()
        fixture_acl(self.style, named_permissions=4)
        fixture_acl(f.plugin, "system.posix_acl_default", named_permissions=4)
        checked = []

        def inspect_publish(publish):
            def wrapped(src, dst, **kwargs):
                if dst in ("style.css", "main.js"):
                    work = os.fstat(kwargs["src_dir_fd"])
                    self.assertNotEqual(work.st_ino, os.fstat(kwargs["dst_dir_fd"]).st_ino)
                    self.assertEqual(work.st_uid, os.geteuid())
                    self.assertEqual(work.st_mode & 0o777, 0o700)
                    checked.append(dst)
                return publish(src, dst, **kwargs)
            return wrapped

        with patch.object(os, "replace", inspect_publish(os.replace)), patch.object(os, "link", inspect_publish(os.link)):
            receipt = self.edit()
            self.assertTrue(f.call(THEME + "restore", **rollback(receipt))["restored"])
            args = reviewed(f.call(PLUGIN + "diff", file="main.js", content="new"), "new")
            self.assertIn("snapshot_id", f.call(PLUGIN + "add", **args))
        self.assertEqual(checked, ["style.css", "style.css", "main.js"])
        for directory in (f.theme, f.plugin, f.vault):
            self.assertFalse(list(directory.glob(".jump-*")))

    def test_opt_in_refuses_failed_acl_copy_extra_attributes_and_snapshot_acl(self):
        f = self.f
        f.mcp["preserve_access_acl"] = True
        f.start()
        original = self.style.read_bytes()
        acl = fixture_acl(self.style)
        args = reviewed(f.call(THEME + "diff", file=self.style.name, content="changed"), "changed")
        for fault in (PermissionError, None):
            with patch.object(managed_files.os, "setxattr", side_effect=fault):
                self.assertEqual(f.call(THEME + "edit", **args)["error"], "verify_change_before_retry")
            self.assertEqual(self.style.read_bytes(), original)
            self.assertEqual(os.getxattr(self.style, "system.posix_acl_access"), acl)
            self.assertFalse(list(f.theme.glob(".jump-*")))
        receipt = f.call(THEME + "edit", **args)
        fixture_acl(f.vault / receipt["snapshot_id"])
        self.assertEqual(f.call(THEME + "restore", **rollback(receipt))["error"], "unsafe_file")
        os.setxattr(self.style, "user.fixture", b"unsupported")
        for action, params in (("diff", {"file": self.style.name, "content": "new"}), ("edit", args),
                               ("restore", rollback(receipt))):
            self.assertEqual(f.call(THEME + action, **params)["error"], "unsafe_file")
        self.assertEqual(self.style.read_bytes(), b"changed")

    def test_add_cannot_publish_a_file_inheriting_an_access_acl(self):
        f = self.f
        name = "parts/new.css"
        args = reviewed(f.call(THEME + "diff", file=name, content="new"), "new")
        # A default directory ACL is inherited by the temporary output file.
        fixture_acl(f.theme / "parts", "system.posix_acl_default")
        self.assertIn("error", f.call(THEME + "add", **args))
        self.assertEqual(list((f.theme / "parts").iterdir()), [])
        self.assertEqual(list(f.vault.iterdir()), [])

    def test_opt_in_add_uses_kernel_inheritance_and_never_sets_its_own_acl(self):
        f = self.f
        f.mcp["preserve_access_acl"] = True
        f.start()
        name = "main.js"
        path = f.plugin / name
        fixture_acl(f.plugin, "system.posix_acl_default", named_permissions=4)
        args = reviewed(f.call(PLUGIN + "diff", file=name, content="new"), "new")
        self.assertFalse(list(f.plugin.iterdir()))
        fixture_acl(f.plugin, "system.posix_acl_default")
        self.assertEqual(f.call(PLUGIN + "add", **args)["error"], "preview_mismatch")
        self.assertFalse(list(f.vault.iterdir()))
        args = reviewed(f.call(PLUGIN + "diff", file=name, content="new"), "new")
        reference = f.plugin / "expected"
        reference.write_bytes(b"")
        expected = os.getxattr(reference, "system.posix_acl_access")
        with patch.object(managed_files.os, "setxattr", side_effect=AssertionError):
            receipt = f.call(PLUGIN + "add", **args)
        self.assertEqual(path.read_text(), "new")
        self.assertEqual(os.getxattr(path, "system.posix_acl_access"), expected)
        self.assertEqual(path.stat().st_mode, reference.stat().st_mode)
        fixture_acl(path, named_permissions=4)
        self.assertEqual(f.call(PLUGIN + "restore", **rollback(receipt))["error"], "snapshot_mismatch")
        self.assertTrue(path.exists())
        os.setxattr(path, "system.posix_acl_access", expected)
        self.assertTrue(f.call(PLUGIN + "restore", **rollback(receipt))["restored"])
        self.assertFalse(path.exists())

    def test_opt_in_add_refuses_unsupported_inheritance_probe(self):
        f = self.f
        f.mcp["preserve_access_acl"] = True
        f.start()
        fixture_acl(f.plugin, "system.posix_acl_default")
        args = reviewed(f.call(PLUGIN + "diff", file="main.js", content="new"), "new")
        open_fd = os.open

        def no_tmpfile(path, flags, *params, **kwargs):
            if flags & os.O_TMPFILE == os.O_TMPFILE:
                raise OSError
            return open_fd(path, flags, *params, **kwargs)

        with patch.object(managed_files.os, "open", no_tmpfile):
            self.assertIn("error", f.call(PLUGIN + "add", **args))
        self.assertEqual(list(f.plugin.iterdir()), [])
        self.assertEqual(list(f.vault.iterdir()), [])

    def test_access_acl_on_snapshot_or_restore_target_is_refused(self):
        for protected in ("snapshot", "target"):
            with self.subTest(protected=protected):
                receipt = self.edit("changed " + protected)
                archived = self.f.vault / receipt["snapshot_id"]
                fixture_acl(archived if protected == "snapshot" else self.style)
                self.assertEqual(self.f.call(THEME + "restore", **rollback(receipt))["error"], "unsafe_file")
                self.assertEqual(self.style.read_text(), "changed " + protected)
                self.assertTrue(archived.exists())

    def test_unsupported_metadata_untrusted_wrappers_and_plugin_code_are_refused(self):
        f = self.f
        with patch.object(managed_files.os, "listxattr", return_value=["system.posix_acl_default"]):
            self.assertEqual(f.call(THEME + "read", file="style.css")["error"], "unsafe_file")
        with self.assertRaises(managed_files.Refused):
            Lifecycle.check_wrapper(("/usr/bin/sudo", "-n", str(self.style)))
        denied = f.call(PLUGIN + "diff", file="main.js", content="<?php echo 42;")
        self.assertEqual(denied["error"], "unexpected_executable_content")

    def test_nested_mount_and_last_moment_external_change_are_refused(self):
        f = self.f
        real_identity = managed_files.identity
        child = (f.theme / "parts").stat().st_ino

        def different_mount(fd):
            dev, inode, mount = real_identity(fd)
            return [dev, inode, mount + int(inode == child)]

        with patch.object(managed_files, "identity", different_mount):
            result = f.call(THEME + "diff", file="parts/new.css", content="new")
            self.assertEqual(result["error"], "mount_crossing")
        args = reviewed(f.call(THEME + "diff", file="style.css", content="mine"), "mine")
        real_persist = managed_files.persist

        def external_change(parent, name, *params):
            if name == "style.css":
                self.style.write_text("external update")
            return real_persist(parent, name, *params)

        with patch.object(managed_files, "persist", external_change):
            self.assertIn("error", f.call(THEME + "edit", **args))
        self.assertEqual(self.style.read_text(), "external update")

    def test_two_writers_same_preview_one_wins(self):
        f = self.f
        args = [reviewed(f.call(THEME + "diff", file="style.css", content=t), t) for t in ("one", "two")]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda a: f.call(THEME + "edit", **a), args))
        self.assertEqual(sum("snapshot_id" in r for r in results), 1)
        self.assertIn("preview_mismatch", [r.get("error") for r in results])

    def test_lifecycle_backup_and_state_receipts_gate_every_mutation(self):
        f = self.f
        op = PLUGIN + "activate"
        spec = {k: "/fixture/" + k for k in ("state", "apply", "snapshot", "restore")}
        f.mcp["lifecycle"] = {op: {**spec, "target": "example/example.php"}}
        f.mcp["grants"]["operator"].extend([op, op + "-rollback"])
        f.start()
        self.assertEqual(f.call(op, "viewer")["code"], -32602)
        self.assertEqual(f.call(PLUGIN + "update")["code"], -32602)
        self.assertEqual(f.call(op, target="other")["code"], -32602)
        state = {"verified": False, "sha": sha("initial")}
        calls = []

        def fake(instance, phase, args=None):
            calls.append(phase)
            if phase == "apply":
                state["sha"] = sha("active")
                raise managed_files.Refused("unverified_apply")
            if phase == "restore":
                state["sha"] = args["before_sha256"]
            return {"state_sha256": state["sha"], "snapshot_sha256": sha("backup"), "verified": state["verified"]}

        with patch.object(Lifecycle, "run", fake):
            self.assertEqual(f.call(op)["error"], "backup_unverified")
            self.assertEqual(calls, ["snapshot"])
            state["verified"] = True
            receipt = f.call(op)
            self.assertEqual(receipt["error"], "operation_failed_check_rollback")
            args = {k: receipt[k] for k in ("snapshot_id", "after_sha256")}
            state["sha"] = sha("unrelated")
            self.assertEqual(f.call(op + "-rollback", **args)["error"], "snapshot_mismatch")
            self.assertNotIn("restore", calls)
            state["sha"] = sha("active")
            self.assertTrue(f.call(op + "-rollback", **args)["restored"])
            self.assertEqual(state["sha"], sha("initial"))
