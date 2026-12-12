"""Disposable two-site proofs for the shipped release launcher and its trust boundaries."""
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

from mcp_fixture import Fixture, REPO, THEME, fixture_acl
sys.path.insert(0, str(REPO / "scripts"))
from build_managed_release import PLUGIN, build  # noqa: E402


def checksum(data):
    return sha256(data).hexdigest()


def private(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True))
    path.chmod(0o600)
    return checksum(path.read_bytes())


def source(name):
    return (REPO / name).read_bytes()


def site(temp, environment):
    temp.mkdir()
    f = Fixture(temp)
    f.sessions = {}
    f.home = temp / "operator"
    f.home.mkdir(0o700)
    (f.home / "policies").mkdir()
    f.policy["tenant_id"] = "fixture-" + environment
    f.policy["token_hashes"]["operator"] = []
    f.mcp.update(environment=environment, site_url="https://" + environment + ".invalid/",
                 preserve_access_acl=True, roots={"theme-workshop": {"style.css": ["read", "diff"]}},
                 grants={"viewer": [THEME+"read", THEME+"diff"], "operator": []})
    css = f.theme / "style.css"
    css.write_text("/* Theme Name: Workshop */\n")
    fixture_acl(css)
    (f.plugin / "example.php").write_text("<?php\n/* Plugin Name: Example */")
    binding = {k:f.mcp[k] for k in ("environment","installation","installation_id","site_url","snapshots")}
    binding.update({k:f.policy[k] for k in ("tenant_id","audit_log","host","port")})
    if environment == "live":
        # Disposable test signature only. The release contains no signer or private key.
        f.signer = temp / "fixture.pem"
        public = f.home / "reviewer.pem"
        (f.home / "approvals").mkdir()
        subprocess.run(["openssl","genpkey","-algorithm","EC","-pkeyopt","ec_paramgen_curve:P-256",
                        "-out",f.signer],check=True,capture_output=True)
        subprocess.run(["openssl","pkey","-in",f.signer,"-pubout","-out",public],check=True,capture_output=True)
        public.chmod(0o640)
        binding["review_key_sha256"] = checksum(public.read_bytes())
    private(f.home / "site.json", binding)
    return f


def policy(f):
    data = json.dumps(f.policy, sort_keys=True).encode()
    key = checksum(data)
    private(f.home / "policies" / (key + ".json"), f.policy)
    return key


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.stage = site(self.tmp / "stage", "staging")
        self.live = site(self.tmp / "live", "live")
        self.version, self.data = build("a"*40, source)
        self.package = self.tmp / "kit.zip"
        self.package.write_bytes(self.data)
        self.package.chmod(0o644)
        self.pin = checksum(self.data)

    def command(self, f, verb, *args, ok=True, pin=None):
        cmd = [sys.executable, "-IB", str(self.package), verb, "--home", str(f.home),
               "--sha256", pin or self.pin, *map(str, args)]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode, 0, p.stdout)
        return p.stderr + p.stdout

    def check(self, f):
        key = policy(f)
        proof = self.command(f, "check", "--policy", key)
        self.assertTrue(proof["files"][0]["access_acl"])
        path = f.home / (key + ".proof")
        private(path, proof)
        return ["--policy", key, "--preflight", path]

    def select(self, f, old="none", extra=(), ok=True):
        return self.command(f, "select", *self.check(f), "--expect", old, *extra, ok=ok)

    def test_zip_is_deterministic_pinned_and_installable(self):
        self.assertEqual(self.data, build("a"*40, source)[1])
        self.assertNotEqual(self.data, build("b"*40, source)[1])
        self.assertIn("checksum_mismatch", self.command(self.stage, "verify", pin="0"*64, ok=False))
        meta = self.command(self.stage, "verify")
        self.assertEqual(meta["commit"], "a"*40)
        with zipfile.ZipFile(self.package) as z:
            bridge = [n for n in z.namelist() if n.endswith(".zip")]
            self.assertEqual(len(bridge), 1)
            with zipfile.ZipFile(io.BytesIO(z.read(bridge[0]))) as nested:
                self.assertEqual(nested.namelist(), [PLUGIN])
                self.assertEqual(nested.read(PLUGIN), source("wordpress-plugin/" + PLUGIN))
        for f in (self.stage, self.live):
            self.assertNotIn(str(f.site).encode(), self.data)
            self.assertNotIn(f.tokens["viewer"].encode(), self.data)

    def test_switch_repeat_restart_revert_and_stale_guard(self):
        f = self.stage
        a = self.select(f)["current"]
        self.assertFalse(self.select(f)["changed"])
        self.assertEqual(self.command(f, "status")["current"], a)
        first = f.home / "current/kit.zip"
        self.assertEqual(first.read_bytes(), self.data)
        process = subprocess.Popen([sys.executable, "-IB", str(first), "serve", "--home", str(f.home)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(60):
                try:
                    if process.poll() is not None:
                        self.fail(process.stderr.read())
                    self.assertEqual(f.send("{}", role="operator")[0], 401)
                    break
                except ConnectionRefusedError:
                    time.sleep(.025)
            else:
                self.fail("managed listener unavailable")
            self.assertEqual(f.call("site-info", role="viewer")["environment"], "staging")
            self.assertIn("metadata_sha256", f.call(THEME+"diff", "viewer", file="style.css", content="test"))
        finally:
            process.terminate()
            process.wait(timeout=5)
            process.stderr.close()
        f.mcp["grants"]["viewer"] = [THEME+"read"]
        self.assertIn("stale_revision", self.select(f, ok=False))
        b = self.select(f, a)["current"]
        self.assertNotEqual(a,b)
        self.assertFalse(self.select(f,a)["changed"])
        self.assertIn("stale_revision", self.command(f,"rollback","--expect",a,ok=False))
        self.assertEqual(self.command(f,"rollback","--expect",b)["current"],a)
        self.assertFalse(self.command(f,"rollback","--expect",b)["changed"])
        self.assertEqual(self.command(f,"rollback","--expect",a)["current"],"none")
        self.assertFalse(self.command(f,"rollback","--expect",a)["changed"])

    def test_inventory_does_not_expose_contents_and_rejects_foreign_config(self):
        f = self.stage
        (f.plugin / "outside.php").symlink_to(f.theme / "style.css")
        (f.theme / "parts").mkdir()
        (f.theme / "parts/contact.php").write_text("do not return source")
        (f.theme / "secrets.php").write_text("protected")
        (f.theme / "elsewhere.php").symlink_to(f.theme / "style.css")
        info = self.command(f, "inventory", "--policy", policy(f))
        self.assertEqual(info["installed_candidates"]["themes"], ["workshop"])
        self.assertIn("plugin/example", info["installed_candidates"]["review_separately"])
        self.assertNotIn("Theme Name", str(info))
        self.assertNotIn("Plugin Name", str(info))
        self.assertNotIn("do not return source", str(info))
        self.assertEqual([entry["file"] for entry in info["source_candidates"]["theme-workshop"]],
                         ["parts/contact.php", "style.css"])
        f.mcp["installation"] = str(self.live.site)
        self.assertIn("wrong_installation",self.command(f, "check", "--policy", policy(f), ok=False))

    def test_live_promotion_needs_matching_receipt_and_separate_identity(self):
        f = self.live
        self.assertIn("approved_staging_receipt_required", self.select(f, ok=False))
        self.select(self.stage)
        self.assertIn("staging_scopes_incomplete", self.command(self.stage,"accept","--evidence",self.tmp,ok=False))
        # Fixtures stand in for the operator's separately authenticated acceptance record.
        proof = self.tmp / "approval"
        acceptance = {"release":self.pin, "revision":"c"*64, "checks":"d"*64,
                      "identities":[checksum(str(i).encode()) for i in range(5)]}
        def args():
            return ["--acceptance", proof, "--acceptance-sha256", private(proof,acceptance)]
        token = f.policy["token_hashes"]["viewer"][0]
        acceptance["identities"].append(checksum(json.dumps([self.pin,token],separators=(",",":")).encode()))
        self.assertIn("shared_site_or_credential", self.select(f,extra=args(),ok=False))
        acceptance["identities"].pop()
        acceptance["release"] = "e"*64
        self.assertIn("invalid_staging_receipt",self.select(f,extra=args(),ok=False))
        acceptance["release"] = self.pin
        self.assertIn("signed_live_approval_required", self.select(f,extra=args(),ok=False))
        message = self.command(f,"review",*self.check(f),*args())
        stem = f.home/"approvals"/(self.pin+"-"+policy(f))
        approval, signature = stem.with_suffix(".json"), stem.with_suffix(".sig")
        private(approval, message)
        subprocess.run(["openssl","dgst","-sha256","-sign",f.signer,"-out",signature,approval],check=True)
        signature.chmod(0o640)
        signed = signature.read_bytes()
        signature.write_bytes(b"invalid")
        self.assertIn("invalid_review_signature",self.select(f,extra=args(),ok=False))
        signature.write_bytes(signed)
        revision = self.select(f,extra=args())["current"]
        self.assertFalse(self.select(f,extra=args())["changed"])
        self.assertEqual((f.home/"current/kit.zip").read_bytes(), (self.stage.home/"current/kit.zip").read_bytes())
        self.assertNotEqual(policy(f), policy(self.stage))
        signature.write_bytes(b"changed")
        self.assertIn("invalid_review_signature",self.command(f,"rollback","--expect",revision,ok=False))
        signature.write_bytes(signed)
        self.assertEqual(self.command(f,"rollback","--expect",revision)["current"],"none")

    def test_private_policy_tampering_symlink_and_foreign_proof_block_selection(self):
        f = self.stage
        key = policy(f)
        path = f.home/"policies"/(key+".json")
        proof = f.home/"proof"
        private(proof,self.command(self.live,"check","--policy",policy(self.live)))
        self.assertIn("service_check_required",self.command(f,"select","--policy",key,"--expect","none",
                                                           "--preflight",proof,ok=False))
        path.write_text("{}")
        self.assertIn("checksum_mismatch",self.command(f,"check","--policy",key,ok=False))
        path.unlink()
        path.symlink_to(proof)
        self.assertIn("unsafe_control_file",self.command(f,"check","--policy",key,ok=False))
        self.assertFalse((f.home/"current").exists())
