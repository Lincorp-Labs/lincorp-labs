# The Sim

melee-sim-light runs the game's own code with no emulator and no picture. A run takes milliseconds, not seconds.
Once built and checked, it is the default engine.

## Building And Checking It

[Setup](SETUP.md) builds the Windows sim with `--sim`. Then check it:

```bash
python -m ssbm.sim check --native     # runs the same cases on Dolphin and the sim, compares every frame
python -m ssbm.sim build              # or: the WSL build (Ubuntu 24.04)
python -m ssbm.sim check
```

Trust the sim only after `check` says all cases match. Run it again after any change to the workers, the hooks in
`scripts/simlight/hook` or the layout maps. The native build needs a CPU with FMA. If it fails, Dolphin still works.
To force Dolphin for one tool call, pass `backend: "dolphin"`.

## What It Covers

Movement, attacks, hits, knockback, DI and SDI, hitlag, hitstun, shields, UCF, techs, ledges, platforms, throws,
items, projectiles, stale moves and the six legal stages. `check` compares every value on every frame, exactly.

## What It Does Not Do

- No picture. Clips need Dolphin.
- No human player and no replay re-simulation.
- Pokemon Stadium does not transform.
- `SSBM_CODES=none` (vanilla) works on Dolphin only.
- Savestates do not move between the two engines.

## Known Differences

- **Randomness.** The engines draw different random numbers, so tumbles and Peach's item pulls can differ. Try
  several seeds before trusting a result that rests on one draw. `check --sync-rng` makes them match.
- **Hurt boxes.** The sim skips moving bones like Fox's tail, so hurt boxes can be several units off. For a close
  hit or miss, rerun with `backend: "dolphin"`.

After changing the Windows build's flags, `python scripts/studies/sim_native/equal.py` compares it with WSL frame by
frame.
