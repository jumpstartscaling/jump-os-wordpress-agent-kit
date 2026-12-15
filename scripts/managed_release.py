"""Offline release controls for one pinned installation. No remote administration operations."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import zipfile

from gateway.managed_files import HEX, Refused, canonical_directory, digest, encoded
from gateway.mcp_gateway import unique_object
from gateway.site_inventory import inspect
from gateway.tenant_gateway import GatewayConfig, build_server

SCOPE = ("environment", "site_url", "installation_id", "installation", "snapshots")
PROOFS = {"isolation", "backup_restore", "bridge_active", "https_permissions", "grok",
          "theme_render_edit_restore", "file_add_restore", "host_recovery"}
OPERATIONS = {"plugin-activate", "plugin-deactivate", "plugin-update",
              "theme-activate", "theme-deactivate", "theme-update"}


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def load(data):
    return json.loads(data, object_pairs_hook=unique_object)


def regular(path, *, private=False):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not st.st_mode & (0o027 if private else 0o022)
            and path.resolve(strict=True) == path, "unsafe_control_file")
    if private:
        require(not os.listxattr(path) and not st.st_mode & 0o111, "unsafe_control_file")
    return path.read_bytes()


def checked(path, expected, *, private=False):
    data = regular(path, private=private)
    require(HEX.fullmatch(expected) and digest(data) == expected, "checksum_mismatch")
    return data


def manifest(path, expected):
    checked(path, expected)
    with zipfile.ZipFile(path) as z:
        release = load(z.read("release.json"))
        files = release["files"]
        require(release["schema"] == 1 and len(z.namelist()) == len(files) + 1
                and set(z.namelist()) == set(files) | {"release.json"}
                and all(digest(z.read(k)) == v for k, v in files.items()), "invalid_manifest")
        return release


def policy_at(home, key):
    require(HEX.fullmatch(key), "invalid_policy_pin")
    path = home / "policies" / (key + ".json")
    return path, load(checked(path, key, private=True))


def site_binding(home, policy):
    raw = regular(home / "site.json", private=True)
    expected = load(raw)
    mcp = policy["mcp"]
    binding = {k: mcp[k] for k in SCOPE}
    binding.update({k: policy[k] for k in ("tenant_id", "audit_log", "host", "port")})
    if mcp["environment"] == "live":
        binding["review_key_sha256"] = digest(regular(home / "reviewer.pem", private=True))
    require(expected == binding and mcp["environment"] in {"staging", "live"}, "wrong_installation")
    site = canonical_directory(mcp["installation"])
    vault = canonical_directory(mcp["snapshots"])
    audit = Path(policy["audit_log"]).resolve()
    st = site.stat()
    require(f"{st.st_dev}:{st.st_ino}" == mcp["installation_id"], "installation_changed")
    require(all(not a.is_relative_to(b) and not b.is_relative_to(a)
                for a, b in ((site, home), (home, vault), (site, vault)))
            and audit.is_absolute() and str(audit) == policy["audit_log"]
            and not any(audit.is_relative_to(p) for p in (site, home, vault)), "shared_storage")
    if mcp["environment"] == "live":
        require(policy["token_hashes"]["operator"] == [] and not mcp["grants"]["operator"]
                and not mcp.get("approved_php_diffs") and not mcp.get("lifecycle")
                and all(set(actions) <= {"read", "diff"} for files in mcp["roots"].values()
                        for actions in files.values()), "live_requires_viewer_only")
    return digest(raw)


def fingerprints(policy, package):
    # Comparison only. The acceptance record contains no paths, tool grants or usable credentials.
    mcp = policy["mcp"]
    identifiers = [policy["tenant_id"], mcp["site_url"].rstrip("/").lower(), mcp["installation_id"]]
    identifiers.extend(h for values in policy["token_hashes"].values() for h in values)
    return sorted({digest(encoded([package, value])) for value in identifiers})


def reference(home, package, policy):
    path, data = policy_at(home, policy)
    return {"release": package, "policy": policy, "site": site_binding(home, data)}, path, data


def preflight(home, package, policy, *, catalog=False):
    ref, path, data = reference(home, package, policy)
    config = GatewayConfig.load(path)
    info = inspect(config, data["mcp"], catalog=catalog)
    return {**ref, "ok": all(not row["issues"] for row in info["files"]), **info}


def inspect_current(home):
    current = home / "current"
    if not current.is_symlink():
        require(not current.exists(), "invalid_current")
        return "none"
    match = re.fullmatch("revisions/([0-9a-f]{64})", os.readlink(current))
    require(match, "invalid_current")
    return match[1]


def read_revision(home, key):
    require(HEX.fullmatch(key), "invalid_revision")
    folder = home / "revisions" / key
    receipt = load(checked(folder / "selection.json", key))
    manifest(folder / "kit.zip", receipt["release"])
    ref, path, data = reference(home, receipt["release"], receipt["policy"])
    if data["mcp"]["environment"] == "live":
        ref["approval"] = validate_approval(home, ref)
    require(receipt == {**ref, "previous": receipt["previous"]}, "revision_binding_changed")
    return receipt, path, data


def switch(home, key):
    if key == "none":
        (home / "current").unlink()
    else:
        with tempfile.TemporaryDirectory(dir=home) as folder:
            link = Path(folder) / "new"
            link.symlink_to("revisions/" + key)
            os.replace(link, home / "current")
    sync_dir(home)


def sync_dir(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(path, data):
    with path.open("xb") as output:
        output.write(data)
        output.flush()
        os.fchmod(output.fileno(), 0o644)
        os.fsync(output.fileno())


def save_revision(home, source, receipt):
    key = digest(encoded(receipt))
    versions = home / "revisions"
    versions.mkdir(mode=0o755, exist_ok=True)
    require(versions.resolve(strict=True) == versions and not versions.stat().st_mode & 0o022,
            "unsafe_revision_store")
    final = versions / key
    if not final.exists():
        with tempfile.TemporaryDirectory(dir=versions) as scratch:
            folder = Path(scratch)
            write(folder / "kit.zip", checked(source, receipt["release"]))
            write(folder / "selection.json", encoded(receipt))
            folder.chmod(0o755)
            sync_dir(folder)
            folder.rename(final)
        sync_dir(versions)
    read_revision(home, key)
    return key


def acceptance(home, package, evidence):
    key = inspect_current(home)
    receipt, _, policy = read_revision(home, key)
    mcp = policy["mcp"]
    require(receipt["release"] == package and mcp["environment"] == "staging", "staging_required")
    roles = mcp["grants"]["operator"]
    kinds = set()
    proof_names = set(PROOFS)
    for operation in mcp.get("lifecycle", {}):
        if operation in roles and operation + "-rollback" in roles:
            kinds.add(operation.split("-", 1)[0] + "-" + operation.rsplit("-", 1)[1])
            proof_names.add(operation + "-rollback")
    require(kinds == OPERATIONS and all(any(v.endswith("-" + action) and v.startswith("theme-")
                                          for v in roles) for action in ("read", "diff", "edit", "add", "restore")),
            "staging_scopes_incomplete")
    checks = {}
    for name in sorted(proof_names):
        # Files are private operator attestations about independently reviewed runtime evidence.
        item = regular(evidence / (name + ".json"), private=True)
        data = load(item)
        require(data["check"] == name and data["revision"] == key and data["passed"] is True
                and HEX.fullmatch(data["evidence_sha256"]), "unverified_staging_check")
        require(checked(evidence / (name + ".receipt"), data["evidence_sha256"], private=True),
                "empty_staging_receipt")
        checks[name] = digest(item)
    return {"release": package, "revision": key, "checks": digest(encoded(checks)),
            "identities": fingerprints(policy, package)}


def live_gate(args, policy):
    require(args.acceptance and args.acceptance_sha256, "approved_staging_receipt_required")
    proof = load(checked(args.acceptance, args.acceptance_sha256, private=True))
    require(set(proof) == {"release", "revision", "checks", "identities"} and proof["release"] == args.sha256
            and HEX.fullmatch(proof["revision"]) and HEX.fullmatch(proof["checks"])
            and isinstance(proof["identities"], list) and len(proof["identities"]) >= 5
            and all(HEX.fullmatch(item) for item in proof["identities"]), "invalid_staging_receipt")
    require(not set(proof["identities"]).intersection(fingerprints(policy, args.sha256)), "shared_site_or_credential")


def validate_approval(home, ref, expected=None):
    # The trusted reviewer key is pinned in the site identity independently of the deployer.
    stem = home / "approvals" / (ref["release"] + "-" + ref["policy"])
    require(stem.with_suffix(".sig").is_file(), "signed_live_approval_required")
    message = regular(stem.with_suffix(".json"), private=True)
    grant = load(message)
    require(set(grant) == set(ref) | {"acceptance_sha256", "preflight_sha256"}
            and all(grant[k] == value for k, value in ref.items())
            and all(HEX.fullmatch(v) for v in grant.values())
            and (expected is None or grant == expected), "approval_scope_mismatch")
    signature = stem.with_suffix(".sig")
    regular(signature, private=True)
    proof = subprocess.run(["/usr/bin/openssl", "dgst", "-sha256", "-verify", str(home / "reviewer.pem"),
                            "-signature", str(signature)], input=message, capture_output=True, timeout=10,
                           env={"PATH": "/usr/bin:/bin"})
    require(proof.returncode == 0, "invalid_review_signature")
    return digest(message)


def decision(args, home):
    ref, _, policy = reference(home, args.sha256, args.policy)
    data = regular(args.preflight, private=True)
    proof = load(data)
    vault = Path(policy["mcp"]["snapshots"])
    require(args.preflight.stat().st_uid in {0, vault.stat().st_uid}
            and proof.get("ok") is True and all(proof.get(k) == v for k, v in ref.items())
            and proof.get("lifecycle") == sorted(policy["mcp"].get("lifecycle", {}))
            and {(row["root"], row["file"]) for row in proof["files"] if not row["issues"]}
            == {(root, file) for root, files in policy["mcp"]["roots"].items() for file in files},
            "service_check_required")
    if policy["mcp"]["environment"] == "live":
        live_gate(args, policy)
        message = {**ref, "acceptance_sha256": args.acceptance_sha256, "preflight_sha256": digest(data)}
        if args.command == "review":
            return message
        ref["approval"] = validate_approval(home, ref, message)
    else:
        require(args.command != "review", "live_review_only")
    return ref


def change(args, source, home):
    fd = os.open(home, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        current = inspect_current(home)
        if args.command == "rollback":
            old, _, _ = read_revision(home, args.expect)
            require(old["release"] == args.sha256, "wrong_release")
            target = old["previous"]
            if target != "none":
                read_revision(home, target)
            require(current in {args.expect, target}, "stale_revision")
        else:
            ref = decision(args, home)
            if current != "none":
                active, _, _ = read_revision(home, current)
                if all(active[k] == v for k, v in ref.items()):
                    return {"changed": False, "current": current}
            require(current == args.expect, "stale_revision")
            target = save_revision(home, source, {**ref, "previous": current})
        if current != target:
            switch(home, target)
        return {"changed": current != target, "current": target, "previous": current}
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["verify", "inventory", "check", "select", "status",
                                            "rollback", "accept", "review", "serve"])
    parser.add_argument("--home", type=Path)
    parser.add_argument("--sha256", help="independently verified outer archive digest")
    parser.add_argument("--policy", help="SHA-256 of the private policy bytes")
    parser.add_argument("--expect", help="expected current revision or none")
    parser.add_argument("--preflight", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--acceptance", type=Path)
    parser.add_argument("--acceptance-sha256")
    args = parser.parse_args()
    source = Path(sys.argv[0]).resolve(strict=True)
    if args.command == "verify":
        return manifest(source, args.sha256)
    home = canonical_directory(str(args.home))
    require(not home.stat().st_mode & 0o022, "unsafe_release_home")
    if args.command == "serve":
        current = inspect_current(home)
        receipt, path, _ = read_revision(home, current)
        require(source == home / "revisions" / current / "kit.zip", "unexpected_executable")
        config = GatewayConfig.load(path)
        build_server(config).serve_forever()
        return
    manifest(source, args.sha256)
    if args.command == "status":
        key = inspect_current(home)
        return {"current": key, "selection": read_revision(home, key)[0] if key != "none" else None}
    if args.command in {"check", "inventory"}:
        return preflight(home, args.sha256, args.policy, catalog=args.command == "inventory")
    if args.command == "accept":
        return acceptance(home, args.sha256, args.evidence)
    if args.command == "review":
        return decision(args, home)
    return change(args, source, home)


if __name__ == "__main__":
    try:
        report = main()
        if report is not None:
            print(json.dumps(report, sort_keys=True))
            if report.get("ok") is False:
                sys.exit(2)
    except Refused as err:
        sys.exit(err.result["error"])
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RuntimeError, zipfile.BadZipFile):
        sys.exit("invalid or inaccessible release, policy, site binding or evidence")
