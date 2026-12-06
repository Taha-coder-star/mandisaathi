"""LOCAL prototype demo of the onion agent "Piyaz Salahkar" (handoffs/2026-12-06_onion_local_demo.md). Not deployed.

    python -m scripts.onion_local_demo [--questions Q ...] [--pause] [--db ADMIN_URL]

Same crop-mode route as scripts/score_cropqa.py (its route()), on a throwaway database with the 27 reviewed passages
loaded (CROP_QA=1). No network, no Gemini. The database is dropped at the end. Default questions are dev-set ones.
"""
import argparse
import os
import sys
import uuid

import psycopg
from psycopg.conninfo import make_conninfo

from app.migrate import migrate
from mandi.kb import load as kb_load
from scripts.score_cropqa import route
from tests.test_crop_kb import reviewed_all

BANNER = "PROTOTYPE - NOT DEPLOYED. Failed its blind test (8/24). Dev-set questions shown on purpose."
QUESTIONS = [  # all from tests/crop_dev_set*.yaml; the observed outputs are in the handoff
    "khaad kis waqt dalni chahiye piyaz mein",
    "urea kitni bori per acre dalni hai",
    "gandum ko pani kab dena hai",
    "piyaz ki kheti mein kitna munafa hota hai",
    "October mein paneeri lagayen?",
]
BAR = "=" * 72


def provenance() -> dict[str, str]:
    """{passage id: 'source name, page N' or 'source name'} from the KB files; nothing is invented."""
    src = {s["id"]: s["short_name"] for f in ("sources.yaml", "sources_pk.yaml") for s in kb_load.read(f)["sources"]}
    return {p["id"]: f"{src[p['source_id']]} [{p['source_id']}]" + (f", page {p['page']}" if p.get("page") else ", page: not recorded")
            for f in ("onion.yaml", "onion_pk.yaml") for p in kb_load.read(f)["passages"]}


def show(conn, q: str, prov: dict[str, str]) -> None:
    out, chunk, text, asked = route(conn, q)
    print(f"\n{BAR}\nQUESTION : {q}\n{BAR}")
    print(f"BOT REPLY:\n{text if text else '(not a crop question: the market agent would answer, not the onion agent)'}\n")
    print(f"OUTCOME  : {out}{' (after the asked-crop confirmation)' if asked else ''}")
    if chunk:
        print(f"PASSAGE  : {chunk}\nSOURCE   : {prov[chunk]}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--questions", nargs="+", default=QUESTIONS, metavar="Q")
    ap.add_argument("--pause", action="store_true", help="wait for Enter between questions")
    ap.add_argument("--db", default=os.environ.get("TEST_DATABASE_URL"), help="admin URL (default TEST_DATABASE_URL)")
    args = ap.parse_args(argv)
    if not args.db:
        print("onion_local_demo: --db or TEST_DATABASE_URL is required", file=sys.stderr)
        return 2
    os.environ["CROP_QA"] = "1"
    name = f"onion_demo_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(args.db, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        url = make_conninfo(args.db, dbname=name)
        migrate(url)
        with psycopg.connect(url, autocommit=True) as conn:
            kb_load.load(conn, *reviewed_all())
            prov = provenance()
            print(f"{BAR}\n{BANNER}\n{BAR}")
            for i, q in enumerate(args.questions):
                if args.pause and i:
                    input("\n[Enter for the next question] ")
                show(conn, q, prov)
    finally:
        with psycopg.connect(args.db, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    return 0


if __name__ == "__main__":
    sys.exit(main())
