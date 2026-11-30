"""S-DEMO coverage check (task 14.3, file 03 §7, file 10 §4, D-065). Read-only; exit 1 with the reasons unless the loaded DB
can run the demo scenarios. Run after a demo restore (scripts/demo_reset.sh) or a load:

  python -m scripts.check_demo_coverage [YYYY-MM-DD]     (needs DATABASE_URL; the optional day = the expected last load)

Checks: coverage is current (series_coverage carries no date, but mandi.batch writes it in the same transaction as the
forecast rows, so "the newest run is R-<newest SYN market date>" proves it); onion, tomato and potato each have >= 5
eligible mandis including LAHORE, OKARA and SAHIWAL; at least one gated series among JHANG / DGKHAN / RYKHAN (scenario 5e);
a cached road distance for every S-DEMO origin x eligible mandi. Also prints scenario 2's list (eligible onion mandis
within F2's radius of OKARA, nearest first) without asserting it. Risk 9: a missing mandi is reported, data is never edited.
"""
import os
import sys
from datetime import date

import psycopg

from mandi.decide.distance import SEED_ORIGINS
from mandi.decide.f2 import RADIUS_KM

CROPS = ("ONION", "TOMATO", "POTATO")
MUST = ("LAHORE", "OKARA", "SAHIWAL")
MIN_ELIGIBLE = 5
GATED = ("JHANG", "DGKHAN", "RYKHAN")  # the thin mandis the coverage gate switches off (E1)


def check(conn, expect: date | None = None, out=print) -> list[str]:
    """The failed conditions (empty = pass); prints what it found."""
    bad = []
    last = conn.execute("SELECT max(market_date) FROM price_obs WHERE source = 'SYN'").fetchone()[0]
    run = conn.execute("SELECT max(run_id) FROM forecast").fetchone()[0]
    n = conn.execute("SELECT count(*) FROM forecast WHERE run_id = %s", (run,)).fetchone()[0] if run else 0
    out(f"newest SYN market date {last}, newest run {run} ({n} forecast rows)")
    if last is None or run != f"R-{last:%Y%m%d}" or n == 0:
        bad.append(f"coverage/forecast not current: newest run {run} with {n} rows, expected R-{last:%Y%m%d} with rows"
                   if last else "no SYN rows loaded")
    if expect and last != expect:
        bad.append(f"last load is {last}, expected {expect}")
    eligible = {}
    for crop in CROPS:
        ids = [m for (m,) in conn.execute("SELECT mandi_id FROM series_coverage WHERE crop_id = %s AND eligible_f1"
                                          " AND window_days = 365 ORDER BY mandi_id", (crop,)).fetchall()]
        eligible[crop] = ids
        out(f"{crop}: {len(ids)} eligible: {', '.join(ids)}")
        miss = [m for m in MUST if m not in ids]
        if len(ids) < MIN_ELIGIBLE or miss:
            bad.append(f"{crop}: {len(ids)} eligible (need >= {MIN_ELIGIBLE}), missing {miss or 'none'}")
    gated = conn.execute("SELECT crop_id, mandi_id FROM series_coverage WHERE NOT eligible_f1 AND mandi_id = ANY(%s)"
                         " ORDER BY 1, 2", (list(GATED),)).fetchall()
    out(f"gated series ({len(gated)}): {', '.join(f'{c}/{m}' for c, m in gated)}")
    if not gated:
        bad.append(f"no gated series among {', '.join(GATED)} (scenario 5e needs one)")
    need = sorted({(o, m) for o in SEED_ORIGINS for ids in eligible.values() for m in ids})
    have = set(conn.execute("SELECT origin_key, mandi_id FROM distance WHERE origin_key = ANY(%s)",
                            (list(SEED_ORIGINS),)).fetchall())
    gaps = [f"{o}->{m}" for o, m in need if (o, m) not in have]
    out(f"distance cache: {len(need) - len(gaps)}/{len(need)} origin x eligible-mandi pairs")
    if gaps:
        bad.append(f"distance cache misses {', '.join(gaps)} (run python -m mandi.decide.distance load)")
    near = conn.execute("SELECT mandi_id, road_km FROM distance WHERE origin_key = 'OKARA' AND mandi_id = ANY(%s)"
                        " AND road_km <= %s ORDER BY road_km", (eligible["ONION"], RADIUS_KM)).fetchall()
    out(f"scenario 2 (onion from OKARA, <= {RADIUS_KM} km): " + ", ".join(f"{m} {float(km):.0f} km" for m, km in near))
    return bad


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    expect = date.fromisoformat(argv[0]) if argv else None
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        bad = check(conn, expect)
    for b in bad:
        print(f"FAIL: {b}", file=sys.stderr)
    print("coverage check: " + ("FAIL" if bad else "OK"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
