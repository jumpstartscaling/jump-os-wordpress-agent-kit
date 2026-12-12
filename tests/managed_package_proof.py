"""Exercise only the installable ZIP from a verified managed release on an offline temporary site."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import zipfile

from wordpress_proof import install, run

SLUG = "jump-os-wordpress-agent-bridge"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument("digest")
    parser.add_argument("archives", type=Path)
    args = parser.parse_args()
    if not __debug__ or sha256(args.kit.read_bytes()).hexdigest() != args.digest:
        raise SystemExit("expected checksum and ordinary Python required")
    with TemporaryDirectory(prefix="jump-package-") as temp:
        root = Path(temp)
        with zipfile.ZipFile(args.kit) as z:
            meta = json.loads(z.read("release.json"))
            version = meta["version"]
            zip_path = root / f"{SLUG}-{version}.zip"
            zip_path.write_bytes(z.read(zip_path.name))
            nested_hash = sha256(zip_path.read_bytes()).hexdigest()
            assert nested_hash == meta["files"][zip_path.name]
        with zipfile.ZipFile(zip_path) as bridge:
            php = bridge.read(f"{SLUG}/{SLUG}.php")
        f, wp = install(root, args.archives.resolve(), bridge_zip=zip_path)
        try:
            installed = f.site / "wp-content/plugins" / SLUG / (SLUG + ".php")
            before = installed.stat()
            run(*wp, "plugin", "is-active", SLUG)
            assert installed.read_bytes() == php
            assert run(*wp, "plugin", "get", SLUG, "--field=version") == version
            assert run(*wp, "eval", "echo defined('JUMP_OS_MANAGED_SITE') ? 'managed' : 'absent';") == "managed"
            print("PASS verified nested ZIP", nested_hash, "installed and activated", version)
            if installed.read_bytes() == php:
                run(*wp, "plugin", "is-active", SLUG)
            assert installed.stat().st_ino == before.st_ino and installed.stat().st_mtime_ns == before.st_mtime_ns
            print("PASS installed plugin bytes match, repeat check skipped replacement and activation")
            run(*wp, "plugin", "deactivate", SLUG)
            assert run(*wp, "plugin", "get", SLUG, "--field=status") == "inactive"
            print("PASS isolated WordPress deactivation, no provider restoration claimed")
        finally:
            f.close()


if __name__ == "__main__":
    main()
