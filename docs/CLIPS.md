# Engine Clips (Experimental)

`ssbm.clips` renders an engine run as a GIF or MP4 on Dolphin. It needs `setup --dolphin`, Pillow
(`pip install -e .[clips]`) and, for MP4, ffmpeg on the PATH (or `ffmpeg_path` in local.toml, or `SSBM_FFMPEG`,
naming it; without one an MP4 render stops with an error that says so).

```bash
python -m ssbm.clips list                                   # the specs in clips/
python -m ssbm.clips render example_fox_waveshine_usmash    # check the outcome, capture, make the GIF
python -m ssbm.clips gif NAME                               # re-make the GIF from the last capture
```

A clip is a spec file `clips/<name>.py` with a `SPEC` dict (stage, players, per-port step programs, frames, the GIF
range, width and timing) and an optional `check(rows)` that says whether the run did what the clip claims. `render`
runs the check in the exact render setup first and stops if it fails (`--force` renders anyway). Output goes to
`data/clips/<name>/`. Copy `clips/example_fox_waveshine_usmash.py` to start one of your own; the step syntax is the
one `ssbm.engine.quick` documents.

The optional controller display drives an installed m-overlay and restores its files after every run
(`ssbm/clips/overlay.py`); pass `--no-overlay` to leave it alone.
