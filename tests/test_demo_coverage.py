"""Task 14.3 (D-065): S-DEMO coverage check on fixture rows, and the one data clock (DEMO_AS_OF)."""
from datetime import date, datetime, timedelta

import psycopg
import pytest

from app.migrate import migrate
from mandi import price
from mandi.decide import distance
from mandi.gazetteer import load_gazetteer
from mandi.normalise import _now_pkt
from scripts.check_demo_coverage import CROPS, check

DAY = date(2026, 12, 11)
GOOD = ("LAHORE", "OKARA", "SAHIWAL", "KASUR", "PAKPATTAN")


@pytest.fixture
def conn(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        distance.load(c)
        yield c


def put(conn, day=DAY, eligible=GOOD, gated=("JHANG",), run_rows=True):
    """A batch-shaped DB: one SYN quote on `day`, coverage rows, and run R-<day> (one row per eligible series)."""
    conn.execute("INSERT INTO price_obs (source, mandi_id, crop_id, market_date, reported_at, avg_pkr100kg, unit_raw,"
                 " value_raw, raw_ref, raw_sha256) VALUES ('SYN', 'LAHORE', 'ONION', %s, %s, 7000, 'PKR/100kg', 7000, 't',"
                 " 'h')", (day, datetime.combine(day, datetime.min.time(), price.PKT) + timedelta(hours=18)))
    conn.execute("INSERT INTO model_registry (model_version, ps_id, file_sha256) VALUES ('f1_v0', 'ps_v1', 'x')"
                 " ON CONFLICT DO NOTHING")
    for crop in CROPS:
        for m, ok in [*((m, True) for m in eligible), *((m, False) for m in gated)]:
            conn.execute("INSERT INTO series_coverage (crop_id, mandi_id, window_days, pct_days, eligible_f1)"
                         " VALUES (%s, %s, 365, 0.9, %s)", (crop, m, ok))
            if ok and run_rows:
                conn.execute("INSERT INTO forecast (run_id, crop_id, mandi_id, issue_date, target_date, p10, p50, p90,"
                             " model_version, ps_id) VALUES (%s, %s, %s, %s, %s, 1, 2, 3, 'f1_v0', 'ps_v1')",
                             (f"R-{day:%Y%m%d}", crop, m, day + timedelta(1), day + timedelta(1)))


def test_passes_and_prints_scenario_2(conn):
    put(conn)
    lines = []
    assert check(conn, DAY, out=lines.append) == []
    s2 = next(x for x in lines if x.startswith("scenario 2"))
    assert s2.index("OKARA 0 km") < s2.index("SAHIWAL") < s2.index("PAKPATTAN") < s2.index("KASUR") < s2.index("LAHORE")


def test_fails_on_thin_crop_missing_must_mandi_no_gated_series(conn):
    put(conn, eligible=("LAHORE", "OKARA", "KASUR", "PAKPATTAN"), gated=())
    bad = check(conn, out=lambda _: None)
    assert any("ONION: 4 eligible" in b and "SAHIWAL" in b for b in bad)
    assert any("no gated series" in b for b in bad)


def test_fails_when_coverage_is_stale_or_not_the_expected_day(conn):
    put(conn, run_rows=False)  # a newer quote than the newest run: coverage was not refreshed for it
    assert any("not current" in b for b in check(conn, out=lambda _: None))
    assert any("expected 2026-12-12" in b for b in check(conn, DAY + timedelta(1), out=lambda _: None))


def test_fails_on_distance_cache_gap(conn):
    put(conn, eligible=(*GOOD, "VEHARI"))
    conn.execute("DELETE FROM distance WHERE origin_key = 'KASUR' AND mandi_id = 'VEHARI'")
    assert any("KASUR->VEHARI" in b for b in check(conn, out=lambda _: None))


def test_one_data_clock_honours_demo_as_of(monkeypatch):
    monkeypatch.setenv("DEMO_AS_OF", "2026-12-12T10:00")  # no offset: read as PKT
    t = price.clock()
    assert t.tzinfo is not None and t.isoformat() == "2026-12-12T10:00:00+05:00"
    assert _now_pkt(None) == date(2026, 12, 12)  # the parser's "today" follows the same clock
    monkeypatch.setenv("DEMO_AS_OF", "2026-12-12T03:00:00+00:00")
    assert price.clock().isoformat() == "2026-12-12T08:00:00+05:00"
    monkeypatch.delenv("DEMO_AS_OF")
    assert abs((price.clock() - datetime.now(price.PKT)).total_seconds()) < 5
