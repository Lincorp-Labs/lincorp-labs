"""ssbm — ground truth, engine control, and knowledge distillation for Super Smash Bros. Melee (NTSC 1.02).

Subpackages:
  iso      read files out of the user's own disc image (.iso/.gcm/.ciso), read-only
  hsd      HSD archive (.dat) container parsing
  gt       ground-truth extraction: characters, moves, hitboxes, stages
  engine   drive the real game in Dolphin (state read/write, freeze, branch)
  studio   drag-and-drop scenario editor (local web app)
  corpus   community-source acquisition with provenance
  kb       distillation: entities, claims, reconciliation, retrieval
"""
