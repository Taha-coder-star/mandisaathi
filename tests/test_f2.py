"""Task 11.3 DONE: on fixture forecasts the P10 risk rule returns the nearest mandi when the gain is inside the noise;
distances are cached (a second lookup makes no OSRM call)."""
import psycopg
import pytest

from app import render
from app.migrate import migrate
from mandi.decide import distance, f2
from mandi.gazetteer import load_gazetteer

KM = {"OKARA": 5.0, "SAHIWAL": 50.0, "LAHORE": 130.0, "MULTAN": 240.0}


def fc(spread: float, lahore_p50: float = 4500.0) -> dict:
    """Okara/Sahiwal 3000 flat; Lahore higher P50 with a +-spread band; Multan (out of radius) best of all."""
    out = {}
    for d in (0, 1):
        out[("OKARA", d)] = (2900, 3000, 3100)
        out[("SAHIWAL", d)] = (2900, 3000, 3100)
        out[("LAHORE", d)] = (lahore_p50 - spread, lahore_p50, lahore_p50 + spread)
        out[("MULTAN", d)] = (9000, 9000, 9000)
    return out


def test_risk_rule_keeps_nearest_when_gain_is_inside_the_noise():
    w = f2.where_to_sell("ONION", "OKARA", 50, KM, fc(spread=900), "run1")
    lahore = next(r for r in w["rows"] if r["mandi_id"] == "LAHORE")
    assert lahore["net"] > w["rows"][0]["net"]          # better at P50 ...
    assert w["nearest_id"] == "OKARA" and w["rows"][0]["mandi_id"] == "OKARA"  # ... but not at P10: nearest stays on top
    assert "MULTAN" not in {r["mandi_id"] for r in w["rows"]}  # beyond 150 km road distance
    assert "Paas wali mandi (Okara) theek hai" in render.where_to_sell(w, "ru").text


def test_far_mandi_advised_when_gain_survives_its_p10():
    w = f2.where_to_sell("ONION", "OKARA", 50, KM, fc(spread=50), "run1")
    top = w["rows"][0]
    assert top["mandi_id"] == "LAHORE" and top["gain_vs_nearest"] > 0
    assert w["km"] == 130 and w["commission_pct"] == 6
    assert "Lahore paas wali mandi se" in render.where_to_sell(w, "ru").text


def test_equal_p10_net_is_not_a_gain():
    # the Lahore P10 at which its P10 net equals Okara's P50 net exactly: "> 0" means the nearest wins
    near = f2.net("ONION", 3000, 5, 50)
    q, cost = 50 * 0.4, f2.transport(130, 50) + f2.FEES_PKR_PER_100KG * 50 * 0.4
    p10 = (near + cost) / (q * (1 - f2.COMMISSION - f2.SPOILAGE_PER_DAY["ONION"]))
    assert f2.net("ONION", p10, 130, 50) == pytest.approx(near)
    w = f2.where_to_sell("ONION", "OKARA", 50, {"OKARA": 5, "LAHORE": 130}, {("OKARA", 0): (3000, 3000, 3000),
                         ("LAHORE", 1): (p10 - 1e-6, 4500, 5000)})
    assert w["rows"][0]["mandi_id"] == "OKARA"
    w = f2.where_to_sell("ONION", "OKARA", 50, {"OKARA": 5, "LAHORE": 130}, {("OKARA", 0): (3000, 3000, 3000),
                         ("LAHORE", 1): (p10 + 1e-3, 4500, 5000)})
    assert w["rows"][0]["mandi_id"] == "LAHORE"


def test_second_best_advised_when_best_fails_risk_rule():
    km = {"OKARA": 5, "SAHIWAL": 50, "LAHORE": 130}
    f = {("OKARA", 0): (3000, 3000, 3000), ("SAHIWAL", 0): (3500, 3550, 3600), ("LAHORE", 1): (2000, 4500, 7000)}
    w = f2.where_to_sell("ONION", "OKARA", 50, km, f)
    assert [r["mandi_id"] for r in w["rows"]] == ["SAHIWAL", "LAHORE", "OKARA"]


def test_delay_and_spoilage_boundary():
    assert (f2.delay_days(80), f2.delay_days(80.1)) == (0, 1)
    # tomato, 10 mann (4 x 100 kg) at 3000: 81 km costs one day of 4% spoilage more than 80 km, plus 1 km of pickup
    diff = f2.net("TOMATO", 3000, 80, 10) - f2.net("TOMATO", 3000, 81, 10)
    assert diff == pytest.approx(4 * 3000 * 0.04 + 90)
    # forecast is read for the arrival day: only a delay-1 forecast exists for a mandi > 80 km
    assert f2.where_to_sell("ONION", "X", 10, {"LAHORE": 130}, {("LAHORE", 0): (1, 1, 1)}) is None


def test_vehicle_choice():
    assert [f2.transport(100, m) for m in (25, 26, 125, 126, 375)] == [9000, 16000, 16000, 26000, 26000]
    assert f2.transport(100, 376) == 2 * 26000 and f2.transport(100, 10, scale=1.5) == 13500


def test_sensitivity_kwargs_change_net():
    base = f2.net("ONION", 3000, 130, 50)
    assert f2.net("ONION", 3000, 130, 50, commission=0.08) < base < f2.net("ONION", 3000, 130, 50, transport_scale=0.5)


def test_decimal_forecasts_and_no_candidates():
    from decimal import Decimal
    w = f2.where_to_sell("ONION", "OKARA", 50, {"OKARA": Decimal("5.0")}, {("OKARA", 0): tuple(map(Decimal, (1, 2, 3)))})
    assert w["rows"][0]["mandi_id"] == "OKARA"
    assert f2.where_to_sell("ONION", "OKARA", 50, {}, {}) is None


def test_pin_key_rounds_before_routing():
    assert distance.pin_key(30.80912, 73.45388) == ("PIN:30.81,73.45", 30.81, 73.45)


@pytest.fixture
def conn(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        yield c


def test_distances_cached(conn):
    calls = []

    def fake(origin, dests):
        calls.append(len(dests))
        return [(100.0 + i, 90.0) for i in range(len(dests))]

    first = distance.road_km(conn, "OKARA", (30.809, 73.454), ["LAHORE", "SAHIWAL"], fake)
    again = distance.road_km(conn, "OKARA", (30.809, 73.454), ["LAHORE", "SAHIWAL"], fake)
    assert first == again == {"LAHORE": 100.0, "SAHIWAL": 101.0} and calls == [2]
    distance.road_km(conn, "OKARA", (30.809, 73.454), ["LAHORE", "KASUR"], fake)  # only the miss is fetched
    assert calls == [2, 1]


def test_osrm_failure_is_not_cached(conn):
    def down(origin, dests):
        raise OSError("timeout")

    assert distance.road_km(conn, "OKARA", (30.809, 73.454), ["LAHORE"], down) == {}
    assert conn.execute("SELECT count(*) FROM distance").fetchone()[0] == 0


def test_seed_then_load_roundtrip(conn, tmp_path):
    p = tmp_path / "d.csv"
    n = distance.seed(conn, lambda o, d: [(50.0, 40.0)] * len(d), p)
    assert n == 4 * conn.execute("SELECT count(*) FROM mandi WHERE covered").fetchone()[0]
    assert p.read_text(encoding="utf-8").startswith("# Road distances")
    conn.execute("DELETE FROM distance")
    assert distance.load(conn, p) == n


def test_detail_matches_the_list_line_and_refuses_beyond_the_radius():
    """14.2 (D-064): the 'tafseel' card's net is the F2 list's net for that mandi; terms add up within rounding."""
    w = f2.where_to_sell("ONION", "OKARA", 50, KM, fc(spread=50), "run1")
    for r in w["rows"]:
        km = KM[r["mandi_id"]]
        d = f2.detail("ONION", "OKARA", r["mandi_id"], 50, km, fc(spread=50)[(r["mandi_id"], f2.delay_days(km))])
        assert d["net"] == r["net"]
        assert abs(d["gross"] - d["commission"] - d["transport"] - d["fees"] - d["spoilage"] - d["net"]) <= 2
    assert f2.detail("ONION", "OKARA", "MULTAN", 50, KM["MULTAN"], (9000, 9000, 9000)) is None
