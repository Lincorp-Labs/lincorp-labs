# Findings: Engine Facts And Caveats

A short selection of things worth knowing before you measure anything or build on the engine: mechanics that were
checked in the decomp and the running game, traps that have produced wrong numbers, and how to read a result. It is
written for builders. The `lookup` tool (and the app's Notes menu) searches the `## ` sections of this file and of a
`NOTES.md` in the repo root, which starts empty: put your own validated results there.

Every item names how it was established: "decomp" means read from the decompilation's source, "engine" means run in
the game (the sim unless it says Dolphin), "replays" means counted over real games.

## How To Read A Number

- **Frames.** In frame data, frame 1 is the frame whose input started the move. In engine scenes, frame 0 is the
  first frame after the fighters are placed.
- **Spacing.** `d` is the centre-to-centre distance in game units.
- **Defaults.** UCF codes on, Final Destination unless a stage is named, aerials on shield short-hopped,
  fast-fallen and L-cancelled.
- **A KO** means the victim is carried into a blast zone by the hit. A victim with no inputs who drifts off the
  stage and falls is not a KO.
- **Replay numbers** say what those players did and how it went for them. They are not the best play, and a public
  ranked set carries no dates.
- **Advantage on shield** is the defender's first frame able to jump out of shield minus the attacker's first free
  frame. Positive means the attacker acts first.

## Mechanics That Hold For The Whole Cast

- **Crouch cancel** scales knockback by 2/3 and adds ASDI down. The fighter stays grounded while the knockback after
  the 2/3 is under 80, which is while the move's raw knockback is under 120. (decomp `ftCo_Damage.c`, engine)
- **Shield drop through a platform** needs the stick between in-game y -0.66 and -0.70, the notch players use. At
  -0.70 or lower it is a spot dodge. (decomp `ftCo_Pass.c`, engine)
- **Acting out of a powershield.** After a powershield of a physical hit, releasing shield and pressing a special one
  frame later gives the special on the first frame of the shield release. Pressing both on the same frame gives
  nothing, a normal shield gives a spot dodge for down and B, and a powershielded projectile does not open the window.
  The release state's attack checks run only after a powershield of a fighter's hitbox. (decomp, engine on Dolphin)
- **Out of shield inputs.** A jump or up special pressed after letting go of the shield button is a shield release,
  not an out-of-shield option. Shield, B and up on one frame is only a jump: the up special comes a frame later, out
  of jumpsquat. A stick snapped down from shield is a spot dodge; a shield drop needs the stick eased down. (engine)
- **Yoshi cannot jump out of shield.** Tables that assume a jump as the defender's first option do not apply to him.
  (engine)
- **Multi-hit moves on shield keep hitting.** A defender who jumps on his first free frame between hits can be
  caught in jumpsquat by the next one (Jigglypuff's down air hits every 3 frames). Advantage alone does not describe
  these moves. (engine on Dolphin)
- **The ledge.** Grabbing it gives 30 frames of intangibility. GALINT, the intangibility left on the first
  actionable frame back on stage, depends on the stage and on the ECB bottom carried from how the ledge was grabbed,
  so one number per character is not enough. (decomp, engine)
- **Side specials.** A side special with the stick snapped sideways is the smash version of the move. For the tilt
  version, script it with `tilt_special` from `ssbm.engine.quick`. (engine)
- **DI is a held stick.** One run has one DI. A claim that something is true (inescapable) needs all nine
  directions, and for kill percents the survival DI. (engine)

## What Is Possible Is Not What Players Do

The engine finds the best line. Real games show how often people reach it. Two examples:

- The best plain ledgedash for Jigglypuff leaves 9 or 10 frames of intangibility depending on the stage. In about
  3,600 attempts by master-rank players in public ranked games, 91% landed with none left and the best seen was 5.
  The gap was mostly the jump-to-air-dodge timing: a median of 13 to 14 frames against the engine's 8. (engine,
  replays)
- A widely repeated tip put the percent at which Sheik's short-hop down air knocks down a crouching Jigglypuff at
  around 40%. In the engine it is 61%. (engine on Dolphin)

So measure a claim before building on it, and check what players actually do from a state before recommending the
engine's line.

## Engine Caveats

- **Whether a fighter can act is found by trying.** The harness presses an action on each candidate frame and
  compares with a run where nothing is pressed. It never trusts a status bit or a state name. (`ssbm/gt/live_extra.py`)
- **Static timing is evidence, not proof.** Many states run their script twice on their first frame, which moves
  every later event one frame earlier than the script alone suggests. (`ssbm/gt/entry.py`) Some hitboxes exist only
  at runtime. Measured frame data is the authority.
- **Stick values.** The game clamps the raw stick vector to radius 80 and divides by 80, then fighter code applies
  its own deadzones. Ask for exact in-game values with `ssbm.engine.pad.stick(x, y)`. (`ssbm/engine/pad.py`)
- **Input timing on Dolphin.** The game polls the controller on a 1/60 s alarm while the emulator's frame callback
  follows the 59.94 Hz video interrupt, so the two drift and a scripted input can land a frame late. The harness
  delivers scripted inputs inside the logic frame to remove this. (`ssbm/engine/padhook.py`)
- **Randomness.** The two engines agree bit for bit once they draw the same random stream. A result that rests on
  one random draw (which tumble animation, an item pull) is one sample on either engine: sweep seeds or force the
  draw. ([SIM.md](SIM.md))
- **What the sim is not.** No picture, no human controller, no replay re-simulation, the six legal stages only, and
  Pokemon Stadium frozen. Its savestates cannot be loaded by Dolphin or the other way round. Its held and pressed
  button words carry only the real buttons, not the stick direction bits Dolphin also sets, so mask with the button
  you mean. ([SIM.md](SIM.md))
- **Hurt capsules can differ.** The sim computes hurt capsules from the bones but leaves out dynamic bones (Fox's
  tail, for one), so a capsule can sit several units off. `sim check` reports capsule positions without failing on
  them: confirm a close hit-or-whiff result with `backend: "dolphin"`.
- **Trust the sim only after the check.** `python -m ssbm.sim check` must say all cases match after any change to
  the workers, hooks or layouts, comment-only edits to the C files included.
- **Unmapped memory raises.** A read of a GameCube address with no counterpart in the sim fails with the member's
  path. That is deliberate: a wrong number must never come back silently. (`ssbm/sim/memory.py`)

## Replay Caveats

- **Rollback replays repeat frames.** The last write for a frame is the finalized one. (`ssbm/replay/slp.py`)
- **Old replays record fewer fields.** The parser decodes only what a file's version recorded.
- **Detectors are heuristics.** "Shield drop", "ledgedash attempt" and "who was hit first" are read off state
  sequences. Watch a few of the returned example games before leaning on a small count.
- **Exact re-simulation runs on Dolphin.** `ssbm.replay.resim` replays a game the way Slippi's own playback does,
  with the replay's own code list, and checks it frame by frame. The sim does not re-simulate replays.

## A Few Worked Examples

These show the shape of a finding: what was run, on what, and the number.

- Jigglypuff's back air, late, fast-fallen and L-cancelled at its farthest spacing, is -3 on shield (d 27 against
  Fox and Falco, 25 against Marth and Sheik). None of six common defenders has an out-of-shield option that hits
  whether she then shields or jumps. Close back airs are not safe: against Fox at d 0 to 8 his shield grab punishes.
  (engine, `shield` and `exchange`)
- Fox crouch cancelling a fresh Jigglypuff back air stays grounded through 68% and is launched from 72%. (engine,
  `exchange`)
- Falco's short-hop laser passes over a crouching Jigglypuff at every spacing tested. Standing, she is hit and he is
  +8 to +10; on her shield he is +3 or +4. (engine, `exchange`)
- Across about 3,900 public ranked games between master-rank players, 76% of 4,559 Rests hit and 67% of those took
  the stock. Against Fox at 40 to 50% before the Rest, 91% killed. (replays, `replay_query`)
- No Jigglypuff throw leads into a grounded Rest: pressed on her first possible frame after each throw, against four
  characters at six percents with nine DI directions, it hit 0 of 864 runs. Not tested: a jump Rest, or a Rest on a
  missed tech. (engine, `engine_scene`)

## Adding Your Own

A finding goes into `NOTES.md` as a level-two heading that states the result, then a paragraph with what was measured,
how (the tool call, the characters, the stage, the codes) and the numbers. One finding per paragraph, because `lookup`
returns the best-matching paragraph. Say what was not tested.
