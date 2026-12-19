# When Does It Kill?

The engine finds the lowest percent a move kills at, with and without DI.

Ask these in the app, with `python -m ssbm.app ask "..."` (or `melee.exe ask "..."`), or in Claude Code.
Your own words work too. These are real answers, made by `python examples/capture.py` (version 0.2.3, on the sim).

## "what percent does jigglypuff's rest kill fox"

A kill means the hit sends them past the blast zone. Needs: an engine. Took 3 s.

```
Reading this as: engine: from what percent Jigglypuff's down special KOs Fox.
(Starting the engine; the first scene takes a little longer.)

Jigglypuff's down special on Fox, who stands in the middle of Final Destination. Run in the sim (melee-sim-light).
The strongest hit (28%) lands from 2 units away (launching at about 41 degrees).
  No DI: KOs from 10% (off the side).
  Survival DI (stick up and toward the attacker): KOs from 26% (off the top).
  (Percent is Fox's before the hit. A KO means the hit carries Fox into a blast zone, even while drifting back toward the stage. Jumps and up-B are not played out, so a hit that only sends Fox off stage does not count. Near a ledge or on a smaller stage, the same hit KOs earlier.)
```

Try next: what percent does jigglypuff's rest kill marth

## "when does marth's fsmash kill fox"

The same, for a smash attack. Needs: an engine. Took 3 s.

```
Reading this as: engine: from what percent Marth's forward smash KOs Fox.
(Starting the engine; the first scene takes a little longer.)

Marth's forward smash on Fox, who stands in the middle of Final Destination. Run in the sim (melee-sim-light).
The strongest hit (20%) lands from 32 units away (launching at about 38 degrees); weaker hits of this move do 14%.
  No DI: KOs from 62% (off the side).
  Survival DI (stick up and toward the attacker): KOs from 100% (off the side).
  (Percent is Fox's before the hit. A KO means the hit carries Fox into a blast zone, even while drifting back toward the stage. Jumps and up-B are not played out, so a hit that only sends Fox off stage does not count. Near a ledge or on a smaller stage, the same hit KOs earlier.)
```

Try next: when does marth's fsmash kill me (your own character, from Setup)

## "does falcon's knee kill marth at 90%"

Yes or no at one percent. Needs: an engine. Took 4 s.

```
Reading this as: engine: does Captain Falcon's forward air KO Marth at 90%.
(Starting the engine; the first scene takes a little longer.)

Captain Falcon's forward air on Marth, who stands in the middle of Final Destination. Run in the sim (melee-sim-light).
The strongest hit (18%) lands from 2 units away (short hop, pressed at once, launching at about 30 degrees); weaker hits of this move do 6%.
At 90% it KOs Marth without DI, but Marth lives with survival DI.
  No DI: KOs from 80% (off the side).
  Survival DI (stick up and toward the attacker): KOs from 100% (off the side).
  (Percent is Marth's before the hit. A KO means the hit carries Marth into a blast zone, even while drifting back toward the stage. Jumps and up-B are not played out, so a hit that only sends Marth off stage does not count. Near a ledge or on a smaller stage, the same hit KOs earlier.)
(4 s)
```

Try next: Raise or lower the percent to find the line.
