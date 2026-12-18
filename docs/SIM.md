# The Sim

melee-sim-light is a C build of the game's own logic from the decomp. It runs a match with no emulator and no
picture, so one engine run takes milliseconds instead of seconds. This project uses it as an engine backend next to
Felk's scripting Dolphin: the same harness, step programs and tools run on either, and the sim is the default once it
is built and its check passes.

## Building And Checking It

```bash
python -m ssbm.doctor setup --sim     # Windows itself: a portable compiler and the sim's source, about 5 minutes, 550 MB
python -m ssbm.sim check --native     # the same cases on Dolphin and on the sim, every frame compared
python -m ssbm.sim build              # the alternative: the WSL build (Ubuntu 24.04), the longer-proven route
python -m ssbm.sim check
```

`SSBM_ENGINE=sim|dolphin` picks the engine for any command, `SSBM_SIM_NATIVE=1` the Windows build over the WSL one,
and `backend: "dolphin"` does the same for one tool call. Trust the sim only after `check` says all cases match, and
run it again after any change to the workers, the hooks in `scripts/simlight/hook` (comment-only edits included) or
the layout maps. The sim's revision is pinned in two places: `REV` in `scripts/simlight/build.sh` and
`MSL_REV` / `MSL_TREE` in `ssbm/sim/native.py`.

## What It Covers

Everything a search reads: movement, attacks, hits, knockback, DI and SDI, hitlag and hitstun, shields and UCF
shield drops, techs, ledges, platforms, throws, items and projectiles (Peach's turnips, Sheik's needles, lasers), the
stale-move queue, and the six legal stages. `check` compares every traced value of every frame (motion, animation
frame, positions, velocities, percent, hitlag, flags, stocks, hitboxes), floats bit for bit.

## What It Does Not Do

- No picture: clips, GIFs and frame dumps need Dolphin.
- No human on a controller, and no replay re-simulation (`ssbm.replay.resim` runs on Dolphin).
- The six legal stages only, and Pokemon Stadium frozen: its transformations run on Dolphin only.
- Gameplay codes: the sim has UCF built in; `SSBM_CODES=none` (vanilla) is Dolphin only.
- Savestates of one engine cannot be loaded by the other.
- The fighter's held and pressed button words carry only the real buttons. Dolphin also sets stick direction bits,
  so mask with the button you mean.

## Known Differences

- **Randomness.** The game has one random stream, shared by gameplay and the stage background. Dolphin draws numbers
  for the background every frame; the sim simulates no background, so from the start the two streams part. Gameplay
  that draws a number can then differ: the tumble animation after a strong launch, the spinning tumble at high
  percent, a Wait idle animation, a Peach item pull. Neither stream is the real one (in a match the state is
  unknowable), so a result that rests on one draw is one sample on either engine: sweep seeds or force the draw.
  `python -m ssbm.sim check --sync-rng` gives the sim Dolphin's seed every frame, and then those cases match.
- **Hurt capsules.** The sim computes hurt capsule positions from the bones on demand and leaves out dynamic bones,
  so Fox's tail capsule can sit a unit or so off, a capsule on the first frame of a new damage state can differ by
  several units for that one frame, and a different idle animation moves them more. `check` reports capsule
  positions but does not fail on them. For a close hit-or-whiff call, run it again with `backend: "dolphin"`.
- **Signed zero.** A velocity Dolphin holds as -0.0 the sim can hold as +0.0. Equal in arithmetic.

## Native Against WSL

`python scripts/studies/sim_native/equal.py` runs a long match of seeded random inputs on both sim builds and
compares every frame, including the whole fighter struct. Run it after changing the native build's flags.
