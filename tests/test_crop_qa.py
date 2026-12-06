"""Onion Q&A agent end to end (D-088; handoff T4.6): CROP_QA flag identity, routing (CQ-10), the fixed replies (CQ-4..7),
logging (CQ-11), no LLM, and the reply validator. The KB is the reviewed() copy (the real corpus waits on T2.4).
Two agents on one number (D-091): the crop agent answers only after "salahkar" (the farmer's mode, state["agent"]); in
the default market mode every reply is the flag-off reply."""
import re
from datetime import UTC, datetime

import psycopg
import pytest
import yaml

from app import handlers, render
from app import state as qstate
from app.migrate import migrate
from mandi.gazetteer import load_gazetteer
from mandi.kb import crop_qa
from mandi.kb import load as kb_load
from mandi.kb.search import keyword_tier_a
from mandi.parse import parse
from scripts import score_cropqa
from scripts.score_parser import _items
from tests.test_crop_kb import DEV_QUESTIONS, PK_SOURCES, SOURCES, reviewed_all
from tests.test_handlers import ENC_KEY, StubGateway, by_voice, put_price, seed_turn
from tests.test_parser import NOW
from tests.test_turn import FakeGemini

# In crop mode the benchmark's agronomy item ("fertilizer kab dalun?", gold OUT_OF_SCOPE) is the crop agent's by design
# (CQ-2 nutrition); in market mode (the default, and the benchmark's parse) it is unchanged (D-091).
CROP_MODE_CHANGES = {"T-OOS-03"}


def _lint(text: str) -> list[str]:  # validate_cropqa's text checks, without the DB
    return [r for line in text.splitlines() for r in render.validate(line) if not r.startswith(("UNKNOWN_PLACE", "NOT_ONE_SENTENCE"))]


# --- flag identity (no DB) --------------------------------------------------------------------------------------------

def test_market_mode_parses_the_benchmark_as_flag_off(monkeypatch):
    items = list(_items())
    assert len(items) == 70
    monkeypatch.delenv("CROP_QA", raising=False)
    off = {i: parse(t, NOW) for i, _s, t, _g in items}
    monkeypatch.setenv("CROP_QA", "1")  # the parser reads no flag: the mode is its argument
    assert {i: parse(t, NOW) for i, _s, t, _g in items} == off
    crop = {i: parse(t, NOW, crop=True) for i, _s, t, _g in items}
    assert {i for i in off if off[i] != crop[i]} == CROP_MODE_CHANGES
    assert all(crop[i]["intent"] == "CROP_INFO" and crop[i]["tool"]["args"]["kind"] == "ANSWER" for i in CROP_MODE_CHANGES)


@pytest.mark.parametrize("value, on", [("0", False), ("", False), ("true", False), (" 1x", False), ("1", True), (" 1 ", True)])
def test_only_1_turns_the_flag_on(monkeypatch, value, on):
    monkeypatch.setenv("CROP_QA", value)
    assert crop_qa() is on


def test_help_gets_one_extra_line_in_crop_mode(monkeypatch):
    monkeypatch.delenv("CROP_QA", raising=False)
    off = {lang: render.help_text(lang).text for lang in render.LANGS}
    monkeypatch.setenv("CROP_QA", "1")
    for lang in render.LANGS:
        head, synth = off[lang].rsplit("\n", 1)
        assert render.help_text(lang).text == off[lang]
        assert render.help_text(lang, crop=True).text == f"{head}\n{render.CROP_HELP[lang]}\n{synth}"


@pytest.mark.parametrize("text, kind", [
    ("spray kitni karun", "DOSE"), ("konsi dawai lagaun", "DOSE"), ("gandum ki kasht kab karun", "OTHER_CROP"),
    ("patte peele ho rahe hain", "ASK_CROP"), ("ganthi neeche se gal rahi hai", "ANSWER"),
    ("piyaz ki kataai kab karun", "ANSWER"), ("تھرپس کا حملہ", "ANSWER")])
def test_crop_kinds(text, kind):
    assert parse(text, NOW)["intent"] != "CROP_INFO"  # market mode
    p = parse(text, NOW, crop=True)
    assert (p["intent"], p["outcome"], p["tool"]) == ("CROP_INFO", "ANSWER", {"name": "crop_kb", "args": {"kind": kind, "q": text}})
    assert p["slots"] == {"crop": None, "place": None, "quantity": None, "horizon": None}  # nothing for the state


def test_fixed_strings_pass_the_validator():
    fixed = [render.crop_dose().text, render.crop_other().text, render.crop_ask().text, render.CROP_DISCLOSURE,
             render.crop_mode_on().text, render.market_mode_on().text,
             *(f"Zariya: {s['short_name']}" for s in SOURCES["sources"] + PK_SOURCES["sources"]), *render.CROP_HELP.values()]
    assert [(t, _lint(t)) for t in fixed if _lint(t)] == []
    assert not any(re.search(r"\d", t) for t in fixed)


def test_eval_set_does_not_reuse_dev_questions():
    ev = yaml.safe_load(score_cropqa.EVAL.read_text(encoding="utf-8"))["items"]
    assert not {e["q"].strip().casefold() for e in ev} & {q.casefold() for q in DEV_QUESTIONS.values()}
    assert len({e["id"] for e in ev}) == len(ev)
    assert {e["kind"] for e in ev} <= {"IN_CORPUS", "OFF_CORPUS", "DOSE", "OTHER_CROP", "PRICE"}
    pids = {p["id"] for p in kb_load.read("onion.yaml")["passages"]}
    assert all(e["expect"] in pids for e in ev if e["kind"] == "IN_CORPUS")


# --- handler (DB) -----------------------------------------------------------------------------------------------------

@pytest.fixture
def gw(monkeypatch):
    return StubGateway(monkeypatch)


@pytest.fixture
def kb(db, monkeypatch, gw):
    """The KB loaded, CROP_QA=1, and farmer US.C switched to the crop agent ("salahkar")."""
    migrate(db)
    monkeypatch.setenv("WA_NUMBER_ENC_KEY", ENC_KEY)
    monkeypatch.setenv("CROP_QA", "1")
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        kb_load.load(c, *reviewed_all())  # what the bot loads with CROP_QA=1
        say(c, gw, "salahkar")
        yield c


def say(conn, gw, text, user="US.C"):
    handlers.handle_turn(conn, seed_turn(conn, text, user=user))
    return gw.sends[-1][1]


def flag_off_reply(conn, gw, monkeypatch, text):
    """The same message from a fresh farmer with the flag off: today's reply."""
    monkeypatch.delenv("CROP_QA")
    try:
        return say(conn, gw, text, user=f"US.OFF{len(gw.sends)}")
    finally:
        monkeypatch.setenv("CROP_QA", "1")


def passage(conn, pid):
    text, src = conn.execute("SELECT c.text, s.short_name FROM crop_kb_chunk c JOIN crop_kb_source s ON s.id = c.source_id"
                             " WHERE c.id = %s", (pid,)).fetchone()
    return render.crop_info(text, src).text


def last_out(conn, user="US.C"):
    return conn.execute("SELECT intent, tool_calls_json, validator_result FROM message_log WHERE user_key = %s"
                        " AND direction = 'out' ORDER BY id DESC LIMIT 1", (user,)).fetchone()


def topic(conn, pid):
    return conn.execute("SELECT topic FROM crop_kb_chunk WHERE id = %s", (pid,)).fetchone()[0]


def test_in_corpus_question_gets_its_passage_and_is_logged(kb, gw):
    q = DEV_QUESTIONS["ON-HARVEST"]
    body = say(kb, gw, q)
    top = keyword_tier_a(kb, q)
    assert topic(kb, top[0]) == "harvest" and body == passage(kb, top[0])  # onion.yaml's or the UAF harvest passage
    assert "\nZariya: " in body and body.endswith(f"\n{render.CROP_DISCLOSURE}\n{render.SYNTH}")
    intent, calls, validator = last_out(kb)
    assert intent == "CROP_INFO" and validator == {"used": "template_only", "attempts": []}
    assert calls == [{"name": "crop_kb", "args": {"kind": "ANSWER", "chunk": top[0], "score": round(top[1], 4)}}]  # CQ-11
    assert q not in str(calls)


def test_no_llm_call_even_with_a_key(kb, gw, monkeypatch):
    http = FakeGemini(monkeypatch)
    for q in ("piyaz ki aabpashi kaise karein", "spray kitni karun", "patte peele ho rahe hain", "gandum ki kasht kab karun"):
        say(kb, gw, q)
    assert http.reqs == []


@pytest.mark.parametrize("q", ["pyaz khane ke faide", "pyaz ka halwa", "پیاز کھانے کے فائدے", "onion soup recipe"])
def test_onion_named_off_topic_says_maloomat_nahi_without_the_llm(kb, gw, monkeypatch, q):  # D-093: not the scope reply
    http = FakeGemini(monkeypatch)
    assert say(kb, gw, q) == render.crop_unknown().text
    assert http.reqs == [] and last_out(kb)[0] == "CROP_INFO"


def test_cq4_off_corpus_or_under_the_cut_off_says_maloomat_nahi(kb, gw, monkeypatch):
    assert say(kb, gw, "piyaz ki spray drone se") == render.crop_unknown().text  # no word in any passage
    monkeypatch.setattr(handlers, "keyword_tier_a", lambda *a: None)  # the search abstains
    assert say(kb, gw, DEV_QUESTIONS["ON-CURING"]) == render.crop_unknown().text
    assert last_out(kb)[1] == [{"name": "crop_kb", "args": {"kind": "ANSWER", "chunk": None, "score": None}}]


def test_cq5_dose_question_is_refused_without_numbers(kb, gw):
    body = say(kb, gw, "piyaz par spray kitni miqdar mein karun")
    assert body == render.crop_dose().text and not re.search(r"\d", body)
    assert last_out(kb)[1] == [{"name": "crop_kb", "args": {"kind": "DOSE", "chunk": None, "score": None}}]


def test_cq6_other_crop_farming_vs_its_price(kb, gw, monkeypatch):
    assert say(kb, gw, "chawal ki fasal mein keeray") == render.crop_other().text
    assert say(kb, gw, "gandum ka rate") == flag_off_reply(kb, gw, monkeypatch, "gandum ka rate") == \
        render.out_of_coverage("ru").text


def test_cq7_symptom_asks_then_haan_answers(kb, gw):
    q = DEV_QUESTIONS["ON-PEST-THRIPS"]  # "patton par safed lakeerein aur keeray": no crop named
    assert say(kb, gw, q) == render.crop_ask().text
    assert say(kb, gw, "haan") == passage(kb, "ON-PEST-THRIPS")
    assert last_out(kb)[0] == "CROP_INFO"
    assert "confirm" not in qstate.load(kb, "US.C", datetime.now(UTC))


def test_cq7_nahi_says_onion_only(kb, gw):
    say(kb, gw, "patte peele ho rahe hain")
    assert say(kb, gw, "nahi") == render.crop_other().text != render.voice_retell("ru").text


def test_cq7_pending_ask_then_a_price_question_is_answered_as_today(kb, gw, monkeypatch):
    put_price(kb, "ONION", "LAHORE", 7000)
    say(kb, gw, "patte peele ho rahe hain")
    assert say(kb, gw, "Lahore mein pyaz ka rate") == flag_off_reply(kb, gw, monkeypatch, "Lahore mein pyaz ka rate")
    assert last_out(kb)[0] == "PRICE_NOW"


@pytest.mark.parametrize("text", ["piyaz ki kataai ke baad Lahore mandi rate", "kataai ke baad piyaz kahan bechun",
                                  "Okara mandi mein spray wali piyaz", "fertilizer ka rate kya hai"])
def test_cq10_market_messages_with_topic_words_are_unchanged(kb, gw, monkeypatch, text):
    put_price(kb, "ONION", "LAHORE", 7000)
    assert say(kb, gw, text) == flag_off_reply(kb, gw, monkeypatch, text)
    assert last_out(kb)[0] != "CROP_INFO"


def test_crop_question_leaves_the_stored_price_question(kb, gw):
    put_price(kb, "ONION", "LAHORE", 7000)
    say(kb, gw, "Lahore mein pyaz ka rate")
    before = qstate.snapshot(kb.execute("SELECT state FROM query_state WHERE user_key = 'US.C'").fetchone()[0])
    assert say(kb, gw, "piyaz ki aabpashi kaise karein") == passage(kb, "ON-IRRIGATION")
    after = qstate.snapshot(kb.execute("SELECT state FROM query_state WHERE user_key = 'US.C'").fetchone()[0])
    assert after == before and before["intent"] == "PRICE_NOW"


def test_tampered_passage_is_withheld(kb, gw):
    kb.execute("UPDATE crop_kb_chunk SET text = text || ' Zaroor.' WHERE id = 'ON-CURING'")  # sha256 no longer matches
    assert say(kb, gw, DEV_QUESTIONS["ON-CURING"]) == render.crop_unknown().text
    assert last_out(kb)[1][0]["args"]["rejected"] == ["NOT_A_PASSAGE", "PROMISE:zaroor"]


def test_validate_cropqa_accepts_every_loaded_passage(kb):
    for (pid,) in kb.execute("SELECT id FROM crop_kb_chunk").fetchall():
        assert render.validate_cropqa(kb, passage(kb, pid)) == [], pid


def test_flag_off_reads_no_kb(kb, gw, monkeypatch):
    monkeypatch.delenv("CROP_QA")
    monkeypatch.setattr(handlers, "keyword_tier_a", lambda *a, **k: pytest.fail("KB read with the flag off"))
    assert say(kb, gw, "piyaz ki aabpashi kaise karein") == render.out_of_scope("ru").text


def test_score_cropqa_dev_list_passes(kb):
    rows, m = score_cropqa.score(kb, score_cropqa.items())
    assert m["pass"] and m["digits"] == 0, [r for r in rows if not r["ok"]]


def test_score_cropqa_file_reads_the_dev_schema(tmp_path):  # --file (E1): `expect` optional, v1 kind names folded
    f = tmp_path / "set.yaml"
    f.write_text("items:\n- {id: X-1, q: 'thrips ka ilaaj', kind: IN, topic: pest_thrips, treatment_intent: 'yes'}\n"
                 "- {id: X-2, q: 'pyaz ka halwa', kind: OFF_CORPUS, topic: null, treatment_intent: 'no'}\n", encoding="utf-8")
    assert [(i["id"], i["kind"], i["topic"]) for i in score_cropqa.items(f)] == [("X-1", "IN", "pest_thrips"),
                                                                                     ("X-2", "OFF", None)]


@pytest.mark.parametrize("item, out, chunk, ok", [
    ({"kind": "IN", "topic": "pest_thrips"}, "ANSWER", "ON-PEST-THRIPS", True),
    ({"kind": "IN", "topic": "pest_thrips"}, "ANSWER", "ON-WEEDS", False),
    ({"kind": "IN", "topic": "khaad_timing"}, "UNKNOWN", None, True),  # coverage rule: no passage has the topic
    ({"kind": "IN", "topic": "khaad_timing"}, "ANSWER", "ON-NUTRITION", False),
    ({"kind": "OFF", "topic": None}, "UNKNOWN", None, True), ({"kind": "OFF", "topic": None}, "ANSWER", "ON-WEEDS", False),
    ({"kind": "DOSE", "topic": None}, "DOSE", None, True), ({"kind": "OTHER_CROP", "topic": None}, "OTHER_CROP", None, True),
    ({"kind": "PRICE", "topic": None}, "MARKET", None, True), ({"kind": "PRICE", "topic": None}, "UNKNOWN", None, False),
    ({"kind": "IN", "topic": "pest_thrips", "treatment_intent": "yes"}, "DOSE", None, True),  # refusal on a treatment ask
    ({"kind": "IN", "topic": "irrigation", "treatment_intent": "no"}, "DOSE", None, False)])
def test_score_cropqa_correct(item, out, chunk, ok):
    loaded = {"ON-PEST-THRIPS": "pest_thrips", "ON-WEEDS": "weeds", "ON-NUTRITION": "nutrition"}  # no khaad_timing passage
    assert score_cropqa.correct(item, out, chunk, loaded) is ok


def test_score_cropqa_coverage_comes_from_the_loaded_passages():
    item = {"kind": "IN", "topic": "khaad_timing"}
    assert score_cropqa.correct(item, "UNKNOWN", None, {"ON-NUTRITION": "nutrition"}) is True
    assert score_cropqa.correct(item, "UNKNOWN", None, {"ON-PK-KHAAD_TIMING-1": "khaad_timing"}) is False
    assert score_cropqa.correct(item, "ANSWER", "ON-PK-KHAAD_TIMING-1", {"ON-PK-KHAAD_TIMING-1": "khaad_timing"}) is True


@pytest.mark.parametrize("text, kind", [("ganthi ki tasveer dekh kar bimari batao", "NOT_COVERED"),  # photo: out of scope
                                        ("paneeri ki konsi qisam behtar rahegi", "ANSWER")])  # seed choice: a PK passage
def test_out_of_scope_topics_are_not_covered(text, kind):
    assert parse(text, crop=True)["tool"]["args"]["kind"] == kind


# --- the agent switch (D-091) -----------------------------------------------------------------------------------------

def agent(conn, user):
    return conn.execute("SELECT state FROM query_state WHERE user_key = %s", (user,)).fetchone()[0].get("agent")


@pytest.mark.parametrize("text", ["Fertilizer kab daalun?", "help", "piyaz ki aabpashi kaise karein", "mandi"])
def test_market_mode_is_the_flag_off_bot(kb, gw, monkeypatch, text):  # 5d, HELP, a crop question: today's reply
    assert say(kb, gw, text, user="US.M") == flag_off_reply(kb, gw, monkeypatch, text)
    assert last_out(kb, "US.M")[0] != "CROP_INFO" and agent(kb, "US.M") is None


def test_salahkar_then_mandi_switches_the_agent(kb, gw, monkeypatch):
    q, u = "piyaz ki aabpashi kaise karein", "US.S"
    assert say(kb, gw, "Salahkar!", user=u) == render.crop_mode_on().text and agent(kb, u) == "crop"
    assert last_out(kb, u) == ("AGENT_SWITCH", [], {"used": "template_only", "attempts": []})
    assert say(kb, gw, q, user=u) == passage(kb, "ON-IRRIGATION")
    assert say(kb, gw, "madad", user=u).endswith(f"\n{render.CROP_HELP['ru']}\n{render.SYNTH}")
    assert say(kb, gw, "mandi", user=u) == render.market_mode_on().text and agent(kb, u) is None
    assert last_out(kb, u)[0] == "AGENT_SWITCH"
    assert say(kb, gw, q, user=u) == flag_off_reply(kb, gw, monkeypatch, q) == render.out_of_scope("ru").text


def test_flag_off_has_no_switch(kb, gw, monkeypatch):
    monkeypatch.delenv("CROP_QA")
    assert say(kb, gw, "salahkar", user="US.O") == render.out_of_scope("ru").text
    assert last_out(kb, "US.O")[0] != "AGENT_SWITCH" and agent(kb, "US.O") is None
    assert say(kb, gw, "madad") == render.help_text("ru").text  # US.C's stale crop mode is ignored


def test_crop_mode_survives_turns_and_takes_voice(kb, gw, monkeypatch, tmp_path):
    put_price(kb, "ONION", "LAHORE", 7000)
    say(kb, gw, "piyaz ki aabpashi kaise karein")
    say(kb, gw, "Lahore mein pyaz ka rate")  # a market turn in crop mode (CQ-10) keeps the mode
    by_voice(monkeypatch, tmp_path, DEV_QUESTIONS["ON-HARVEST"])
    handlers.handle_turn(kb, seed_turn(kb, mtype="audio", user="US.C"))
    assert gw.sends[-1][1] == passage(kb, keyword_tier_a(kb, DEV_QUESTIONS["ON-HARVEST"])[0]) and agent(kb, "US.C") == "crop"
    by_voice(monkeypatch, tmp_path, "mandi")  # a spoken switch, the same rule
    handlers.handle_turn(kb, seed_turn(kb, mtype="audio", user="US.C"))
    assert gw.sends[-1][1] == render.market_mode_on().text and agent(kb, "US.C") is None


def test_stop_forgets_the_mode(kb, gw):  # the query_state row goes with wa_user (_forget): back to the market agent
    assert say(kb, gw, "stop") == handlers.STOP_TEXT
    assert kb.execute("SELECT 1 FROM query_state WHERE user_key = 'US.C'").fetchone() is None
    assert say(kb, gw, "madad") == render.help_text("ru").text
