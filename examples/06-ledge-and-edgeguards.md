# Ledge And Edgeguards

The ledge game from the engine: the best ledgedash on each stage, and which recoveries an edgeguard reaches.

Ask any of these in the app's Ask box (`python -m ssbm.app`), from a shell with `python -m ssbm.app ask "..."`
(`melee.exe ask "..."` without Python), or in Claude Code opened in this folder. Your own words work too: the first
line of every answer says how the question was read. The answers below are real output, captured with
`python examples/capture.py` (Lincorp Labs 0.2.1, on the sim); your PC gives the same numbers from the same setup.

## "how much galint does sheik's ledgedash get"

Galint is the intangibility left after a ledgedash: the engine's best on each legal stage.

Needs: an engine. Took 52 s here.

```
Reading this as: Sheik's best ledgedash on each stage.

Sheik's best plain ledgedash (drop from the ledge, double jump, air dodge onto the stage), searched in the sim (melee-sim-light). GALINT = intangible frames left on the first frame Sheik can act.
  stage               GALINT  how
  ------------------  ------  --------------------------------------------------------------------------------------
  Battlefield         11      jump 1 frame after the drop, air dodge 7 frames after the jump, 60 degrees below level
  Final Destination   11      jump 1 frame after the drop, air dodge 7 frames after the jump, 60 degrees below level
  Yoshi's Story       12      jump 1 frame after the drop, air dodge 6 frames after the jump, 10 degrees above level
  Dream Land          11      jump 1 frame after the drop, air dodge 7 frames after the jump, 60 degrees below level
  Fountain of Dreams  11      jump 1 frame after the drop, air dodge 7 frames after the jump, 60 degrees below level
  Pokemon Stadium     11      jump 1 frame after the drop, air dodge 7 frames after the jump, 60 degrees below level
(52 s)
```

Try next: how much galint does marth's ledgedash get

## "can marth ledgehop fair fox's firefox on battlefield"

Every Firefox angle in the library against the edgeguard: which ones it reaches, when to press, the KO percents.

Needs: the edgeguard library (Setup, Analysis packs). Took 3 s here.

```
Reading this as: engine: Marth's forward air from the ledge against Fox's recoveries on Battlefield.

Marth's hop fair against Fox's Firefox families on Battlefield, run in the sim (melee-sim-light).
Marth hop fair from the ledge reaches 45-above, horizontal, low, low-wall, slight-above; it kills at 100% on low-wall (1 of 2). Widest timing (horizontal): press -3 to 3 frames after the Firefox launch.
  recovery family  reached  kills (no DI saves it)  press window
  ---------------  -------  ----------------------  ---------------------------------------
  45-above         2 of 4   70% 0, 100% 0           9 to 15 frames from the Firefox launch
  horizontal       3 of 4   70% 0, 100% 0           -3 to 3 frames from the Firefox launch
  low              1 of 4   70% 0, 100% 0           39 to 45 frames from the Firefox launch
  low-wall         2 of 4   70% 1, 100% 1           -1 to -1 frames from the Firefox launch
  slight-above     3 of 4   70% 0, 100% 0           -7 to 3 frames from the Firefox launch
Example: 12 out, -50 high, Firefox aimed 70 deg, pressed -1 frames after the Firefox launch, at 70%: every DI dies.
```

Try next: Try another stage, or a move from the stage instead of the ledge.
