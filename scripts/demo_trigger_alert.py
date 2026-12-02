"""Task 16.1 (D-072): the scenario 4 trigger, the operator's "next-day row crosses the number" (file 10 sc. 4).

  DEMO_AS_OF=<iso> python -m scripts.demo_trigger_alert --day <S-DEMO day> [--threshold 5500]   (needs DATABASE_URL)
  VM: sudo sh scripts/demo_trigger_alert.sh <S-DEMO day>

One prepared Lahore tomato row for the data clock's day (the day after the S-DEMO load), published 30 min before
DEMO_AS_OF, goes the normal way: mandi.ingest.loader (upsert, unit to PKR/100 kg) → QC (mandi.ingest.qc, the batch's
rule over the same 56-day window) → alerts.evaluate for that day (C14). The running worker then sends the alert job.
A second run the same day re-loads the same row and evaluates again: no second alert (alert_event UNIQUE per day).

It does NOT run `mandi.batch --day <next day>`: that would load the generator's rows for that day and start a new
forecast run, changing the answers scenarios 2, 3 and 5 are checked against. Only this one row is added.

The row is the latest S-DEMO Lahore tomato row scaled so its average is ABOVE_PCT over the farmer's number (min / max keep
their spread around the average): close enough to the last rates for QC to pass (a SUSPECT row never alerts, so the
script stops with exit 1 instead). The S-DEMO day and the number are parameters, never constants (CLAUDE.md demo-date
rule); scripts/expected_answers.py builds the s4 golden alert text from plan_row, the same function.
"""
import argparse
import hashlib
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import psycopg

from mandi import alerts, batch
from mandi import price as prices
from mandi.gazetteer import load_gazetteer
from mandi.ingest import loader, qc

CROP, MANDI, MANDI_RAW, DIRECTION = "TOMATO", "LAHORE", "Lahore", "ABOVE"  # file 10 sc. 4: Tamatar · Lahore · se upar
DEMO_ALERT_PER_MANN = 5500  # D-072: above S-DEMO's Lahore tomato on the S-DEMO day (max Rs 5,133 fi mann, D-066): armed
ABOVE_PCT = Decimal("0.04")  # the trigger row's average: 4% over the number (Rs 5,720 for 5,500)
PUBLISH_BEFORE = timedelta(minutes=30)  # reported_at = DEMO_AS_OF - 30 min: published, so price_now sees it
RAW_REF = "demo_trigger_alert"
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Row:
    """The prepared row, PKR per 100 kg (what price_obs stores)."""
    market_date: date
    reported_at: datetime
    min_pkr100kg: Decimal
    max_pkr100kg: Decimal
    avg_pkr100kg: Decimal

    def price(self, obs_id: int = 0) -> prices.Price:
        """As mandi.price would return it on the alert day (age 0, not stale): for rendering the expected alert."""
        return prices.Price(obs_id, CROP, MANDI, "SYN", None, self.market_date, self.min_pkr100kg, self.max_pkr100kg,
                            self.avg_pkr100kg, 0, False)


def plan_row(last: prices.Price, day: date, as_of: datetime, threshold_per_mann: int) -> Row:
    """The trigger row for the data clock's day; `last` = the latest rate published by the end of the S-DEMO day. Refuses
    a clock that is not after the S-DEMO day, a non-trading day, a stale last rate,
    and a number the last rate is already past (the opt-in would start disarmed and nothing could fire, D-068)."""
    alert_day = as_of.astimezone(prices.PKT).date()
    if alert_day <= day:
        raise ValueError(f"DEMO_AS_OF {as_of.isoformat()} is not after the S-DEMO day {day}: no next-day row possible")
    if not prices.is_trading_day(alert_day):
        raise ValueError(f"{alert_day} (the DEMO_AS_OF day) is not a trading day")
    if last.stale:  # the S-DEMO day may be a closed day (a Sunday re-date): the last trading day's rate is fine, older is not
        raise ValueError(f"the latest {CROP}/{MANDI} rate up to {day} is stale ({last.market_date})")
    if alerts.crossed(alerts.value_per_mann(last), threshold_per_mann, DIRECTION) or (
            last.max_pkr100kg is not None and alerts.crossed(per_mann(last.max_pkr100kg), threshold_per_mann, DIRECTION)):
        raise ValueError(f"the {day} rate is already above Rs {threshold_per_mann} fi mann: pick a higher number")
    avg = Decimal(threshold_per_mann) * (1 + ABOVE_PCT) / Decimal("0.4")
    base = alerts.compared_pkr100kg(last)
    lo = last.min_pkr100kg if last.min_pkr100kg is not None else base
    hi = last.max_pkr100kg if last.max_pkr100kg is not None else base
    k = avg / base  # the same spread around the average as the last row
    return Row(alert_day, as_of - PUBLISH_BEFORE, (Decimal(str(lo)) * k).quantize(CENT, ROUND_HALF_UP),
               (Decimal(str(hi)) * k).quantize(CENT, ROUND_HALF_UP), avg.quantize(CENT, ROUND_HALF_UP))


def per_mann(v) -> int:
    return int((Decimal(str(v)) * Decimal("0.4")).quantize(Decimal(1), ROUND_HALF_UP))


def qc_reasons(conn, row: Row) -> set[str]:
    """The batch's QC rule (batch.requalify: 56-day window, confirm=True) on the stored rows plus this one; its reasons."""
    rows = [r for r in batch._rows(conn, "market_date > %(lo)s AND market_date <= %(d)s",
                                   {"lo": row.market_date - timedelta(2 * qc.WINDOW_DAYS), "d": row.market_date})
            if not (r["crop_id"] == CROP and r["mandi_id"] == MANDI and r["market_date"] == row.market_date)]
    me = {"crop_id": CROP, "mandi_id": MANDI, "market_date": row.market_date, "min_pkr100kg": float(row.min_pkr100kg),
          "max_pkr100kg": float(row.max_pkr100kg), "avg_pkr100kg": float(row.avg_pkr100kg)}
    rows.append(me)
    rows.sort(key=lambda r: (r["market_date"], r["crop_id"], r["mandi_id"]))
    return qc.flag(rows, confirm=True)[next(i for i, r in enumerate(rows) if r is me)]


def load(conn, row: Row) -> int:
    """Ingest: the prepared row through the normal loader (name resolution, unit, upsert). Returns its obs_id."""
    obs = loader.RawObs(market_date=row.market_date, crop_id=CROP, mandi_raw=MANDI_RAW, unit_raw="PKR/100kg",
                        min_raw=row.min_pkr100kg, max_raw=row.max_pkr100kg, avg_raw=row.avg_pkr100kg, arrivals_qty=None,
                        arrivals_unit=None, reported_at=row.reported_at, raw_ref=RAW_REF)
    sha = hashlib.sha256(repr(obs).encode()).hexdigest()
    res = loader.load(conn, batch.SOURCE, [obs], sha, loader.name_resolver(conn))
    if res.upserted != 1:
        raise RuntimeError(f"trigger row not loaded: unmatched {res.unmatched}, rejected {res.rejected}")
    return conn.execute("SELECT obs_id FROM price_obs WHERE source = %s AND crop_id = %s AND mandi_id = %s AND grade IS NULL"
                        " AND market_date = %s", (batch.SOURCE, CROP, MANDI, row.market_date)).fetchone()[0]


def trigger(conn, day: date, as_of: datetime, threshold_per_mann: int, log=print) -> dict:
    """Load → QC → evaluate. conn in autocommit mode. Returns alerts.evaluate's counts plus the row; raises if QC flags it."""
    # the last rate published by the end of the S-DEMO day, and never the trigger row itself (a second run, even when
    # DEMO_AS_OF is just after midnight and the row's reported_at falls on the S-DEMO day)
    cutoff = min(datetime.combine(day + timedelta(1), datetime.min.time(), prices.PKT), as_of - PUBLISH_BEFORE - timedelta(seconds=1))
    last = prices.price_now(conn, CROP, MANDI, cutoff)
    if last is None:
        raise ValueError(f"no {CROP}/{MANDI} rate up to {day}: not the S-DEMO database")
    row = plan_row(last, day, as_of, threshold_per_mann)
    why = qc_reasons(conn, row)
    flag = "SUSPECT" if why else "OK"
    with conn.transaction():  # the row and its QC flag commit together: nobody sees an unchecked row as OK
        obs_id = load(conn, row)
        conn.execute("UPDATE price_obs SET outlier_flag = %s WHERE obs_id = %s", (flag, obs_id))
    log(f"trigger: {CROP}/{MANDI} {row.market_date} Rs {per_mann(row.min_pkr100kg):,}–{per_mann(row.max_pkr100kg):,} fi mann"
        f" (avg {per_mann(row.avg_pkr100kg):,}), reported {row.reported_at.isoformat()}, obs {obs_id}, QC {flag}")
    if why:
        raise RuntimeError(f"QC flagged the trigger row ({', '.join(sorted(why))}): a SUSPECT row never alerts; lower ABOVE_PCT")
    out = alerts.evaluate(conn, row.market_date, as_of, log=log)
    return {**out, "obs_id": obs_id, "row": row}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.demo_trigger_alert")
    ap.add_argument("--day", required=True, type=date.fromisoformat, help="S-DEMO last load day, YYYY-MM-DD")
    ap.add_argument("--threshold", type=int, default=DEMO_ALERT_PER_MANN, help="the scenario 4 number, Rs fi mann")
    a = ap.parse_args(argv)
    if not os.environ.get("DEMO_AS_OF", "").strip():
        print("demo_trigger_alert: DEMO_AS_OF is not set (S-DEMO only)", file=sys.stderr)
        return 1
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("demo_trigger_alert: DATABASE_URL is not set", file=sys.stderr)
        return 1
    with psycopg.connect(url, autocommit=True) as conn:
        load_gazetteer(conn)
        try:
            out = trigger(conn, a.day, prices.clock(), a.threshold, log=lambda s: print(f"demo_trigger_alert: {s}", flush=True))
        except (ValueError, RuntimeError) as e:
            print(f"demo_trigger_alert: FAILED: {e}", file=sys.stderr)
            return 1
    if out["errors"]:
        return 1
    print(f"demo_trigger_alert: {out['alerts']} alert(s) queued for the worker"
          + (" (none: already sent today, or no armed subscription)" if not out["alerts"] else ""), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
