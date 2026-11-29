"""Task 12.2 E5 (F2 backtest; D-057). Toy fixtures where the right answer is known, plus the coverage gate vs its SQL."""
from datetime import date, timedelta

import psycopg
import pytest

from app.migrate import migrate
from mandi import price
from mandi.decide import e5, f2
from mandi.gazetteer import load_gazetteer
from mandi.ingest import loader
from mandi.models import devdata
from scripts import make_synthetic as ms
from scripts.score_e5 import scenarios, score

T = date(2025, 6, 11)  # Wednesday; T + 1 is a trading day
KMS = {"OKARA": 0.0, "SAHIWAL": 38.6, "LAHORE": 130.0}  # from OKARA (data/distance_cache.csv)
Q100 = 50 * f2.MANN_KG / 100


def _run(fc, last, realised, eligible=None, days=(T,), **kw):
    ok = eligible or (lambda t: {("ONION", m) for m in KMS})
    return e5.units("ONION", "OKARA", days, KMS, lambda m, t, h: fc.get((m, h)), lambda m, t: last.get(m), ok, realised, **kw)


def test_far_mandi_inside_the_noise_is_not_advised_and_gains_are_realised_nets():
    # Lahore's P50 is clearly higher but its P10 is not: the risk rule keeps the nearest (OKARA, 0 km)
    fc = {("OKARA", 1): (9000, 10000, 11000), ("SAHIWAL", 1): (9000, 10050, 11000), ("LAHORE", 2): (8000, 11500, 13000)}
    last = {"OKARA": 10000, "SAHIWAL": 10050, "LAHORE": 11600}
    realised = {("ONION", "OKARA", T): 10000.0, ("ONION", "SAHIWAL", T): 10000.0, ("ONION", "LAHORE", T + timedelta(1)): 12000.0}
    (u,) = _run(fc, last, realised)
    assert u["choice"] == {"PROP": "OKARA", "NEAREST": "OKARA", "YESTERDAY_BEST": "LAHORE"}
    want = f2.net("ONION", 12000.0, 130.0, 50) / Q100
    assert u["gain"]["YESTERDAY_BEST"] == pytest.approx(want)
    assert u["gain"]["PROP"] == u["gain"]["NEAREST"] == pytest.approx(f2.net("ONION", 10000.0, 0.0, 50) / Q100)


def test_a_clear_gain_is_advised():
    fc = {("OKARA", 1): (9900, 10000, 10100), ("SAHIWAL", 1): (11500, 11600, 11700), ("LAHORE", 2): (9000, 9500, 10000)}
    last = {"OKARA": 10000, "SAHIWAL": 11600, "LAHORE": 9500}
    realised = {("ONION", m, d): 10000.0 for m in KMS for d in (T, T + timedelta(1))} | {("ONION", "SAHIWAL", T): 11000.0}
    (u,) = _run(fc, last, realised)
    assert u["choice"]["PROP"] == "SAHIWAL"
    assert u["gain"]["PROP"] - u["gain"]["NEAREST"] == pytest.approx(
        (f2.net("ONION", 11000.0, 38.6, 50) - f2.net("ONION", 10000.0, 0.0, 50)) / Q100)


def test_missing_realised_price_drops_the_unit_for_all_three():
    fc = {("OKARA", 1): (9900, 10000, 10100), ("SAHIWAL", 1): (11500, 11600, 11700)}
    last = {"OKARA": 10000, "SAHIWAL": 11600}
    (u,) = _run(fc, last, {("ONION", "OKARA", T): 10000.0})  # SAHIWAL (PROP and YESTERDAY-BEST) has no quote
    assert u["skip"] == "no_realised" and "gain" not in u


def test_candidates_need_eligibility_a_forecast_and_a_trading_arrival_day():
    sat = date(2025, 6, 14)  # Lahore (130 km) would arrive on Sunday
    fc = {("OKARA", 1): (9900, 10000, 10100), ("SAHIWAL", 1): (9900, 10000, 10100), ("LAHORE", 2): (20000, 21000, 22000)}
    last = {m: 10000 for m in KMS}
    realised = {("ONION", m, sat): 10000.0 for m in KMS}
    (u,) = _run(fc, last, realised, days=(sat,))
    assert "LAHORE" not in u["choice"].values()
    (v,) = _run(fc, last, realised, eligible=lambda t: {("ONION", "SAHIWAL")}, days=(sat,))
    assert set(v["choice"].values()) == {"SAHIWAL"}  # OKARA not eligible: Sahiwal is the nearest candidate
    (w,) = _run({}, last, realised, days=(sat,))
    assert w["skip"] == "no_candidate"


def test_score_is_the_paired_mean_with_a_bootstrap_ci():
    recs = [{"crop": "ONION", "day": T + timedelta(i), "choice": {"PROP": "SAHIWAL" if i % 2 else "OKARA", "NEAREST": "OKARA",
             "YESTERDAY_BEST": "OKARA"}, "gain": {"PROP": 10.0 + (i % 2) * 4, "NEAREST": 10.0, "YESTERDAY_BEST": 9.0}}
            for i in range(40)]
    rows = score(recs, {"block_days": 10, "n_boot": 200, "seed": 0})
    r = next(r for r in rows if r["crop"] == "ALL" and r["comparison"] == "PROP-NEAREST")
    assert r["mean_gain"] == pytest.approx(2.0) and r["ci_lo"] <= 2.0 <= r["ci_hi"]
    assert r["share_prop_not_nearest"] == 0.5 and r["gain_when_prop_differs"] == pytest.approx(4.0)


def test_sensitivity_grid_is_one_factor_at_a_time():
    import yaml

    from mandi.models import f1eval
    s = scenarios(yaml.safe_load(f1eval.PARAMS.read_text(encoding="utf-8"))["f2"])
    assert [n for n, _ in s] == ["base", "transport x0.5", "transport x1.5", "commission 4%", "commission 8%",
                                 "spoilage x0.5", "spoilage x2"]
    assert sum(kw != s[0][1] for _, kw in s) == 6


def test_coverage_gate_equals_the_price_service_sql(db, tmp_path):
    spec = ms.load_spec()
    syn = ms.generate(spec, "SYN")
    lo, hi = date(2024, 5, 1), date(2025, 6, 20)
    feed = [r for r in syn if lo.isoformat() <= r["market_date"] <= hi.isoformat()]
    path = tmp_path / "cov.csv"
    sha = ms.write_csv(feed, path)
    migrate(db)
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        aliases = {**loader.MANDI_ALIASES, "OKARA": ("Ukara",)}  # load every row, so both sides see the same data
        loader.load(c, "SYN", loader.read_syn_csv(path), sha,
                    loader.make_matcher([(m["id"], m["name_en"]) for m in spec["mandis"]], aliases))
        rows = [r for r in devdata.price_rows(syn, hi) if r["market_date"] >= lo]
        for r in rows:
            r["outlier_flag"] = "OK"  # the DB rows were loaded unflagged; compare like with like
        cov = e5.Coverage(rows)
        for t in (date(2025, 5, 13), date(2025, 6, 2), date(2025, 6, 21)):
            price.refresh_coverage(c, t)
            sql = set(c.execute("SELECT crop_id, mandi_id FROM series_coverage WHERE eligible_f1").fetchall())
            assert cov.eligible(t) == sql and len(sql) >= 30, t
