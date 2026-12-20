"""
NOVA MCP connectors — a small, dependency-free Model Context Protocol client.

NOVA reads the de-facto standard config shape used across MCP clients:

    ~/.iot-st-kitts-code/mcp.json
    {
      "mcpServers": {
        "filesystem": { "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:/work"] },
        "github":     { "url": "https://api.githubcopilot.com/mcp/", "headers": { "Authorization": "Bearer ${GITHUB_TOKEN}" } },
        "disabled-one": { "command": "...", "disabled": true }
      }
    }

Transports: stdio (newline-delimited JSON-RPC) and Streamable HTTP
(JSON or SSE responses, Mcp-Session-Id). `${ENV_VAR}` placeholders in
args / env / headers / url are expanded from the environment so secrets
stay out of the config file. Every server's tools are exposed to the model
as ordinary OpenAI-style functions named `mcp_<server>_<tool>`, so MCP works
with any tool-calling model, not just one vendor's.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO      = {"name": "NOVA", "version": "2.0"}
CALL_TIMEOUT     = 120
INIT_TIMEOUT     = 45

_ENV_RX = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand(v):
    if isinstance(v, str):
        return _ENV_RX.sub(lambda m: os.environ.get(m.group(1), ""), v)
    if isinstance(v, list):
        return [_expand(x) for x in v]
    if isinstance(v, dict):
        return {k: _expand(x) for k, x in v.items()}
    return v


def _safe(s: str, n: int = 24) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", s)[:n].strip("_") or "x"


# ── Transports ────────────────────────────────────────────────────────────────

class _Stdio:
    def __init__(self, name: str, spec: dict) -> None:
        cmd = spec["command"]
        exe = shutil.which(cmd) or cmd          # npx → npx.cmd on Windows
        env = {**os.environ, **{k: str(v) for k, v in (spec.get("env") or {}).items()}}
        flags = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(
            [exe, *[str(a) for a in spec.get("args") or []]],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=spec.get("cwd") or None, creationflags=flags,
        )
        self.name = name
        self._pending: dict[int, dict] = {}
        self._lock = threading.Lock()
        self.stderr_tail: list[str] = []
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self) -> None:
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            mid = msg.get("id")
            if mid is not None and ("result" in msg or "error" in msg):
                with self._lock:
                    slot = self._pending.get(mid)
                if slot:
                    slot["msg"] = msg
                    slot["ev"].set()
            elif mid is not None and msg.get("method"):
                # server → client request (ping, roots/list…): answer minimally
                reply = {"jsonrpc": "2.0", "id": mid,
                         "result": {"roots": []} if msg["method"] == "roots/list" else {}}
                self._write(reply)

    def _read_err(self) -> None:
        for raw in iter(self.proc.stderr.readline, b""):
            self.stderr_tail = (self.stderr_tail + [raw.decode("utf-8", "replace").rstrip()])[-20:]

    def _write(self, obj: dict) -> None:
        data = (json.dumps(obj) + "\n").encode("utf-8")
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def request(self, mid: int, method: str, params: dict, timeout: float) -> dict:
        slot = {"ev": threading.Event(), "msg": None}
        with self._lock:
            self._pending[mid] = slot
        try:
            self._write({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
            if not slot["ev"].wait(timeout):
                if self.proc.poll() is not None:
                    raise RuntimeError("server exited: " + " | ".join(self.stderr_tail[-3:]))
                raise TimeoutError(f"{method} timed out after {timeout:.0f}s")
            return slot["msg"]
        finally:
            with self._lock:
                self._pending.pop(mid, None)

    def notify(self, method: str, params: dict | None = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        try:
            self.proc.terminate()
        except Exception:
            pass


class _Http:
    def __init__(self, name: str, spec: dict) -> None:
        self.name = name
        self.url = spec["url"]
        self.headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()}
        self.session_id: str | None = None

    def _post(self, obj: dict, timeout: float) -> dict | None:
        hdr = {"Content-Type": "application/json",
               "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": PROTOCOL_VERSION, **self.headers}
        if self.session_id:
            hdr["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(self.url, data=json.dumps(obj).encode(), headers=hdr, method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"HTTP {e.code}: {body}") from None
        sid = resp.headers.get("Mcp-Session-Id")
        if sid:
            self.session_id = sid
        if "id" not in obj:
            return None
        ctype = resp.headers.get("Content-Type", "")
        if "text/event-stream" in ctype:
            data_lines: list[str] = []
            for raw in resp:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
                elif line == "" and data_lines:
                    try:
                        msg = json.loads("\n".join(data_lines))
                    except Exception:
                        msg = None
                    data_lines = []
                    if msg and msg.get("id") == obj["id"]:
                        return msg
            raise RuntimeError("stream ended without a response")
        raw = resp.read().decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else {}

    def request(self, mid: int, method: str, params: dict, timeout: float) -> dict:
        return self._post({"jsonrpc": "2.0", "id": mid, "method": method, "params": params}, timeout) or {}

    def notify(self, method: str, params: dict | None = None) -> None:
        try:
            self._post({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}, 15)
        except Exception:
            pass

    def alive(self) -> bool:
        return True

    def close(self) -> None:
        pass


# ── Server + manager ──────────────────────────────────────────────────────────

class MCPServer:
    def __init__(self, name: str, spec: dict) -> None:
        self.name, self.spec = name, spec
        self.state = "starting"          # starting | ready | error | disabled
        self.error = ""
        self.tools: list[dict] = []
        self.info: dict = {}
        self._t = None
        self._id = 0
        self._lock = threading.Lock()

    def _next(self) -> int:
        with self._lock:
            self._id += 1
            return self._id

    def _rpc(self, method: str, params: dict | None = None, timeout: float = CALL_TIMEOUT) -> dict:
        msg = self._t.request(self._next(), method, params or {}, timeout)
        if msg.get("error"):
            e = msg["error"]
            raise RuntimeError(f"{e.get('message', 'error')} ({e.get('code')})")
        return msg.get("result") or {}

    def start(self) -> None:
        try:
            spec = _expand(self.spec)
            self._t = _Http(self.name, spec) if spec.get("url") else _Stdio(self.name, spec)
            res = self._rpc("initialize", {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"roots": {"listChanged": False}},
                "clientInfo": CLIENT_INFO,
            }, INIT_TIMEOUT)
            self.info = res.get("serverInfo") or {}
            self._t.notify("notifications/initialized")
            tools, cursor = [], None
            for _ in range(20):
                page = self._rpc("tools/list", {"cursor": cursor} if cursor else {}, INIT_TIMEOUT)
                tools += page.get("tools") or []
                cursor = page.get("nextCursor")
                if not cursor:
                    break
            self.tools = tools
            self.state, self.error = "ready", ""
        except Exception as e:
            self.state, self.error = "error", str(e)[:400]
            if self._t:
                self._t.close()

    def call(self, tool: str, args: dict) -> str:
        if self.state != "ready" or not self._t or not self._t.alive():
            self.start()
            if self.state != "ready":
                return f"✗ MCP server '{self.name}' is unavailable: {self.error}"
        try:
            res = self._rpc("tools/call", {"name": tool, "arguments": args or {}})
        except Exception as e:
            return f"✗ MCP {self.name}/{tool} failed: {e}"
        out: list[str] = []
        for part in res.get("content") or []:
            t = part.get("type")
            if t == "text":
                out.append(part.get("text", ""))
            elif t == "image":
                out.append(f"SCREENSHOT_B64:data:{part.get('mimeType', 'image/png')};base64,{part.get('data', '')}")
            elif t == "resource":
                r = part.get("resource") or {}
                out.append(r.get("text") or f"[resource {r.get('uri', '')}]")
            elif t == "resource_link":
                out.append(f"[resource link {part.get('uri', '')}]")
        if res.get("structuredContent") and not out:
            out.append(json.dumps(res["structuredContent"], ensure_ascii=False)[:20000])
        text = "\n".join(out) or "(no content)"
        if len(text) > 40_000:
            text = text[:40_000] + "\n[...truncated]"
        return ("✗ " if res.get("isError") else "") + text

    def close(self) -> None:
        if self._t:
            self._t.close()


class MCPManager:
    def __init__(self, config_path: Path) -> None:
        self.path = config_path
        self.servers: dict[str, MCPServer] = {}
        self._map: dict[str, tuple[str, str]] = {}     # fn name → (server, tool)
        self._lock = threading.Lock()

    def load(self) -> dict:
        """(Re)start every server in the config. Runs servers in parallel."""
        with self._lock:
            for s in self.servers.values():
                s.close()
            self.servers, self._map = {}, {}
            try:
                cfg = json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}
            except Exception as e:
                return {"ok": False, "error": f"mcp.json is not valid JSON: {e}"}
            for name, spec in (cfg.get("mcpServers") or {}).items():
                srv = MCPServer(name, spec or {})
                if spec.get("disabled") or not (spec.get("command") or spec.get("url")):
                    srv.state = "disabled" if spec.get("disabled") else "error"
                    srv.error = "" if spec.get("disabled") else "needs 'command' or 'url'"
                self.servers[name] = srv
        threads = [threading.Thread(target=s.start, daemon=True)
                   for s in self.servers.values() if s.state == "starting"]
        for t in threads:
            t.start()
        for t in threads:
            t.join(INIT_TIMEOUT + 5)
        self._rebuild()
        return {"ok": True, **self.status()}

    def _rebuild(self) -> None:
        m: dict[str, tuple[str, str]] = {}
        for sname, s in self.servers.items():
            if s.state != "ready":
                continue
            for t in s.tools:
                fn = f"mcp_{_safe(sname, 20)}_{_safe(t.get('name', ''), 38)}"[:64]
                m[fn] = (sname, t.get("name", ""))
        self._map = m

    def tool_defs(self) -> list[dict]:
        defs = []
        for fn, (sname, tname) in self._map.items():
            s = self.servers.get(sname)
            tool = next((t for t in (s.tools if s else []) if t.get("name") == tname), None)
            if not tool:
                continue
            schema = tool.get("inputSchema") or {}
            if schema.get("type") != "object":
                schema = {"type": "object", "properties": {}}
            schema = {k: v for k, v in schema.items() if k != "$schema"}
            defs.append({"type": "function", "function": {
                "name": fn,
                "description": f"[MCP · {sname}] " + (tool.get("description") or tname)[:900],
                "parameters": schema,
            }})
        return defs

    def owns(self, fn: str) -> bool:
        return fn in self._map

    def call(self, fn: str, args: dict) -> str:
        sname, tname = self._map[fn]
        return self.servers[sname].call(tname, args)

    def status(self) -> dict:
        return {
            "config": str(self.path),
            "servers": [{
                "name": n, "state": s.state, "error": s.error,
                "tools": [t.get("name") for t in s.tools],
                "server": (s.info.get("name") or "") + (" " + s.info.get("version", "") if s.info.get("version") else ""),
            } for n, s in self.servers.items()],
        }
