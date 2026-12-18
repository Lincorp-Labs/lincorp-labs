#!/usr/bin/env bash
# Build melee-sim-light inside WSL (Ubuntu 24.04, gcc-13) from a local clone of external/melee-sim-light, with the
# melee project's additions: scripts/simlight/patches/*.patch (applied with git apply) and scripts/simlight/hook/*.c
# (copied into src/runtime; the engine hooks ssbm.sim uses). Only non-downloading targets: native (gate -O0 profile),
# python-library (gate profile .so), python-release (strict O1 + -march=native .so, what ssbm.sim loads),
# native-release, validator (needs python3-dev headers).
#   wsl.exe -d Ubuntu-24.04 -- bash /mnt/c/<repo>/scripts/simlight/build.sh [targets...]
# (from Git Bash: MSYS_NO_PATHCONV=1 first). python -m ssbm.sim build runs this, then the layout dump.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
SRC=${MSL_SRC:-$REPO/external/melee-sim-light}
WORK=${MSL_WORK:-$HOME/melee-sim-light}
# The upstream commit our patches are made for and `python -m ssbm.sim check` was proven on: a new clone is put on it
# (upstream's head moves on, and patch 0001 no longer applies there). MSL_REV overrides; an existing clone is left alone.
REV=${MSL_REV:-45bae153e56ad39551df114541b9cb5a981655f9}
# no local clone yet: upstream's own repository (nothing of it is copied into this repo; extract.py reads its extractor)
[ -d "$SRC/.git" ] || { git clone -q https://github.com/kyhavlov/melee-sim-light "$SRC" && git -C "$SRC" checkout -q "$REV"; }
PATCHES=$HERE/patches
HOOKS=$HERE/hook
[ -d "$WORK/.git" ] || { git -c advice.detachedHead=false clone -q "$SRC" "$WORK" && git -C "$WORK" checkout -q "$REV"; }
cd "$WORK"
# local patches and hook sources: reapplied from scratch only when they changed
stamp=.msl_patches.sha
want=$(cat "$PATCHES"/*.patch "$HOOKS"/*.c 2>/dev/null | sha256sum | cut -d' ' -f1)
if [ "$(cat $stamp 2>/dev/null)" != "$want" ]; then
  git checkout -q -- src && rm -f src/runtime/msl_hook.c src/runtime/msl_engine_hook.c
  for p in "$PATCHES"/*.patch; do
    [ -e "$p" ] || continue
    git apply "$p" || { echo "patch $(basename "$p") does not apply to $(git rev-parse --short HEAD) (made for ${REV:0:7})" >&2; exit 1; }
    echo "applied $(basename "$p")"
  done
  for c in "$HOOKS"/*.c; do [ -e "$c" ] && cp "$c" src/runtime/ && echo "copied $(basename "$c")"; done
  echo "$want" > $stamp
fi
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  # pinned as in their uv.lock; numpy for melee_sim, peppi-py/pyarrow/zstandard for the replay validator
  .venv/bin/pip install -q --only-binary=:all: numpy==2.5.1 peppi-py==0.8.6 pyarrow==21.0.0 zstandard==0.25.0
fi
mkdir -p "$REPO/data/simlight"
[ -e data ] || ln -sfn "$REPO/data/simlight" data   # -f: a link left dangling by an interrupted first build
targets=${*:-python-release}
# MSL_OWN_TRIG=1 (off unless asked: it changes the library `python -m ssbm.sim check` was proven on, so run the check
# after it): gcc is told nothing about sinf / cosf. Without it gcc-13 turns a sinf / cosf pair on one angle into one
# call of glibc's sincosf in camera.c, lbspdisplay.c, dolphin_mtx.c and viewer.c, whose values are not the game's on
# 27% of angles (hair, tail and cape bones, the camera); the Windows build (ssbm.sim.native) always calls the game's
# own, and the two builds are equal frame for frame only with this on (scripts/studies/sim_native, NOTES "Native
# sim"). HOST_ARCH_FLAGS is empty on Linux and goes into every compile line; upstream's Makefile does not rebuild on
# a changed flag, so the objects are dropped when the setting changes.
extra=()
[ "${MSL_OWN_TRIG:-0}" = 1 ] && extra+=(HOST_ARCH_FLAGS="-fno-builtin-sinf -fno-builtin-cosf")
if [ "$(cat .msl_flags 2>/dev/null)" != "${extra[*]}" ]; then
  [ -e .msl_flags ] || [ ${#extra[@]} -gt 0 ] && rm -rf build/melee_core/*/obj
  echo "${extra[*]}" > .msl_flags
fi
time make -j"$(nproc)" HOST_CC=gcc-13 PY="$WORK/.venv/bin/python" "${extra[@]}" $targets
ls -la build/melee_core/*/ | grep -E 'melee-core|\.so' || true
