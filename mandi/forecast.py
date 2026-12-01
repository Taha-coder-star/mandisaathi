"""Forecast reader (task 13.1, RFC C9, file 10 C9; DECISIONS.md D-060): the current run's F1 rows behind the coverage gate.

Only series with an eligible_f1 series_coverage row (WINDOW_DAYS) AND rows in the current run (mandi.batch.current_run)
are answered; otherwise the caller says "andaza nahi" with the latest rate. A run's rows: target_date = issue_date + h - 1,
trading days only. Shared by app.handlers and, later, the golden answers (scripts/expected_answers.py).
"""
from datetime import timedelta

from mandi.batch import current_run
from mandi.price import WINDOW_DAYS

_GATED = ("SELECT f.mandi_id, f.issue_date, f.target_date, f.p10, f.p50, f.p90, f.reasons FROM forecast f"
          " JOIN series_coverage s ON s.crop_id = f.crop_id AND s.mandi_id = f.mandi_id AND s.eligible_f1"
          " AND s.window_days = %(win)s WHERE f.run_id = %(run)s AND f.crop_id = %(crop)s AND f.mandi_id = ANY(%(mandis)s)")


def get_forecast(conn, crop: str, mandi: str, h: int) -> dict | None:
    """The render.forecast dict for horizon h, or None if the gate is closed. A non-trading target (Sunday, holiday) takes
    the latest earlier row of the run, else the first later one (a Saturday run's issue day is a Sunday); h in the result
    is the row's own horizon, so the reply names the day it really shows. Rolls BACKWARD on purpose (D-060); F2's
    arrival day rolls FORWARD (f2_forecasts, D-067): do not harmonise them."""
    run = current_run(conn)
    rows = conn.execute(_GATED + " ORDER BY f.target_date", {"win": WINDOW_DAYS, "run": run, "crop": crop, "mandis": [mandi]}
                        ).fetchall() if run else []
    if not rows:
        return None
    target = rows[0][1] + timedelta(h - 1)
    before = [r for r in rows if r[2] <= target]
    _, issue, day, p10, p50, p90, reasons = before[-1] if before else rows[0]
    return {"crop_id": crop, "mandi_id": mandi, "h": (day - issue).days + 1, "p10": p10, "p50": p50, "p90": p90,
            "reasons": list(reasons), "run_id": run}


def f2_forecasts(conn, crop: str, mandis: list[str]) -> tuple[dict[tuple[str, int], tuple], str | None]:
    """f2.where_to_sell's forecasts: (mandi, d) -> (p10, p50, p90), d in {0, 1}: d = 0 is the sell day t0 (the run's first
    target date, i.e. the issue day, or the next trading day when the issue day is closed); d = 1 is the arrival day of a
    delayed load = the run's NEXT target date after t0, the next trading day (a load reaching a closed mandi sells when it
    opens; D-067, rolls FORWARD, unlike get_forecast's backward roll). A mandi with no row on that day is not a candidate.
    E5's backtest keeps its pre-registered "closed arrival day = skip" (D-057), a documented live/backtest divergence."""
    run = current_run(conn)
    if not run or not mandis:
        return {}, run
    days = [d for (d,) in conn.execute("SELECT DISTINCT target_date FROM forecast WHERE run_id = %s ORDER BY 1 LIMIT 2",
                                       (run,))]
    d_of = {day: d for d, day in enumerate(days)}  # once per run: every mandi shares the same sell and arrival days
    rows = conn.execute(_GATED, {"win": WINDOW_DAYS, "run": run, "crop": crop, "mandis": list(mandis)}).fetchall()
    return {(m, d_of[day]): (p10, p50, p90) for m, _, day, p10, p50, p90, _ in rows if day in d_of}, run
