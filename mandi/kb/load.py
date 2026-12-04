"""Crop knowledge base loader (onion Q&A agent, FYP-II preview, DECISIONS.md D-088; handoff T3.2).

  python -m mandi.kb.load   (needs DATABASE_URL; exit 1 = nothing loaded)

data/crop_kb/sources.yaml + onion.yaml -> crop_kb_source, crop_kb_chunk. The whole file loads or nothing does: one
passage that is not `reviewed: true`, or that cites a source whose licence is not OK / PARAPHRASE_ONLY, stops the load.
"""
import hashlib
import os
import sys
from pathlib import Path

import psycopg
import yaml

from mandi.gazetteer import norm

KB_DIR = Path(__file__).resolve().parents[2] / "data" / "crop_kb"
LOADABLE = {"OK", "PARAPHRASE_ONLY"}
SOURCE_COLS = ("id", "title", "short_name", "publisher", "year", "url", "licence")
CHUNK_COLS = ("id", "crop", "topic", "text", "keywords", "source_id", "sha256")


def read(name: str, kb_dir: Path = KB_DIR) -> dict:
    return yaml.safe_load((kb_dir / name).read_text(encoding="utf-8"))


def rows(sources: dict, corpus: dict) -> tuple[list[tuple], list[tuple]]:
    """(source rows, chunk rows). Raises ValueError if any passage is unreviewed, cites an unloadable source, or repeats an id."""
    srcs = {s["id"]: s for s in sources["sources"]}
    passages = corpus.get("passages") or []
    if not passages:
        raise ValueError("no passages in the corpus")
    if bad := [p["id"] for p in passages if p.get("reviewed") is not True]:
        raise ValueError(f"not reviewed (T2.4): {bad}")
    if bad := [p["id"] for p in passages if srcs.get(p["source_id"], {}).get("licence") not in LOADABLE]:
        raise ValueError(f"source missing or licence not in {sorted(LOADABLE)} (T1.2): {bad}")
    if len({p["id"] for p in passages}) != len(passages):
        raise ValueError("duplicate passage id")
    used = {p["source_id"] for p in passages}
    src_rows = [tuple(srcs[i].get(c) for c in SOURCE_COLS) for i in sorted(used)]
    chunk_rows = [(p["id"], corpus["crop"], p["topic"], p["text"].strip(), " ".join(norm(k) for k in p["keywords"]),
                   p["source_id"], hashlib.sha256(p["text"].strip().encode()).hexdigest()) for p in passages]
    return src_rows, chunk_rows


def load(conn: psycopg.Connection, sources: dict | None = None, corpus: dict | None = None) -> int:
    """Replace the KB in one transaction (a passage dropped from the YAML leaves the DB too). Returns passages loaded."""
    src_rows, chunk_rows = rows(sources or read("sources.yaml"), corpus or read("onion.yaml"))
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM crop_kb_chunk")
        cur.execute("DELETE FROM crop_kb_source")
        for table, cols, data in (("crop_kb_source", SOURCE_COLS, src_rows), ("crop_kb_chunk", CHUNK_COLS, chunk_rows)):
            cur.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", data)
    return len(chunk_rows)


def main() -> int:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("kb.load: DATABASE_URL is not set", file=sys.stderr)
        return 1
    try:
        with psycopg.connect(url, autocommit=True) as conn:  # autocommit: conn.transaction() is a real commit
            n = load(conn)
    except ValueError as e:
        print(f"kb.load: nothing loaded: {e}", file=sys.stderr)
        return 1
    print(f"kb.load: loaded {n} passages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
