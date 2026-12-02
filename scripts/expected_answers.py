"""Task 15.1 (D-066, D-067; s4 trigger row and alert: 16.1, D-072): golden answers for the FYP-I demo scenarios 1-5
(file 03 §7, file 10 §4-5).

  DEMO_AS_OF=<iso> python -m scripts.expected_answers --day <last-load-day> --dump <sdemo.dump> [--check]
      write demo/golden/*.json from the restored S-DEMO database; --check recomputes and compares with the committed
      files byte for byte (exit 1 on a diff)

The S-DEMO day is ONE parameter (CLAUDE.md demo-date rule): --day gives the frozen run R-<day> and the S1 rate date;
as_of is DEMO_AS_OF read by mandi.price.clock(), the bot's own clock (unset = exit); the dump's sha256 goes into meta.

DATABASE_URL = the S-DEMO dump restored the scripts/demo_reset.sh way (fresh DB, migrate, per-user tables truncated,
distance cache loaded). Facts come from DIRECT engine calls with the inputs resolved here by hand (crop, mandi, origin,
mann, h, as_of), never from app.handlers: M4 (15.4) compares the bot's reply facts with these files, so they must not be
the bot's own output. The rendered text is kept as a secondary field. Distances come from the cache only: a miss raises.
The golden files are hash-guarded as the freeze group "golden" (scripts/freeze_hash.py, D-066).
"""
import argparse
import hashlib
import json
import os
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import psycopg

from app import render
from app.speech import SILENT_TEXT
from mandi import forecast
from mandi.decide import distance, f2
from mandi.price import clock, price_now
from scripts import demo_trigger_alert as trig
from scripts.freeze_hash import file_sha

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo" / "golden"
NAMES = ("s1", "s2", "s3a", "s3b", "s3c", "s4", "s5")
BAG_KG, BORI = 50, 100  # file 10 sc. 3c (100 bori, [50 kg] tap)
ALERT_PER_MANN = trig.DEMO_ALERT_PER_MANN  # sc. 4: 5500 se upar (D-072; file 10 says 2500, already crossed on S-DEMO)
GATED_5E = ("ONION", "JHANG")  # 5e's series: a plain name ("khan" in D.G. Khan is an ambiguous alias), fresh rate on the S-DEMO day


def no_fetch(origin, dests):
    """Golden answers never call OSRM. RuntimeError is not one of the errors distance.road_km swallows."""
    raise RuntimeError(f"distance cache miss for {len(dests)} mandi(s) from {origin}: load the cache (demo_reset.sh step 4)")


def _money(v):
    return None if v is None else str(Decimal(v).quantize(Decimal("0.01")))


def _price(p) -> dict | None:
    if p is None:
        return None
    lo, hi, avg = p.min_pkr100kg, p.max_pkr100kg, p.avg_pkr100kg
    return {"crop_id": p.crop_id, "mandi_id": p.mandi_id, "source": p.source, "market_date": p.market_date.isoformat(),
            "age_trading_days": p.age, "stale": p.stale,
            "pkr100kg": {"min": _money(lo), "max": _money(hi), "avg": _money(avg)},
            "per_mann": {"min": lo and render.per_mann(lo), "max": hi and render.per_mann(hi), "avg": avg and render.per_mann(avg)}}


def _band(p10, p50, p90) -> dict:
    return {"pkr100kg": {"p10": _money(p10), "p50": _money(p50), "p90": _money(p90)},
            "per_mann": {"p10": render.per_mann(p10), "p50": render.per_mann(p50), "p90": render.per_mann(p90)}}


def _forecast(f: dict) -> dict:
    return {"crop_id": f["crop_id"], "mandi_id": f["mandi_id"], "h": f["h"], "run_id": f["run_id"], "reasons": f["reasons"],
            **_band(f["p10"], f["p50"], f["p90"])}


def _f2(conn, crop: str, origin: str, quantity_kg: int) -> dict:
    """F2 from engine calls, the same sequence as a WHERE_TO_SELL answer: origin coords, cached road km, run forecasts."""
    lat, lon = conn.execute("SELECT lat, lon FROM place WHERE place_id = %s", (origin,)).fetchone()
    km = distance.candidates(conn, crop, origin, (lat, lon), fetch=no_fetch)
    eligible = {m for (m,) in conn.execute("SELECT mandi_id FROM series_coverage WHERE crop_id = %s AND eligible_f1", (crop,))}
    assert set(km) == eligible, f"distance cache does not cover every eligible {crop} mandi"
    fcs, run = forecast.f2_forecasts(conn, crop, list(km))
    w = f2.where_to_sell(crop, origin, quantity_kg / f2.MANN_KG, km, fcs, run)
    assert w is not None, f"no F2 candidate for {crop} from {origin}"
    rows = [{**{k: r[k] for k in ("mandi_id", "km", "net", "net_p10", "gain_vs_nearest")}, **_band(r["p10"], r["p50"], r["p90"])}
            for r in w["rows"]]
    return {"crop_id": crop, "origin_id": origin, "quantity_kg": quantity_kg, "quantity_mann": quantity_kg / f2.MANN_KG,
            "radius_km": f2.RADIUS_KM, "nearest_id": w["nearest_id"],
            "outcome": "NEAREST_OK" if w["rows"][0]["mandi_id"] == w["nearest_id"] else "FARTHER_BETTER",
            "transport_per_mann": w["transport_per_mann"], "km": w["km"], "commission_pct": w["commission_pct"],
            "run_id": w["run_id"], "rows": rows}, w


def _reply(r: render.Reply) -> dict:
    return {"text": r.text, "buttons": [b["id"] for b in r.buttons or []]}


def compute(conn, as_of: datetime, day: date) -> dict[str, dict]:
    """{name: golden dict without meta}. Pure engine calls; raises on a cache miss or a missing answer."""
    out = {}
    p = price_now(conn, "ONION", "LAHORE", as_of)
    out["s1"] = {"message": "Lahore mein pyaz ka aaj ka rate kya hai?", "intent": "PRICE_NOW", "crop_id": "ONION",
                 "mandi_id": "LAHORE", "consent_first_contact": True, "price": _price(p),
                 "reply": _reply(render.price(p, "ru", "ONION", "LAHORE"))}

    s2, w2 = _f2(conn, "ONION", "OKARA", 50 * f2.MANN_KG)
    out["s2"] = {"message": "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?", "input": "voice",
                 "intent": "WHERE_TO_SELL", "f2": s2, "reply": _reply(render.where_to_sell(w2, "ru"))}

    s3a, w3a = _f2(conn, "TOMATO", "OKARA", 50 * f2.MANN_KG)
    out["s3a"] = {"message": "Aur tamatar?", "intent": "WHERE_TO_SELL", "f2": s3a, "reply": _reply(render.where_to_sell(w3a, "ru"))}

    m2 = s3a["rows"][1]["mandi_id"]  # position 2 of the 3a list, taken from the computed list, not from follow-up state
    f = forecast.get_forecast(conn, "TOMATO", m2, 7)  # agle hafte = h 7 (D-020)
    inner = render.forecast(f, "ru") if f else render.no_forecast(price_now(conn, "TOMATO", m2, as_of), "ru", "TOMATO", m2)
    out["s3b"] = {"message": "2 number wali mandi ka agle hafte ka andaza?", "intent": "FORECAST", "position": 2,
                  "crop_id": "TOMATO", "mandi_id": m2, "h_asked": 7, "eligible": f is not None,
                  "forecast": f and _forecast(f), "reply": _reply(render.ref_echo(2, m2, inner, "ru"))}

    kg = BORI * BAG_KG
    s3c, w3c = _f2(conn, "TOMATO", "OKARA", kg)
    echo = render.bori_echo(BORI, BAG_KG, kg, render.where_to_sell(w3c, "ru"), "ru")
    out["s3c"] = {"message": "Nahi, 100 bori hain", "steps": [
        {"step": "ask_bag_weight", "reply": _reply(render.clarify("quantity_unit", "ru"))},
        {"step": "tap", "tap": "BAG_50", "bori": BORI, "bag_kg": BAG_KG, "quantity_kg": kg, "quantity_mann": kg / f2.MANN_KG,
         "intent": "WHERE_TO_SELL", "f2": s3c, "reply": _reply(echo)}]}

    p4 = price_now(conn, trig.CROP, trig.MANDI, as_of)
    now = _price(p4)
    assert now is not None and now["per_mann"]["max"] <= ALERT_PER_MANN, "S4 number already crossed: opt-in starts disarmed"
    row = trig.plan_row(p4, day, as_of, ALERT_PER_MANN)  # the demo_trigger_alert.sh row (16.1, D-072)
    why = trig.qc_reasons(conn, row)
    assert not why, f"the S4 trigger row would be SUSPECT ({why}): no alert"
    lim = f"Rs {ALERT_PER_MANN:,}"
    out["s4"] = {"message": f"Jab Lahore mein tamatar {ALERT_PER_MANN} se upar jaye to mujhe batana", "intent": "ALERT",
                 "crop_id": trig.CROP, "mandi_id": trig.MANDI, "direction": trig.DIRECTION, "threshold_per_mann": ALERT_PER_MANN,
                 "threshold_pkr100kg": ALERT_PER_MANN * 100 // f2.MANN_KG,
                 "confirm_text_plan": f"Tamatar · Lahore · {lim} fi mann se upar: alert lagayein? [Haan] [Nahi]",
                 "confirm_buttons_plan": ["Haan", "Nahi"], "current_rate": now, "already_above_threshold": False,
                 "trigger_row": {"market_date": row.market_date.isoformat(), "reported_at": row.reported_at.isoformat(),
                                 "qc": "OK", "pkr100kg": {k: _money(getattr(row, f"{k}_pkr100kg")) for k in ("min", "max", "avg")},
                                 "per_mann": {k: render.per_mann(getattr(row, f"{k}_pkr100kg")) for k in ("min", "max", "avg")}},
                 "alert": {"alerts_first_trigger": 1, "alerts_second_trigger": 0, "channel": "text",
                           "reply": _reply(render.alert_text(row.price(), trig.DIRECTION, ALERT_PER_MANN, "ru"))}}

    crop, m = GATED_5E
    gated = [f"{c}/{mm}" for c, mm in conn.execute("SELECT crop_id, mandi_id FROM series_coverage WHERE NOT eligible_f1"
                                                    " ORDER BY crop_id, mandi_id")]
    assert f"{crop}/{m}" in gated and forecast.get_forecast(conn, crop, m, 7) is None, "5e series is not gated"
    p5e = price_now(conn, crop, m, as_of)
    cov, scope = render.out_of_coverage("ru"), render.out_of_scope("ru")
    out["s5"] = {
        "5a": {"message": "Multan mein kapas ka rate?", "outcome": "OUT_OF_COVERAGE", "template": "out_of_coverage",
               "has_number": False, "reply": _reply(cov)},
        "5b": {"message": "Hyderabad mein pyaz?", "outcome": "OUT_OF_COVERAGE", "template": "out_of_coverage",
               "has_number": False, "reply": _reply(cov)},
        "5c": {"message": "(silent 3 s voice note)", "outcome": "SILENT", "template": "speech.SILENT_TEXT", "no_stt_call": True,
               "reply": {"text": SILENT_TEXT, "buttons": []}},
        "5d": {"message": "Fertilizer kab daalun?", "outcome": "OUT_OF_SCOPE", "template": "out_of_scope", "has_number": False,
               "reply": _reply(scope)},
        "5e": {"message": "Jhang mein pyaz ka agle hafte ka andaza?", "intent": "FORECAST", "crop_id": crop, "mandi_id": m,
               "h_asked": 7, "gated_series": gated, "eligible": False, "price": _price(p5e), "template": "no_forecast",
               "reply": _reply(render.no_forecast(p5e, "ru", crop, m))}}
    return out


def run_id(day: date) -> str:
    return f"R-{day:%Y%m%d}"  # mandi.batch's name for the run loaded on `day`


def demo_as_of() -> datetime:
    """DEMO_AS_OF through the bot's clock, so the goldens use the instant the bot answers at; unset = exit, never now."""
    if not os.environ.get("DEMO_AS_OF", "").strip():
        sys.exit("expected_answers: set DEMO_AS_OF (the same value as the VM .env)")
    return clock()


def dump_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()  # raw bytes: a binary pg_dump, no CRLF folding


def meta(as_of: datetime, day: date, dump_sha: str) -> dict:
    return {"as_of": as_of.isoformat(), "run_id": run_id(day), "dump_sha256": dump_sha, "dump_tag": "s-demo",
            "ps_v1_sha256": file_sha(ROOT / "params" / "ps_v1.yaml"), "source_label": render.SYNTH, "lang": "ru",
            "f3_outlook": "not_available (F3 offline in FYP-I, D-058)", "decision": "D-072"}


def check_db(conn, golden: dict, day: date) -> None:
    """Refuse a database that is not the S-DEMO load of `day` (a wrong dump or as_of would freeze wrong answers)."""
    run = conn.execute("SELECT max(run_id) FROM forecast").fetchone()[0]
    s1 = golden["s1"]["price"]
    problems = [f"newest run {run}, want {run_id(day)}"] * (run != run_id(day))
    problems += [f"S1 rate {s1 and s1['market_date']}, want {day} and not stale"] * (
        not s1 or s1["market_date"] != day.isoformat() or s1["stale"])
    if problems:
        sys.exit("expected_answers: not the S-DEMO state: " + "; ".join(problems))


def files(golden: dict, m: dict) -> dict[str, bytes]:
    return {f"{n}.json": (json.dumps({"scenario": n, "meta": m, **golden[n]}, ensure_ascii=False, indent=2, sort_keys=True)
                          + "\n").encode("utf-8") for n in NAMES}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.expected_answers")
    ap.add_argument("--day", required=True, type=date.fromisoformat, help="S-DEMO last load day, YYYY-MM-DD (run R-<day>)")
    ap.add_argument("--dump", required=True, type=Path, help="the S-DEMO pg_dump -Fc file restored into DATABASE_URL")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    as_of = demo_as_of()
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        golden = compute(conn, as_of, a.day)
        check_db(conn, golden, a.day)
    want = files(golden, meta(as_of, a.day, dump_sha256(a.dump)))
    if a.check:
        bad = [n for n, b in want.items() if not (OUT / n).exists() or (OUT / n).read_bytes().replace(b"\r\n", b"\n") != b]
        for n in want:
            print(f"{'DIFF' if n in bad else 'same'}  demo/golden/{n}")
        print("expected_answers --check:", "FAILED" if bad else "OK, every golden file regenerates byte for byte")
        return 1 if bad else 0
    OUT.mkdir(parents=True, exist_ok=True)
    for n, b in want.items():
        (OUT / n).write_bytes(b)
    print(f"expected_answers: wrote {len(want)} files to demo/golden (run {run_id(a.day)}, as_of {as_of.isoformat()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
