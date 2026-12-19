# Engine Clips (Experimental)

`ssbm.clips` turns an engine run into a GIF or MP4. It needs `setup --dolphin` and `pip install -e .[clips]`. MP4
also needs ffmpeg on the PATH (or `ffmpeg_path` in local.toml, or `SSBM_FFMPEG`).

```bash
python -m ssbm.clips list                                   # the specs in clips/
python -m ssbm.clips render example_fox_waveshine_usmash    # check it, record it, make the GIF
python -m ssbm.clips gif NAME                               # remake the GIF from the last recording
```

To make a clip, copy `clips/example_fox_waveshine_usmash.py`. If its `check(rows)` fails, `render` stops (`--force`
renders anyway). Output goes to `data/clips/<name>/`. `--no-overlay` skips the controller display.
