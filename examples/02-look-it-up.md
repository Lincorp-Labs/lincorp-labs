# Look It Up

Instant answers from data measured on your own disc image: frame data, attributes, action states and the notes. Nothing runs in the engine.

Ask any of these in the app's Ask box (`python -m ssbm.app`), from a shell with `python -m ssbm.app ask "..."`
(`melee.exe ask "..."` without Python), or in Claude Code opened in this folder. Your own words work too: the first
line of every answer says how the question was read. The answers below are real output, captured with
`python examples/capture.py` (Lincorp Labs 0.2.1, on the sim); your PC gives the same numbers from the same setup.

## "how many frames is marth's fair"

Startup, active frames, damage, angles, landing lag with and without an L-cancel, and the auto-cancel window.

Needs: frame data for Marth (measured once, about a minute on the sim). Took 1 s here.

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
Auto-cancels (normal landing) when landing on aerial frames 27 to 33.
```

Try next: Is it safe on shield? See Punish It. Does it beat another move? See Will It Hit.

## "how fast is fox's shine"

Specials work too: "shine" is read as Fox's down special.

Needs: frame data for Fox. Took 1 s here.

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

Ledge options, throws and landing lag are measured as well as attacks.

Needs: frame data for Captain Falcon. Took 1 s here.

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

A character's attributes (weight, jumpsquat, fall speeds, jumps) and move list.

Needs: frame data for Jigglypuff. Took 1 s here.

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

Action state ids and names, for reading replays or writing your own scripts. With no character named it uses yours (Marth here).

Needs: the disc's ground truth. Took 1 s here.

```
Reading this as: Marth's action states about 'GuardSetOff'.

Marth: 1 action state matching 'GuardSetOff'
  id   name         in words
  ---  -----------  -----------
  181  GuardSetOff  shield stun
```

Try next: what are fox's firefox states

## "what do the notes say about crouch cancel"

Searches NOTES.md, the project's record of engine findings, each with how it was measured.

Needs: nothing. Took 1 s here.

```
Reading this as: what the notes say about: crouch cancel.

From the notes (4 sections):

* A Few Worked Examples  (docs/FINDINGS.md, line 101)
  - Jigglypuff's back air, late, fast-fallen and L-cancelled at its farthest spacing, is -3 on shield (d 27 against Fox and Falco, 25 against Marth and Sheik). None of six common defenders has an out-of-shield option that hits whether she then shields or jumps. Close back airs are not safe: against Fox at d 0 to 8 his shield grab punishes. (engine, `shield` and `exchange`) - Fox crouch cancelling a fresh Jigglypuff back air stays grounded through 68% and is launched from 72%. ( ...

* Mechanics That Hold For The Whole Cast  (docs/FINDINGS.md, line 25)
  - **Crouch cancel** scales knockback by 2/3 and adds ASDI down. The fighter stays grounded while the knockback after the 2/3 is under 80, which is while the move's raw knockback is under 120. (decomp `ftCo_Damage.c`, engine) - **Shield drop through a platform** needs the stick between in-game y -0.66 and -0.70, the notch players use. At -0.70 or lower it is a spot dodge. (decomp `ftCo_Pass.c`, engine) - **Acting out of a powershield.** After a powershield of a physical hit, r ...

* How To Read A Number  (docs/FINDINGS.md, line 11)
  - **Frames.** In frame data, frame 1 is the frame whose input started the move. In engine scenes, frame 0 is the first frame after the fighters are placed. - **Spacing.** `d` is the centre-to-centre distance in game units. - **Defaults.** UCF codes on, Final Destination unless a stage is named, aerials on shield short-hopped, fast-fallen and L-cancelled. - **A KO** means the victim is carried into a blast zone by the hit. A victim with no inputs who drifts off the stage and f ...

* What Is Possible Is Not What Players Do  (docs/FINDINGS.md, line 51)
  - The best plain ledgedash for Jigglypuff leaves 9 or 10 frames of intangibility depending on the stage. In about 3,600 attempts by master-rank players in public ranked games, 91% landed with none left and the best seen was 5. The gap was mostly the jump-to-air-dodge timing: a median of 13 to 14 frames against the engine's 8. (engine, replays) - A widely repeated tip put the percent at which Sheik's short-hop down air knocks down a crouching Jigglypuff at around 40%. In the e ...
```

Try next: what do the notes say about shield drops
