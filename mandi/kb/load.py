"""Crop knowledge base loader (onion Q&A agent, FYP-II preview, DECISIONS.md D-088; handoff T3.2).

  python -m mandi.kb.load   (needs DATABASE_URL; exit 1 = nothing loaded)

data/crop_kb/sources.yaml + onion.yaml -> crop_kb_source, crop_kb_chunk; with CROP_QA=1 also sources_pk.yaml +
onion_pk.yaml (D-093: the owner-reviewed UAF booklet passages), into the same tables and columns. Everything loads in one
transaction or nothing does: a passage that is not `reviewed: true`, that cites a missing source or one whose licence is
not OK / PARAPHRASE_ONLY, or an id that two files share, stops the load.
"""
import hashlib
import os
import sys
from pathlib import Path

import psycopg
import yaml

from mandi.gazetteer import norm
from mandi.kb import crop_qa

KB_DIR = Path(__file__).resolve().parents[2] / "data" / "crop_kb"
LOADABLE = {"OK", "PARAPHRASE_ONLY"}
SOURCE_COLS = ("id", "title", "short_name", "publisher", "year", "url", "licence")
CHUNK_COLS = ("id", "crop", "topic", "text", "keywords", "source_id", "sha256")
BASE = ("sources.yaml", "onion.yaml")
PK = ("sources_pk.yaml", "onion_pk.yaml")  # D-093: loaded only with CROP_QA=1


def read(name: str, kb_dir: Path = KB_DIR) -> dict:
    return yaml.safe_load((kb_dir / name).read_text(encoding="utf-8"))


def combine(*pairs: tuple[dict, dict]) -> tuple[dict, dict]:
    """One (sources, corpus) from several (sources, corpus) file pairs. Raises ValueError if two files share a source or
    passage id, or name different crops."""
    if len({c["crop"] for _, c in pairs}) != 1:
        raise ValueError("corpus files name different crops")
    srcs = [s for src, _ in pairs for s in src["sources"]]
    passages = [p for _, c in pairs for p in c.get("passages") or []]
    for kind, ids in (("source", [s["id"] for s in srcs]), ("passage", [p["id"] for p in passages])):
        if dup := sorted({i for i in ids if ids.count(i) > 1}):
            raise ValueError(f"{kind} id in two files: {dup}")
    return {"sources": srcs}, {"crop": pairs[0][1]["crop"], "passages": passages}


def files(kb_dir: Path = KB_DIR) -> tuple[dict, dict]:
    """The (sources, corpus) the bot loads: the base files, plus the PK files when CROP_QA=1."""
    return combine(*((read(s, kb_dir), read(c, kb_dir)) for s, c in (BASE, PK) if (s, c) == BASE or crop_qa()))


def rows(sources: dict, corpus: dict) -> tuple[list[tuple], list[tuple]]:
    """(source rows, chunk rows). Raises ValueError if any passage is unreviewed, cites an unloadable source, or repeats an id."""
    srcs = {s["id"]: s for s in sources["sources"]}
    passages = corpus.get("passages") or []
    if not passages:
        raise ValueError("no passages in the corpus")
    if bad := [p["id"] for p in passages if p.get("reviewed") is not True]:
        raise ValueError(f"not reviewed (T2.4): {bad}")
    if bad := [p["id"] for p in passages if p.get("source_id") not in srcs]:
        raise ValueError(f"source_id not in the sources file: {bad}")
    if bad := [p["id"] for p in passages if srcs[p["source_id"]].get("licence") not in LOADABLE]:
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
    src_rows, chunk_rows = rows(*((sources, corpus) if sources and corpus else files()))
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
