"""Threshold alerts (task 15.2, RFC C14 §7, file 06 §3; choices: DECISIONS.md D-068). No LLM anywhere here (RFC §9).

  subscribe(...)          the farmer's [Haan] on the opt-in question stores one THRESHOLD subscription
  evaluate(conn, day, as_of)   after each successful daily batch run: one alert job per subscription that crossed

Rules, from params/ps_v1.yaml `alerts` (frozen at G2; read here, never copied):
  * the compared value is the latest OK rate published by as_of (mandi.price.price_now: SUSPECT and SYN-NULL rows are never
    seen), its average (else the mean of min / max, else the one known value: compared_pkr100kg), in whole rupees per mann
    (render.per_mann); the outside-window template shows the same value per 100 kg;
  * ABOVE fires when that value is strictly above the farmer's number, BELOW when strictly below; a stale rate (> 2 trading
    days old) never fires;
  * hysteresis: an alert disarms the subscription; it re-arms only once the value is back `rearm_pct` (3%) past the
    number (ABOVE: value <= T × 0.97; BELOW: value >= T × 1.03);
  * caps per batch day (`alert_day`): max 1 per subscription (UNIQUE in alert_event; a second crossing that day is
    consumed: no alert, disarmed, unless that day's alert was skipped for the template budget), max 3 per farmer (the
    capped one stays armed for a later day; skipped and superseded alerts do not count);
  * the daily template budget is spent at send time (app/handlers.handle_alert), per real Karachi day.
A subscription made while the rate is already past the number starts disarmed: only a real crossing alerts (D-068).
evaluate only runs for a batch day within MAX_LAG_DAYS of the data clock, so a back-fill of old days sends nothing.
"""
import functools
import logging
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml
from psycopg.types.json import Jsonb

from mandi import price as prices

PARAMS = Path(__file__).resolve().parent.parent / "params" / "ps_v1.yaml"
JOB_KIND = "alert"
MAX_LAG_DAYS = 3  # a batch day older than this (calendar days before the data clock) is a back-fill: no alerts (D-068)

_log = logging.getLogger(__name__)


@functools.cache
def config() -> dict:
    cfg = yaml.safe_load(PARAMS.read_text(encoding="utf-8"))["alerts"]
    if cfg["from_suspect"]:
        raise ValueError("alerts.from_suspect = true is not supported: price_now never returns a SUSPECT row")
    if cfg["max_per_subscription_per_day"] != 1:
        raise ValueError("alerts.max_per_subscription_per_day must be 1: alert_event is UNIQUE (subscription, alert_day)")
    return cfg


def compared_pkr100kg(p: prices.Price) -> Decimal:
    """The compared rate per 100 kg, unrounded: average, else mean of min / max, else the one known value."""
    if p.avg_pkr100kg is not None:
        return Decimal(str(p.avg_pkr100kg))
    if p.min_pkr100kg is not None and p.max_pkr100kg is not None:
        return (Decimal(str(p.min_pkr100kg)) + Decimal(str(p.max_pkr100kg))) / 2
    return Decimal(str(p.min_pkr100kg if p.min_pkr100kg is not None else p.max_pkr100kg))


def value_per_mann(p: prices.Price) -> int:
    """The compared value in whole rupees per mann, half up (the same rounding as render.per_mann, so the number compared
    is the number a farmer is shown)."""
    return int((compared_pkr100kg(p) * Decimal("0.4")).quantize(Decimal(1), ROUND_HALF_UP))


def crossed(value: int, threshold: int, direction: str) -> bool:
    return value > threshold if direction == "ABOVE" else value < threshold


def rearms(value: int, threshold: int, direction: str, rearm_pct: float) -> bool:
    """Back far enough past the number for the next crossing to count (file 06 §3 hysteresis)."""
    pct = Decimal(str(rearm_pct))
    if direction == "ABOVE":
        return value <= threshold * (1 - pct)
    return value >= threshold * (1 + pct)


def step(armed: bool, value: int, threshold: int, direction: str, rearm_pct: float) -> tuple[bool, bool]:
    """One evaluation of one subscription: (fire, armed after). Pure, so the hysteresis is tested without a database."""
    if armed and crossed(value, threshold, direction):
        return True, False
    if not armed and rearms(value, threshold, direction, rearm_pct):
        return False, True
    return False, armed


def subscribe(conn, user_key: str, crop_id: str, mandi_id: str, direction: str, threshold_per_mann: int, lang: str,
              to_enc: str, confirm_wamid: str, opted_in_at: datetime, as_of: datetime) -> int:
    """Store the subscription the farmer just confirmed; one with the same crop × mandi × direction is closed
    (active = false) and a new row started, so the new number has its own per-day cap and a queued alert of the old number
    is not sent. Armed unless the latest rate (stale or not) is already past the number (D-068). Returns its id."""
    p = prices.price_now(conn, crop_id, mandi_id, as_of)
    armed = p is None or not crossed(value_per_mann(p), threshold_per_mann, direction)
    with conn.transaction():
        old = [r[0] for r in conn.execute(
            "UPDATE subscription SET active = false WHERE user_key = %s AND crop_id = %s AND mandi_id = %s"
            " AND direction = %s AND active RETURNING id", (user_key, crop_id, mandi_id, direction))]
        # an alert of the old number still queued is never sent (handle_alert needs an active row): settle it, so it
        # does not stay 'queued' or count against the farmer's daily cap
        conn.execute("UPDATE alert_event SET status = 'superseded' WHERE subscription_id = ANY(%s) AND status = 'queued'",
                     (old,))
        return conn.execute(
            "INSERT INTO subscription (user_key, crop_id, mandi_id, direction, threshold_per_mann, armed, lang, to_enc,"
            " opted_in_at, confirm_wamid) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (user_key, crop_id, mandi_id, direction, threshold_per_mann, armed, lang, to_enc, opted_in_at, confirm_wamid),
        ).fetchone()[0]


def _evaluate_one(conn, sid: int, day: date, as_of: datetime, cfg: dict, out: dict) -> None:
    """One subscription in one transaction: the row is re-read and locked (FOR UPDATE), so a STOP or a new number from the
    farmer between the list and here is seen (gone / inactive → skipped), and the alert_event, its job and the
    disarm are written together."""
    with conn.transaction():
        row = conn.execute("SELECT user_key, crop_id, mandi_id, direction, threshold_per_mann, armed FROM subscription"
                           " WHERE id = %s AND active FOR UPDATE", (sid,)).fetchone()
        if row is None:
            out["gone"] += 1
            return
        user, crop, mandi, direction, threshold, armed = row
        out["subscriptions"] += 1
        p = prices.price_now(conn, crop, mandi, as_of)
        if p is None or p.stale:
            out["no_rate"] += 1
            return
        fire, armed_after = step(armed, value_per_mann(p), threshold, direction, cfg["rearm_pct"])
        if fire:
            # lock the farmer's alert rows for this day so two evaluations cannot both pass the farmer cap
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 15))", (f"alert:{user}:{day}",))
            n = conn.execute("SELECT count(*) FROM alert_event WHERE user_key = %s AND alert_day = %s"
                             " AND status NOT IN ('skipped_budget', 'superseded')", (user, day)).fetchone()[0]
            if n >= cfg["max_per_farmer_per_day"]:
                out["capped"] += 1
                return  # stays armed: it may alert on a later day
            ev = conn.execute(
                "INSERT INTO alert_event (subscription_id, user_key, alert_day, obs_id) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (subscription_id, alert_day) DO NOTHING RETURNING id", (sid, user, day, p.obs_id)).fetchone()
            if ev is None:  # already an alert today (max 1 per subscription per day)
                out["capped"] += 1
                status = conn.execute("SELECT status FROM alert_event WHERE subscription_id = %s AND alert_day = %s",
                                      (sid, day)).fetchone()[0]
                if status == "skipped_budget":
                    return  # that one was never sent (handle_alert re-armed it): stays armed for a later day
                # else this crossing is consumed: disarmed below
            else:
                job = conn.execute("INSERT INTO job (kind, user_key, payload) VALUES (%s, %s, %s) RETURNING id",
                                   (JOB_KIND, user, Jsonb({"alert_event_id": ev[0]}))).fetchone()[0]
                conn.execute("UPDATE alert_event SET job_id = %s WHERE id = %s", (job, ev[0]))
                out["alerts"] += 1
        elif armed_after and not armed:
            out["rearmed"] += 1
        if armed_after != armed:
            conn.execute("UPDATE subscription SET armed = %s WHERE id = %s", (armed_after, sid))


def evaluate(conn, day: date, as_of: datetime, log=print) -> dict:
    """Evaluate every active subscription on the rates published by as_of, for batch day `day` (the caps' day). conn must
    be in autocommit mode (each subscription is its own transaction). A re-run (same day) never adds a second alert.
    One subscription failing is logged and counted in `errors`; the others are still evaluated. Returns counts."""
    cfg = config()
    out = {"subscriptions": 0, "alerts": 0, "rearmed": 0, "capped": 0, "no_rate": 0, "gone": 0, "errors": 0}
    lag = (as_of.astimezone(prices.PKT).date() - day).days
    if not 0 <= lag <= MAX_LAG_DAYS:
        log(f"alerts: skipped, batch day {day} is {lag} days from the data clock (back-fill or future day: no alerts)")
        return out
    ids = [r[0] for r in conn.execute("SELECT id FROM subscription WHERE active ORDER BY user_key, id")]
    for sid in ids:
        try:
            _evaluate_one(conn, sid, day, as_of, cfg, out)
        except Exception as e:  # one bad row must not stop the other farmers' alerts
            out["errors"] += 1
            _log.exception("alerts: subscription %s failed (%s)", sid, type(e).__name__)
    log("alerts: " + " ".join(f"{k}={v}" for k, v in out.items()))
    return out
