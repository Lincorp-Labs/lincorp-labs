# Punish It

What you can do after blocking or absorbing a move: crouch cancel, out of shield, a platform shield drop, and frame advantage on shield.

Ask any of these in the app's Ask box (`python -m ssbm.app`), from a shell with `python -m ssbm.app ask "..."`
(`melee.exe ask "..."` without Python), or in Claude Code opened in this folder. Your own words work too: the first
line of every answer says how the question was read. The answers below are real output, captured with
`python examples/capture.py` (Lincorp Labs 0.2.1, on the sim); your PC gives the same numbers from the same setup.

## "can peach crouch cancel fox's dash attack and down smash at 30%"

The crouch cancel, then the punish as early as it comes out: does it land before Fox can act or escape.

Needs: an engine. Took 3 s here.

```
Reading this as: engine: Peach crouch cancels Fox's dash attack at 30% and answers with down smash.
(Starting the engine; the first scene takes a little longer.)

Peach crouches at 30%, 12 units from Fox, and takes the dash attack while holding down (crouch cancel). Then Peach answers with down smash as early as it works, and Fox tries to shield on the first frame that is possible. Run in the sim (melee-sim-light); frame 0 is the start.
Yes: the dash attack hits on frame 8, Peach presses down smash 6 frames later, and it lands on frame 19, before Fox can shield.
  Fox: standing, dash from frame 1, dash attack from frame 5, hit, flinching from frame 19, landing from frame 61, shield coming up from frame 65, shield dropping from frame 73, standing from frame 88
  Peach: crouching, hit, flinching from frame 8, landing from frame 11, down smash from frame 15, standing from frame 70
```

Try next: Change the percent: crouch cancel stops working once the knockback is too high.

## "can jigglypuff rest fox's up smash out of shield"

The move hits a shield; the defender punishes out of shield as soon as the game allows.

Needs: an engine. Took 4 s here.

```
Reading this as: engine: Jigglypuff shields Fox's up smash and answers with down special out of shield.
(Starting the engine; the first scene takes a little longer.)

Jigglypuff holds shield 12 units from Fox, who uses up smash on it. Then Jigglypuff answers with down special as early as it works, and Fox tries to shield on the first frame that is possible. Run in the sim (melee-sim-light); frame 0 is the start.
Yes: the up smash hits the shield on frame 7, Jigglypuff jumps at Fox on the first frame out of shieldstun and presses down special after drifting toward them for 14 frames, and it lands on frame 47, before Fox can shield.
  Fox: standing, up smash from frame 1, launched from frame 47
  Jigglypuff: shielding, shield stun from frame 7, shielding from frame 26, jumpsquat from frame 27, jump from frame 32, down special (air) from frame 47, down special from frame 76
```

Try next: can marth grab fox's dtilt out of shield

## "can jigglypuff shield drop rest after fox's uair on battlefield top platform"

Shield on a platform, drop through it, punish.

Needs: an engine. Took 7 s here.

```
Reading this as: Jigglypuff shields Fox's up air on a platform (BF, top), shield drops and uses down special.

Jigglypuff shields Fox's up air on the top platform of Battlefield, shield drops and uses down special.
By spacing (the sim (melee-sim-light); d = units between them when the attacker starts):
  d 0: poke, adv 12; nothing punishes
  d 2..4: shielded, adv -3; nothing punishes
  d 6..12: poke, adv 12..13; nothing punishes
  d 14..18: whiff
  d 20..28: attacker off the platform
The attacker's best spacing: d 8, nothing punishes there.
Where it changes: d 0 -> 2: poke -> shielded (adv 12 -> -3); d 4 -> 6: shielded -> poke (adv -3 -> 12..13); d 12 -> 14: poke -> whiff
(6 s)
```

Try next: can sheik shield drop bair after fox's uair on battlefield side platform

## "is marth's fair safe on fox's shield"

Frame advantage on shield and Fox's fastest punishes out of shield, from the measured tables.

Needs: the on-shield tables for Marth (Setup, Analysis packs; about 20 minutes on the sim). Took 1 s here.

```
Reading this as: Marth's forward air on Fox's shield.

Marth on Fox's shield (aerials short-hopped, fast-fallen, L-cancelled). Advantage: negative means the defender is free first.
  move  best case  range over timings  farthest spacing
  ----  ---------  ------------------  ----------------
  fair  -2         -21 to -2           28
Out-of-shield punishes (those that hit whatever the attacker does next):
  attack                   advantage  always punished by  only if the attacker shields
  -----------------------  ---------  ------------------  -----------------------------------------
  fair @ 28, aerial on 20  -2         none guaranteed     wavedash in, grab, drop shield, dash grab
```

Try next: is fox's dair safe on marth's shield
