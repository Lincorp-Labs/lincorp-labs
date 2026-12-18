"""Engine-faithful mechanics formulas (knockback, hitstun, DI, trajectories).

Every function mirrors a named decomp function and reads its constants from the user's
own PlCo.dat (data/gt/common.json). Use these for fast estimates and search pruning;
the engine harness is the authority for anything that depends on collision or ECBs.
"""
