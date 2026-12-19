# Look It Up

Instant answers from your own game files. No engine needed.

Ask these in the app, with `python -m ssbm.app ask "..."` (or `melee.exe ask "..."`), or in Claude Code.
Your own words work too. These are real answers, made by `python examples/capture.py` (version 0.2.3, on the sim).

## "how many frames is marth's fair"

Startup, active frames, damage, and landing lag. Needs: frame data for Marth. Took 1 s.

```
Reading this as: frame data for Marth's forward air.

Marth, forward air (frame 1 is the press)
First active on frame 4.
  active  damage  angle                knockback
  ------  ------  -------------------  ------------------
  4 to 7  10%     361 (Sakurai angle)  base 30, growth 70
  4 to 7  13%     67                   base 42, growth 70
Can act again on frame 30 (if still in the air).
Landing lag: 15 frames; 7 with an L-cancel (the game halves it, rounded down).
Auto-cancels (normal landing) if it lands on aerial frames 27 to 33.
```

Try next: Is it safe on shield? See Punish It. Does it beat another move? See Will It Hit.

## "how fast is fox's shine"

Specials work too. Needs: frame data for Fox. Took 1 s.

```
Reading this as: frame data for Fox's down special.

Fox, down special (frame 1 is the press)
First active on frame 1.
  active  damage  angle  knockback
  ------  ------  -----  ----------------------------
  1       5%      0      base 0, growth 100, fixed 80
Can act again on frame 40 (39 frames in total).
Intangible on frame 1.
```

Try next: how fast is falco's shine, how many frames is sheik's needle

## "what are the frames on falcon's ledge roll"

Ledge options and throws are measured too. Needs: frame data for Captain Falcon. Took 1 s.

```
Reading this as: frame data for Captain Falcon's ledge roll.

Captain Falcon, ledge roll (frame 1 is the press)
  option     what it is                intangible frames
  ---------  ------------------------  -----------------
  roll 0%    ledge roll                1 to 30
  roll 100%  ledge roll (100%+, slow)  1 to 54
```

Try next: what are the frames on marth's ledge attack

## "how heavy is jigglypuff"

Weight, jumpsquat, fall speed, jumps, and the move list. Needs: frame data for Jigglypuff. Took 1 s.

```
Reading this as: Jigglypuff's moves and attributes.

Jigglypuff
  Weight                  60
  Jumpsquat (frames)      5
  Jumps                   6
  Gravity                 0.06
  Top fall speed          1.3
  Fast-fall speed         1.6
  Initial dash speed      1.4
  Top dash speed          1.1
  Full hop launch speed   1.6
  Short hop launch speed  1.05
  Double jump multiplier  0
Moves with frame data: jab, forward tilt, up tilt, down tilt, forward smash, up smash, down smash, grab, dash attack, neutral special, side special, up special, down special, spot dodge, neutral air, forward air, back air, up air, down air, air dodge, neutral special (air), side special (air), up special (air), down special (air), jab 2, jab 3.
Throws: forward throw, back throw, up throw, down throw; also grab and pummel.
Ledge options: attack, climb, jump, roll (below and from 100%).
```

Try next: how heavy is falcon, how fast does fox fall

## "what is the state id for shield stun"

Action state names and numbers. Uses your character if you name none (Marth here). Needs: the disc's ground truth. Took 1 s.

```
Reading this as: Marth's action states about 'GuardSetOff'.

Marth: 1 action state matching 'GuardSetOff'
  id   name         in words
  ---  -----------  -----------
  181  GuardSetOff  shield stun
```

Try next: what are fox's firefox states

## "what do the notes say about crouch cancel"

Searches the project's notes. Needs: nothing. Took 1 s.

```
Reading this as: what the notes say about: crouch cancel.

From the notes (4 sections):

* A Few Worked Examples  (docs/FINDINGS.md, line 57)
  - Jigglypuff's spaced late back air, fast-fallen and L-cancelled, is -3 on shield (d 27 vs Fox and Falco, 25 vs Marth and Sheik), and no common out-of-shield option covers both her shield and jump. Against Fox at d 0 to 8, his shield grab punishes. (engine, `shield` and `exchange`) - Fox crouch cancelling a fresh Jigglypuff back air stays grounded through 68%, launched from 72%. (engine, `exchange`) - Falco's short-hop laser misses a crouching Jigglypuff. Standing, he is +8 t ...

* Mechanics That Hold For The Whole Cast  (docs/FINDINGS.md, line 14)
  - Crouch cancel scales knockback by 2/3 and adds ASDI down. You stay grounded while raw knockback is under 120. (decomp `ftCo_Damage.c`, engine) - Shield drop through a platform needs the stick between y -0.66 and -0.70. At -0.70 or lower it spot dodges. (decomp `ftCo_Pass.c`, engine) - After powershielding a hit (not a projectile), release shield, then press a special one frame later: it comes out on the release's first frame. Pressing both together gives nothing; after a no ...

* How To Read A Number  (docs/FINDINGS.md, line 5)
  - Frame data counts the input frame as 1. Engine scenes start at frame 0. - `d` is the distance between the fighters' centres, in game units. - Defaults: UCF on, Final Destination, aerials on shield short-hopped, fast-fallen and L-cancelled. - A KO means the hit carries the victim into a blast zone. - Replay numbers show what players did, not the best play. - Shield advantage: the defender's first jump minus the attacker's first free frame. Positive favours the attacker.

* What Is Possible Is Not What Players Do  (docs/FINDINGS.md, line 34)
  - Jigglypuff's best plain ledgedash leaves 9 or 10 frames of intangibility. In about 3,600 master-rank tries, 91% left none and the best was 5, mostly from slow jump-to-air-dodge timing (median 13 to 14 frames, engine 8). (engine, replays) - A common tip says Sheik's short-hop down air knocks down a crouching Jigglypuff at about 40%. It is 61%. (engine on Dolphin)
```

Try next: what do the notes say about shield drops
