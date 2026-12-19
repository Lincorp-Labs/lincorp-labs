# Working In Claude Code

Claude Code is optional: the app does everything too.

## What Is Set Up

`.mcp.json` adds the `melee` tools (through `scripts/mcp.cmd`). Claude Code asks once if you trust them. The skill
`.claude/skills/melee-question` tells Claude which tool fits which question. Just ask, for example "is Marth's down
tilt safe on Fox's shield". Each tool needs its part set up: run `python -m ssbm.doctor` first.

## With melee.exe, No Python

1. Install Claude Code in PowerShell: `irm https://claude.ai/install.ps1 | iex` (no admin rights needed).
2. Open melee.exe once. It makes a `melee-files` folder.
3. Start Claude Code there, and say yes when it asks to trust the folder and the `melee` server:

```
cd path\to\melee-files
claude
```

To use another provider's gateway, set `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN` first.

## Good To Know

Without melee.exe, the tools need `python` 3.12 or newer on your PATH. Edit `scripts/mcp.cmd` if yours has another
name.
