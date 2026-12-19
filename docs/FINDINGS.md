# Findings: Engine Facts And Caveats

Checked Melee facts. Tags: "decomp" is the game's code, "engine" a game run (sim unless it says Dolphin), "replays"
real games.

## How To Read A Number

- Frame data counts the input frame as 1. Engine scenes start at frame 0.
- `d` is the distance between the fighters' centres, in game units.
- Defaults: UCF on, Final Destination, aerials on shield short-hopped, fast-fallen and L-cancelled.
- A KO means the hit carries the victim into a blast zone.
- Replay numbers show what players did, not the best play.
- Shield advantage: the defender's first jump minus the attacker's first free frame. Positive favours the attacker.

## Mechanics That Hold For The Whole Cast

- Crouch cancel scales knockback by 2/3 and adds ASDI down. You stay grounded while raw knockback is under 120.
  (decomp `ftCo_Damage.c`, engine)
- Shield drop through a platform needs the stick between y -0.66 and -0.70. At -0.70 or lower it spot dodges.
  (decomp `ftCo_Pass.c`, engine)
- After powershielding a hit (not a projectile), release shield, then press a special one frame later: it comes out
  on the release's first frame. Pressing both together gives nothing; after a normal
  shield, down and B spot dodges. (decomp, engine on Dolphin)
- Jump or up special after letting go of shield is a shield release.
  Shield, B and up together is a jump, with up special a frame later. Stick snapped down spot dodges; eased down,
  it shield drops. (engine)
- Yoshi cannot jump out of shield. (engine)
- Multi-hit moves can catch a shield jumping between hits (Jigglypuff's down air hits every 3 frames). (engine on
  Dolphin)
- Ledge grab gives 30 frames of intangibility. What is left on stage (GALINT) depends on stage and grab. (decomp,
  engine)
- Side special with the stick snapped is the smash version; script the tilt one with `tilt_special`
  (`ssbm.engine.quick`). (engine)
- One run has one DI. "Inescapable" needs all nine directions; kill percents need survival DI. (engine)

## What Is Possible Is Not What Players Do

- Jigglypuff's best plain ledgedash leaves 9 or 10 frames of intangibility. In about 3,600 master-rank tries, 91%
  left none and the best was 5, mostly from slow jump-to-air-dodge timing (median 13 to 14 frames, engine 8).
  (engine, replays)
- A common tip says Sheik's short-hop down air knocks down a crouching Jigglypuff at about 40%. It is 61%. (engine on
  Dolphin)

## Engine Caveats

- Whether a fighter can act is found by trying an action, never from a status bit. (`ssbm/gt/live_extra.py`)
- Trust measured frame data over scripts: many states run twice on frame one. (`ssbm/gt/entry.py`)
- The stick is clamped to radius 80 and divided by 80. Use `ssbm.engine.pad.stick(x, y)`. (`ssbm/engine/pad.py`)
- A result resting on one random draw is one sample: try several seeds. ([SIM.md](SIM.md))
- The sim has no picture, human controller or replay re-simulation, only six stages, and Pokemon Stadium frozen.
  Dolphin cannot load its savestates. ([SIM.md](SIM.md))
- The sim skips dynamic bones (Fox's tail), so hurt capsules can be several units off. Confirm close hits with
  `backend: "dolphin"`.
- `python -m ssbm.sim check` must pass after any change to workers, hooks or layouts.
- Reading memory the sim does not map raises an error, never a wrong number. (`ssbm/sim/memory.py`)

## Replay Caveats

- Rollback replays repeat frames; the last copy counts. (`ssbm/replay/slp.py`)
- Old replays record fewer fields.
- Detectors like "shield drop" are guesses. Watch examples before trusting a small count.
- Exact re-simulation (`ssbm.replay.resim`) runs on Dolphin only.

## A Few Worked Examples

- Jigglypuff's spaced late back air, fast-fallen and L-cancelled, is -3 on shield (d 27 vs Fox and Falco, 25 vs
  Marth and Sheik), and no common out-of-shield option covers both her shield and jump. Against Fox at d 0 to 8, his
  shield grab punishes. (engine, `shield` and `exchange`)
- Fox crouch cancelling a fresh Jigglypuff back air stays grounded through 68%, launched from 72%. (engine,
  `exchange`)
- Falco's short-hop laser misses a crouching Jigglypuff. Standing, he is +8 to +10; on shield, +3 or +4. (engine,
  `exchange`)
- In about 3,900 master-rank games, 76% of 4,559 Rests hit and 67% of those killed; against Fox at 40 to 50%, 91%.
  (replays, `replay_query`)
- No Jigglypuff throw leads to a grounded Rest: 0 of 864 runs (four characters, six percents, nine DI). Untested: jump
  Rest, missed tech. (engine, `engine_scene`)

## Adding Your Own

Add a `## ` heading to `NOTES.md` with one paragraph: what, how, the numbers, what was not tested.
