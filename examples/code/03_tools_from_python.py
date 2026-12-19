"""The tools from Python: the functions behind the app and the MCP server (`python -m ssbm.mcp list` names them all),
called with a dict of arguments; each returns plain JSON-able data.

    python examples/code/03_tools_from_python.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ssbm.mcp import tools  # noqa: E402

fair = tools.call("frame_data", {"char": "Ms", "move": "forward air"})
md, lag = fair["move_data"], fair["landing"]["lag"]
print("Marth's forward air")
print("  first active frame:", md["first_active"])
for h in md["hitboxes"]:
    print(f"  hitbox: {h['damage']:.0f}% on frames {h['frames']}, angle {h['angle']}, base {h['bkb']}, growth {h['kbg']}")
print("  landing lag:", lag["lag"], "frames; auto-cancel windows:", fair["landing"]["landing_map"]["auto_cancel"])

print()
print("Fox's state for shield stun:", tools.call("states", {"char": "Fx", "query": "GuardSetOff"})["states"])
