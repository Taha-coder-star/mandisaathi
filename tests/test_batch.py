"""Task 12.1: batch pipeline (C13). DONE = a run completes in < 10 min; rows only for eligible series; data_health row
written (file 11). Pure parts here; the DB run needs TEST_DATABASE_URL (conftest.db). DECISIONS.md D-056."""
import functools
import hashlib
from datetime import date, datetime, time, timedelta

import numpy as np
import psycopg
import pytest

from app.migrate import migrate
from mandi import batch
from mandi.features import fs_s
from mandi.gazetteer import load_gazetteer
from mandi.ingest import loader, qc
from mandi.models import devdata, f1_lgbm
from mandi.price import is_trading_day
from scripts import make_synthetic as ms

D = date(2025, 6, 12)  # a Thursday inside the development period; D + 3 is a Sunday (no target that day)
MODEL_SHA256 = "f1a70028ca8cad6bfaa5c6a5472c82f5bdc6c99137ff2d9c92d7bcbbd28a34f9"  # D-056; a new file = a new model_version


@functools.cache
def spec():
    return ms.load_spec()


@functools.cache
def syn():
    return ms.generate(spec(), "SYN")


@functools.cache
def model():
    return f1_lgbm.LGBMQuantile.loads(batch.MODEL_FILE.read_text(encoding="utf-8"))


# --- feed -------------------------------------------------------------------------------------------------------------

def test_day_feed_is_exactly_the_rows_published_that_day():
    for day in (D, D + timedelta(3)):  # a trading day and a Sunday (only late rows of Saturday)
        got = ms.day_rows(spec(), day)
        assert got == [r for r in syn() if r["reported_at"].startswith(day.isoformat())]
    on_time = {(r["crop_id"], r["truth_mandi_id"]) for r in syn() if r["market_date"] == D.isoformat() and r["truth_late"] == "0"}
    fed = {(r["crop_id"], r["truth_mandi_id"]) for r in ms.day_rows(spec(), D) if r["market_date"] == D.isoformat()}
    assert on_time and on_time == fed
    assert all(r["market_date"] == (D + timedelta(2)).isoformat() for r in ms.day_rows(spec(), D + timedelta(3)))


def test_day_cli_writes_one_file(tmp_path):
    ms.main(["--day", "2025-06-15", "--out", str(tmp_path)])  # a Sunday: late Saturday rows only, header kept
    text = (tmp_path / "syn_day_2025-06-15.csv").read_text(encoding="utf-8")
    assert text.splitlines()[0] == ",".join(ms.HEADER)


# --- QC confirmation ----------------------------------------------------------------------------------------------------

def _series(mids, start=date(2025, 1, 1)):
    return [{"crop_id": "ONION", "mandi_id": "LAHORE", "market_date": start + timedelta(i), "avg_pkr100kg": m,
             "min_pkr100kg": m * 0.95, "max_pkr100kg": m * 1.05} for i, m in enumerate(mids)]


def test_level_move_is_confirmed_by_the_next_quote_a_typo_is_not():
    calm = [1000.0 + 5 * (i % 3) for i in range(20)]
    jump = _series(calm + [2000.0, 2010.0])
    typo = _series(calm + [10000.0, 1003.0])
    assert qc.flag(jump)[20] == {qc.ROBUST_SD} and qc.flag(jump, confirm=True)[20] == set()
    assert qc.flag(jump, confirm=True)[21] == {qc.ROBUST_SD}  # the newest quote waits for its own next day
    assert qc.flag(typo, confirm=True)[20] == {qc.ROBUST_SD}


def test_confirmation_never_clears_a_data_error():
    calm = _series([1000.0 + 5 * (i % 3) for i in range(20)] + [2000.0, 2010.0])
    calm[20]["min_pkr100kg"], calm[20]["max_pkr100kg"] = 2100.0, 1900.0  # min > max as well as the move
    assert qc.flag(calm, confirm=True)[20] == {qc.ROBUST_SD, qc.MIN_GT_MAX}


# --- features: the batch reads the same features the model was trained on --------------------------------------------

def test_batch_features_equal_the_training_panel_rows():
    issue = D + timedelta(1)
    rows = devdata.price_rows(syn(), devdata.dev_end(spec()))
    events = fs_s.spec_events(spec())
    X, _, dates = fs_s.make_xy(rows, horizons=[1], events=events, same_weekday=True)
    train = X[dates == np.datetime64(issue)]
    cut = datetime.combine(issue, time(0), fs_s.PKT)
    window = [r for r in rows if r["market_date"] >= issue - timedelta(fs_s.HISTORY_DAYS) and r["reported_at"] < cut]
    keys, F = fs_s.features_on(window, issue, events)
    col = fs_s.xy_columns(same_weekday=True)
    by_key = {(int(r[col.index("crop")]), int(r[col.index("mandi")])): r[:len(fs_s.FEATURES)] for r in train}
    code = {c: i for i, c in enumerate(fs_s.read()["crops"])}
    mcode = {m["id"]: i for i, m in enumerate(fs_s.read()["mandis"])}
    assert len(by_key) >= 30
    for (crop, mandi), f in zip(keys, F, strict=True):
        if (code[crop], mcode[mandi]) in by_key:
            np.testing.assert_allclose(f, by_key[(code[crop], mcode[mandi])], rtol=1e-12, equal_nan=True)


def test_forecast_rows_only_eligible_ordered_and_on_trading_days():
    issue = D + timedelta(1)
    rows = [r for r in devdata.price_rows(syn(), D) if r["market_date"] >= issue - timedelta(fs_s.HISTORY_DAYS)]
    eligible = {("ONION", "LAHORE"), ("TOMATO", "OKARA")}
    out = batch.forecast_rows(model(), rows, issue, eligible, fs_s.spec_events(spec()))
    assert {(r["crop_id"], r["mandi_id"]) for r in out} == eligible
    assert all(r["p10"] <= r["p50"] <= r["p90"] for r in out)
    assert all(is_trading_day(r["target_date"]) and 0 <= (r["target_date"] - issue).days < 7 for r in out)
    assert len(out) == 2 * sum(is_trading_day(issue + timedelta(k)) for k in range(7))


def test_frozen_model_file_is_the_recorded_one_and_round_trips():
    assert hashlib.sha256(batch.MODEL_FILE.read_bytes()).hexdigest() == MODEL_SHA256
    m = model()
    assert f1_lgbm.LGBMQuantile.loads(m.dumps()).dumps() == m.dumps()


def test_holdout_days_need_the_demo_flag():
    assert batch.main(["--day", "2025-12-19"]) == 2  # first holdout-year day; refused before any DB access


def test_no_day_is_the_smoke_run(capsys):
    assert batch.main([]) == 0 and "batch ok" in capsys.readouterr().out


# --- DB run -----------------------------------------------------------------------------------------------------------

def _preload(conn, lo: date, hi: date, tmp_path) -> None:
    """Load SYN rows published in [lo, hi] through the normal loader (the 'earlier batch runs')."""
    rows = [r for r in syn() if lo.isoformat() <= r["reported_at"][:10] <= hi.isoformat()]
    path = tmp_path / "pre.csv"
    sha = ms.write_csv(rows, path)
    loader.load(conn, "SYN", loader.read_syn_csv(path), sha, loader.name_resolver(conn))


@pytest.fixture
def conn(db, tmp_path):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        _preload(c, D - timedelta(fs_s.HISTORY_DAYS), D - timedelta(1), tmp_path)
        batch.requalify(c)  # the one-off `--requalify-all` pass the VM history needs (D-056)
        yield c


def test_run_writes_health_and_forecasts_only_for_eligible_series(conn):
    out = batch.run(conn, D, spec(), model(), log=lambda s: None)
    # every name in the day's feed resolves ("Ukara" is a reviewed alias since D-059), so the status is OK
    assert (out["status"], out["rejected"]) == (batch.OK, 0) and out["loaded"] > 0 and out["seconds"] < 600
    health = conn.execute("SELECT run_date, source, rows_loaded, rows_rejected, status, latest_market_date"
                          " FROM data_health").fetchall()
    assert health == [(D, "SYN", out["loaded"], 0, "OK", D)]
    eligible = set(conn.execute("SELECT crop_id, mandi_id FROM series_coverage WHERE eligible_f1").fetchall())
    got = set(conn.execute("SELECT DISTINCT crop_id, mandi_id FROM forecast").fetchall())
    assert got and got <= eligible
    thin = {m["id"] for m in spec()["mandis"] if m["thin"]}
    assert thin and not {m for _, m in got} & thin  # the thin mandis fail the coverage gate (E1, D-036)
    bad = conn.execute("SELECT count(*) FROM forecast WHERE NOT (p10 <= p50 AND p50 <= p90) OR issue_date <> %s",
                       (D + timedelta(1),)).fetchone()[0]
    assert bad == 0
    assert batch.current_run(conn) == "R-20250612"
    assert conn.execute("SELECT model_version, file_sha256 FROM model_registry").fetchall() == [("f1_v0", MODEL_SHA256)]


def test_rerun_of_a_done_day_changes_nothing(conn):
    batch.run(conn, D, spec(), model(), log=lambda s: None)
    before = conn.execute("SELECT count(*), sum(p50) FROM forecast").fetchone()
    assert batch.run(conn, D, spec(), model(), log=lambda s: None)["status"] == "already done"
    assert conn.execute("SELECT count(*), sum(p50) FROM forecast").fetchone() == before
    assert conn.execute("SELECT count(*) FROM data_health").fetchone()[0] == 1


def test_rows_published_after_the_run_day_change_no_forecast(conn, tmp_path):
    issue = D + timedelta(1)
    batch.run(conn, D, spec(), model(), log=lambda s: None)
    clean = batch.forecast_rows(model(), batch.history(conn, issue), issue, {("ONION", "LAHORE")}, fs_s.spec_events(spec()))
    _preload(conn, issue, issue + timedelta(10), tmp_path)  # the future, poisoned x5 below
    conn.execute("UPDATE price_obs SET min_pkr100kg = min_pkr100kg * 5, max_pkr100kg = max_pkr100kg * 5,"
                 " avg_pkr100kg = avg_pkr100kg * 5 WHERE reported_at >= %s", (datetime.combine(issue, time(0), fs_s.PKT),))
    hist = batch.history(conn, issue)
    assert max(r["reported_at"] for r in hist) < datetime.combine(issue, time(0), fs_s.PKT)
    assert batch.forecast_rows(model(), hist, issue, {("ONION", "LAHORE")}, fs_s.spec_events(spec())) == clean


def test_a_failed_run_keeps_nothing_and_the_previous_run_stays_current(conn, monkeypatch):
    batch.run(conn, D - timedelta(1), spec(), model(), log=lambda s: None)
    n_obs = conn.execute("SELECT count(*) FROM price_obs").fetchone()[0]
    monkeypatch.setattr(batch, "forecast_rows", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        batch.run(conn, D, spec(), model(), log=lambda s: None)
    batch.record_failure(conn, D)
    assert conn.execute("SELECT count(*) FROM price_obs").fetchone()[0] == n_obs  # D's load rolled back
    assert [s for s, in conn.execute("SELECT status FROM data_health ORDER BY id")][1:] == ["FAILED"]
    assert batch.current_run(conn) == "R-20250611"


def test_a_changed_model_file_is_refused(conn, tmp_path):
    batch.register_model(conn)
    other = tmp_path / "f1_v0.json"
    other.write_bytes(batch.MODEL_FILE.read_bytes() + b" ")
    with pytest.raises(RuntimeError, match="new file = new version"):
        batch.register_model(conn, other)


def test_qc_flags_are_written_for_the_recent_window(conn):
    batch.run(conn, D, spec(), model(), log=lambda s: None)
    rows = conn.execute("SELECT crop_id, mandi_id, market_date, avg_pkr100kg, min_pkr100kg, max_pkr100kg, outlier_flag"
                        " FROM price_obs WHERE market_date > %s ORDER BY market_date, crop_id, mandi_id",
                        (D - timedelta(2 * qc.WINDOW_DAYS),)).fetchall()
    dicts = [{"crop_id": c, "mandi_id": m, "market_date": d, "avg_pkr100kg": float(a), "min_pkr100kg": float(lo),
              "max_pkr100kg": float(hi)} for c, m, d, a, lo, hi, _ in rows]
    want = ["SUSPECT" if w else "OK" for w in qc.flag(dicts, confirm=True)]
    recent = [(r[6], w) for r, w in zip(rows, want, strict=True) if r[2] > D - timedelta(qc.WINDOW_DAYS)]
    assert recent and all(got == w for got, w in recent)


def test_live_features_match_training_except_the_confirmation_rule(conn):
    """The DB path (loader names, stored flags, confirm=True) vs the training panel on issue day D + 1. D-056 measured two
    causes of difference; D-059 removed (a), Okara's refused spelling "Ukara". The only one left is (b), the confirmation
    rule, which reaches the features only through arrivals_dev's 3-year norm."""
    issue = D + timedelta(1)
    batch.run(conn, D, spec(), model(), log=lambda s: None)  # loads D's feed, as live
    X, _, dates = fs_s.make_xy(devdata.price_rows(syn(), devdata.dev_end(spec())), horizons=[1],
                               events=fs_s.spec_events(spec()), same_weekday=True)
    cols, gaz = fs_s.FEATURES, fs_s.read()
    code = {c: i for i, c in enumerate(gaz["crops"])}
    mcode = {m["id"]: i for i, m in enumerate(gaz["mandis"])}
    train = {(int(r[cols.index("crop")]), int(r[cols.index("mandi")])): r[:len(cols)] for r in X[dates == np.datetime64(issue)]}
    keys, F = fs_s.features_on(batch.history(conn, issue), issue, fs_s.spec_events(spec()))
    exact = unexplained = 0
    for (crop, mandi), f in zip(keys, F, strict=True):
        t = train.get((code[crop], mcode[mandi]))
        if t is None:
            continue
        bad = {cols[i] for i in range(len(cols)) if not np.isclose(f[i], t[i], rtol=1e-9, equal_nan=True)}
        exact += not bad
        unexplained += bool(bad - {"arrivals_dev"})
    assert unexplained == 0 and exact >= 15


def test_zero_rows_on_a_trading_day_fails_a_quiet_sunday_does_not(conn, monkeypatch):
    monkeypatch.setattr(batch, "load_day", lambda *a: loader.LoadResult())
    with pytest.raises(RuntimeError, match="source failed"):
        batch.run(conn, D, spec(), model(), log=lambda s: None)
    sunday = D + timedelta(3)
    assert batch.run(conn, sunday, spec(), model(), log=lambda s: None)["status"] == batch.NO_DATA


def test_an_unmatched_name_in_the_feed_makes_the_day_partial(conn, monkeypatch):
    """data_health PARTIAL (D-056): a near-miss place name the matcher refuses is not loaded and is counted."""
    real = ms.day_rows

    def feed(*a, **k):
        rows = [dict(r) for r in real(*a, **k)]
        rows[0]["mandi_raw"] = "Akora"  # a real place (Akora Khattak), not a covered mandi: refused, never guessed
        return rows
    monkeypatch.setattr(ms, "day_rows", feed)
    out = batch.run(conn, D, spec(), model(), log=lambda s: None)
    assert (out["status"], out["rejected"]) == (batch.PARTIAL, 1)
    assert conn.execute("SELECT status, rows_rejected FROM data_health").fetchall() == [("PARTIAL", 1)]
