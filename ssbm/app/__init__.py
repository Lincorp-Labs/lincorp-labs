"""Lincorp Labs, this repo's terminal app: numbered menus and a plain-English "Ask" prompt on top of the melee tools (ssbm.mcp.tools).

    python -m ssbm.app                 # the clickable app in your browser (ssbm.app.gui)
    python -m ssbm.app --terminal      # the menu, in the terminal
    python -m ssbm.app ask "how fast is marth's fair"
    python -m ssbm.app route "..."     # only show which prewritten call a question maps to
    python -m ssbm.app eval [--set test|dev|puff-test|puff-dev] [--show]

How a question becomes an answer (nothing leaves the PC):
  1. ssbm.app.lexicon finds the characters, moves, numbers and state topics in the question, in player language
     ("shiek", "knee", "upsmash", "cc grab", "OOS").
  2. ssbm.app.nlu finds the closest prewritten questions in the seed library (seeds.json). Each seed names an intent
     (ssbm.app.intents): a prepared tool call with slots. The nearest seeds vote for the intent and the best one's
     slots are refilled from the question's own entities by rule; "I", "my" and a move nobody owns are the user's
     own character (main in local.toml; the seed library leans toward Jigglypuff questions).
  3. ssbm.app.intents expands the intent into the real tool call (or, for a KO percent, a crouch / shield poke
     check and the matchup sheet, a short prepared search of several engine scenes), ssbm.mcp.tools runs it,
     ssbm.app.say words it.
"""

NAME = "Lincorp Labs"
VERSION = "0.2.1"
