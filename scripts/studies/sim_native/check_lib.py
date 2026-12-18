"""python -m ssbm.sim check against another WSL build of the library, results to a file of its own (the check's own
record, data/simlight/check.json, is left alone).

    MSYS_NO_PATHCONV=1 python scripts/studies/sim_native/check_lib.py /home/<user>/msl-nsc/build/melee_core/python-release/libmelee_core.so OUT.json
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
os.environ["SSBM_SIM_NATIVE"] = "0"
os.environ["SSBM_SIM_LIB"] = sys.argv[1]
from ssbm.sim import check  # noqa: E402

failed = check.main(None, False, Path(sys.argv[2]))
print("all cases match" if not failed else f"{failed} case(s) differ")
sys.exit(1 if failed else 0)
