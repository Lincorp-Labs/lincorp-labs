"""Drive the real game: attach to a running Dolphin, read and (later) write game state.

  dolphin   Windows process attach + emulated MEM1 discovery (ReadProcessMemory)
  layout    decomp-derived addresses and struct offsets (Fighter, StaticPlayer, symbols)
  state     read players/fighters into plain dicts
  bridge    what the studio calls: status(), apply(scenario)
"""
