import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/bridge_lifecycle.php"
PLUGIN = ROOT / "wordpress-plugin/jump-os-wordpress-agent-bridge/jump-os-wordpress-agent-bridge.php"
PHP = shutil.which("php")


@unittest.skipUnless(PHP, "PHP CLI is required for the WordPress bridge fixture")
class WordPressBridgeLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.site = Path(temporary.name).resolve()
        self.files = {
            "wp-content/plugins/fixture-plugin/fixture-plugin.php": "1.0.0",
            "wp-content/plugins/jump-os-wordpress-agent-bridge/jump-os-wordpress-agent-bridge.php": "0.4.0",
            "wp-content/themes/fixture-theme/style.css": "1.0.0",
            "wp-content/themes/fallback-theme/style.css": "1.0.0",
            "unpacked/fixture-plugin/fixture-plugin.php": "2.0.0",
            "unpacked/fixture-theme/style.css": "2.0.0",
            "unpacked/another-plugin/fixture-plugin.php": "2.0.0",
            "wp-admin/includes/plugin.php": "",
            "wp-admin/includes/file.php": "",
            "wp-admin/includes/class-wp-upgrader.php": "",
        }
        self.restore_files()

    def restore_files(self):
        for path, contents in self.files.items():
            target = self.site / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(contents, encoding="utf-8")

    def invoke(self, operation, scenario="staging"):
        result = subprocess.run(
            [PHP, str(FIXTURE), str(PLUGIN), str(self.site), operation, scenario],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_each_staging_operation_changes_only_its_configured_target(self):
        for kind, target, active, theme in (
            ("plugin-activate", "fixture-plugin/fixture-plugin.php", True, "fallback-theme"),
            ("plugin-deactivate", "fixture-plugin/fixture-plugin.php", False, "fallback-theme"),
            ("plugin-update", "fixture-plugin/fixture-plugin.php", True, "fallback-theme"),
            ("theme-activate", "fixture-theme", False, "fixture-theme"),
            ("theme-deactivate", "fixture-theme", False, "fallback-theme"),
            ("theme-update", "fixture-theme", False, "fixture-theme"),
        ):
            with self.subTest(kind=kind):
                self.restore_files()
                fixture = self.invoke(kind)
                self.assertEqual(fixture["operations"], [])
                self.assertFalse(fixture["has_rest_mutations"])
                self.assertEqual(fixture["direct_rest_error"], "jump_os_operation_not_found")
                self.assertEqual(fixture["viewer_errors"], {"anonymous": "jump_os_unauthorized", "viewer": None})
                self.assertIsNone(fixture["error"])
                expected = {"ok": True, "tenant_id": "fixture-staging", "operation": kind, "kind": kind, "target": target}
                if kind == "theme-deactivate":
                    expected["fallback"] = "fallback-theme"
                self.assertEqual(fixture["receipt"], expected)
                self.assertEqual(fixture["plugin_active"], active)
                self.assertEqual(fixture["theme"], theme)
                self.assertEqual(
                    fixture["plugin_version"], "2.0.0" if kind == "plugin-update" else "1.0.0",
                )
                self.assertEqual(
                    fixture["theme_version"], "2.0.0" if kind == "theme-update" else "1.0.0",
                )

    def test_managed_mode_denies_live_foreign_site_extra_arguments_and_invalid_policy(self):
        for scenario in ("live", "foreign-site", "multisite", "extra-option", "extra-argument", "invalid-policy"):
            with self.subTest(scenario=scenario):
                fixture = self.invoke("plugin-activate", scenario)
                self.assertEqual(fixture["error"], "This managed lifecycle operation is unavailable.")
                self.assertEqual(fixture["operations"], [])
                self.assertFalse(fixture["plugin_active"])
                self.assertFalse(fixture["has_rest_mutations"])
                self.assertIsNone(fixture["receipt"])
        fixture = self.invoke("unknown-operation")
        self.assertEqual(fixture["error"], "This managed lifecycle operation is unavailable.")

    def test_unusable_target_or_update_fails_closed(self):
        for kind, scenario in (
            ("plugin-activate", "self-target"),
            ("plugin-activate", "traversal"),
            ("theme-deactivate", "missing-fallback"),
            ("theme-deactivate", "inactive-theme"),
            ("plugin-update", "unapproved-archive-root"),
            ("plugin-update", "no-pending-update"),
            ("theme-update", "nonlocal-filesystem"),
            ("plugin-update", "package-failure"),
        ):
            with self.subTest(kind=kind, scenario=scenario):
                fixture = self.invoke(kind, scenario)
                self.assertEqual(fixture["error"], "The managed lifecycle operation failed.")
                self.assertIsNone(fixture["receipt"])
                self.assertEqual(fixture["plugin_version"], "1.0.0")
                self.assertEqual(fixture["theme_version"], "1.0.0")

    def test_symlink_target_and_nested_update_link_are_rejected(self):
        with tempfile.TemporaryDirectory() as sibling:
            sibling = Path(sibling)
            (sibling / "fixture-plugin.php").write_text("1.0.0", encoding="utf-8")
            target = self.site / "wp-content/plugins/fixture-plugin"
            shutil.rmtree(target)
            target.symlink_to(sibling, target_is_directory=True)
            outcome = self.invoke("plugin-activate")
            self.assertEqual(outcome["error"], "The managed lifecycle operation failed.")
            self.assertFalse(outcome["plugin_active"])
            target.unlink()
            self.restore_files()
            (target / "linked.php").symlink_to(sibling / "fixture-plugin.php")
            outcome = self.invoke("plugin-update")
            self.assertEqual(outcome["error"], "The managed lifecycle operation failed.")
            self.assertEqual(outcome["plugin_version"], "1.0.0")

    def test_legacy_activation_remains_available_when_managed_mode_is_absent(self):
        fixture = self.invoke("plugin-fixture-plugin-activate", "legacy")
        self.assertTrue(fixture["has_rest_mutations"])
        self.assertEqual(fixture["operations"], [
            {"id": "plugin-fixture-plugin-activate", "method": "POST", "minimum_role": "operator"},
        ])
        self.assertTrue(fixture["plugin_active"])
        self.assertIsNone(fixture["direct_rest_error"])
        self.assertIsNone(fixture["receipt"])


if __name__ == "__main__":
    unittest.main()
