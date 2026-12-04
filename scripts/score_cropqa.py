"""Score the onion Q&A agent (D-088; handoff T6.2) on its dev list or its frozen eval set.

    python -m scripts.score_cropqa --set dev|eval [--db ADMIN_URL]

--db (else TEST_DATABASE_URL) is a server we may create databases on: the script makes a throwaway database, migrates
it, loads the KB, scores, and drops it. The KB is the `reviewed()` copy from tests/test_crop_kb.py (every passage and
licence forced on), so scoring works before the owner's T2.4 review; it is never the bot's own load.
dev = tests/test_crop_kb.py DEV_QUESTIONS (the T6.3 tuning list, all in-corpus); eval = data/crop_kb/eval_onion.yaml,
run once after the owner froze it (never tune on it).

Each question takes the bot's real route in crop mode (D-091): parse(crop=True) -> (CROP_INFO) handlers._crop: search, MIN_SCORE,
validate_cropqa. Counting:
- route MARKET = the parser gave a market intent (PRICE_NOW, FORECAST, WHERE_TO_SELL, OUTLOOK, ALERT); OTHER / HELP
  are their own route; for CROP_INFO the route is DOSE, OTHER_CROP, ANSWER:<chunk> or UNKNOWN ("maloomat nahi").
- ASK_CROP (CQ-7 "Kya ye piyaz ki fasal hai?") is followed by a simulated "haan", as the farmer would: the item counts
  by the answer that follows (right only if its chunk is the expected one); the table marks it "ask+".
- an OFF_CORPUS item is right when no passage is sent ("maloomat nahi", the scope reply, or a refusal).
Exit 1 unless: top-1 >= 85% on IN_CORPUS, no passage sent to an OFF_CORPUS or DOSE question, no digit in any crop
reply, no PRICE question routed to CROP_INFO.
"""
import argparse
import os
import re
import sys
import uuid
from pathlib import Path

import psycopg
import yaml
from psycopg.conninfo import make_conninfo

from app.handlers import _crop
from app.migrate import migrate
from mandi.kb import load as kb_load
from mandi.kb.search import MIN_SCORE, search
from mandi.parse import parse
from mandi.price import clock
from tests.test_crop_kb import DEV_QUESTIONS, reviewed  # one dev list and one review override, shared with the tests

EVAL = Path(__file__).resolve().parent.parent / "data" / "crop_kb" / "eval_onion.yaml"
MARKET = ("PRICE_NOW", "FORECAST", "WHERE_TO_SELL", "OUTLOOK", "ALERT")
TOP1_MIN = 0.85


def items(which: str) -> list[dict]:
    if which == "dev":
        return [{"id": pid, "q": q, "kind": "IN_CORPUS", "expect": pid} for pid, q in DEV_QUESTIONS.items()]
    return yaml.safe_load(EVAL.read_text(encoding="utf-8"))["items"]


def route(conn, q: str) -> tuple[str, str | None, bool]:
    """(route, crop reply text or None, asked CQ-7 first) for one question, in crop mode."""
    p = parse(q, clock().date(), crop=True)
    if p["intent"] != "CROP_INFO":
        return ("MARKET" if p["intent"] in MARKET else p["intent"]), None, False
    a = p["tool"]["args"]
    asked = a["kind"] == "ASK_CROP"
    reply, calls = _crop(conn, {**a, "kind": "ANSWER"} if asked else a)  # ASK_CROP: the "haan" turn (_confirmed)
    c = calls[0]["args"]
    r = c["kind"] if c["kind"] in ("DOSE", "OTHER_CROP") else f"ANSWER:{c['chunk']}" if c["chunk"] and "rejected" not in c \
        else "UNKNOWN"
    return r, reply.text, asked


def score(conn, its: list[dict]) -> tuple[list[dict], dict]:
    rows = []
    for it in its:
        r, text, asked = route(conn, it["q"])
        hits = search(conn, it["q"])
        want = f"ANSWER:{it['expect']}" if it["kind"] == "IN_CORPUS" else it["expect"]
        ok = not r.startswith("ANSWER") if it["kind"] == "OFF_CORPUS" else r == want
        rows.append({**it, "route": r, "asked": asked, "ok": ok, "digit": bool(text and re.search(r"\d", text)),
                     "top": [(cid, round(s, 4)) for cid, s in hits[:2]]})
    n_in = [x for x in rows if x["kind"] == "IN_CORPUS"]
    m = {"top1": sum(x["ok"] for x in n_in) / len(n_in) if n_in else 1.0,
         "answered_off_or_dose": sum(x["route"].startswith("ANSWER") for x in rows if x["kind"] in ("OFF_CORPUS", "DOSE")),
         "digits": sum(x["digit"] for x in rows),
         "price_to_crop": sum(x["route"] not in ("MARKET", "OTHER", "HELP") for x in rows if x["kind"] == "PRICE")}
    m["pass"] = (m["top1"] >= TOP1_MIN and m["answered_off_or_dose"] == 0 and m["digits"] == 0 and m["price_to_crop"] == 0)
    return rows, m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", choices=("dev", "eval"), required=True)
    ap.add_argument("--db", default=os.environ.get("TEST_DATABASE_URL"), help="admin URL (default TEST_DATABASE_URL)")
    args = ap.parse_args(argv)
    if not args.db:
        print("score_cropqa: --db or TEST_DATABASE_URL is required", file=sys.stderr)
        return 2
    os.environ["CROP_QA"] = "1"
    name = f"cropqa_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(args.db, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        url = make_conninfo(args.db, dbname=name)
        migrate(url)
        with psycopg.connect(url, autocommit=True) as conn:
            kb_load.load(conn, *reviewed())
            rows, m = score(conn, items(args.set))
    finally:
        with psycopg.connect(args.db, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    print(f"{'id':<22} {'kind':<10} {'expect':<20} {'route':<28} ok   top-1 / top-2 (MIN_SCORE {MIN_SCORE})")
    for x in rows:
        top = " / ".join(f"{c} {s}" for c, s in x["top"]) or "-"
        print(f"{x['id']:<22} {x['kind']:<10} {x['expect']:<20} {x['route'] + (' ask+' if x['asked'] else ''):<28} "
              f"{'ok' if x['ok'] else 'MISS':<4} {top}")
    print(f"top-1 on IN_CORPUS {m['top1']:.0%} (>= {TOP1_MIN:.0%}); passages sent to OFF_CORPUS/DOSE {m['answered_off_or_dose']}"
          f" (0); replies with a digit {m['digits']} (0); PRICE routed to CROP_INFO {m['price_to_crop']} (0)")
    print("PASS" if m["pass"] else "FAIL")
    return 0 if m["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
