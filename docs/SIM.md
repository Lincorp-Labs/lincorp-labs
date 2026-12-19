# The Sim

melee-sim-light runs the game's own code with no emulator and no picture. A run takes milliseconds, not seconds.
Once built and checked, it is the default engine.

## Building And Checking It

```bash
python -m ssbm.doctor setup --sim     # Windows build: about 5 minutes, 550 MB
python -m ssbm.sim check --native     # runs the same cases on Dolphin and the sim, compares every frame
python -m ssbm.sim build              # or: the WSL build (Ubuntu 24.04)
python -m ssbm.sim check
```

Trust the sim only after `check` says all cases match. Run it again after any change to the workers, the hooks in
`scripts/simlight/hook` or the layout maps.

`SSBM_ENGINE=sim|dolphin` picks the engine. `SSBM_SIM_NATIVE=1` picks the Windows build over WSL. For one tool call,
pass `backend: "dolphin"`.

## What It Covers

Movement, attacks, hits, knockback, DI and SDI, hitlag, hitstun, shields, UCF, techs, ledges, platforms, throws,
items, projectiles, stale moves and the six legal stages. `check` compares every value on every frame, exactly.

## What It Does Not Do

- No picture. Clips and GIFs need Dolphin.
- No human player and no replay re-simulation.
- Pokemon Stadium does not transform.
- `SSBM_CODES=none` (vanilla) works on Dolphin only.
- Savestates do not move between the two engines.

## Known Differences

- **Randomness.** The two engines draw different random numbers. Tumble animations, idle animations and Peach's
  item pulls can differ. Do not trust a result that rests on one random draw. `python -m ssbm.sim check --sync-rng`
  makes them match.
- **Hurt boxes.** Positions can be off by a unit or so. For a close hit or miss, rerun with `backend: "dolphin"`.

## Native Against WSL

`python scripts/studies/sim_native/equal.py` compares the two sim builds frame by frame. Run it after changing the
Windows build's flags.
