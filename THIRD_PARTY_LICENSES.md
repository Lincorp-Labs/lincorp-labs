# Third-Party Licenses

The source in this repository is MIT licensed (see `LICENSE`). Running it from source uses your own Python
installation and the packages below; a `melee.exe` built with `scripts/app/build.py` bundles the first three. Tools
that setup downloads onto your PC (Dolphin, the decomp, melee-sim-light, Zig, 7zr) are not bundled and are listed in
`NOTICE` with their sources.

## Python

The Python interpreter and standard library, bundled into `melee.exe`.
Python Software Foundation License Version 2. Copyright (c) 2001 Python Software Foundation; All Rights Reserved.
Full text: https://docs.python.org/3/license.html

## NumPy

Bundled into `melee.exe` (pinned in `scripts/app/build.py`), and a dependency when running from source.
BSD 3-Clause License. Copyright (c) 2005, NumPy Developers. All rights reserved.
NumPy's wheels bundle further libraries under their own licenses (OpenBLAS: BSD 3-Clause; LAPACK: BSD 3-Clause;
the GCC runtime libraries: GPL-3.0 with the GCC Runtime Library Exception). The list ships inside each wheel as
`numpy-*.dist-info/LICENSE.txt`. Full text: https://github.com/numpy/numpy/blob/main/LICENSE.txt

## PyInstaller Bootloader

`melee.exe` is produced by PyInstaller and starts through its bootloader.
PyInstaller is GPL-2.0-or-later with a special exception: the bootloader may be distributed as part of a built
program under any license, so the executable is not covered by the GPL.
Full text: https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt

## Pillow (optional)

Used only by the experimental clips package (`ssbm/clips`), installed with `pip install -e .[clips]`; never
bundled into `melee.exe`.
MIT-CMU License (HPND). Full text: https://github.com/python-pillow/Pillow/blob/main/LICENSE

## ssbm_gym

The layout of the Match Setup Gecko code (`ssbm/engine/gecko.py`) follows `gen_code.py` from ssbm_gym.
MIT License. Copyright (c) its authors. Source: https://github.com/Gurvan/ssbm_gym
