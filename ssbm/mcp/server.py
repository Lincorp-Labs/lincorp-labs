"""MCP server (stdio, JSON-RPC 2.0, stdlib only) exposing ssbm.mcp.tools to Claude Code as mcp__melee__<tool>.

Registered in the repo's .mcp.json; Claude Code starts it per session. Engines it launches (engine_scene) stay up for the
session and close when it exits. Tool output is JSON text; a tool error comes back as isError with the message, so the
agent can fix its spec instead of falling back to a script.

    python -m ssbm.mcp.server          # what Claude Code runs; speaks MCP on stdin/stdout
"""
from __future__ import annotations

import contextlib
import json
import sys
import traceback

PROTOCOL = "2025-06-18"


def _reply(out, mid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    out.write(json.dumps(msg, default=str) + "\n")
    out.flush()


def serve() -> int:
    out = sys.stdout
    sys.stdout = sys.stderr            # anything a tool prints must not corrupt the protocol stream
    from . import tools as T
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
            if mid is None:            # notifications (initialized, cancelled): nothing to answer
                continue
            if method == "initialize":
                _reply(out, mid, {"protocolVersion": params.get("protocolVersion", PROTOCOL),
                                  "capabilities": {"tools": {"listChanged": False}},
                                  "serverInfo": {"name": "melee", "version": "1"},
                                  "instructions": "Melee tools: lookup known findings, frame data, on-shield data, "
                                                  "replay statistics over cached games, and engine scenes. Use them "
                                                  "instead of writing Python for these jobs."})
            elif method == "ping":
                _reply(out, mid, {})
            elif method == "tools/list":
                _reply(out, mid, {"tools": [{"name": n, "description": t["description"], "inputSchema": t["inputSchema"]}
                                            for n, t in T.TOOLS.items()]})
            elif method == "tools/call":
                name, args = params.get("name"), params.get("arguments") or {}
                try:
                    with contextlib.redirect_stdout(sys.stderr):
                        res = T.call(name, args)
                    _reply(out, mid, {"content": [{"type": "text", "text": json.dumps(res, default=str, separators=(",", ":"))}]})
                except Exception as e:
                    tb = traceback.format_exc(limit=3)
                    _reply(out, mid, {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}\n{tb}"}],
                                      "isError": True})
            else:
                _reply(out, mid, error={"code": -32601, "message": f"method not found: {method}"})
    finally:
        T.close_engines()
    return 0


if __name__ == "__main__":
    sys.exit(serve())
