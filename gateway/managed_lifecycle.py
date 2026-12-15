"""Orchestrate fixed host wrappers for a single WordPress lifecycle action."""

from __future__ import annotations

import json
import re
import stat
import subprocess
from pathlib import Path

if __package__:
    from .managed_files import HEX, ROOT, Refused, encoded
else:
    from managed_files import HEX, ROOT, Refused, encoded


class Lifecycle:
    """A provider-specific backup adapter is mandatory, never inferred from WP."""

    def __init__(self, root, action, spec, timeout):
        if root.store.scope["environment"] != "staging":
            raise ValueError("lifecycle requires staging")
        if action not in {"activate", "deactivate", "update"}:
            raise ValueError("unknown lifecycle action")
        self.root = root
        self.timeout = timeout
        self.name = root.name + "-" + action
        kind = root.kind + "-" + action
        target = spec["target"]
        if root.kind == "plugin":
            if not re.fullmatch(re.escape(root.slug) + r"/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.php", target):
                raise ValueError("plugin target must match the approved root")
        elif root.slug != target:
            raise ValueError("theme target must match the approved root")
        scope = root.store.scope
        self.bridge = {"ok": True, "tenant_id": scope["tenant_id"], "operation": self.name,
                       "kind": kind, "target": target}
        if kind == "theme-deactivate":
            fallback = spec["fallback"]
            if not ROOT.fullmatch("theme-" + fallback) or fallback == target:
                raise ValueError("invalid fallback theme")
            self.bridge["fallback"] = fallback
        self.host = {**self.bridge, "site_url": scope["site_url"], "environment": scope["environment"]}
        self.commands = {}
        for phase in ("snapshot", "apply", "state", "restore"):
            # Each wrapper is a separate, fixed, root-owned executable. No shell or argv from RPC.
            path = spec[phase]
            if not isinstance(path, str) or not Path(path).is_absolute() or ".." in Path(path).parts:
                raise ValueError("fixed absolute wrapper required")
            self.commands[phase] = ("/usr/bin/sudo", "-n", path)
        if len(set(self.commands.values())) != len(self.commands):
            raise ValueError("use separate phase wrappers")

    @staticmethod
    def check_wrapper(command):
        path = Path(command[-1])
        for item in (path, *path.parents):
            st = item.lstat()
            if st.st_uid != 0 or st.st_mode & 0o022 or stat.S_ISLNK(st.st_mode):
                raise Refused("unsafe_wrapper")
            if item == path and (not stat.S_ISREG(st.st_mode) or not st.st_mode & 0o100):
                raise Refused("unsafe_wrapper")

    def run(self, phase, receipt=None):
        try:
            self.check_wrapper(self.commands[phase])
            result = subprocess.run(
                self.commands[phase], check=True, shell=False, input=encoded(receipt) if receipt else b"",
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=self.timeout,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
            )
            data = json.loads(result.stdout) if len(result.stdout) <= 8192 else None
            expected = self.bridge if phase == "apply" else self.host
            if (isinstance(data, dict) and data.get("ok") is True
                    and all(data.get(k) == v for k, v in expected.items())):
                if phase == "apply" or HEX.fullmatch(data.get("state_sha256", "")):
                    return data
        except (OSError, ValueError, TypeError, subprocess.SubprocessError, RecursionError):
            pass
        raise Refused("unverified_" + phase)

    def apply(self, site, vault):
        with self.root.parent(site, ""):
            backup = self.run("snapshot")
            if (backup.get("verified") is not True or not isinstance(backup.get("snapshot_sha256"), str)
                    or not HEX.fullmatch(backup["snapshot_sha256"])
                    or self.run("state")["state_sha256"] != backup["state_sha256"]):
                raise Refused("backup_unverified")
            record = {"operation": self.host, "snapshot_sha256": backup["snapshot_sha256"],
                      "before_sha256": backup["state_sha256"]}
            prepared = self.root.store.save(vault, record)
            failed = False
            try:
                self.run("apply")
            except Refused:
                failed = True
            try:
                after = self.run("state")["state_sha256"]
                key = self.root.store.save(vault, {**record, "after_sha256": after})
            except (Refused, OSError) as exc:
                raise Refused("offline_verification_required", prepared_id=prepared) from exc
            receipt = {"snapshot_id": key, "before_sha256": record["before_sha256"], "after_sha256": after}
            if failed:
                raise Refused("operation_failed_check_rollback", **receipt)
            return receipt

    def restore(self, vault, args):
        key = args["snapshot_id"]
        record = self.root.store.load(vault, key)
        if (record.get("operation") != self.host or record.get("after_sha256") != args["after_sha256"]
                or self.run("state")["state_sha256"] != args["after_sha256"]):
            raise Refused("snapshot_mismatch")
        # Only previously verified, gateway-held digests enter the offline wrapper.
        expected = {k: record[k] for k in ("snapshot_sha256", "before_sha256", "after_sha256")}
        restored = self.run("restore", expected)
        if (restored.get("snapshot_sha256") != expected["snapshot_sha256"]
                or restored["state_sha256"] != expected["before_sha256"]
                or self.run("state")["state_sha256"] != expected["before_sha256"]):
            raise Refused("restore_unverified")
        self.root.store.consume(vault, key)
        return {"restored": True, "sha256": expected["before_sha256"]}
