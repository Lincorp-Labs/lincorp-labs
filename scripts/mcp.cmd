@echo off
rem The melee MCP server for Claude Code (.mcp.json runs this). melee.exe in the repository root, when it is there,
rem stands in for Python (no install needed); otherwise the Python on PATH runs it.
setlocal
set "ROOT=%~dp0.."
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
if exist "%ROOT%\melee.exe" (
  "%ROOT%\melee.exe" -m ssbm.mcp.server
) else (
  set "PYTHONPATH=%ROOT%"
  python -m ssbm.mcp.server
)
