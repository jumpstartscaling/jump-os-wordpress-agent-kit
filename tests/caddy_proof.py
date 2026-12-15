"""Loopback-only test of the example Caddy HTTPS route using the official MCP SDK."""

import asyncio
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mcp_fixture import Fixture, REPO, THEME
from wordpress_proof import tls_pair


async def prove(f):
    _, verify = tls_pair(f.root)
    snippet = (REPO / "deploy/caddy/managed-mcp.caddyfile.example").read_text()
    snippet = snippet.replace("127.0.0.1:8790", "127.0.0.1:" + str(f.policy["port"]))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"https://127.0.0.1:{port}"
    caddyfile = f"""{{
    admin off
    auto_https off
}}
{url} {{
    bind 127.0.0.1
    tls loopback.crt loopback.key
    {snippet}
    handle {{
        respond 404
    }}
}}
"""
    (f.root / "Caddyfile").write_text(caddyfile)
    command = [shutil.which("caddy"), "run", "--config", "Caddyfile", "--adapter", "caddyfile"]
    with subprocess.Popen(command, cwd=f.root, env={**os.environ, "HOME": str(f.root),
                          "XDG_CONFIG_HOME": str(f.root), "XDG_DATA_HOME": str(f.root)}) as proxy:
        try:
            async with httpx.AsyncClient(verify=verify, trust_env=False) as http:
                for attempt in range(60):
                    try:
                        response = await http.get(url + "/mcp")
                        break
                    except httpx.ConnectError:
                        if proxy.poll() is not None or attempt == 59:
                            raise
                        await asyncio.sleep(0.1)
                assert response.status_code == 401 and "Bearer" in response.headers["www-authenticate"]
                assert (await http.get(url + "/healthz")).status_code == 404
                assert (await http.get(url + "/mcp", headers={"Origin": "https://untrusted.invalid"})).status_code == 403
                print("Caddy HTTPS anonymous 401, foreign origin 403, unmatched route 404")
                http.headers["Authorization"] = "Bearer " + f.tokens["viewer"]
                async with streamable_http_client(url + "/mcp", http_client=http) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        result = await session.initialize()
                        tools = {tool.name for tool in (await session.list_tools()).tools}
                        assert tools == {"site-info", THEME + "read", THEME + "diff"}
                        assert not (await session.call_tool("site-info", {})).isError
                        print("Authenticated", result.protocolVersion, "viewer tools", ", ".join(sorted(tools)))
        finally:
            proxy.terminate()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        fixture = Fixture(Path(temp))
        fixture.start()
        try:
            asyncio.run(prove(fixture))
        finally:
            fixture.close()
