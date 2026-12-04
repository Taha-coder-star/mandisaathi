-- Onion Q&A agent, FYP-II preview (DECISIONS.md D-088; handoffs/2026-12-04_CQ_onion_qa_plan.md T3.1): checked passages,
-- searched with Postgres full-text search. Loaded by `python -m mandi.kb.load` from data/crop_kb/*.yaml; no farmer data here.

CREATE TABLE crop_kb_source (
    id         text PRIMARY KEY,
    title      text NOT NULL,
    short_name text NOT NULL,                 -- the reply's "Zariya:" line; no digits (it goes through the validator)
    publisher  text NOT NULL,
    year       integer,
    url        text,
    licence    text NOT NULL CHECK (licence IN ('OK', 'PARAPHRASE_ONLY'))  -- a NO / UNCHECKED source is never loaded
);

CREATE TABLE crop_kb_chunk (
    id        text PRIMARY KEY,
    crop      text NOT NULL,                  -- crop.crop_id ('ONION'); no FK so the KB loads without the gazetteer
    topic     text NOT NULL,
    text      text NOT NULL,                  -- sent word for word; never rewritten
    keywords  text NOT NULL,                  -- gazetteer.norm() of each keyword, space-joined
    source_id text NOT NULL REFERENCES crop_kb_source (id),
    sha256    text NOT NULL,                  -- of text (utf-8): the renderer checks a reply equals a loaded passage
    tsv       tsvector GENERATED ALWAYS AS (
                  setweight(to_tsvector('simple'::regconfig, keywords), 'A')
                  || setweight(to_tsvector('simple'::regconfig, text), 'B')) STORED
);
CREATE INDEX crop_kb_chunk_tsv ON crop_kb_chunk USING gin (tsv);
