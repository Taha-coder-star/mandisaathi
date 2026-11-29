"""Forecast reader (task 13.1, D-060): current run, coverage gate, h -> target day, F2's sell/arrival-day rows."""
from datetime import date, timedelta

import psycopg
import pytest

from app.migrate import migrate
from mandi import forecast
from mandi.gazetteer import load_gazetteer
from mandi.price import is_trading_day


@pytest.fixture
def conn(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        yield c


def put_run(conn, crop, mandi, issue, p50=7000, run=None, eligible=True):
    """A batch-shaped run for one series (h = 1..7, trading-day targets only) + its coverage row; returns {target: (p10,
    p50, p90)} in PKR/100 kg. run defaults to R-<issue - 1>, as mandi.batch names it."""
    conn.execute("INSERT INTO model_registry (model_version, ps_id, file_sha256) VALUES ('f1_v0', 'ps_v1', 'x')"
                 " ON CONFLICT DO NOTHING")
    conn.execute("INSERT INTO series_coverage (crop_id, mandi_id, window_days, pct_days, eligible_f1) VALUES (%s, %s, 365, 0.9, %s)"
                 " ON CONFLICT (crop_id, mandi_id, window_days) DO UPDATE SET eligible_f1 = EXCLUDED.eligible_f1",
                 (crop, mandi, eligible))
    run, rows = run or f"R-{issue - timedelta(1):%Y%m%d}", {}
    for h in range(1, 8):
        t = issue + timedelta(h - 1)
        if is_trading_day(t):
            rows[t] = (p50 - 300 - 10 * h, p50 + 5 * h, p50 + 300 + 10 * h)
            conn.execute("INSERT INTO forecast (run_id, crop_id, mandi_id, issue_date, target_date, p10, p50, p90, model_version,"
                         " ps_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'f1_v0', 'ps_v1')", (run, crop, mandi, issue, t, *rows[t]))
    return rows


def test_newest_run_and_target_is_issue_plus_h_minus_1(conn):
    put_run(conn, "ONION", "LAHORE", date(2025, 12, 2), 7000)
    rows = put_run(conn, "ONION", "LAHORE", date(2025, 12, 3), 8000)
    f = forecast.get_forecast(conn, "ONION", "LAHORE", 3)
    assert (f["run_id"], f["h"], (f["p10"], f["p50"], f["p90"])) == ("R-20251202", 3, rows[date(2025, 12, 5)])
    assert f["crop_id"] == "ONION" and f["mandi_id"] == "LAHORE" and f["reasons"] == []


def test_non_trading_target_takes_the_earlier_row_and_names_its_own_h(conn):
    rows = put_run(conn, "ONION", "LAHORE", date(2025, 12, 15))  # Mon; h = 7 is Sunday 21 Dec
    assert not is_trading_day(date(2025, 12, 21))
    f = forecast.get_forecast(conn, "ONION", "LAHORE", 7)
    assert f["h"] == 6 and (f["p10"], f["p50"], f["p90"]) == rows[date(2025, 12, 20)]


def test_sunday_issue_day_answers_from_the_first_trading_day(conn):
    rows = put_run(conn, "ONION", "LAHORE", date(2025, 12, 21))  # a Saturday run: issue day Sunday, no h = 1 row
    f = forecast.get_forecast(conn, "ONION", "LAHORE", 1)
    assert f["h"] == 2 and (f["p10"], f["p50"], f["p90"]) == rows[date(2025, 12, 22)]
    fcs, run = forecast.f2_forecasts(conn, "ONION", ["LAHORE"])
    assert run == "R-20251220" and fcs == {("LAHORE", 0): rows[date(2025, 12, 22)], ("LAHORE", 1): rows[date(2025, 12, 23)]}


def test_f2_closed_arrival_day_has_no_row(conn):
    rows = put_run(conn, "ONION", "LAHORE", date(2025, 12, 20))  # Sat sell day; a delay-1 arrival is Sunday
    assert forecast.f2_forecasts(conn, "ONION", ["LAHORE"])[0] == {("LAHORE", 0): rows[date(2025, 12, 20)]}


def test_gate_closed_no_coverage_or_no_run_is_none(conn):
    assert forecast.get_forecast(conn, "ONION", "LAHORE", 1) is None and forecast.f2_forecasts(conn, "ONION", ["LAHORE"]) == ({}, None)
    put_run(conn, "ONION", "LAHORE", date(2025, 12, 2), eligible=False)
    put_run(conn, "ONION", "OKARA", date(2025, 12, 2))
    assert forecast.get_forecast(conn, "ONION", "LAHORE", 1) is None  # rows in the run, but the gate is closed
    assert forecast.get_forecast(conn, "TOMATO", "OKARA", 1) is None  # no coverage row, no rows
    fcs, _ = forecast.f2_forecasts(conn, "ONION", ["LAHORE", "OKARA"])
    assert {m for m, _ in fcs} == {"OKARA"}
