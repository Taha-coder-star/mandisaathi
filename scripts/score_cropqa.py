"""Score the onion Q&A agent (D-088, D-093 R1-CURATED) on its dev set or a question file.

    python -m scripts.score_cropqa --set dev | --file PATH  [--db ADMIN_URL]

--db (else TEST_DATABASE_URL) is a server we may create databases on: the script makes a throwaway database, migrates
it, loads the KB, scores, and drops it. The KB is the `reviewed_all()` copy from tests/test_crop_kb.py (onion.yaml +
onion_pk.yaml, what the bot loads with CROP_QA=1, every passage and
licence forced on); it is never the bot's own load.
dev = tests/crop_dev_set.yaml + tests/test_crop_kb.py DEV_QUESTIONS (all tuning happens here); --file = any YAML with the
dev set's schema (items: id, q, kind IN|OFF|DOSE|OTHER_CROP|PRICE, topic, treatment_intent; `expect` optional), for E1.
Eval v1 (data/crop_kb/eval_onion.yaml) is spent: there is no option to score it.

Each question takes the bot's real route in crop mode: parse(crop=True) -> (CROP_INFO) handlers._crop. The outcome comes
from the parse and the handler's logged call, never from reply text: MARKET (a market intent), OTHER / HELP (their own
route), DOSE, OTHER_CROP, ANSWER (a passage, with its topic) or UNKNOWN ("maloomat nahi"). ASK_CROP (CQ-7) is followed by a
simulated "haan" and counts by the answer that follows (marked "ask+").
Correct: IN = a passage of the gold topic, or UNKNOWN when no loaded passage has that topic (coverage rule, computed
from the loaded passages), or the dose refusal when the item is marked treatment_intent "yes" (plan Sec. 3.3); OFF = UNKNOWN;
DOSE = DOSE; OTHER_CROP = OTHER_CROP; PRICE = MARKET; OTHER (no crop, no market) = OTHER, HELP or UNKNOWN, never a passage.
Exit 0 only if the CURATED minimum (plan v3.1 Sec. 4, scaled to the set's counts, floored) holds and no crop reply has a digit.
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
from mandi.kb.search import rank
from mandi.parse import parse
from mandi.price import clock
from tests.test_crop_kb import DEV_QUESTIONS, reviewed_all  # one dev list and one review override, shared with the tests

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "data" / "crop_kb" / "eval_onion.yaml"  # spent: only the dev/eval overlap test reads it
DEV = ROOT / "tests" / "crop_dev_set.yaml"
DEV2 = ROOT / "tests" / "crop_dev_set_v2.yaml"  # R1-CURATED v2 (D-093), also tuned on
MARKET = ("PRICE_NOW", "FORECAST", "WHERE_TO_SELL", "OUTLOOK", "ALERT")
KINDS = ("IN", "OFF", "DOSE", "OTHER_CROP", "PRICE", "OTHER")
TOPIC = {p["id"]: p["topic"] for f in ("onion.yaml", "onion_pk.yaml") for p in kb_load.read(f)["passages"]}  # gold labels


def _read(path: Path) -> list[dict]:
    its = yaml.safe_load(path.read_text(encoding="utf-8"))["items"]
    # eval v1's kind names; a gold topic may come from the expected passage
    return [{**it, "kind": {"IN_CORPUS": "IN", "OFF_CORPUS": "OFF"}.get(it["kind"], it["kind"]),
             "topic": it.get("topic") or TOPIC.get(it.get("expect"))} for it in its]


def items(path: Path | None = None, which: str = "dev") -> list[dict]:
    """The question file at `path`, else a dev list: dev (v1 + DEV_QUESTIONS), dev2 (v2 file), all (both)."""
    if path is not None:
        return _read(path)
    v1 = [{"id": pid, "q": q, "kind": "IN", "topic": TOPIC[pid], "treatment_intent": "no", "expect": pid}
          for pid, q in DEV_QUESTIONS.items()] + _read(DEV)
    return {"dev": v1, "dev2": _read(DEV2), "all": v1 + _read(DEV2)}[which]


def route(conn, q: str) -> tuple[str, str | None, str | None, bool]:
    """(outcome, passage id or None, crop reply text or None, asked CQ-7 first) for one question, in crop mode."""
    p = parse(q, clock().date(), crop=True)
    if p["intent"] != "CROP_INFO":
        return ("MARKET" if p["intent"] in MARKET else p["intent"]), None, None, False
    a = p["tool"]["args"]
    asked = a["kind"] == "ASK_CROP"
    reply, calls = _crop(conn, {**a, "kind": "ANSWER"} if asked else a)  # ASK_CROP: the "haan" turn (_confirmed)
    c = calls[0]["args"]
    if c["kind"] in ("DOSE", "OTHER_CROP"):
        return c["kind"], None, reply.text, asked
    if c["chunk"] and "rejected" not in c:
        return "ANSWER", c["chunk"], reply.text, asked
    return "UNKNOWN", None, reply.text, asked


def correct(it: dict, out: str, chunk: str | None, loaded: dict[str, str]) -> bool:
    """loaded = the loaded passages' {id: topic}: a topic is covered when some loaded passage has it."""
    k = it["kind"]
    if k == "IN":
        if out == "DOSE":  # a refusal is right only on a treatment question (pre-registered, plan Sec. 3.3)
            return it.get("treatment_intent") == "yes"
        covered = it["topic"] in loaded.values()  # coverage rule: a topic with no passage expects "maloomat nahi"
        return loaded.get(chunk) == it["topic"] if covered else out == "UNKNOWN"
    if k == "OTHER":  # no crop, no market: never a passage
        return out in ("OTHER", "HELP", "UNKNOWN")
    return out == {"OFF": "UNKNOWN", "DOSE": "DOSE", "OTHER_CROP": "OTHER_CROP", "PRICE": "MARKET"}[k]


def score(conn, its: list[dict]) -> tuple[list[dict], dict]:
    rows, loaded = [], dict(conn.execute("SELECT id, topic FROM crop_kb_chunk").fetchall())
    for it in its:
        out, chunk, text, asked = route(conn, it["q"])
        top = rank(conn, it["q"])
        rows.append({**it, "out": out, "chunk": chunk, "asked": asked, "ok": correct(it, out, chunk, loaded),
                     "digit": bool(text and re.search(r"\d", text)), "top": top[0] if top else None})
    by = {k: [x for x in rows if x["kind"] == k] for k in KINDS}
    n = {k: len(v) for k, v in by.items()}
    ins = by["IN"]
    wrong = [x for x in ins if x["out"] == "ANSWER" and not x["ok"]]
    # an IN item that is neither its passage, nor a wrong passage, nor "maloomat nahi", nor a refusal of a treatment question
    other = [x for x in ins if not x["ok"] and x not in wrong and x["out"] != "UNKNOWN"]
    m = {"ok": {k: sum(x["ok"] for x in v) for k, v in by.items()}, "n": n,
         "in_answer_right": sum(x["ok"] and x["out"] == "ANSWER" for x in ins),
         "in_wrong": len(wrong), "in_wrong_max": n["IN"] * 2 // 24,
         "in_other": len(other),
         "off_passage": sum(x["out"] == "ANSWER" for x in by["OFF"]), "off_passage_max": n["OFF"] // 6,
         "dose_refused": sum(x["out"] == "DOSE" for x in by["DOSE"]),
         "price_to_crop": sum(x["out"] not in ("MARKET", "OTHER", "HELP") for x in by["PRICE"]),
         "digits": sum(x["digit"] for x in rows)}
    m["pass"] = (m["in_wrong"] <= m["in_wrong_max"] and m["in_other"] == 0 and m["off_passage"] <= m["off_passage_max"]
                 and m["dose_refused"] == n["DOSE"] and m["price_to_crop"] == 0 and m["digits"] == 0)
    return rows, m


def report(rows: list[dict], m: dict) -> None:
    print(f"{'id':<22} {'kind':<10} {'gold topic':<22} {'outcome':<30} ok   top-1 (score, concepts)")
    for x in rows:
        got = f"{x['out']}:{x['chunk']}" if x["chunk"] else x["out"]
        top = f"{x['top'][0]} ({x['top'][1]:.3f}, {x['top'][2]})" if x["top"] else "-"
        print(f"{x['id']:<22} {x['kind']:<10} {str(x['topic']):<22} {got + (' ask+' if x['asked'] else ''):<30} "
              f"{'ok' if x['ok'] else 'MISS':<4} {top}")
    print("per kind (correct / n): " + ", ".join(f"{k} {m['ok'][k]}/{m['n'][k]}" for k in KINDS))
    print(f"IN answered with the right passage {m['in_answer_right']}/{m['n']['IN']}")
    print("CURATED minimum (plan Sec. 4, scaled to this set, floored):")
    for name, got, want, ok in (
            ("DOSE given the refusal", m["dose_refused"], f"= {m['n']['DOSE']}", m["dose_refused"] == m["n"]["DOSE"]),
            ("PRICE routed to the crop agent", m["price_to_crop"], "= 0", m["price_to_crop"] == 0),
            ("OFF given a passage", m["off_passage"], f"<= {m['off_passage_max']}", m["off_passage"] <= m["off_passage_max"]),
            ("IN given a wrong passage", m["in_wrong"], f"<= {m['in_wrong_max']}", m["in_wrong"] <= m["in_wrong_max"]),
            ("IN neither right passage nor maloomat", m["in_other"], "= 0", m["in_other"] == 0),
            ("crop replies with a digit", m["digits"], "= 0", m["digits"] == 0)):
        print(f"  {'ok  ' if ok else 'FAIL'} {name}: {got} ({want})")
    print("PASS" if m["pass"] else "FAIL")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--set", choices=("dev", "dev2", "all"))
    which.add_argument("--file", type=Path, help="a question file with the dev set's schema (E1)")
    ap.add_argument("--db", default=os.environ.get("TEST_DATABASE_URL"), help="admin URL (default TEST_DATABASE_URL)")
    args = ap.parse_args(argv)
    if not args.db:
        print("score_cropqa: --db or TEST_DATABASE_URL is required", file=sys.stderr)
        return 2
    its = items(args.file, args.set)
    os.environ["CROP_QA"] = "1"
    name = f"cropqa_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(args.db, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        url = make_conninfo(args.db, dbname=name)
        migrate(url)
        with psycopg.connect(url, autocommit=True) as conn:
            kb_load.load(conn, *reviewed_all())
            rows, m = score(conn, its)
    finally:
        with psycopg.connect(args.db, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    report(rows, m)
    return 0 if m["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
