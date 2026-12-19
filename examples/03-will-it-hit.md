# Will It Hit?

The real game engine places two characters and presses the buttons. You see what happened.

Ask these in the app, with `python -m ssbm.app ask "..."` (or `melee.exe ask "..."`), or in Claude Code.
Your own words work too. These are real answers, made by `python examples/capture.py` (version 0.2.2, on the sim).

## "can marth crouch under falcon's grab"

Tries every distance, standing and crouching. Needs: an engine (the sim or Dolphin). Took 3 s.

```
Reading this as: engine: can Marth crouch under Captain Falcon's grab.
(Starting the engine; the first scene takes a little longer.)

Captain Falcon's grab against Marth, tried from 4 to 60 units apart in the sim (melee-sim-light), with Marth standing and with Marth crouching.
No: it grabs a crouching Marth wherever it grabs a standing one.
  Standing: it grabs from 4 to 14 units.
  Crouching: it grabs from 4 to 16 units.
```

Try next: can fox crouch under marth's grab

## "does marth's dtilt shield poke fox"

Checks if the move gets past a full shield. Needs: an engine. Took 3 s.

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

The distances where the move hits. Needs: an engine. Took 3 s.

```
Reading this as: engine: how far Fox's back air reaches on Marth.
(Starting the engine; the first scene takes a little longer.)

Fox's back air against a standing Marth at 0%, tried every 2 units from 4 to 80 apart, in the sim (melee-sim-light).
It connects from 4 to 14 units (so its reach on Marth is about 14 units, measured between the two fighters' positions). It lands on frame 8.
```

Try next: how far does sheik's ftilt reach on fox

## "does falco's nair beat marth's fair"

Both press on the same frame. Who wins? Needs: an engine. Took 3 s.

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

One exact spacing. Needs: an engine. Took 3 s.

```
Reading this as: engine: does Sheik's forward tilt hit Fox (standing, 15 units, 0%).
(Starting the engine; the first scene takes a little longer.)

Sheik's forward tilt against Fox standing 15 units away at 0%, run in the sim (melee-sim-light). Frame 0 is the start; the move is pressed on the first frame.
Yes: it hits on frame 5. Fox takes 7% in all and ends 21.6 units from Sheik's starting spot.
  Sheik: standing, forward tilt from frame 1, standing from frame 34
  Fox: standing, hit, flinching from frame 5, landing from frame 24, standing from frame 54
```

Try next: Try 20 units, or the same move against another character.
