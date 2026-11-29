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
    is the row's own horizon, so the reply names the day it really shows."""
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
    """f2.where_to_sell's forecasts: (mandi, d) -> (p10, p50, p90) of the row on sell day t0 + d, d in {0, 1}; E5's
    convention (sell day h = 1, arrival h = 1 + d; no row = not a candidate). t0 = the run's first target date, i.e. the
    issue day, or the next trading day when the issue day is closed."""
    run = current_run(conn)
    if not run or not mandis:
        return {}, run
    t0 = conn.execute("SELECT min(target_date) FROM forecast WHERE run_id = %s", (run,)).fetchone()[0]
    rows = conn.execute(_GATED, {"win": WINDOW_DAYS, "run": run, "crop": crop, "mandis": list(mandis)}).fetchall()
    return {(m, (day - t0).days): (p10, p50, p90) for m, _, day, p10, p50, p90, _ in rows if (day - t0).days in (0, 1)}, run
