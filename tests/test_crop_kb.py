"""Onion knowledge base (D-088; handoff T3.5): corpus lint, loader gate + idempotence, search top-1 per passage.

The real corpus is unreviewed until the owner checks it (T2.4), so the DB tests load a copy with `reviewed` and the licence
forced on. DEV_QUESTIONS is the T6.3 dev list: never copy these into data/crop_kb/eval_onion.yaml.
"""
import copy
import re

import psycopg
import pytest

from app.migrate import migrate
from app.render import validate
from mandi.kb import load as kb_load
from mandi.kb.safety import is_safety
from mandi.kb.search import expand, keyword_tier_a

SOURCES = kb_load.read("sources.yaml")
CORPUS = kb_load.read("onion.yaml")
PASSAGES = CORPUS["passages"]
PK_SOURCES = kb_load.read("sources_pk.yaml")  # D-093: the owner-reviewed UAF booklet passages (loaded with CROP_QA=1)
PK = kb_load.read("onion_pk.yaml")
TOPICS = {t["id"] for t in kb_load.read("topics.yaml")["topics"]}  # the 18 topic ids (O1.2)
# brands and active ingredients: names and symptoms only (CQ-2, CQ-5)
CHEMICALS = re.compile(r"\b(ridomil|dithane|antracol|topsin|score|tilt|amistar|confidor|karate|regent|lorsban|mancozeb|"
                       r"metalaxyl|carbendazim|thiophanate|difenoconazole|imidacloprid|fipronil|chlorpyrifos|cypermethrin|"
                       r"lambda|pendimethalin|oxyfluorfen)\b", re.I)

DEV_QUESTIONS = {
    "ON-NURSERY-SOWING": "piyaz ki paneeri kab kasht karun",
    "ON-NURSERY-BED": "nursery ke bed mein paude gir rahe hain",
    "ON-TRANSPLANT": "paneeri muntaqil kab karein",
    "ON-IRRIGATION": "piyaz ki aabpashi kaise karein",
    "ON-WEEDS": "khet mein jari bootiyan bohat hain",
    "ON-NUTRITION": "fertilizer kab dalein",
    "ON-PEST-THRIPS": "patton par safed lakeerein aur keeray",
    "ON-PEST-MAGGOT": "zameen mein safed sundi ganthi kha rahi hai",
    "ON-DIS-PURPLE-BLOTCH": "پتوں پر جامنی دھبے",
    "ON-DIS-DOWNY-MILDEW": "downy mildew on onion leaves",
    "ON-DIS-STEMPHYLIUM": "patton ka jhulsao",
    "ON-DIS-BASAL-ROT": "ganthi neeche se gal rahi hai",
    "ON-BOLTING": "piyaz mein gandal nikal aya",
    "ON-DOUBLING": "ganthi phat gayi hai",
    "ON-HARVEST": "kataai kab karun",
    "ON-CURING": "piyaz ko kaise sukhana hai",
    "ON-STORAGE": "piyaz ka zakhira kaise karein",
}


def reviewed(corpus=CORPUS, sources=SOURCES):
    c, s = copy.deepcopy(corpus), copy.deepcopy(sources)
    for p in c["passages"]:
        p["reviewed"] = True
    for src in s["sources"]:
        src["licence"] = "OK"
    return s, c


# --- lint (no DB) ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("p", PASSAGES + PK["passages"], ids=[p["id"] for p in PASSAGES + PK["passages"]])
def test_passage_lint(p):
    text = p["text"]
    # the reply validator's own checks; place names and length are not sentence rules here
    assert [r for r in validate(text) if not r.startswith(("UNKNOWN_PLACE", "NOT_ONE_SENTENCE"))] == []
    assert len(text.split()) <= 80
    assert not re.search(r"\d", text) and not is_safety(text) and not CHEMICALS.search(text)
    assert p["keywords"] and p["topic"] in TOPICS and isinstance(p["reviewed"], bool)


def reviewed_all():
    """Every passage the bot loads with CROP_QA=1 (onion.yaml + onion_pk.yaml), review and licence forced on."""
    return kb_load.combine(reviewed(), reviewed(PK, PK_SOURCES))


def test_corpus_shape():
    assert CORPUS["crop"] == "ONION"
    assert 14 <= len(PASSAGES) <= 18
    assert {p["topic"] for p in PASSAGES} <= TOPICS
    assert {p["topic"] for p in PASSAGES + PK["passages"]} == TOPICS  # with the PK file every topic has a passage
    assert PK["crop"] == "ONION" and {p["source_id"] for p in PK["passages"]} <= {s["id"] for s in PK_SOURCES["sources"]}
    assert len({p["id"] for p in PASSAGES}) == len(PASSAGES)
    src = {s["id"]: s for s in SOURCES["sources"]}
    assert {p["source_id"] for p in PASSAGES} <= set(src)
    for s in src.values():
        assert not re.search(r"\d", s["short_name"])  # the "Zariya:" line goes through the validator
        assert s["licence"] in {"OK", "PARAPHRASE_ONLY", "NO", "UNCHECKED"}
    assert set(DEV_QUESTIONS) == {p["id"] for p in PASSAGES}


# --- loader gate (no DB) --------------------------------------------------------------------------------------------

def test_unreviewed_passage_rejected():
    s, c = reviewed()
    c["passages"][0]["reviewed"] = False
    with pytest.raises(ValueError, match="not reviewed"):
        kb_load.rows(s, c)


def test_unlicensed_source_rejected():
    s, c = reviewed()
    s["sources"][0]["licence"] = "UNCHECKED"
    with pytest.raises(ValueError, match="licence"):
        kb_load.rows(s, c)


def test_pk_id_repeating_an_onion_id_is_rejected():
    s, c = reviewed(PK, PK_SOURCES)
    c["passages"][0]["id"] = PASSAGES[0]["id"]
    with pytest.raises(ValueError, match="passage id in two files"):
        kb_load.combine(reviewed(), (s, c))


def test_pk_missing_source_is_rejected():
    s, c = reviewed_all()
    c["passages"][-1]["source_id"] = "NO-SUCH-SOURCE"
    with pytest.raises(ValueError, match="source_id not in the sources file"):
        kb_load.rows(s, c)


def test_pk_unreviewed_passage_is_rejected():
    s, c = kb_load.combine(reviewed(), (PK_SOURCES, PK))
    c["passages"][-1] = {**c["passages"][-1], "reviewed": False}
    with pytest.raises(ValueError, match="not reviewed"):
        kb_load.rows(s, c)


def test_empty_corpus_rejected():  # demo_reset relies on this exit: an empty KB never counts as loaded
    s, c = reviewed()
    c["passages"] = []
    with pytest.raises(ValueError, match="no passages"):
        kb_load.rows(s, c)


def concepts(text):
    return [cs for _q, cs, _n in expand(text)[0]]


def test_expand_drops_function_and_crop_words():
    assert concepts("pyaz ka kya") == concepts("onion") == concepts("پیاز") == []  # a crop name is never a hit
    assert concepts("Piyaz ki paneeri") == [{"nursery"}]
    assert expand("tractor marammat")[0] == [("tractor", frozenset(), 1), ("marammat", frozenset(), 1)]  # unknown: its own word


@pytest.mark.parametrize("variant", ["zakhira", "zakheera", "ذخیرہ", "storage", "zakhirah"])
def test_expand_spellings_scripts_and_english_reach_one_concept(variant):
    assert concepts(variant) == [{"storage"}]


def test_expand_longest_glossary_phrase_first():  # "khaad kis waqt" is fertiliser timing, not fertiliser + a word
    assert concepts("khaad kis waqt dalni chahiye") == [{"fertilizer_timing"}, frozenset()]
    assert concepts("bimariyon") == [{"fungal_disease"}]  # a long term also as a prefix


# --- DB: load + search ----------------------------------------------------------------------------------------------

@pytest.fixture
def kb(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as conn:
        kb_load.load(conn, *reviewed())
        yield conn


def test_load_idempotent_and_replaces(kb):
    dump = "SELECT * FROM crop_kb_chunk ORDER BY id"
    before = kb.execute(dump).fetchall()
    assert len(before) == len(PASSAGES)
    s, c = reviewed()
    assert kb_load.load(kb, s, c) == len(PASSAGES)
    assert kb.execute(dump).fetchall() == before
    c["passages"] = c["passages"][1:]  # a passage dropped from the YAML leaves the DB
    kb_load.load(kb, s, c)
    assert kb.execute("SELECT count(*) FROM crop_kb_chunk").fetchone()[0] == len(PASSAGES) - 1


@pytest.mark.parametrize("pid", list(DEV_QUESTIONS))
def test_own_question_top1(kb, pid):
    hit = keyword_tier_a(kb, DEV_QUESTIONS[pid])
    assert hit and hit[0] == pid, hit


def test_urdu_script_reaches_the_roman_urdu_passage(kb):
    assert keyword_tier_a(kb, "پیاز کا ذخیرہ")[0] == keyword_tier_a(kb, "piyaz ka zakhira")[0] == "ON-STORAGE"


@pytest.mark.parametrize("text", ["tractor kiraye", "piyaz", "pyaz ka halwa kaise banta hai", "onion soup recipe",
                                  "پیاز کاٹتے وقت آنکھوں میں پانی کیوں آتا ہے"])
def test_off_topic_abstains(kb, text):  # no shared word, the crop name alone, or one generic word of many
    assert keyword_tier_a(kb, text) is None


@pytest.mark.parametrize("text", ["patte patte", "پیاز کاٹتے وقت آنکھوں میں پانی پانی کیوں آتا ہے"])
def test_repeating_a_word_is_one_match(kb, text):  # one concept said twice is one group, not two
    assert keyword_tier_a(kb, text) is None


def test_repeated_spellings_are_one_group():
    assert len(expand("pani paani")[0]) == len(expand("keeray keera")[0]) == 1


@pytest.mark.parametrize("text, want", [
    ("khaad kis waqt dalni chahiye piyaz mein", None),  # topic rule: khaad_timing has no passage, so no nutrition passage
    ("piyaz mein gandal nikal aya", "ON-BOLTING"),  # one group, 1 of 3 words, but specific (<= DF_MAX passages)
    ("How often should I water onions?", "ON-IRRIGATION"),  # one common group covering 1 of 2 words (= COVER_MIN)
])
def test_guard_boundaries(kb, text, want):
    assert (keyword_tier_a(kb, text) or [None])[0] == want


def test_a_safety_tagged_passage_is_never_returned(kb):
    assert not [p["id"] for p in PASSAGES if is_safety(p["text"])]  # the guard drops nothing today
    q = DEV_QUESTIONS["ON-CURING"]
    assert keyword_tier_a(kb, q)[0] == "ON-CURING"
    kb.execute("UPDATE crop_kb_chunk SET text = text || ' Mancozeb do gram per litre.' WHERE id = 'ON-CURING'")
    assert (keyword_tier_a(kb, q) or [None])[0] != "ON-CURING"


@pytest.mark.parametrize("flag, n", [("", len(PASSAGES)), ("1", len(PASSAGES) + len(PK["passages"]))])
def test_main_loads_pk_only_with_crop_qa(db, monkeypatch, flag, n):  # demo_reset step 8: python -m mandi.kb.load
    migrate(db)
    monkeypatch.setenv("DATABASE_URL", db)
    monkeypatch.setenv("CROP_QA", flag)
    assert kb_load.main() == 0
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM crop_kb_chunk").fetchone()[0] == n
    assert flag != "1" or n == 27


def test_failed_pk_load_leaves_the_old_kb(kb):  # all or nothing, one transaction
    s, c = reviewed_all()
    c["passages"][-1]["source_id"] = "NO-SUCH-SOURCE"
    with pytest.raises(ValueError):
        kb_load.load(kb, s, c)
    assert kb.execute("SELECT count(*) FROM crop_kb_chunk").fetchone()[0] == len(PASSAGES)
