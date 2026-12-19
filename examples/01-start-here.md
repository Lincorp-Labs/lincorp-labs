# Start Here

Ask these first. The first one also tells you what to fix.

Ask these in the app, with `python -m ssbm.app ask "..."` (or `melee.exe ask "..."`), or in Claude Code.
Your own words work too. These are real answers, made by `python examples/capture.py` (version 0.2.3, on the sim).

## "is everything installed"

Shows what works and how to fix what does not. Needs: nothing. Took 1 s.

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

Lists every kind of question, with an example. Needs: nothing. Took 1 s.

```
Try typing these (your own words work too):
  how many frames is rest                  (frame data)
  how heavy is falcon                      (weight, fall speed, moves)
  what percent does rest kill fox          (kill percent, with and without DI)
  when does marth's fsmash kill me
  can i crouch under falcon's grab         (runs in the engine)
  does marth's dtilt shield poke me
  how far does my bair reach on marth
  does my bair beat marth's fair           (both press at once)
  can i cc fox's dash attack and rest at 20%     (crouch cancel, then punish)
  can i rest fox's up smash out of shield
  is my bair safe on fox's shield          (needs the shield pack: Setup)
  can i shield drop rest after fox's uair on bf top plat
  can i ledgehop bair fox's firefox on battlefield   (edgeguards)
  how much galint does my ledgedash get
  how often do real puffs ledgedash well   (from replays)
  what do puffs do out of shield vs fox    (from replays)
  what is the state id for shield stun
  what do the notes say about crouch cancel
  is everything installed
"I" and "my" mean your character (set in Setup).
The first line of each answer shows how your question was read. If it is wrong, say it another way.
```

Try next: Pick a line, change the characters and the move, and ask it.
