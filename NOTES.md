# Notes: Your Own Validated Findings

This file starts empty. It is where you keep results you measured and checked, so that the `lookup` tool (and the
app's Notes menu) finds them next time instead of measuring again. `lookup` also searches `docs/FINDINGS.md`, which
holds the findings that come with the repo.

Format: one level-two heading (`## `) per finding that states the result, then a paragraph with what was measured,
how (the tool call, the characters, the stage, the codes) and the numbers. One finding per paragraph, because `lookup`
returns the best-matching paragraph. Say what was not tested. A section titled `## Index` is skipped.
