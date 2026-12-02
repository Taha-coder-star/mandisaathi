"""Batch role (C13; RFC §5, task 12.1, DECISIONS.md D-056). One run per market day, then exit.

  python -m mandi.batch --day YYYY-MM-DD [--demo]        (needs DATABASE_URL; `docker compose run --rm batch --day ...`)
  python -m mandi.batch                                  (no --day: prints "batch ok" and exits 0; the image smoke test)

A run for market day D, after that day's 18:00 PKT publish time:
  1. feed     the synthetic daily increment: scripts.make_synthetic.day_rows(D) = the SYN rows PUBLISHED on D, written to a
              file and loaded by the normal loader (raw sha256, idempotent upsert). FYP-II swaps in the real loader here.
  2. QC       qc.flag(confirm=True) over the last 2 x 28 days of SYN rows; outlier_flag rewritten for the last 28 days
              (a SUSPECT level move turns OK once the next quote confirms it, file 03 §6). REJECTED is never touched.
  3. health   one data_health row: OK | PARTIAL (some rows rejected/unmatched) | NO_DATA (nothing published, e.g. Sunday)
              | FAILED (the run raised; written after the rollback, nothing else of the run is kept).
  4. coverage price.refresh_coverage(as_of = issue day).
  5. F1       issue day = D + 1 (every row published by D is known from D + 1 00:00 PKT, rule T1); features (FS-S, the
              training code path) from SYN rows known then; the frozen model (models/f1_v0.json) predicts h = 1..7 for
              every ELIGIBLE series; target_date = issue day + h - 1, trading days only; p10 <= p50 <= p90.
  6. write    forecast rows under run_id R-<D> in the same transaction as steps 1-4; model_registry row first.
  7. alerts   after the run (also an "already done" one), mandi.alerts.evaluate(day D, as_of = the data clock): one alert job
              per subscription that crossed (task 15.2, D-068). A FAILED run skips it (RFC §14); a day more than
              alerts.MAX_LAG_DAYS before the data clock (a back-fill) sends no alerts.
The newest run_id in `forecast` is the current run (current_run), so a FAILED run leaves yesterday's run current.
A run_id that already has forecast rows is not redone (exit 0, "already done").

Days after the development end (2025-12-18) belong to the synthetic holdout year: they are loaded only with --demo, for the
S-DEMO snapshot, and those rows are never scored in E2-E5 or S1-S3 (D-056).
"""
import argparse
import hashlib
import math
import os
import sys
import tempfile
import time as clock
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MODEL_FILE = ROOT / "models" / "f1_v0.json"
MODEL_VERSION = "f1_v0"
PS_ID = "ps_v1"
SOURCE = "SYN"
HORIZONS = range(1, 8)
OK, PARTIAL, NO_DATA, FAILED = "OK", "PARTIAL", "NO_DATA", "FAILED"
PRICE_COLS = "crop_id, mandi_id, market_date, reported_at, min_pkr100kg, max_pkr100kg, avg_pkr100kg, arrivals_qty, outlier_flag"


def run_id(day: date) -> str:
    return f"R-{day:%Y%m%d}"


def current_run(conn) -> str | None:
    """The run replies use: the newest run_id with forecast rows (R-YYYYMMDD sorts by date)."""
    return conn.execute("SELECT max(run_id) FROM forecast").fetchone()[0]


def _rows(conn, sql: str, params: dict) -> list[dict]:
    cur = conn.execute(f"SELECT {PRICE_COLS}, obs_id FROM price_obs WHERE source = %(src)s AND {sql}", {"src": SOURCE, **params})
    names = [c.name for c in cur.description]
    out = []
    for rec in cur.fetchall():
        r = dict(zip(names, rec, strict=True))
        for k in ("min_pkr100kg", "max_pkr100kg", "avg_pkr100kg", "arrivals_qty"):
            r[k] = None if r[k] is None else float(r[k])
        out.append(r)
    return out


def requalify(conn, day: date | None = None) -> int:
    """Step 2: rewrite outlier_flag for SYN rows with market date in (D - 28, D]; returns rows changed.
    day=None (`--requalify-all`): every SYN row, once, for history loaded before the batch existed (the loader leaves
    outlier_flag at its default OK; without this pass 10x typos stay in the features, D-056)."""
    from mandi.ingest import qc
    if day is None:
        rows, recent = _rows(conn, "true", {}), date.min
    else:
        rows = _rows(conn, "market_date > %(lo)s AND market_date <= %(d)s", {"lo": day - timedelta(2 * qc.WINDOW_DAYS), "d": day})
        recent = day - timedelta(qc.WINDOW_DAYS)
    rows.sort(key=lambda r: (r["market_date"], r["crop_id"], r["mandi_id"]))
    upd = []
    for r, why in zip(rows, qc.flag(rows, confirm=True), strict=True):
        new = "SUSPECT" if why else "OK"
        if r["market_date"] > recent and r["outlier_flag"] != "REJECTED" and r["outlier_flag"] != new:
            upd.append((new, r["obs_id"]))
    with conn.cursor() as cur:
        cur.executemany("UPDATE price_obs SET outlier_flag = %s WHERE obs_id = %s", upd)
    return len(upd)


def history(conn, issue: date) -> list[dict]:
    """SYN rows a forecast issued on `issue` may use (reported before issue 00:00 PKT), back as far as any feature reads."""
    from mandi.features import fs_s
    from mandi.models.devdata import DAILY_CROPS
    return _rows(conn, "crop_id = ANY(%(crops)s) AND market_date >= %(lo)s AND reported_at < %(cut)s",
                 {"crops": list(DAILY_CROPS), "lo": issue - timedelta(fs_s.HISTORY_DAYS),
                  "cut": datetime.combine(issue, time(0), fs_s.PKT)})


def forecast_rows(model, rows: list[dict], issue: date, eligible: set[tuple[str, str]], events) -> list[dict]:
    """Step 5 (pure): forecast rows for the eligible series with a known LAST, h = 1..7, trading-day targets only."""
    from mandi.features import fs_s
    from mandi.models import f1_lgbm
    from mandi.price import is_trading_day
    keys, F = fs_s.features_on(rows, issue, events)
    last = fs_s.FEATURES.index("last")
    X, meta = [], []
    for (crop, mandi), f in zip(keys, F, strict=True):
        if (crop, mandi) not in eligible or math.isnan(f[last]):
            continue
        for h in HORIZONS:
            target = issue + timedelta(h - 1)
            if is_trading_day(target):
                X.append([*f, math.nan, math.nan, h])  # the two B-SN columns: in the layout, never read by the model
                meta.append((crop, mandi, target))
    if not X:
        return []
    q = np.sort(model.predict(f1_lgbm.with_dates(X, [np.datetime64(issue)] * len(X))), axis=1)
    return [{"crop_id": c, "mandi_id": m, "issue_date": issue, "target_date": t, "p10": round(float(a), 2),
             "p50": round(float(b), 2), "p90": round(float(e), 2)} for (c, m, t), (a, b, e) in zip(meta, q, strict=True)]


def register_model(conn, path: Path = MODEL_FILE, version: str = MODEL_VERSION) -> str:
    """model_registry row for the frozen file; a file whose bytes changed under the same version is refused."""
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    row = conn.execute("SELECT file_sha256 FROM model_registry WHERE model_version = %s", (version,)).fetchone()
    if row is None:
        conn.execute("INSERT INTO model_registry (model_version, ps_id, file_sha256) VALUES (%s, %s, %s)", (version, PS_ID, sha))
    elif row[0] != sha:
        raise RuntimeError(f"{path.name} sha256 {sha} differs from the registered {version} ({row[0]}): new file = new version")
    return sha


def load_day(conn, spec: dict, day: date):
    """Step 1: the day's feed file -> price_obs through the normal loader."""
    from mandi.ingest import loader
    from scripts.make_synthetic import day_rows, write_csv
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"syn_day_{day.isoformat()}.csv"
        sha = write_csv(day_rows(spec, day, SOURCE), path)
        return loader.load(conn, SOURCE, loader.read_syn_csv(path), sha, loader.name_resolver(conn))


def run(conn, day: date, spec: dict, model, log=print) -> dict:
    """Steps 1-6 in one transaction (conn in autocommit mode). Returns a summary; raises on failure (nothing kept)."""
    from mandi import price
    from mandi.features import fs_s
    rid, issue = run_id(day), day + timedelta(1)
    if conn.execute("SELECT 1 FROM forecast WHERE run_id = %s LIMIT 1", (rid,)).fetchone():
        return {"run_id": rid, "status": "already done"}
    t0 = clock.monotonic()
    with conn.transaction():
        res = load_day(conn, spec, day)
        if res.upserted == 0 and price.is_trading_day(day):
            raise RuntimeError(f"no rows loaded for trading day {day}: source failed, yesterday's run stays current (RFC §5)")
        rejected = len(res.rejected) + len(res.unmatched)
        changed = requalify(conn, day)
        latest = conn.execute("SELECT max(market_date) FROM price_obs WHERE source = %s", (SOURCE,)).fetchone()[0]
        status = NO_DATA if res.upserted == 0 else PARTIAL if rejected else OK
        conn.execute("INSERT INTO data_health (run_date, source, rows_loaded, rows_rejected, latest_market_date, status)"
                     " VALUES (%s, %s, %s, %s, %s, %s)", (day, SOURCE, res.upserted, rejected, latest, status))
        price.refresh_coverage(conn, issue)
        eligible = set(conn.execute("SELECT crop_id, mandi_id FROM series_coverage WHERE eligible_f1 AND window_days = %s",
                                    (price.WINDOW_DAYS,)).fetchall())
        rows = forecast_rows(model, history(conn, issue), issue, eligible, fs_s.spec_events(spec))
        register_model(conn)
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO forecast (run_id, crop_id, mandi_id, issue_date, target_date, p10, p50, p90, model_version,"
                            " ps_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            [(rid, r["crop_id"], r["mandi_id"], r["issue_date"], r["target_date"], r["p10"], r["p50"], r["p90"],
                              MODEL_VERSION, PS_ID) for r in rows])
    out = {"run_id": rid, "status": status, "loaded": res.upserted, "rejected": rejected, "flags_changed": changed,
           "eligible": len(eligible), "series": len({(r["crop_id"], r["mandi_id"]) for r in rows}), "forecast_rows": len(rows),
           "seconds": round(clock.monotonic() - t0, 1)}
    log(" ".join(f"{k}={v}" for k, v in out.items()))
    return out


def _freshness(conn, day: date) -> None:
    """After every run (16.3, D-075): the freshness check, and the team alarm when STALE / FAILED. Never fails the run.
    Skipped for a back-fill (a batch day more than alerts.MAX_LAG_DAYS before the data clock, like the alerts step): a
    bulk reload of old days (the S-DEMO re-date) would otherwise alarm on every early day."""
    from mandi import alerts, freshness, price
    as_of = price.clock()
    if not 0 <= (as_of.date() - day).days <= alerts.MAX_LAG_DAYS:
        print(f"batch: freshness check skipped, {day} is a back-fill day for the data clock {as_of.date()}", flush=True)
        return
    try:
        res = freshness.check(conn, as_of)
        freshness.report(res, log=lambda s: print(f"batch: {s}", flush=True))
        freshness.alarm(conn, res, log=lambda s: print(f"batch: {s}", flush=True))
    except Exception as e:  # the alarm is a side channel: the run's own result and exit code stand
        print(f"batch: freshness check failed: {type(e).__name__}", file=sys.stderr)


def record_failure(conn, day: date) -> None:
    conn.execute("INSERT INTO data_health (run_date, source, rows_loaded, rows_rejected, latest_market_date, status)"
                 " VALUES (%s, %s, 0, 0, (SELECT max(market_date) FROM price_obs WHERE source = %s), %s)",
                 (day, SOURCE, SOURCE, FAILED))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="One batch run (task 12.1).")
    ap.add_argument("--day", type=date.fromisoformat, help="market day D to load and forecast from (YYYY-MM-DD)")
    ap.add_argument("--demo", action="store_true", help="allow a day after the development end (S-DEMO only, D-056)")
    ap.add_argument("--requalify-all", action="store_true", help="one-off QC pass over every SYN row already loaded, then exit")
    a = ap.parse_args(argv)
    if a.requalify_all:
        import psycopg
        url = os.environ.get("DATABASE_URL")
        if not url:
            print("batch: DATABASE_URL is not set", file=sys.stderr)
            return 1
        with psycopg.connect(url, autocommit=True) as conn, conn.transaction():
            print(f"batch: requalified all SYN rows, {requalify(conn)} flags changed", flush=True)
        return 0
    if a.day is None:
        print("batch ok (no --day: nothing to run)", flush=True)  # the image smoke test (scripts/smoke_roles.sh)
        return 0
    import psycopg

    from mandi.gazetteer import load_gazetteer
    from mandi.models import f1_lgbm
    from mandi.models.devdata import dev_end
    from scripts.make_synthetic import load_spec
    spec = load_spec()
    if a.day > dev_end(spec) and not a.demo:
        print(f"batch: {a.day} is after the development end {dev_end(spec)}; pass --demo (S-DEMO feed only, D-056)",
              file=sys.stderr)
        return 2
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("batch: DATABASE_URL is not set", file=sys.stderr)
        return 1
    model = f1_lgbm.LGBMQuantile.loads(MODEL_FILE.read_text(encoding="utf-8"))
    with psycopg.connect(url, autocommit=True) as conn:
        load_gazetteer(conn)
        try:
            run(conn, a.day, spec, model, log=lambda s: print(f"batch: {s}", flush=True))
        except Exception as e:
            record_failure(conn, a.day)
            print(f"batch: FAILED for {a.day}: {type(e).__name__}: {e}; the previous run stays current", file=sys.stderr)
            _freshness(conn, a.day)
            return 1  # RFC §14: a failed run skips that day's alerts
        # 7. alerts (C14, task 15.2, D-068): after a successful (or already done) run, on the rates published by the data
        # clock (DEMO_AS_OF for S-DEMO, D-065); a re-run of the same day adds no second alert (alert_event UNIQUE per day)
        from mandi import alerts, price
        try:
            out = alerts.evaluate(conn, a.day, price.clock(), log=lambda s: print(f"batch: {s}", flush=True))
        except Exception as e:
            print(f"batch: alerts FAILED for {a.day}: {type(e).__name__}: {e}; the run itself is kept", file=sys.stderr)
            return 1
        _freshness(conn, a.day)  # after the alerts: slow team sends never delay the farmers' alerts
        if out.get("errors"):  # the other subscriptions were evaluated; exit 1 so the failure is seen
            print(f"batch: alerts for {a.day}: {out['errors']} subscription(s) failed; the run itself is kept", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
