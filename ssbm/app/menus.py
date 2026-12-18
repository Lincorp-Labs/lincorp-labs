"""The app's menus as data: one tree that the terminal's numbered menus and the GUI's tiles both show.

    tree(app)  ->  {"main": Node, "scene": Node, "replay": Node, "progress": Node, "setup": Node}

A Node is a menu (id, title, items); an Item is one entry: `label` is the terminal's line, `short` the GUI tile's
title, and `action` one of

    ("intent", name, preset)      a prepared question (ssbm.app.intents): ask for its open slots, then answer
    ("ask", text)                 a typed question
    ("method", name, kwargs)      a method of ssbm.app.ui.App, run as it is (its questions are asked on the way)
    ("menu", id)                  another node

`needs` = "mine": the entry is about the user's own games and says so when they are not imported yet. A Node with a
`guard` cannot open yet; the guard is the sentence that says why. The tree is built from the App each time it is
shown, because its words follow the user's character and what is loaded.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .. import config
from . import lexicon as L

NOT_IMPORTED = "Your own games are not imported yet: choose Import my games first."
NO_CODE = ("Your games are imported, but your connect code is not set, so your port in them is unknown: add "
           "me_code = \"ABCD#123\" to local.toml (games played offline or on console carry no code).")


def mine_blocked(sets) -> str:
    """Why the "my games" entries cannot run yet ('' = they can)."""
    if "mine" not in sets:
        return NOT_IMPORTED
    return "" if config.me_code() else NO_CODE


@dataclass
class Item:
    label: str
    action: tuple
    short: str = ""
    needs: str = ""


@dataclass
class Node:
    id: str
    title: str
    items: list[Item] = field(default_factory=list)
    short: str = ""
    guard: str = ""


def _main(app) -> Node:
    return Node("main", "Main menu", [
        Item("Ask a question in plain English", ("method", "ask_loop", {}), "Ask"),
        Item("Matchup sheet: my character against an opponent (KO percents, what I can crouch under)",
             ("method", "matchup_sheet", {}), "Matchup Sheet"),
        Item("Frame data for a move", ("intent", "frame_data", {}), "Frame Data"),
        Item("A character's moves and attributes", ("intent", "move_list", {}), "Moves And Attributes"),
        Item("Engine scene: place two characters and see what happens", ("menu", "scene"), "Engine Scene"),
        Item("Action states (ids and names)", ("intent", "states", {}), "Action States"),
        Item("What the notes say about a topic", ("intent", "lookup", {}), "Notes"),
        Item("Replays: what real players did", ("menu", "replay"), "Replays"),
        Item("My progress: two focus habits over time, next to master level", ("menu", "progress"), "My Progress"),
        Item("Setup and status", ("menu", "setup"), "Setup"),
        Item("Help and example questions", ("method", "show_examples", {}), "Help")], "Home")


def _scene(app) -> Node:
    m = app.main
    if m:
        items = [
            Item("Does my move KO them? (the lowest percent, with and without DI)",
                 ("intent", "scene_kill", {"attacker": m}), "Does My Move KO Them"),
            Item("When does their move KO me?", ("intent", "scene_kill", {"defender": m}), "When Does Their Move KO Me"),
            Item("Does my move hit them? (distance, percent, standing / crouching / shielding)",
                 ("intent", "scene_hit", {"attacker": m}), "Does My Move Hit Them"),
            Item("Does their move hit me? (can I crouch under it, does it poke my shield)",
                 ("intent", "scene_hit", {"defender": m}), "Does Their Move Hit Me"),
            Item("How far does my move reach on them?", ("intent", "scene_range", {"attacker": m}), "My Move's Reach"),
            Item("How far does their move reach on me?", ("intent", "scene_range", {"defender": m}), "Their Move's Reach"),
            Item("My move against theirs on the same frame: which wins?", ("intent", "scene_trade", {"attacker": m}),
                 "My Move Against Theirs"),
            Item("I crouch cancel their move, then punish", ("intent", "scene_cc", {"defender": m}),
                 "Crouch Cancel, Then Punish"),
            Item("I shield their move, then punish out of shield", ("intent", "scene_oos", {"defender": m}),
                 "Shield, Then Punish"),
            Item("Does my move edgeguard their recovery? (which recoveries it reaches, when it kills)",
                 ("intent", "edgeguard", {"attacker": m}), "Edgeguard Their Recovery"),
            Item("Does their move edgeguard my recovery?", ("intent", "edgeguard", {"victim": m}),
                 "Their Edgeguard On Me"),
            Item("Any two characters: choose what each presses and when", ("method", "free_scene", {}), "Free Scene")]
        title = f"Engine scene ({L.char_name(m)} and an opponent on Final Destination, run in the engine)"
    else:
        items = [
            Item("Does a move KO? (the lowest percent, with and without DI)", ("intent", "scene_kill", {}), "Does A Move KO"),
            Item("Does a move hit? (distance, percent, standing / crouching / shielding)", ("intent", "scene_hit", {}),
                 "Does A Move Hit"),
            Item("How far does a move reach?", ("intent", "scene_range", {}), "A Move's Reach"),
            Item("Two moves on the same frame: which wins?", ("intent", "scene_trade", {}), "Move Against Move"),
            Item("Crouch cancel a move, then punish", ("intent", "scene_cc", {}), "Crouch Cancel, Then Punish"),
            Item("Shield a move, then punish out of shield", ("intent", "scene_oos", {}), "Shield, Then Punish"),
            Item("Edgeguard a recovery with a move", ("intent", "edgeguard", {}), "Edgeguard A Recovery"),
            Item("Free scene: choose what each presses and when", ("method", "free_scene", {}), "Free Scene")]
        title = "Engine scene (two characters on Final Destination, run in the engine)"
    return Node("scene", title, items, "Engine Scene")


def _replay(app) -> Node:
    me = app.you()
    mine = {"set": "mine", "char": me}
    move = {**mine, "move": "down special"} if me == "Pr" else mine      # a Jigglypuff player's entry is about Rest
    return Node("replay", "Replays: what real players did (the sets you have loaded)", [
        Item("Which replay sets are loaded", ("intent", "replay_sets", {}), "Loaded Replay Sets"),
        Item("After a shield hit: what do they do?", ("intent", "replay_oos", {}), "After A Shield Hit"),
        Item("Tech choices after a knockdown", ("intent", "replay_tech", {}), "Tech Choices"),
        Item("What they do from the ledge", ("intent", "replay_ledge", {}), "From The Ledge"),
        Item("A move: how often, and who is hit first", ("intent", "replay_move", {}), "A Move In Real Games"),
        Item("Ledgedashes: how often they work, GALINT, timing", ("intent", "replay_ledgedash", {}), "Ledgedashes"),
        Item("My games: what I do after a shield hit (next to master players)", ("intent", "replay_oos", mine),
             "My Games: After A Shield Hit", "mine"),
        Item("My games: my Rests (or another move): how often, who is hit first", ("intent", "replay_move", move),
             "My Games: A Move", "mine"),
        Item("My games: my ledgedashes", ("intent", "replay_ledgedash", mine), "My Games: Ledgedashes", "mine"),
        Item("My games: what I do from the ledge", ("intent", "replay_ledge", mine), "My Games: From The Ledge", "mine"),
        Item("Import my games (your Slippi replay folder, a folder or a .zip of .slp files)",
             ("method", "import_my_games", {}), "Import My Games")], "Replays")


def _progress(app) -> Node:
    if not config.me_code():
        why = mine_blocked(app.sets) if hasattr(app, "sets") else ""
        return Node("progress", "My progress", [], "My Progress",
                    why if why and why != NOT_IMPORTED else
                    "Your own games are not imported yet: choose Replays, Import my games first.")
    from . import progress as P
    char, focus, _ = P.settings(char=None)
    names = " and ".join(P.METRICS[k]["label"] for k in focus)
    return Node("progress", f"My progress ({L.char_name(char)}): {names}", [
        Item("By month (charts open in your browser)", ("method", "progress_run", {"by": "month"}), "By Month"),
        Item("By session", ("method", "progress_run", {"by": "session"}), "By Session"),
        Item("Change my two focus habits", ("method", "progress_focus", {}), "Change My Two Focus Habits"),
        Item("Ask Claude for a read on my progress (sends these numbers, not your replays, to Claude Code; "
             "needs it installed)", ("method", "progress_run", {"by": "month", "claude": True}),
             "Ask Claude For A Read")], "My Progress")


def _setup(app) -> Node:
    me = L.char_name(app.you())
    return Node("setup", "Setup and status", [
        Item("Show what is set up", ("method", "setup_status", {"full": False}), "What Is Set Up"),
        Item("Set up the game data and the Dolphin engine (asks for your disc image)", ("method", "first_setup", {}),
             "Game Data And Engine"),
        Item("Measure frame data for characters", ("method", "measure_menu", {}), "Measure Frame Data"),
        Item(f"Analysis packs for {me} (on-shield tables, edgeguard libraries)", ("method", "packs_menu", {}),
             "Analysis Packs"),
        Item(f"Download real ranked games of {me} (for the replay questions)", ("method", "replay_pack", {}),
             "Download Ranked Games"),
        Item("Build a replay set from a folder of .slp files", ("method", "build_set", {}), "Build A Replay Set"),
        Item(f"Change my character (now: {L.char_name(app.main) if app.main else 'not set'})",
             ("method", "choose_main", {}), "Change My Character"),
        Item("Build the fast engine on this PC", ("method", "sim_setup", {}), "Build The Fast Engine"),
        Item("Full technical report", ("method", "setup_status", {"full": True}), "Technical Report")], "Setup")


BUILDERS = {"main": _main, "scene": _scene, "replay": _replay, "progress": _progress, "setup": _setup}


def node(app, node_id: str) -> Node:
    return BUILDERS[node_id](app)


def tree(app) -> dict[str, Node]:
    return {k: f(app) for k, f in BUILDERS.items()}


def methods(app) -> dict[str, list[dict]]:
    """Every App method the tree can run, with the keyword sets it runs it with (what a GUI may ask the App to do)."""
    out: dict[str, list[dict]] = {}
    for n in tree(app).values():
        for it in n.items:
            if it.action[0] == "method":
                out.setdefault(it.action[1], []).append(it.action[2])
    return out
