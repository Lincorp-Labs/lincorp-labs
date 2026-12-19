# Start Here

Two questions to ask first: what is set up on this PC, and what the app can do. The first one also tells you the next step when something is missing.

Ask any of these in the app's Ask box (`python -m ssbm.app`), from a shell with `python -m ssbm.app ask "..."`
(`melee.exe ask "..."` without Python), or in Claude Code opened in this folder. Your own words work too: the first
line of every answer says how the question was read. The answers below are real output, captured with
`python examples/capture.py` (Lincorp Labs 0.2.1, on the sim); your PC gives the same numbers from the same setup.

## "is everything installed"

The setup check. Every line says what works now and the exact fix for what does not.

Needs: nothing. Took 1 s here.

```
This PC (files in .):
  Game data from your disc image  ready
  Dolphin engine (the real game)  ready
  Sim engine (fast, optional)     ready
  Frame data                      ready
  Replays (optional)              ready
  Frame data for: Captain Falcon, Young Link, Donkey Kong, Dr. Mario, Falco, Roy, Fox, Ganondorf, Mr. Game & Watch, Kirby, Bowser, Luigi, Link, Mario, Marth, Mewtwo, Ness, Pichu, Peach, Pikachu, Ice Climbers, Jigglypuff, Sheik, Samus, Yoshi, Zelda
```

Try next: Anything marked MISS: run the fix it names, or open Setup in the app.

## "what can you do"

The app's own list of question types, with an example of each.

Needs: nothing. Took 1 s here.

```
Things you can type at the Ask prompt (your own words work; these are only examples):
  how many frames is rest                         (frame data of a move; your own character when none is named)
  how heavy is falcon                             (a character's attributes and move list)
  what percent does rest kill fox                 (the engine finds the lowest percent that KOs, with and without DI)
  when does marth's fsmash kill me
  can i crouch under falcon's grab                (runs it in the engine)
  does marth's dtilt shield poke me
  how far does my bair reach on marth
  does my bair beat marth's fair                  (both press on the same frame)
  can i cc fox's dash attack and rest at 20%      (crouch cancel, then a punish)
  can i rest fox's up smash out of shield         (out of shield punish)
  is my bair safe on fox's shield                 (on-shield tables: Setup, Analysis packs)
  can i shield drop rest after fox's uair on bf top plat   (platform shield drop, in the engine)
  can i ledgehop bair fox's firefox on battlefield (edgeguards: which recoveries it reaches, when it kills)
  how much galint does my ledgedash get           (the engine's best ledgedash on each stage)
  how often do real puffs ledgedash well          (real ledgedashes from your replay sets)
  what do puffs do out of shield vs fox           (real games, if you have loaded replays)
  what is the state id for shield stun            (action states)
  what do the notes say about crouch cancel       (the notes file)
  is everything installed                         (setup check)
"I", "my" and a move with no owner mean your own character (Setup changes it).
The line "Reading this as: ..." shows how your question was understood. If it is wrong, rephrase or use the menus.
```

Try next: Pick a line, change the characters and the move, and ask it.
