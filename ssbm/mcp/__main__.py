"""Prebuilt melee tools for agents, from the shell (the same functions the MCP server serves).

    python -m ssbm.mcp list [NAME ...]               # tools (or only these) with argument names and descriptions
    python -m ssbm.mcp call frame_data '{"char": "Sk", "move": "nair"}'
    python -m ssbm.mcp call replay_query @spec.json  # arguments from a file
    python -m ssbm.mcp serve                         # MCP over stdio (what .mcp.json runs)
"""
import json
import sys


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "serve":
        from .server import serve
        return serve()
    from . import tools as T
    if argv[0] == "list":           # list [NAME ...]: only those tools, with argument names (a lean caller's schema)
        for n, t in T.TOOLS.items():
            if argv[1:] and n not in argv[1:]:
                continue
            props = t["inputSchema"].get("properties", {})
            req = set(t["inputSchema"].get("required", []))
            sig = ", ".join(k + ("" if k in req else "?") for k in props)
            print(f"{n}({sig})\n  " + t["description"].replace("\n", "\n  ") + "\n")
        return 0
    if argv[0] == "call":
        a = argv[2] if len(argv) > 2 else "{}"
        args = json.loads(open(a[1:], encoding="utf-8").read() if a.startswith("@") else a)
        try:
            # compact, as the MCP server sends it: indentation was a quarter of the characters an agent read back
            print(json.dumps(T.call(argv[1], args), default=str, separators=(",", ":")))
        finally:
            T.close_engines()
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
