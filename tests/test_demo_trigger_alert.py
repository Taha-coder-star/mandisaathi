"""Task 16.1 (D-072): scenario 4's trigger (scripts/demo_trigger_alert.py) on a throwaway database shaped like S-DEMO.

DONE condition (file 11, 16.1; file 10 sc. 4): exactly 1 alert delivered, 0 duplicates, the alert's numbers equal the
loaded row, the opt-in number starts armed, and the row went through ingest → QC → C14. STOP is covered by test_alerts.
"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import psycopg
import pytest

from app import crypto, render
from app.migrate import migrate
from mandi import alerts
from mandi.gazetteer import load_gazetteer
from mandi.price import PKT, is_trading_day, price_now
from scripts import demo_trigger_alert as trig
from tests.test_alerts import events, farmer, put, run_jobs
from tests.test_handlers import ENC_KEY, NUMBER, StubGateway

DAY = date(2026, 1, 13)                    # the S-DEMO load day (a Tuesday)
AS_OF = datetime.combine(DAY + timedelta(1), time(10), PKT)  # DEMO_AS_OF: the next morning
T = trig.DEMO_ALERT_PER_MANN
LAST_100KG = 12118                          # Rs 4,847 fi mann, S-DEMO's Lahore tomato level (D-066)


@pytest.fixture
def conn(db, monkeypatch):
    """A migrated throwaway database with the gazetteer loaded (as tests/test_alerts.py)."""
    migrate(db)
    monkeypatch.setenv("WA_NUMBER_ENC_KEY", ENC_KEY)
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        yield c


@pytest.fixture
def gw(monkeypatch):
    return StubGateway(monkeypatch)


def history(conn, level=LAST_100KG):
    """20 trading days of Lahore tomato up to DAY, ±1% around the level (enough for QC's 28-day rule to apply)."""
    d, n = DAY, 0
    while n < 20:
        if is_trading_day(d):
            put(conn, level * (1 + (n % 3 - 1) / 100) if n else level, d=d)
            n += 1
        d -= timedelta(1)


def opt_in(conn, user="US.A"):
    farmer(conn, user)
    to = crypto.encrypt(ENC_KEY, NUMBER)
    return alerts.subscribe(conn, user, "TOMATO", "LAHORE", "ABOVE", T, "ru", to, "wamid.OPTIN", AS_OF, AS_OF)


def trigger(conn):
    return trig.trigger(conn, DAY, AS_OF, T, log=lambda s: None)


def test_the_days_and_the_number_fit_s_demo():
    assert is_trading_day(DAY) and is_trading_day(AS_OF.date())
    assert render.per_mann(LAST_100KG) < T  # the opt-in starts armed (D-072); 2,500 was already crossed (D-066)


def test_scenario_4_one_alert_with_the_loaded_rows_numbers_then_none_on_a_second_trigger(conn, gw):
    history(conn)
    sid = opt_in(conn)
    assert conn.execute("SELECT armed FROM subscription WHERE id = %s", (sid,)).fetchone()[0] is True
    out = trigger(conn)
    assert out["alerts"] == 1 and out["errors"] == 0
    row, obs = out["row"], out["obs_id"]
    assert (row.market_date, row.reported_at) == (AS_OF.date(), AS_OF - timedelta(minutes=30))
    stored = conn.execute("SELECT min_pkr100kg, max_pkr100kg, avg_pkr100kg, outlier_flag, source, raw_ref FROM price_obs"
                          " WHERE obs_id = %s", (obs,)).fetchone()
    assert stored == (row.min_pkr100kg, row.max_pkr100kg, row.avg_pkr100kg, "OK", "SYN", trig.RAW_REF)
    assert price_now(conn, "TOMATO", "LAHORE", AS_OF).obs_id == obs  # published by DEMO_AS_OF: the bot now shows it
    run_jobs(conn)
    expected = render.alert_text(row.price(obs), "ABOVE", T, "ru").text
    assert [body for _, body in gw.sends] == [expected]
    assert f"Rs {T:,} fi mann se upar" in expected and f"{AS_OF.day} {AS_OF:%b}" in expected
    assert trigger(conn)["alerts"] == 0  # the operator triggers again the same day
    run_jobs(conn)
    assert len(gw.sends) == 1 and events(conn) == [("sent", "text", obs)]
    assert conn.execute("SELECT count(*) FROM price_obs WHERE raw_ref = %s", (trig.RAW_REF,)).fetchone()[0] == 1


def test_the_row_is_the_last_row_scaled_to_4_percent_over_the_number():
    last = alerts_price(Decimal("11403.19"), Decimal("12832.56"), Decimal("12117.88"))  # S-DEMO's 11 Dec row
    row = trig.plan_row(last, DAY, AS_OF, T)
    assert row.avg_pkr100kg == Decimal("14300.00") and trig.per_mann(row.avg_pkr100kg) == 5720
    k = row.avg_pkr100kg / last.avg_pkr100kg
    assert abs(row.min_pkr100kg - last.min_pkr100kg * k) < 1 and abs(row.max_pkr100kg - last.max_pkr100kg * k) < 1
    assert alerts.crossed(alerts.value_per_mann(row.price()), T, "ABOVE")


def alerts_price(lo, hi, avg, d=DAY, stale=False):
    from mandi.price import Price
    return Price(1, "TOMATO", "LAHORE", "SYN", None, d, lo, hi, avg, 3 if stale else 0, stale)


@pytest.mark.parametrize("last, as_of, match", [
    (alerts_price(None, None, Decimal(T * 2.5 + 10)), AS_OF, "already above"),        # avg past the number
    (alerts_price(Decimal(13000), Decimal(T * 2.5 + 10), Decimal(13100)), AS_OF, "already above"),  # max past it
    (alerts_price(None, None, Decimal(12000)), AS_OF - timedelta(days=1), "not after the S-DEMO day"),
    (alerts_price(None, None, Decimal(12000), d=DAY - timedelta(5), stale=True), AS_OF, "is stale"),
    (alerts_price(None, None, Decimal(12000), d=date(2026, 1, 10)), datetime(2026, 1, 11, 10, tzinfo=PKT),
     "not a trading day"),  # a Sunday
])
def test_plan_row_refuses_what_could_not_fire(last, as_of, match):
    with pytest.raises(ValueError, match=match):
        trig.plan_row(last, last.market_date if match != "is stale" else DAY, as_of, T)


def test_a_closed_s_demo_day_uses_the_last_trading_days_rate():
    sat, sun, mon = date(2026, 1, 10), date(2026, 1, 11), datetime(2026, 1, 12, 9, tzinfo=PKT)  # a Sunday S-DEMO day
    row = trig.plan_row(alerts_price(None, None, Decimal(12000), d=sat), sun, mon, T)
    assert row.market_date == mon.date() and row.reported_at == mon - timedelta(minutes=30)


def test_a_row_qc_would_flag_is_left_suspect_and_alerts_nobody(conn, gw, monkeypatch):
    history(conn)
    opt_in(conn)
    monkeypatch.setattr(trig, "ABOVE_PCT", Decimal("0.80"))  # Rs 9,900 fi mann: far outside the 28-day band
    with pytest.raises(RuntimeError, match="QC flagged"):
        trigger(conn)
    assert conn.execute("SELECT outlier_flag FROM price_obs WHERE raw_ref = %s", (trig.RAW_REF,)).fetchone()[0] == "SUSPECT"
    assert events(conn) == [] and gw.sends == []


def test_cli_needs_demo_as_of(monkeypatch, capsys):
    monkeypatch.delenv("DEMO_AS_OF", raising=False)
    assert trig.main(["--day", DAY.isoformat()]) == 1
    assert "DEMO_AS_OF is not set" in capsys.readouterr().err


def test_a_second_run_just_after_midnight_still_reads_the_s_demo_days_rate_not_the_trigger_row(conn, gw):
    history(conn)
    opt_in(conn)
    early = datetime.combine(DAY + timedelta(1), time(0, 10), PKT)  # the row is reported 23:40 on the S-DEMO day
    assert trig.trigger(conn, DAY, early, T, log=lambda s: None)["alerts"] == 1
    assert trig.trigger(conn, DAY, early, T, log=lambda s: None)["alerts"] == 0  # no "already above" refusal
