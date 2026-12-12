#!/usr/bin/env python3
"""One reproducible managed release from a pinned Git tree, with an installable bridge ZIP."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SLUG = "jump-os-wordpress-agent-bridge"
PLUGIN = f"{SLUG}/{SLUG}.php"
FILES = (
    "VERSION", "LICENSE", "gateway/tenant_gateway.py", "gateway/managed_files.py",
    "gateway/managed_lifecycle.py", "gateway/mcp_gateway.py", "gateway/site_inventory.py",
    "examples/managed-staging.template.json", "examples/managed-live.template.json",
    "deploy/systemd/jump-tenant-gateway.service", "docs/INSTALL-HOST.md", "docs/MCP-VERIFICATION.md",
    "deploy/caddy/managed-mcp.caddyfile.example", "docs/MANAGED-RELEASE.md", "docs/MANAGED-MCP.md",
)


def archive(files):
    stream = BytesIO()
    # Stored bytes, fixed timestamps, order and permissions. No local metadata.
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as bundle:
        for name, data in sorted(files.items()):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            bundle.writestr(entry, data)
    return stream.getvalue()


def build(commit, read):
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("a full commit SHA is required")
    files = {name: read(name) for name in FILES}
    version = files["VERSION"].decode().strip()
    plugin = read("wordpress-plugin/" + PLUGIN)
    if (not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", version)
            or f" * Version: {version}\n".encode() not in plugin
            or f'"version": "{version}"'.encode() not in files["gateway/mcp_gateway.py"]):
        raise ValueError("version mismatch")
    files["__main__.py"] = read("scripts/managed_release.py")
    files["gateway/__init__.py"] = b""
    files[f"{SLUG}-{version}.zip"] = archive({PLUGIN: plugin})
    manifest = {"schema": 1, "version": version, "commit": commit,
                "files": {k: sha256(v).hexdigest() for k, v in files.items()}}
    files["release.json"] = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
    return version, archive(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    def read(path):
        return subprocess.check_output(["git", "cat-file", "blob", f"{args.commit}:{path}"], cwd=ROOT)

    version, data = build(args.commit, read)
    args.output.mkdir(parents=True, exist_ok=False)
    target = args.output / f"jump-os-wordpress-agent-kit-{version}.zip"
    target.write_bytes(data)
    line = f"{sha256(data).hexdigest()}  {target.name}\n"
    (args.output / "SHA256SUMS").write_text(line)
    print(line, end="")


if __name__ == "__main__":
    main()
