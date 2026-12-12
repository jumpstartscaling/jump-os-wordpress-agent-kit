"""Fixed disposable-site backup adapter for wordpress_proof.py only. Never install."""

import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

root = Path(sys.argv[1]).resolve()
phase = sys.argv[2]
site = root / "wordpress"
db_files = list((site / "wp-content/database").rglob(".ht.sqlite"))
if (root.parent != Path(tempfile.gettempdir()).resolve() or not root.name.startswith("jump-wp-proof-")
        or "https://fixture.invalid" not in (site / "wp-config.php").read_text()
        or site.is_symlink() or len(db_files) != 1 or not db_files[0].is_file()):
    raise SystemExit("expected the isolated SQLite fixture")
backup = root / "backup"


def state(tree):
    result = hashlib.sha256()
    for path in sorted(tree.rglob("*")):
        if path.is_symlink():
            raise SystemExit("unexpected link")
        if path.is_file():
            result.update(str(path.relative_to(tree)).encode() + b"\0")
            result.update(str(path.stat().st_mode).encode() + b"\0")
            result.update(hashlib.sha256(path.read_bytes()).digest())
    return result.hexdigest()


response = {"ok": True, "tenant_id": "fixture-staging", "environment": "staging",
            "site_url": "https://fixture.invalid/", "operation": "plugin-example-activate",
            "kind": "plugin-activate", "target": "example/example.php"}
if phase == "snapshot":
    before = state(site)
    shutil.copytree(site, backup)
    response.update(snapshot_sha256=state(backup), verified=state(backup) == before)
elif phase == "restore":
    expected = json.load(sys.stdin)
    if not (state(backup) == expected["snapshot_sha256"] == expected["before_sha256"]
            and state(site) == expected["after_sha256"]):
        raise SystemExit("fixture state mismatch")
    # This one action affects only SQLite. Refuse extra changes during verification.
    db = db_files[0].relative_to(site)
    shutil.copy2(backup / db, site / db)
    response.update(snapshot_sha256=state(backup))
elif phase != "state":
    raise SystemExit("invalid phase")
print(json.dumps({**response, "state_sha256": state(site)}))
