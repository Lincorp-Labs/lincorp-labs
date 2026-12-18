"""The clickable app: Lincorp Labs in your browser, served from this PC to this PC only.

    python -m ssbm.app                 # opens the GUI (melee.exe does the same)
    python -m ssbm.app gui [--no-browser] [--port N]
    python -m ssbm.app --terminal      # the numbered menus instead (or SSBM_APP_UI=terminal)

It is a second way to show the same App (ssbm.app.ui), never a second app: every answer, question and setup step is
the terminal app's own code, run as a job whose console (ssbm.app.console) is the page instead of the terminal.

    server.py       http.server on 127.0.0.1 (a free port), the JSON API, static files, one instance at a time
    jobs.py         Job and JobManager: worker threads, lanes that keep the engines few, cancel
    guiconsole.py   the console of a job: lines, tables and answers as events, questions as prompts
    pick.py         a file / folder dialog in a child process (no window toolkit in the server)
    static/         index.html, app.css, app.js: plain files, no build step, nothing loaded from the internet

Start: the server binds 127.0.0.1 on a free port, makes a random key, writes data/app/gui.lock {pid, port, token} and
opens http://127.0.0.1:PORT/?t=KEY. A second start finds the lock, sees the first one answering and opens the browser
there. Quit: the page's Quit button (POST /api/quit) or Ctrl+C: running jobs are cancelled, their child processes and
engines ended, the lock removed. Closing the console window ends everything too (the children are tied to it).

API (every route needs the header X-Lab-Token and a Host of 127.0.0.1:PORT or localhost:PORT):

    GET  /api/ping  /api/state  /api/vocab  /api/menus  /api/focus
    GET  /api/form?intent=NAME&preset={...}   or   ?method=matchup_sheet | free_scene
    GET  /api/report                          the technical report, as a job: {id}
    GET  /api/files/progress.html             the charts page My Progress made
    POST /api/route {q}                       how a question is understood; runs nothing
    POST /api/jobs {kind: "ask", q, args?} | {kind: "intent", intent, args} | {kind: "action", method, kwargs?}
                   | {kind: "free_scene", p1, p2, distance, pct1, pct2, act1, frame1, act2, frame2}      -> {id}
    GET  /api/jobs   /api/jobs/ID?after=N&wait=S      (JSON; the page falls back to this)
    GET  /api/jobs/ID/stream                  server-sent events, resumable with Last-Event-ID
    POST /api/jobs/ID/reply {id, value}   /api/jobs/ID/cancel
    POST /api/settings {main?, progress_focus?}   /api/pick {kind: iso | zip | folder | replays | slp}   /api/quit

Events of a job: ssbm.app.gui.guiconsole. Check: python scripts/app/gui_smoke.py (headless; --engine adds one scene).
"""
