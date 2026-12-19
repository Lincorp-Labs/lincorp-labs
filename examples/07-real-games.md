# What Do Real Players Do?

Statistics from replay sets: your own games, or public ranked games of one character fetched in the app. Engine answers say what is possible; these say what people actually do.

Ask any of these in the app's Ask box (`python -m ssbm.app`), from a shell with `python -m ssbm.app ask "..."`
(`melee.exe ask "..."` without Python), or in Claude Code opened in this folder. Your own words work too: the first
line of every answer says how the question was read. The answers below are real output, captured with
`python examples/capture.py` (Lincorp Labs 0.2.1, on the sim); your PC gives the same numbers from the same setup.

## "which replay sets do i have"

What is loaded and how many games.

Needs: a replay set. Took 1 s here.

```
Reading this as: the replay sets that are loaded.

Replay sets loaded:
  set                         games  first  last
  --------------------------  -----  -----  ----
  ranked/MARTH_master-master  50
```

Try next: Get more: Setup, My games, or fetch ranked games of a character.

## "how often do marths tech in place"

Tech choices (in place, away, in, missed).

Needs: a replay set with that character. Took 1 s here.

```
Reading this as: real games (ranked/MARTH_master-master): Marth's tech choices.

Marth, landing from a knockdown: 256 times in 50 games of the replay set 'ranked/MARTH_master-master' (what these players did then, not a recommendation).
  what they did           times  share
  ----------------------  -----  -----
  missed tech, face up    125    49%
  tech in place           56     22%
  tech roll back          33     13%
  missed tech, face down  24     9%
  tech roll forward       18     7%
```

Try next: how often do marths tech in place vs fox

## "what do marths do out of shield vs fox"

What players actually pick after their shield is hit.

Needs: a replay set. Took 1 s here.

```
Reading this as: real games (ranked/MARTH_master-master): what Marth does after a shield hit against Fox.

Marth's shield against Fox: 111 hits in 18 games of 'ranked/MARTH_master-master'. Got hit first = within 45 frames of the first free frame.
  how they left shield  times  share  got hit first  hit first  frames after free
  --------------------  -----  -----  -------------  ---------  -----------------
  pushed off            19     17%    21%            11%        0
  shield grab           13     12%    46%            38%        5
  held: hit again       11     10%    36%            9%         6
  jump empty            11     10%    64%            0%         7
  wavedash              11     10%    27%            18%        6
  roll in               10     9%     10%            0%         2.5
  jump fair             9      8%     11%            33%        6
  release               7      6%     29%            0%         2
  shield drop           6      5%     0%             50%        5.5
  jump dair             5      5%     0%             60%        2
Too rare to rate: roll away 3, jump nair 3, held: hit 2, jump bair 1.
Costliest: jump empty (64% got hit first, 11 times); watch a1-master-master-0069a0712b68749826e16b88.slp 7:04.33 f3340 p1. Best that they use: shield grab (hit first 38%, got hit 46%).
```

Try next: Compare with the engine: can marth grab fox's dtilt out of shield.

## "what do marths do from the ledge"

Ledge options by how often they are picked.

Needs: a replay set. Took 1 s here.

```
Reading this as: real games (ranked/MARTH_master-master): what Marth does from the ledge.

Marth, hanging on the ledge, what came next: 513 times in 50 games of the replay set 'ranked/MARTH_master-master' (what these players did then, not a recommendation).
  what they did              times  share  median frames until then
  -------------------------  -----  -----  ------------------------
  let go (drop)              404    79%    4
  ledge getup                37     7%     12
  ledge roll                 19     4%     28
  ledge jump                 18     4%     3
  ledge attack               14     3%     19
  ledge jump (100%+, slow)   7      1%     2
  ledge getup (100%+, slow)  6      1%     9.5
  nothing (the game ended)   4      1%
```

Try next: how often do marths ledgedash well

## "how often do marths ledgedash well"

Real ledgedashes: how often they work, the galint they get, and what the failed ones did wrong.

Needs: a replay set (and the ledgedash reference, offered the first time). Took 2 s here.

```
Reading this as: real games (ranked/MARTH_master-master): how Marth players ledgedash.

150 ledgedashes by Marth in 'ranked/MARTH_master-master' (44 player-games). GALINT = intangible frames left on the first frame they can act; best = the engine's best from the same hang.
  stage  tries  landed intangible  GALINT median  best  hang (frames)  jump to dodge  frames lost to
  -----  -----  -----------------  -------------  ----  -------------  -------------  ------------------------------------
  BF     40     1 (2%)             0              4     3.5            19             hang 2.5, jump 1.5, dodge 5, air 0
  DL     24     5 (21%)            0              4     3              18             hang 2, jump 1, dodge 4, air 0.5
  FD     6      0 (0%)             0              4     4.5            18             hang 3.5, jump 0.5, dodge 4, air 0.5
  FOD    16     0 (0%)             0              4     2.5            18.5           hang 1.5, jump 1, dodge 4.5, air 0
  PS     43     0 (0%)             0              4     4              19             hang 3, jump 2, dodge 5, air 0
  YS     21     0 (0%)             0              4     4              18             hang 3, jump 1, dodge 10, air -5
```

Try next: Your own: point My games at your replays and ask about your character.

## "how often do marths use fair and what happens after"

How often a move is used and who gets hit first after it.

Needs: a replay set. Took 2 s here.

```
Reading this as: real games (ranked/MARTH_master-master): Marth's forward air.

Marth, forward air started: 1493 times in 50 games of the replay set 'ranked/MARTH_master-master' (what these players did then, not a recommendation).
  then                             times
  -------------------------------  ---------
  nobody was hit within 45 frames  652 (44%)
  the opponent was hit first       561 (38%)
  Marth was hit first              252 (17%)
  both hit on the same frame       28 (2%)
```

Try next: how often do marths use dtilt and what happens after
