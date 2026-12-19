# Will It Hit?

Two characters placed in the real game's engine and the moves pressed, frame by frame. The answer is what the engine did, not a formula.

Ask any of these in the app's Ask box (`python -m ssbm.app`), from a shell with `python -m ssbm.app ask "..."`
(`melee.exe ask "..."` without Python), or in Claude Code opened in this folder. Your own words work too: the first
line of every answer says how the question was read. The answers below are real output, captured with
`python examples/capture.py` (Lincorp Labs 0.2.1, on the sim); your PC gives the same numbers from the same setup.

## "can marth crouch under falcon's grab"

Tries the move at every distance against a standing and a crouching defender.

Needs: an engine (the sim or Dolphin). Took 5 s here.

```
Reading this as: engine: can Marth crouch under Captain Falcon's grab.
(Starting the engine; the first scene takes a little longer.)

Captain Falcon's grab against Marth, tried from 4 to 60 units apart in the sim (melee-sim-light), with Marth standing and with Marth crouching.
No: it grabs a crouching Marth wherever it grabs a standing one.
  Standing: it grabs from 4 to 14 units.
  Crouching: it grabs from 4 to 16 units.
(4 s)
```

Try next: can fox crouch under marth's grab

## "does marth's dtilt shield poke fox"

A held, full shield: does the hitbox reach past it, and from how far.

Needs: an engine. Took 4 s here.

```
Reading this as: engine: does Marth's down tilt poke Fox's shield.
(Starting the engine; the first scene takes a little longer.)

Marth's down tilt against Fox, tried from 4 to 60 units apart in the sim (melee-sim-light), with Fox standing and with Fox holding a full shield.
No: a full shield blocks it at every distance it reaches (4 to 32 units).
  Standing: it hits from 4 to 28 units.
  Shielding: blocked from 4 to 32 units; never hits past the shield.
  (A full, fresh shield. A shield that has been held or hit is smaller and easier to poke.)
```

Try next: does falco's dair shield poke sheik

## "how far does fox's bair reach on marth"

The distances a move connects from, against a real hurtbox.

Needs: an engine. Took 5 s here.

```
Reading this as: engine: how far Fox's back air reaches on Marth.
(Starting the engine; the first scene takes a little longer.)

Fox's back air against a standing Marth at 0%, tried every 2 units from 4 to 80 apart, in the sim (melee-sim-light).
It connects from 4 to 14 units (so its reach on Marth is about 14 units, measured between the two fighters' positions). It lands on frame 8.
(4 s)
```

Try next: how far does sheik's ftilt reach on fox

## "does falco's nair beat marth's fair"

Both press on the same frame at several distances: who gets hit, who trades.

Needs: an engine. Took 3 s here.

```
Reading this as: engine: Falco's neutral air against Marth's forward air on the same frame.
(Starting the engine; the first scene takes a little longer.)

Falco's neutral air and Marth's forward air, both pressed on the same frame, 12 units apart at 0%, in the sim (melee-sim-light).
They trade: both are hit on frame 10.
  Falco: standing, jumpsquat from frame 1, jump from frame 6, neutral air from frame 7, hit, flinching from frame 10, landing from frame 32, standing from frame 62
  Marth: standing, jumpsquat from frame 1, jump from frame 5, forward air from frame 6, hit, flinching from frame 10, standing from frame 39
```

Try next: does fox's uair beat sheik's nair

## "does sheik's ftilt hit fox from 15 units away"

One exact spacing: when it hits and for how much.

Needs: an engine. Took 4 s here.

```
Reading this as: engine: does Sheik's forward tilt hit Fox (standing, 15 units, 0%).
(Starting the engine; the first scene takes a little longer.)

Sheik's forward tilt against Fox standing 15 units away at 0%, run in the sim (melee-sim-light). Frame 0 is the start; the move is pressed on the first frame.
Yes: it hits on frame 5. Fox takes 7% in all and ends 21.6 units from Sheik's starting spot.
  Sheik: standing, forward tilt from frame 1, standing from frame 34
  Fox: standing, hit, flinching from frame 5, landing from frame 24, standing from frame 54
(3 s)
```

Try next: Try 20 units, or the same move against another character.
