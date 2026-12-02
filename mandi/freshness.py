"""Freshness check and team alarm (task 16.3, file 09 R-28 / R-29, RFC C13 "if any core source failed → keep yesterday's
run as current, flag stale, alert team"; DECISIONS.md D-075).

  python -m mandi.freshness [--no-alarm]     (needs DATABASE_URL; exit 0 = OK, 1 = STALE / FAILED)
  mandi.batch calls check + alarm after every run, a failed one included.

check(): FAILED when the newest data_health row is FAILED (that day's run was rolled back; the previous run stays
current); STALE when the current run is behind the schedule (mandi.forecast.run_stale: the same rule that puts the
"Naya data nahi aaya" line under forecast / F2 replies) or the newest OK rate is older than 2 trading days (the price
reply's stale line, mandi.price). The data clock is mandi.price.clock() (DEMO_AS_OF on S-DEMO, where all is OK).

alarm(): one WhatsApp text per real Karachi day and status (tried again later that day while it has reached nobody) to each
number in TEAM_ALERT_NUMBERS (comma-separated, E.164,
in .env), through app.gateway. Meta delivers a free-form text only inside the 24 h window of that phone's last message
to the bot; a refusal is logged and counted (sent = 0), never raised: the exit code and the data_health row stay the
signal. Plain facts only (run ids, dates), never farmer data.
"""
import argparse
import logging
import os
import sys
from datetime import datetime

from mandi import price as prices

OK, STALE, FAILED = "OK", "STALE", "FAILED"
_log = logging.getLogger(__name__)


def check(conn, as_of: datetime) -> dict:
    """{"status", "reasons": [str], "run", "health": (run_date, status) | None, "latest_rate": date | None}."""
    from mandi import forecast
    from mandi.batch import SOURCE, current_run
    run = current_run(conn)
    health = conn.execute("SELECT run_date, status FROM data_health ORDER BY id DESC LIMIT 1").fetchone()
    latest = conn.execute("SELECT max(market_date) FROM price_obs WHERE source = %s AND outlier_flag = 'OK'"
                          " AND reported_at <= %s", (SOURCE, as_of)).fetchone()[0]
    reasons, status = [], OK
    if health and health[1] == FAILED:
        status = FAILED
        reasons.append(f"batch FAILED for {health[0]}; replies use run {run or '(none)'}")
    if forecast.run_stale(run, as_of):
        status = status if status == FAILED else STALE
        reasons.append(f"current run {run} is behind the schedule (forecast / F2 replies carry the stale line)")
    if latest is not None and prices.trading_age(latest, as_of.astimezone(prices.PKT).date()) > prices.STALE_AFTER:
        status = status if status == FAILED else STALE
        reasons.append(f"newest OK rate is {latest}, older than {prices.STALE_AFTER} trading days")
    return {"status": status, "reasons": reasons, "run": run, "health": health and (health[0], health[1]),
            "latest_rate": latest}


def team_numbers() -> list[str]:
    return [n.strip() for n in os.environ.get("TEAM_ALERT_NUMBERS", "").split(",") if n.strip()]


def message(res: dict) -> str:
    return f"MandiSaathi data alarm: {res['status']}\n" + "\n".join(f"- {r}" for r in res["reasons"])


def alarm(conn, res: dict, log=print) -> int | None:
    """Send the alarm for a STALE / FAILED result once per real day and status. Returns the numbers that accepted it,
    or None when nothing was due (OK, or already sent today). conn: autocommit."""
    if res["status"] == OK:
        return None
    from app import gateway
    text = message(res)
    # claim today's slot; a slot whose earlier try reached nobody (no number set, outside every 24 h window) is tried again
    row = conn.execute("INSERT INTO ops_alarm (alarm_day, status, detail, sent) VALUES ((now() AT TIME ZONE 'Asia/Karachi')::date,"
                       " %s, %s, 0) ON CONFLICT (alarm_day, status) DO UPDATE SET detail = EXCLUDED.detail"
                       " WHERE ops_alarm.sent = 0 RETURNING alarm_day", (res["status"], text)).fetchone()
    if row is None:
        log(f"freshness: {res['status']} alarm already sent today")
        return None
    sent = 0
    numbers = team_numbers()
    for n in numbers:
        try:
            gateway.send_text(n, text)
            sent += 1
        except Exception as e:  # 131047 outside the window, a bad body, …: logged (type only, no number), never raised
            _log.warning("freshness alarm: a team number was not reached (%s)", type(e).__name__)
    conn.execute("UPDATE ops_alarm SET sent = %s WHERE alarm_day = %s AND status = %s", (sent, row[0], res["status"]))
    log(f"freshness: {res['status']} alarm sent to {sent} of {len(numbers)} team number(s)"
        + ("" if numbers else " (TEAM_ALERT_NUMBERS is empty)"))
    return sent


def report(res: dict, log=print) -> None:
    h = res["health"] and f"{res['health'][0]} {res['health'][1]}"
    log(f"freshness: {res['status']} (run {res['run']}, last data_health {h}, newest OK rate {res['latest_rate']})"
        + "".join(f"\n  - {r}" for r in res["reasons"]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mandi.freshness")
    ap.add_argument("--no-alarm", action="store_true", help="only print the check; send nothing")
    a = ap.parse_args(argv)
    import psycopg
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("freshness: DATABASE_URL is not set", file=sys.stderr)
        return 1
    with psycopg.connect(url, autocommit=True) as conn:
        res = check(conn, prices.clock())
        report(res)
        if not a.no_alarm:
            alarm(conn, res)
    return 0 if res["status"] == OK else 1


if __name__ == "__main__":
    sys.exit(main())
