#!/usr/bin/env bash
# Struct layouts for the sim engine's address translation (ssbm.sim.layout), straight from the compiler:
#   gc.txt      the decomp's headers (external/melee-decomp) as the GameCube compiles them: clang
#               --target=ppc32-none-eabi with the decomp's own lint flags (configure.py clang_flags_base)
#   native.txt  the sim's headers (~/melee-sim-light/src) as its build compiles them for x86-64 (Makefile CPPFLAGS)
# Both are clang -fdump-record-layouts-complete of one translation unit that includes the headers the engine reads,
# with the typedefs of each (gc_typedefs.txt, native_typedefs.txt: clang -ast-dump TypedefDecl lines).
#   wsl.exe -d Ubuntu-24.04 -- bash /mnt/c/<repo>/scripts/simlight/layout_dump.sh
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
DECOMP=$REPO/external/melee-decomp
SIM=${MSL_WORK:-$HOME/melee-sim-light}
OUT=$REPO/data/simlight/layout
mkdir -p "$OUT"
command -v clang >/dev/null || { echo "clang missing: sudo apt-get install -y clang" >&2; exit 1; }
# the records the engine reads (Fighter and what it embeds, the static player block, items); more headers can be
# added here, a record only needs to be reachable from one of them
TU=$(mktemp --suffix=.c)
cat > "$TU" <<'EOF'
#include "melee/ft/types.h"
#include "melee/pl/player.h"
#include "melee/it/types.h"
#include "melee/lb/types.h"
EOF
cd "$DECOMP"
clang -xc -std=c99 -nostdinc -fno-builtin --target=ppc32-none-eabi -DLINT -fno-short-enums \
  -Isrc -Ilibs/doldecomp/include -isystem src/MSL -isystem libs/dolphin/include -isystem libs/dolphin/src \
  -isystem build/GALE01/include -w -fsyntax-only -Xclang -fdump-record-layouts-complete "$TU" > "$OUT/gc.txt"
clang -xc -std=c99 -nostdinc -fno-builtin --target=ppc32-none-eabi -DLINT -fno-short-enums   -Isrc -Ilibs/doldecomp/include -isystem src/MSL -isystem libs/dolphin/include -isystem libs/dolphin/src   -isystem build/GALE01/include -w -fsyntax-only -Xclang -ast-dump "$TU" | grep -a TypedefDecl > "$OUT/gc_typedefs.txt"
cd "$SIM"
C=src
clang -xc -std=gnu11 -fgnu89-inline -fno-short-enums -DBUGFIX -DMSL_CORE_NATIVE -DMSL_CORE_SHARED \
  -include $C/platform/compat.h -I$C -I$C/platform/include -I$C/melee -I$C/melee/ft/chara -I$C/sysdolphin \
  -I$C/Runtime -I$C/extern/dolphin/include -Ibuild/melee_core/python/generated -Ibuild/melee_core/native/generated \
  -w -fsyntax-only -Xclang -fdump-record-layouts-complete "$TU" > "$OUT/native.txt"
clang -xc -std=gnu11 -fgnu89-inline -fno-short-enums -DBUGFIX -DMSL_CORE_NATIVE -DMSL_CORE_SHARED   -include $C/platform/compat.h -I$C -I$C/platform/include -I$C/melee -I$C/melee/ft/chara -I$C/sysdolphin   -I$C/Runtime -I$C/extern/dolphin/include -Ibuild/melee_core/python/generated -Ibuild/melee_core/native/generated   -w -fsyntax-only -Xclang -ast-dump "$TU" | grep -a TypedefDecl > "$OUT/native_typedefs.txt"
rm -f "$TU"
( cd "$DECOMP" && git rev-parse HEAD ) > "$OUT/decomp.rev" 2>/dev/null || true
( cd "$SIM" && git rev-parse HEAD ) > "$OUT/sim.rev"
wc -l "$OUT/gc.txt" "$OUT/native.txt"
