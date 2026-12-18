"""My progress: a few key habits measured in your own replays over time, by session and by month, next to the level of
master-rank players of your character. Two of them are your focus at a time (local.toml `progress_focus`).

    python -m ssbm.app progress [--by session|month] [--focus di,shine] [--char Pr] [--no-open] [--claude]
    python -m ssbm.app progress targets SET CHAR [--limit N]     # master level for a character from a replay set

Metrics (each counted per game as a rate, then pooled over a session or a month):
    di        hits that launch you where you held a real DI direction (stick at least half across the launch); higher is better
    shine     shines that start a punish on you, per 100 neutral exchanges, in games against Fox and Falco; lower
    lcancel   L-cancels made on aerial landings; higher
    guard     punishes that start while you are in shield or crouching, per 100 neutral exchanges; lower
    grab      punishes that start while you are grabbing, per 100 neutral exchanges; lower

A session is games with less than 15 minutes between them. Sessions with too few samples are drawn faint and kept out
of the trend line. Your games come from the replay set `progress_set` (default "mine") and your port from your connect
code (me_code); your character from `progress_char`, else the app's main character. The charts are a page written to
data/app/progress.html and opened in your browser; nothing leaves the PC unless you choose --claude, which sends these
numbers (not your replays) to Claude Code's `claude -p` for a short read on them, if Claude Code is installed.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import subprocess
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from .. import config

TARGETS = Path(__file__).with_name("progress_targets.json")
OUT = config.DATA / "app" / "progress.html"
GAP = 60                                   # frames without a hit before a new punish (opening) starts
HURT = ("Damage", "Down", "Capture", "Thrown", "Shouldered", "Passive", "Furafura", "Bury")
SESSION_GAP = timedelta(minutes=15)

METRICS = {
    "di": dict(label="DI on launches", unit="%", higher=True, scale=100, min_den=40,
               what="hits that launch you where you held a real DI direction"),
    "shine": dict(label="Shined, per 100 exchanges vs Fox / Falco", unit="", higher=False, scale=100, min_den=150,
                  what="shines that start a punish on you, per 100 neutral exchanges against Fox and Falco"),
    "lcancel": dict(label="L-cancels made", unit="%", higher=True, scale=100, min_den=40,
                    what="L-cancels made on aerial landings"),
    "guard": dict(label="Opened in shield or crouch, per 100 exchanges", unit="", higher=False, scale=100, min_den=150,
                  what="punishes that start while you are in shield or crouching, per 100 neutral exchanges"),
    "grab": dict(label="Opened while grabbing, per 100 exchanges", unit="", higher=False, scale=100, min_den=150,
                 what="punishes that start while you are grabbing, per 100 neutral exchanges"),
}
DEFAULT_FOCUS = {"Pr": ["di", "shine"], "Sk": ["lcancel", "guard"]}


# ---------------------------------------------------------------- measuring one game (module level: C.scan pickles it)

def _names(code):
    from ..replay import corpus as C
    nm = C.state_names(code)
    return lambda arr: [nm.get(int(s), "") for s in arr]


def _opens(pc, vsn, L):
    """Frames where a punish on this player starts: percent rises after GAP quiet frames, not mid-combo."""
    out, last = [], -10**9
    for q in np.where(np.diff(pc) > 0.5)[0] + 1:
        if q - last > GAP and q > 120 and not vsn[q - 1].startswith(HURT):
            out.append(int(q))
        last = q
    return out


def game_fn(g):
    if g.me is None or g.opp is None:
        return []
    me, op = g.me, g.opp
    mc, oc = g.char(me), g.char(op)
    sn = _names(mc)(g.post(me, "action_state").astype(int))
    osn = _names(oc)(g.post(op, "action_state").astype(int))
    L = len(sn)
    pc = np.nan_to_num(g.post(me, "percent").astype(float))
    opc = np.nan_to_num(g.post(op, "percent").astype(float))
    c = {k: [0, 0] for k in METRICS}
    # DI: stick on the last hitlag frame against the launch direction
    hl, kvx, kvy = g.post(me, "hitlag"), g.post(me, "kb_vx"), g.post(me, "kb_vy")
    jx, jy = g.pre(me, "joy_x"), g.pre(me, "joy_y")
    for i in range(121, L - 2):
        if hl[i] > 0 and not hl[i + 1] > 0 and sn[i + 1].startswith("DamageFly"):
            vx, vy = float(kvx[i + 1]), float(kvy[i + 1])
            sp = (vx * vx + vy * vy) ** 0.5
            sx, sy = float(jx[i]), float(jy[i])
            if np.isnan(sp) or sp < 1.0 or np.isnan(sx):
                continue
            c["di"][1] += 1
            c["di"][0] += abs(sx * (-vy / sp) + sy * (vx / sp)) >= 0.5
    # L-cancels: the lcancel field on each aerial landing (1 made, 2 missed)
    lc = g.post(me, "lcancel")
    for i in range(1, L):
        if sn[i].startswith("LandingAir") and not sn[i - 1].startswith("LandingAir") and not np.isnan(lc[i]):
            v = int(lc[i])
            if v in (1, 2):
                c["lcancel"][1] += 1
                c["lcancel"][0] += v == 1
    # punishes: what you were doing, what started it
    lost, won = _opens(pc, sn, L), _opens(opc, osn, L)
    ex = len(lost) + len(won)
    for k in ("guard", "grab"):
        c[k][1] = ex
    for q in lost:
        s = sn[q - 1]
        c["guard"][0] += s.startswith(("Guard", "Squat"))
        c["grab"][0] += s.startswith("Catch")
    if oc in ("Fx", "Fc"):
        c["shine"][1] = ex
        c["shine"][0] = sum(any(osn[k].startswith("SpecialLw") for k in range(max(0, q - 3), q + 1)) for q in lost)
    return [dict(start=g.meta.get("start"), frames=L, opp=oc, char=mc, c=c)]


# ---------------------------------------------------------------- grouping

def _sessions(rows):
    rs = sorted((r for r in rows if r.get("start")), key=lambda r: r["start"])
    out, cur, prev_end = [], [], None
    for r in rs:
        t = datetime.fromisoformat(r["start"].replace("Z", "+00:00")).astimezone()
        if prev_end is not None and t - prev_end > SESSION_GAP:
            out.append(cur)
            cur = []
        cur.append(r)
        prev_end = t + timedelta(seconds=r["frames"] / 60)
    if cur:
        out.append(cur)
    return out


def _months(rows):
    by = {}
    for r in rows:
        if r.get("start"):
            m = datetime.fromisoformat(r["start"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m")
            by.setdefault(m, []).append(r)
    return [by[k] for k in sorted(by)]


def _label(group, by):
    t = datetime.fromisoformat(group[0]["start"].replace("Z", "+00:00")).astimezone()
    return t.strftime("%b %d") if by == "session" else t.strftime("%b %Y")


def series(rows, metric, by):
    """[(label, value or None, numerator, denominator, games)] per session or month."""
    groups = _sessions(rows) if by == "session" else _months(rows)
    m = METRICS[metric]
    out = []
    for gr in groups:
        num = sum(r["c"][metric][0] for r in gr)
        den = sum(r["c"][metric][1] for r in gr)
        out.append((_label(gr, by), m["scale"] * num / den if den else None, num, den, len(gr)))
    return out


def targets() -> dict:
    return json.load(open(TARGETS, encoding="utf-8")) if TARGETS.exists() else {}


def build_targets(set_name: str, char: str, limit: int | None = None) -> dict:
    """Master level of each metric for one character, pooled over a replay set of strong players."""
    from ..replay import corpus as C
    rows = C.scan(set_name, game_fn, char=char)
    if limit:
        rows = rows[:limit]
    t = targets()
    t[char] = {"set": set_name, "games": len(rows)}
    for k, m in METRICS.items():
        num = sum(r["c"][k][0] for r in rows); den = sum(r["c"][k][1] for r in rows)
        t[char][k] = round(m["scale"] * num / den, 2) if den else None
    TARGETS.write_text(json.dumps(t, indent=1), encoding="utf-8")
    return t[char]


# ---------------------------------------------------------------- output

def _fmt(v, metric):
    if v is None:
        return "-"
    return f"{v:.0f}%" if METRICS[metric]["unit"] == "%" else f"{v:.1f}"


def _trend(s, metric):
    pts = [v for _, v, _, d, _ in s if v is not None and d >= METRICS[metric]["min_den"]]
    return pts


def summary_line(s, metric, target, label=True):
    pts = _trend(s, metric)
    m = METRICS[metric]
    if not pts:
        return f"{m['label']}: not enough games yet." if label else "Not enough games yet."
    first, last = sum(pts[:3]) / len(pts[:3]), sum(pts[-3:]) / len(pts[-3:])     # first and last three readable points
    line = (f"{m['label']}: " if label else "") + f"{_fmt(first, metric)} at the start, {_fmt(last, metric)} lately"
    if target is not None:
        line += f"; master level {_fmt(target, metric)}"
        gap0 = (target - first) if m["higher"] else (first - target)
        gap1 = (target - last) if m["higher"] else (last - target)
        if gap0 > 0:
            line += f" ({max(0, min(100, 100 * (gap0 - gap1) / gap0)):.0f}% of the gap closed)" if gap1 > 0 else " (at master level)"
        elif gap1 <= 0:
            line += " (at or past master level)"
        else:
            line += " (further from it than at the start)"
    return line + "."


def spark(s, metric):
    pts = _trend(s, metric)
    if not pts:
        return ""
    bars = "▁▂▃▄▅▆▇█"
    lo, hi = min(pts), max(pts)
    return "".join(bars[int((v - lo) / (hi - lo + 1e-9) * 7.99)] for v in pts[-30:])


def _svg(s, metric, target, w=520, h=260):
    m = METRICS[metric]
    vals = [v for _, v, _, _, _ in s if v is not None]
    if not vals:
        return "<p>No games yet.</p>"
    lo = min(vals + ([target] if target is not None else [])); hi = max(vals + ([target] if target is not None else []))
    pad = (hi - lo) * 0.15 or 1
    lo, hi = max(0, lo - pad), hi + pad
    if m["unit"] == "%":
        hi = min(hi, 100)
    L, R, T, B = 44, 12, 14, 34
    n = len(s)
    X = lambda i: L + (w - L - R) * (i / max(1, n - 1))
    Y = lambda v: T + (h - T - B) * (1 - (v - lo) / (hi - lo))
    out = [f"<svg viewBox='0 0 {w} {h}' role='img' aria-label='{html.escape(m['label'])}'>"]
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        out.append(f"<line x1='{L}' x2='{w - R}' y1='{Y(v):.1f}' y2='{Y(v):.1f}' class='grid'/>"
                   f"<text x='{L - 6}' y='{Y(v) + 4:.1f}' class='ax' text-anchor='end'>{_fmt(v, metric)}</text>")
    if target is not None:
        out.append(f"<line x1='{L}' x2='{w - R}' y1='{Y(target):.1f}' y2='{Y(target):.1f}' class='target'/>"
                   f"<text x='{L + 6}' y='{Y(target) - 9:.1f}' class='tl'>master {_fmt(target, metric)}</text>")
    good = [(i, v) for i, (_, v, _, d, _) in enumerate(s) if v is not None and d >= m["min_den"]]
    # rolling mean of the readable points (window 3) as the trend
    if len(good) >= 2:
        roll = []
        for j in range(len(good)):
            win = [v for _, v in good[max(0, j - 2):j + 1]]
            roll.append((good[j][0], sum(win) / len(win)))
        out.append("<polyline class='trend' points='" + " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in roll) + "'/>")
    for i, (lab, v, num, den, ng) in enumerate(s):
        if v is None:
            continue
        faint = den < m["min_den"]
        v = min(v, hi)
        out.append(f"<circle cx='{X(i):.1f}' cy='{Y(v):.1f}' r='{3 if faint else 4.5}' class='{'pt faint' if faint else 'pt'}'>"
                   f"<title>{html.escape(lab)}: {_fmt(v, metric)} ({num} of {den}, {ng} games)</title></circle>")
    step = max(1, n // 6)
    for i in range(0, n, step):
        out.append(f"<text x='{X(i):.1f}' y='{h - 12}' class='ax' text-anchor='middle'>{html.escape(s[i][0])}</text>")
    out.append("</svg>")
    return "".join(out)


CSS = """body{margin:0;background:#120f12;color:#f1eef0;font:16px/1.5 Inter,system-ui,sans-serif}
.wrap{max-width:1120px;margin:0 auto;padding:28px 18px}h1{font:900 30px/1.1 Impact,'Arial Black',system-ui,sans-serif;margin:0 0 4px}
.sub{color:#b3aab0;margin:0 0 18px}.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px}
.card{background:#1d181c;border:1px solid #33292f;border-radius:14px;padding:16px}.card h2{margin:0 0 4px;font-size:18px;color:#ffd23f}
.card p{margin:6px 0;color:#d8d0d5;font-size:15px}svg{width:100%;height:auto}.grid{stroke:#2e2529}.ax{fill:#8f858b;font-size:11px}
.target{stroke:#3fd65f;stroke-dasharray:6 5;stroke-width:2}.tl{fill:#3fd65f;font-size:12px;font-weight:700}
.trend{fill:none;stroke:#ff7a3d;stroke-width:3}.pt{fill:#ffd23f}.pt.faint{fill:#6b5f66}.foot{color:#8f858b;font-size:13px;margin-top:16px}"""


def page(name, char, focus, data, by, tg):
    from . import lexicon as L
    cards = []
    for k in focus:
        s = data[k]
        cards.append(f"<div class='card'><h2>{html.escape(METRICS[k]['label'])}</h2><p>{html.escape(summary_line(s, k, tg.get(k), label=False))}</p>"
                     f"{_svg(s, k, tg.get(k))}<p class='foot'>{html.escape(METRICS[k]['what'])}. "
                     f"{'Higher' if METRICS[k]['higher'] else 'Lower'} is better.</p></div>")
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>My progress</title><style>{CSS}</style></head><body><div class='wrap'><h1>My progress: {html.escape(name)}</h1>"
            f"<p class='sub'>{html.escape(L.char_name(char))}, by {by}. Orange = trend, yellow dots = {by}s, faint dots = too few "
            f"samples to read, dashed green = master-rank {html.escape(L.char_name(char))} level.</p><div class='grid2'>{''.join(cards)}</div>"
            f"<p class='foot'>Made by Lincorp Labs from your replays on this PC. A session is games less than 15 minutes apart.</p>"
            f"</div></body></html>")


def ask_claude(name, char, focus, data, tg) -> str:
    """A short read on the numbers from Claude Code (claude -p), if it is installed. Sends these numbers only."""
    exe = shutil.which("claude")
    if not exe:
        return "Claude Code is not installed on this PC (https://claude.com/claude-code), so there is no read on the numbers."
    lines = []
    for k in focus:
        lines.append(f"{METRICS[k]['label']} ({METRICS[k]['what']}; {'higher' if METRICS[k]['higher'] else 'lower'} is better; "
                     f"master level {tg.get(k)}): " + ", ".join(f"{lab} {v:.1f} (n={d})" for lab, v, _, d, _ in data[k] if v is not None))
    prompt = (f"You are a Super Smash Bros. Melee coach. A {char} player's numbers from their own ranked replays, by month or "
              f"session:\n" + "\n".join(lines) + "\nIn under 150 words, plain prose: is each improving, how far from master level, "
              "and one concrete practice idea for each. Treat small samples (n) with caution. No headings.")
    try:
        # lean: no tools, no settings,
        # hooks or MCP servers, a one-line system prompt, run from the temp folder so no project CLAUDE.md loads.
        # A plain `claude -p` here would carry Claude Code's whole default context for one paragraph.
        import tempfile
        cmd = [exe, "-p", "--tools", "", "--system-prompt", "You are a concise Super Smash Bros. Melee coach.",
               "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"]
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=180, encoding="utf-8",
                           cwd=tempfile.gettempdir(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (r.stdout or r.stderr).replace("**", "").strip() or "No answer came back."      # plain text for a terminal
    except Exception as e:  # noqa: BLE001
        return f"claude -p did not run: {type(e).__name__}."


def load_rows(set_name: str, code: str | None, char: str | None):
    from ..replay import corpus as C
    return C.scan(set_name, game_fn, me=code, char=char)


def settings(char=None, focus=None, set_name=None):
    cfg = config._local_config()
    char = char or cfg.get("progress_char") or os.environ.get("MELEE_APP_MAIN") or cfg.get("main") or "Pr"
    focus = focus or cfg.get("progress_focus") or DEFAULT_FOCUS.get(char, ["di", "guard"])
    return char, [f for f in focus if f in METRICS][:2], set_name or cfg.get("progress_set") or "mine"


def run(by="month", char=None, focus=None, set_name=None, open_page=True, claude=False, say=print) -> int:
    char, focus, set_name = settings(char, focus, set_name)
    code = config.me_code()
    if not code:
        say("Set your connect code first (Replays, Import my games).")
        return 1
    rows = load_rows(set_name, code, char)
    if not rows:
        say(f"No games of yours as {char} in the replay set '{set_name}'.")
        return 1
    tg = targets().get(char, {})
    data = {k: series(rows, k, by) for k in focus}
    say(f"{len(rows)} games, by {by}:")
    for k in focus:
        say(f"  {summary_line(data[k], k, tg.get(k))}")
        sp = spark(data[k], k)
        if sp:
            say(f"    {sp}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page(code.split("#")[0], char, focus, data, by, tg), encoding="utf-8")
    say(f"Charts: {OUT}")
    if open_page:
        webbrowser.open(OUT.as_uri())
    if claude:
        say("")
        say(ask_claude(code.split("#")[0], char, focus, data, tg))
    return 0


def main(argv=None) -> int:
    argv = list(argv or [])
    if argv[:1] == ["targets"]:
        ap = argparse.ArgumentParser(prog="python -m ssbm.app progress targets")
        ap.add_argument("set"); ap.add_argument("char"); ap.add_argument("--limit", type=int)
        a = ap.parse_args(argv[1:])
        print(json.dumps(build_targets(a.set, a.char, a.limit), indent=1))
        return 0
    ap = argparse.ArgumentParser(prog="python -m ssbm.app progress", description=__doc__.split("\n\n")[0])
    ap.add_argument("--by", choices=["session", "month"], default="month")
    ap.add_argument("--focus", help="two metric names, comma separated: " + ", ".join(METRICS))
    ap.add_argument("--char"); ap.add_argument("--set")
    ap.add_argument("--no-open", action="store_true"); ap.add_argument("--claude", action="store_true")
    a = ap.parse_args(argv)
    return run(a.by, a.char, a.focus.split(",") if a.focus else None, a.set, not a.no_open, a.claude)
