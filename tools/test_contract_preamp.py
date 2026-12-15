"""The contracts of db_to_lin and _clamp_db in ascolta/core/preamp.py.

Seeded random finite values, the bounds, plus +-infinity and NaN. No sound card needed.
Usage: python tools/test_contract_preamp.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from ascolta.core.preamp import GAIN_MAX_DB, GAIN_MIN_DB, _clamp_db, db_to_lin

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def test_clamp_db() -> None:
    print("_clamp_db")
    rng = np.random.default_rng(1)
    inside = rng.uniform(GAIN_MIN_DB, GAIN_MAX_DB, 2000)
    below = GAIN_MIN_DB - rng.uniform(1e-9, 1e6, 2000)
    above = GAIN_MAX_DB + rng.uniform(1e-9, 1e6, 2000)
    wide = rng.uniform(-1.0, 1.0, 2000) * 1e308
    every = np.concatenate([inside, below, above, wide,
                            [GAIN_MIN_DB, GAIN_MAX_DB, 0.0, -0.0, 1e308, -1e308]])
    check("the result is always inside [GAIN_MIN_DB, GAIN_MAX_DB]",
          all(GAIN_MIN_DB <= _clamp_db(x) <= GAIN_MAX_DB for x in every))
    check("a value inside the range comes back unchanged",
          all(_clamp_db(x) == float(x) for x in inside))
    check("a value below the range becomes the lower bound",
          all(_clamp_db(x) == GAIN_MIN_DB for x in below))
    check("a value above the range becomes the upper bound",
          all(_clamp_db(x) == GAIN_MAX_DB for x in above))
    check("any non-finite value is 0.0 dB (unity), not a bound and not the top of the range",
          all(_clamp_db(x) == 0.0 for x in
              (math.nan, math.inf, -math.inf, np.float32("nan"), "nan", "inf", "-inf")))
    check("text that reads as a number is read as one",
          _clamp_db("3.5") == 3.5 and _clamp_db("-99") == GAIN_MIN_DB)


def test_db_to_lin() -> None:
    print("db_to_lin")
    rng = np.random.default_rng(2)
    dbs = np.sort(rng.uniform(GAIN_MIN_DB, GAIN_MAX_DB, 2000))
    lin = [db_to_lin(x) for x in dbs]
    check("10 ** (db / 20) over the gain range, positive",
          all(l > 0.0 and math.isclose(l, 10.0 ** (x / 20.0), rel_tol=1e-12)
              for x, l in zip(dbs, lin)))
    check("strictly increasing in db", all(a < b for a, b in zip(lin, lin[1:])))
    check("0 dB is exactly 1.0 and +20 dB is 10.0",
          db_to_lin(0.0) == 1.0 and math.isclose(db_to_lin(20.0), 10.0, rel_tol=1e-12))
    check("the result is a Python float", type(db_to_lin(np.float32(3.0))) is float)
    check("-inf is 0.0, +inf is inf, NaN is NaN",
          db_to_lin(-math.inf) == 0.0 and db_to_lin(math.inf) == math.inf
          and math.isnan(db_to_lin(math.nan)))
    check("never negative, and 0.0 once it underflows (about -6500 dB and below)",
          all(db_to_lin(x) >= 0.0 for x in rng.uniform(-1e4, 0.0, 500))
          and db_to_lin(-7000.0) == 0.0 and db_to_lin(-6000.0) > 0.0)
    # A clamped value always lands in the gain range, so the composition is safe.
    wide = rng.uniform(-1.0, 1.0, 500) * 1e308
    comp = [db_to_lin(_clamp_db(x)) for x in wide]
    lo, hi = 10.0 ** (GAIN_MIN_DB / 20.0), 10.0 ** (GAIN_MAX_DB / 20.0)
    check("db_to_lin(_clamp_db(x)) is always inside the linear gain range",
          all(lo * (1 - 1e-12) <= c <= hi * (1 + 1e-12) for c in comp))
    try:
        db_to_lin(7000.0)
        raised = False
    except OverflowError:
        raised = True
    check("above the stated limit a Python float overflows (why the requires is there)", raised)


if __name__ == "__main__":
    test_clamp_db()
    test_db_to_lin()
    print()
    for f in failures:
        print("  FAIL  ", f)
    print(f"{'FAIL' if failures else 'PASS'}: preamp contracts ({len(failures)} failed)")
    sys.exit(1 if failures else 0)
