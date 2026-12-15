"""Local-only Host Gateway harness. No real wrappers, accounts or tenants."""

import hashlib
import http.client
import json
import os
import secrets
import socket
import struct
import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "gateway"))
import tenant_gateway  # noqa: E402

THEME = "theme-workshop-"
PLUGIN = "plugin-example-"
VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26"]


def fixture_acl(path, attribute="system.posix_acl_access", named_permissions=0):
    # Linux POSIX ACL xattr v2. A named entry for the current UID works even in
    # single-UID containers. The owner bits still govern access to this fixture.
    entries = [(1, 6, -1), (2, named_permissions, os.getuid()), (4, 0, -1), (16, 0, -1), (32, 0, -1)]
    acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHi", *entry) for entry in entries)
    os.setxattr(path, attribute, acl)
    return acl


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Fixture:
    def __init__(self, root):
        self.root = root.resolve()
        self.site = self.root / "wordpress"
        self.theme = self.site / "wp-content/themes/workshop"
        self.plugin = self.site / "wp-content/plugins/example"
        self.vault = self.root / "vault"
        self.vault.mkdir(mode=0o700)
        self.theme.mkdir(parents=True, exist_ok=True)
        self.plugin.mkdir(parents=True, exist_ok=True)
        self.tokens = {role: secrets.token_urlsafe(32) for role in ("operator", "viewer")}
        self.config_path = self.root / "policy.json"
        self.audit = self.root / "audit.jsonl"
        self.mcp = {
            "site_url": "https://fixture.invalid/", "environment": "staging",
            "installation_id": f"{self.site.stat().st_dev}:{self.site.stat().st_ino}",
            "installation": str(self.site), "snapshots": str(self.vault),
            "origins": ["https://client.invalid"],
            "roots": {
                "theme-workshop": {
                    "front-page.php": ["read", "diff", "edit", "restore"],
                    "functions.php": ["read", "diff", "edit", "restore"],
                    "style.css": ["read", "diff", "edit", "restore"],
                    "parts/new.css": ["read", "diff", "add", "restore"],
                },
                "plugin-example": {"main.js": ["read", "diff", "edit", "add", "restore"]},
            },
            "approved_php_diffs": [],
            "grants": {
                "viewer": [THEME + "read", THEME + "diff"],
                "operator": [p + a for p in (THEME, PLUGIN) for a in ("read", "diff", "edit", "add", "restore")],
            },
        }
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.policy = {
            "tenant_id": "fixture-staging", "host": "127.0.0.1", "port": port, "audit_log": str(self.audit),
            "token_hashes": {role: [sha(token)] for role, token in self.tokens.items()}, "mcp": self.mcp,
        }
        self.server = None

    def load(self):
        self.config_path.write_text(json.dumps(self.policy))
        return tenant_gateway.GatewayConfig.load(self.config_path)

    def start(self, tls=None):
        self.close()
        self.sessions = {}
        self.config = self.load()
        self.server = tenant_gateway.build_server(self.config)
        if tls:
            self.server.socket = tls.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = None

    def send(self, body, role="operator", headers=None, method="POST", path="/mcp"):
        defaults = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if role:
            defaults["Authorization"] = "Bearer " + self.tokens[role]
        con = http.client.HTTPConnection(self.policy["host"], self.policy["port"], timeout=10)
        try:
            con.request(method, path, body=body, headers={**defaults, **(headers or {})})
            response = con.getresponse()
            self.connection_header = response.getheader("Connection")
            self.session_id = response.getheader("MCP-Session-Id")
            data = response.read()
            return response.status, json.loads(data) if data else None
        finally:
            con.close()

    def handshake(self, role="operator", version=VERSIONS[0]):
        status, data = self.send(json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {"protocolVersion": version, "capabilities": {}, "clientInfo": {
                "name": "fixture", "version": "1.0"}}}), role)
        assert status == 200, data
        session = {"MCP-Session-Id": self.session_id, "MCP-Protocol-Version": data["result"]["protocolVersion"]}
        self.sessions[role] = session
        assert self.send(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                         role, session) == (202, None)
        return session

    def rpc(self, method, params=None, role="operator", **kwargs):
        if role and role not in self.sessions:
            self.handshake(role)
        kwargs["headers"] = {**self.sessions.get(role, {}), **kwargs.get("headers", {})}
        return self.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}),
                         role, **kwargs)

    def call(self, tool, role="operator", **args):
        status, data = self.rpc("tools/call", {"name": tool, "arguments": args}, role)
        if status != 200 or "error" in data:
            return data["error"]
        return json.loads(data["result"]["content"][0]["text"])


def reviewed(preview, content):
    fields = ("file", "before_sha256", "diff_sha256", "metadata_sha256")
    return {"content": content, **{k: preview[k] for k in fields if k in preview}}


def rollback(receipt):
    return {k: receipt[k] for k in ("file", "snapshot_id", "after_sha256")}
