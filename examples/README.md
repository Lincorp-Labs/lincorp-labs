# Examples: What Can It Do?

Real questions, with the real answers the app gave. Try them with any characters.

## Where To Start

<!-- index -->
| You Want To | Page | Try |
| --- | --- | --- |
| Check setup | [Start Here](01-start-here.md) | "is everything installed" |
| Look up frames, weight, states | [Look It Up](02-look-it-up.md) | "how many frames is marth's fair" |
| Know if a move hits | [Will It Hit?](03-will-it-hit.md) | "can marth crouch under falcon's grab" |
| Punish after you block | [Punish It](04-punish-it.md) | "can peach crouch cancel fox's dash attack and down smash at 30%" |
| Know when a move kills | [When Does It Kill?](05-when-does-it-kill.md) | "what percent does jigglypuff's rest kill fox" |
| Ledgedash and edgeguard | [Ledge And Edgeguards](06-ledge-and-edgeguards.md) | "how much galint does sheik's ledgedash get" |
| See what real players do | [What Do Real Players Do?](07-real-games.md) | "which replay sets do i have" |
| Write your own scripts | [Build On It](08-build-on-it.md) | An Engine Scene In Python |
<!-- /index -->

## A First Hour

1. Ask "is everything installed".
2. Ask about your main: "how many frames is my fair".
3. Ask what beat you: "can i crouch under falcon's grab".
4. Load your replays (Setup, My games). Ask "how often do i tech in place".
5. Fetch ranked games (Setup, Replays). See what master players do.

## Beyond One Question

In the app: Matchup Sheet, My Progress (your habits over time) and Setup, Analysis packs. To build one moment by hand,
see Scenario Studio in the [README](../README.md#scenario-studio). To ask Claude, see
[Claude Code](../docs/CLAUDE_CODE.md).

## Keeping These True

`python examples/capture.py` asks every question in `catalog.json` again and rewrites the pages.
