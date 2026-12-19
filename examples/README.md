# Examples: What Can It Do, And What Should I Do?

Every page here is a set of real questions with the real answers the app gave, captured by running them (not written
by hand). Ask the same things on your PC, change the characters and moves, and you get answers from your own copy of
the game.

## Where To Start

Pick the line that sounds like you.

| You want to | Go to |
| --- | --- |
| Check that setup worked, and see what the app can answer | [Start Here](01-start-here.md) |
| Know how fast a move is, how heavy someone is, what a state is called | [Look It Up](02-look-it-up.md) |
| Know whether a move hits, reaches, beats another move or pokes a shield | [Will It Hit?](03-will-it-hit.md) |
| Know what to do after you block or absorb something | [Punish It](04-punish-it.md) |
| Know when a move kills | [When Does It Kill?](05-when-does-it-kill.md) |
| Get better at the ledge: ledgedashes and edgeguards | [Ledge And Edgeguards](06-ledge-and-edgeguards.md) |
| See what real players do in the same spot | [What Do Real Players Do?](07-real-games.md) |
| Write your own scripts on the engine, the replays or the tools | [Build On It](08-build-on-it.md) |

## A First Hour

1. Run setup (the app does it on first start) and ask "is everything installed".
2. Ask about your own main's best moves: "how many frames is my fair" ("my" is the character you picked in Setup).
3. Ask the thing that beat you last session: "can i crouch under falcon's grab", "is fox's dair safe on my shield",
   "when does marth's fsmash kill me".
4. Load your own replays (Setup, My games), then ask what you do: "how often do i tech in place".
5. Fetch ranked games of your character (Setup, Replays) and ask what master players do in the same spot.

The engine says what is possible; replays say what people actually do. A good answer usually wants both.

## Beyond One Question

Some things are bigger than a question. Each has a menu in the app and a command:

| What | In the app | Command |
| --- | --- | --- |
| A matchup sheet: KO percents, what you can crouch under, against one opponent | Matchup Sheet | menu only |
| Your own replays as a set the replay questions can read | Setup, My games | `python -m ssbm.app mygames PATH` |
| Two habits of yours charted over time next to master level | My Progress | `python -m ssbm.app progress` |
| Data some answers need: on-shield tables, edgeguard libraries | Setup, Analysis packs | `python -m ssbm.app packs` |
| Build a moment by hand, send it to the engine frozen, step it frame by frame | (separate app) | `python -m ssbm.studio --open` |
| Ask in plain conversation and let Claude pick the tools | (Claude Code) | see [docs/CLAUDE_CODE.md](../docs/CLAUDE_CODE.md) |

## Every Example

<!-- index -->
| Group | Questions |
| --- | --- |
| [Start Here](01-start-here.md) | "is everything installed"; "what can you do" |
| [Look It Up](02-look-it-up.md) | "how many frames is marth's fair"; "how fast is fox's shine"; "what are the frames on falcon's ledge roll"; "how heavy is jigglypuff"; "what is the state id for shield stun"; "what do the notes say about crouch cancel" |
| [Will It Hit?](03-will-it-hit.md) | "can marth crouch under falcon's grab"; "does marth's dtilt shield poke fox"; "how far does fox's bair reach on marth"; "does falco's nair beat marth's fair"; "does sheik's ftilt hit fox from 15 units away" |
| [Punish It](04-punish-it.md) | "can peach crouch cancel fox's dash attack and down smash at 30%"; "can jigglypuff rest fox's up smash out of shield"; "can jigglypuff shield drop rest after fox's uair on battlefield top platform"; "is marth's fair safe on fox's shield" |
| [When Does It Kill?](05-when-does-it-kill.md) | "what percent does jigglypuff's rest kill fox"; "when does marth's fsmash kill fox"; "does falcon's knee kill marth at 90%" |
| [Ledge And Edgeguards](06-ledge-and-edgeguards.md) | "how much galint does sheik's ledgedash get"; "can marth ledgehop fair fox's firefox on battlefield" |
| [What Do Real Players Do?](07-real-games.md) | "which replay sets do i have"; "how often do marths tech in place"; "what do marths do out of shield vs fox"; "what do marths do from the ledge"; "how often do marths ledgedash well"; "how often do marths use fair and what happens after" |
| [Build On It](08-build-on-it.md) | An Engine Scene In Python; A Replay Statistic In Python; The Tools From Python |
<!-- /index -->

## Keeping These True

`python examples/capture.py` asks every question in `catalog.json` again and rewrites the pages. To add an example,
add its question to the catalog (with what it needs and what to try next), run the capture, and check the answer reads
the way you meant.
