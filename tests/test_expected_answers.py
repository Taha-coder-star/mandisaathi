"""Task 15.1 (D-066): the committed S-DEMO golden answers (demo/golden/*.json) and their generator.

The bytes are guarded by the freeze group "golden" (tests/test_freeze_hash.py); `python -m scripts.expected_answers --check`
against a restored S-DEMO database proves they regenerate. Here: their shape and the D-066 values (no DB), then the
generator's inputs and the cache-only rule on a tiny seeded database."""
import hashlib
import json
import re
from datetime import date, datetime, time, timedelta

import psycopg
import pytest

from app import render
from app.migrate import migrate
from mandi import forecast
from mandi.decide import distance, f2
from mandi.gazetteer import load_gazetteer
from mandi.price import PKT, price_now
from scripts import demo_trigger_alert as trig
from scripts import expected_answers as ea
from scripts.freeze_hash import file_sha
from tests.test_alerts import put
from tests.test_forecast import put_run

G = {n: json.loads((ea.OUT / f"{n}.json").read_text(encoding="utf-8")) for n in ea.NAMES}
DAY = date.fromisoformat(G["s1"]["price"]["market_date"])  # the S-DEMO day, read from the files (never hard-coded)


def replies(g):
    """Every reply dict in a golden file."""
    if "reply" in g:
        yield g["reply"]
    for v in [*g.get("steps", []), *(v for k, v in g.items() if k[:1] == "5")]:
        yield v["reply"]


def test_every_file_carries_the_same_metadata_and_names_itself():
    m = G["s1"]["meta"]
    assert datetime.fromisoformat(m["as_of"]).date() > DAY and re.fullmatch(r"[0-9a-f]{64}", m["dump_sha256"])
    for n, g in G.items():
        assert g["scenario"] == n
        assert g["meta"] == {"as_of": m["as_of"], "run_id": ea.run_id(DAY), "dump_tag": "s-demo", "dump_sha256": m["dump_sha256"],
                             "ps_v1_sha256": file_sha(ea.ROOT / "params/ps_v1.yaml"), "source_label": "Demo data (synthetic)",
                             "lang": "ru", "f3_outlook": "not_available (F3 offline in FYP-I, D-058)", "decision": "D-072"}


def test_every_reply_says_demo_data_except_the_silent_voice_note():
    for n, g in G.items():
        for r in replies(g):
            assert (render.SYNTH in r["text"]) != (r["text"] == G["s5"]["5c"]["reply"]["text"]), n


def test_s1_is_the_s_demo_day_lahore_onion_rate_with_buttons_after_consent():
    s1 = G["s1"]
    assert s1["consent_first_contact"] is True and s1["reply"]["buttons"] == ["F1", "F2", "ALERT"]
    p = s1["price"]
    assert (p["crop_id"], p["mandi_id"], p["market_date"], p["stale"], p["source"]) == (
        "ONION", "LAHORE", DAY.isoformat(), False, "SYN")
    lo, hi = render.rs(p["per_mann"]["min"]), render.rs(p["per_mann"]["max"])
    assert f"Rs {lo}–{hi} fi mann (40 kg) · {DAY.day} {DAY:%b}" in s1["reply"]["text"]


def f2_lists():
    return {"s2": G["s2"]["f2"], "s3a": G["s3a"]["f2"], "s3c": G["s3c"]["steps"][1]["f2"]}


def test_f2_lists_follow_the_p10_risk_rule_and_rank_the_rest_by_net():
    for n, w in f2_lists().items():
        rows = w["rows"]
        assert 1 <= len(rows) <= f2.TOP_N and all(r["km"] <= f2.RADIUS_KM for r in rows), n
        assert [r["net"] for r in rows[1:]] == sorted((r["net"] for r in rows[1:]), reverse=True), n
        assert (w["outcome"] == "NEAREST_OK") == (rows[0]["mandi_id"] == w["nearest_id"]), n
        if w["outcome"] == "FARTHER_BETTER":  # only a mandi whose P10 net beats the nearest's P50 net goes on top (±1 rounding)
            assert rows[0]["net_p10"] >= rows[0]["net"] - rows[0]["gain_vs_nearest"] - 1, n
        assert w["run_id"] == ea.run_id(DAY) and w["origin_id"] == "OKARA", n
    assert [(w["crop_id"], w["quantity_kg"]) for w in f2_lists().values()] == [("ONION", 2000), ("TOMATO", 2000), ("TOMATO", 5000)]


def test_s3b_is_position_2_of_the_s3a_list_at_h7_and_s3c_asks_then_reruns_at_125_mann():
    s3b, s3c = G["s3b"], G["s3c"]
    assert s3b["mandi_id"] == G["s3a"]["f2"]["rows"][1]["mandi_id"] and s3b["crop_id"] == "TOMATO" and s3b["h_asked"] == 7
    assert s3b["reply"]["text"].startswith(f"2 number: {render.place_name(s3b['mandi_id'], 'ru')}\n")
    ask, tap = s3c["steps"]
    assert ask["reply"]["buttons"] == ["BAG_50", "BAG_100", "BAG_OTHER"]
    assert (tap["tap"], tap["quantity_kg"], tap["quantity_mann"]) == ("BAG_50", 5000, 125.0)
    assert tap["reply"]["text"].startswith("100 bori × 50 kg = 5,000 kg = 125 mann\nTamatar · 125 mann · Okara se\n")


def test_s4_pins_the_confirmation_facts_and_s5_the_no_number_templates():
    s4, s5 = G["s4"], G["s5"]
    assert (s4["crop_id"], s4["mandi_id"], s4["direction"], s4["threshold_per_mann"], s4["threshold_pkr100kg"]) == (
        "TOMATO", "LAHORE", "ABOVE", 5500, 13750)  # D-072: 2,500 was already crossed on S-DEMO
    assert s4["message"] == "Jab Lahore mein tamatar 5500 se upar jaye to mujhe batana"
    assert s4["already_above_threshold"] is False and s4["current_rate"]["per_mann"]["max"] <= 5500
    assert s4["confirm_text_plan"] == "Tamatar · Lahore · Rs 5,500 fi mann se upar: alert lagayein? [Haan] [Nahi]"
    row, alert = s4["trigger_row"], s4["alert"]  # 16.1: the demo_trigger_alert.sh row and the one alert it causes
    assert row["qc"] == "OK" and DAY < date.fromisoformat(row["market_date"]) == datetime.fromisoformat(s4["meta"]["as_of"]).date()
    assert datetime.fromisoformat(row["reported_at"]) < datetime.fromisoformat(s4["meta"]["as_of"])
    assert row["per_mann"]["avg"] > 5500 and (alert["alerts_first_trigger"], alert["alerts_second_trigger"]) == (1, 0)
    lo, hi = render.rs(row["per_mann"]["min"]), render.rs(row["per_mann"]["max"])
    assert alert["reply"]["text"].startswith(f"Alert: Tamatar · Lahore · Rs {lo}–{hi} fi mann (40 kg) · ")
    assert alert["reply"]["text"].endswith("Rate aap ke bataye hue Rs 5,500 fi mann se upar chala gaya.")
    for k in ("5a", "5b", "5d"):
        assert not re.search(r"\d", s5[k]["reply"]["text"]), k
    assert s5["5c"]["no_stt_call"] is True and s5["5c"]["reply"]["text"] == "Awaaz nahi aayi, dobara bhejein."
    e = s5["5e"]
    assert f"{e['crop_id']}/{e['mandi_id']}" in e["gated_series"] and e["eligible"] is False and e["price"]["market_date"]
    assert e["reply"]["text"].startswith("Is mandi ka andaza dene ke liye data poora nahi; aaj ka rate ye hai:\n")


# --- the generator on a tiny seeded database ----------------------------------------------------------------------------

P50 = {"ONION": {"OKARA": 7000, "SAHIWAL": 7100, "KASUR": 7050}, "TOMATO": {"OKARA": 5000, "SAHIWAL": 5600, "FAISALABAD": 6400}}


# Fri: the delay-1 arrival day (Sat) trades. Sat (S-DEMO's shape): it is Sunday, so the load sells Monday (D-067). Either
# way KASUR and FAISALABAD (> 80 km from Okara) are candidates and every list has 3 rows.
@pytest.fixture(params=[date(2025, 12, 19), date(2025, 12, 20)], ids=["fri_issue", "sat_issue"])
def issue(request):
    return request.param


@pytest.fixture
def as_of(issue):
    return datetime.combine(issue, time(10), PKT)  # DEMO_AS_OF: the issue day's morning, after the run day's rates


@pytest.fixture
def seeded(db, issue):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        distance.load(c)
        for crop, ms in P50.items():
            for m, p in ms.items():
                put_run(c, crop, m, issue, p)
        put_run(c, "ONION", "JHANG", issue, eligible=False)
        for crop, m in (("ONION", "LAHORE"), ("TOMATO", "LAHORE"), ("ONION", "JHANG")):
            put(c, 8000, d=issue - timedelta(1), crop=crop, mandi=m)  # the run day's rate, published 18:00 that day
        yield c


def engine_f2(conn, crop, mann):
    km = dict(conn.execute("SELECT mandi_id, road_km::float FROM distance WHERE origin_key = 'OKARA' AND mandi_id = ANY(%s)",
                           (list(P50[crop]),)).fetchall())
    fcs, run = forecast.f2_forecasts(conn, crop, list(km))
    return f2.where_to_sell(crop, "OKARA", mann, km, fcs, run)


def test_generator_facts_equal_direct_engine_calls_on_the_hand_resolved_inputs(seeded, issue, as_of):
    g = ea.compute(seeded, as_of, issue - timedelta(1))
    p = price_now(seeded, "ONION", "LAHORE", as_of)
    assert g["s1"]["price"]["market_date"] == p.market_date.isoformat() and g["s1"]["reply"]["text"] == render.price(
        p, "ru", "ONION", "LAHORE").text
    for name, crop, mann, got in (("s2", "ONION", 50, g["s2"]["f2"]), ("s3a", "TOMATO", 50, g["s3a"]["f2"]),
                                  ("s3c", "TOMATO", 125, g["s3c"]["steps"][1]["f2"])):
        w = engine_f2(seeded, crop, mann)
        assert [(r["mandi_id"], r["net"], r["net_p10"]) for r in got["rows"]] == [
            (r["mandi_id"], r["net"], r["net_p10"]) for r in w["rows"]], name
        assert len(got["rows"]) == 3 and got["nearest_id"] == w["nearest_id"] == "OKARA", name
        assert max(r["km"] for r in got["rows"]) > f2.DELAY_OVER_KM, name  # a delayed (next trading day) mandi is listed
    m2 = engine_f2(seeded, "TOMATO", 50)["rows"][1]["mandi_id"]
    f = forecast.get_forecast(seeded, "TOMATO", m2, 7)
    assert (g["s3b"]["mandi_id"], g["s3b"]["forecast"]["h"], g["s3b"]["forecast"]["per_mann"]["p50"]) == (
        m2, f["h"], render.per_mann(f["p50"]))
    assert g["s5"]["5e"]["gated_series"] == ["ONION/JHANG"] and g["s5"]["5e"]["price"]["mandi_id"] == "JHANG"
    t = trig.plan_row(price_now(seeded, "TOMATO", "LAHORE", as_of), issue - timedelta(1), as_of, ea.ALERT_PER_MANN)
    assert g["s4"]["trigger_row"]["pkr100kg"]["avg"] == ea._money(t.avg_pkr100kg)
    assert g["s4"]["alert"]["reply"]["text"] == render.alert_text(t.price(), "ABOVE", ea.ALERT_PER_MANN, "ru").text


def test_an_s4_number_already_crossed_fails_instead_of_freezing_a_disarmed_demo(seeded, issue, as_of):
    seeded.execute("UPDATE price_obs SET avg_pkr100kg = 14000, max_pkr100kg = 14100 WHERE crop_id = 'TOMATO'")
    with pytest.raises(AssertionError, match="already crossed"):
        ea.compute(seeded, as_of, issue - timedelta(1))


def test_a_distance_cache_miss_fails_loudly_instead_of_calling_osrm(seeded, issue, as_of):
    seeded.execute("DELETE FROM distance WHERE origin_key = 'OKARA' AND mandi_id = 'SAHIWAL'")
    with pytest.raises(RuntimeError, match="distance cache miss"):
        ea.compute(seeded, as_of, issue - timedelta(1))


def test_cli_needs_demo_as_of_and_refuses_a_db_that_is_not_the_given_day(seeded, issue, as_of, monkeypatch, tmp_path):
    monkeypatch.delenv("DEMO_AS_OF", raising=False)
    with pytest.raises(SystemExit, match="set DEMO_AS_OF"):
        ea.demo_as_of()
    monkeypatch.setenv("DEMO_AS_OF", "2025-12-20T10:00")
    assert ea.demo_as_of().isoformat() == "2025-12-20T10:00:00+05:00"  # PKT, mandi.price.clock()'s parse
    g, run = ea.compute(seeded, as_of, issue - timedelta(1)), seeded.execute("SELECT max(run_id) FROM forecast").fetchone()[0]
    day = datetime.strptime(run, "R-%Y%m%d").date()
    assert day == issue - timedelta(1) and ea.check_db(seeded, g, day) is None  # the S-DEMO state of `day`
    with pytest.raises(SystemExit, match=f"newest run {run}, want {ea.run_id(day + timedelta(1))}"):
        ea.check_db(seeded, g, day + timedelta(1))
    seeded.execute("UPDATE price_obs SET market_date = market_date - 1 WHERE crop_id = 'ONION' AND mandi_id = 'LAHORE'")
    with pytest.raises(SystemExit, match="S1 rate"):  # right run, but the S1 rate is not `day`'s
        ea.check_db(seeded, ea.compute(seeded, as_of, issue - timedelta(1)), day)
    (tmp_path / "d.dump").write_bytes(b"x\r\n")
    assert ea.dump_sha256(tmp_path / "d.dump") == hashlib.sha256(b"x\r\n").hexdigest()  # raw bytes, no CRLF folding
