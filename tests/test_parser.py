"""Task 7.1: rule-based parser. parse() returns the benchmark gold shape (SPEC §2.1/§2.5).

One case per intent and per producible outcome (GRACEFUL_FAIL is a voice-control outcome, not reachable from text);
spans for alias / Urdu script / number words / Punjabi crop names; the two-crop list; STOP; a fuzzy span; plus a
regression floor on the overall D9 scores set just below the first measured numbers (D-031)."""
import json
from datetime import date
from pathlib import Path

import pytest

from mandi.parse import parse
from scripts.score_parser import metrics, score

ROOT = Path(__file__).resolve().parent.parent
NOW = date(2026, 12, 11)  # S-DEMO reference so MONTH horizons match gold (D-025)


def _gold():
    items = {}
    for name, use_roman in (("text.jsonl", False), ("voice.jsonl", True)):
        for line in (ROOT / "data/benchmark" / name).read_text(encoding="utf-8").splitlines():
            it = json.loads(line)
            items[it["id"]] = (it["gold_transcript"]["roman"] if use_roman else it["input"], it["gold"])
    return items


GOLD = _gold()

# id -> what it exercises. Together these cover every intent, every text-reachable outcome, and each span kind.
CASES = {
    "T-EN-01": "PRICE_NOW / ANSWER / English alias",
    "T-RU-04": "FORECAST / 'kal' + future verb / spelling variant",
    "T-RU-07": "WHERE_TO_SELL / number word 'dedh sau' / origin role",
    "T-RU-01": "OUTLOOK / Punjabi crop 'kanak' / month horizon / WHEAT-only-under-OUTLOOK",
    "T-RU-11": "ALERT / direction + threshold / alert_action",
    "T-EN-05": "STOP",
    "T-EN-06": "HELP / no tool",
    "T-OOS-03": "OTHER -> OUT_OF_SCOPE",
    "T-AMB-01": "CLARIFY crop (no crop, no place)",
    "T-AMB-03": "CLARIFY place ('<word> mandi' -> UNKNOWN)",
    "T-AMB-02": "CLARIFY quantity_unit (bori, value_kg null)",
    "T-AMB-04": "CLARIFY horizon (bare 'kal ka rate' -> AMBIGUOUS)",
    "T-AMB-06": "two crops -> crop list + two tool calls",
    "T-OOS-01": "OUT_OF_COVERAGE crop (kapas)",
    "T-OOS-02": "OUT_OF_COVERAGE place (Hyderabad)",
    "T-UR-01": "Urdu-script spans + Urdu 'ریٹ' intent trigger",
    "T-UR-03": "Urdu-script sell verb 'بیچوں' -> WHERE_TO_SELL",
    "T-RU-06": "number word 'sau'",
    "V16": "Punjabi crop 'gandha' (voice transcript)",
}


@pytest.mark.parametrize("item_id", CASES, ids=lambda i: f"{i}:{CASES[i]}")
def test_parses_benchmark_item_to_gold(item_id):
    text, gold = GOLD[item_id]
    assert parse(text, NOW) == gold


def test_two_crops_make_a_list():
    out = parse("Bahawalpur mein pyaz aur aloo ka rate", NOW)
    assert [c["id"] for c in out["slots"]["crop"]] == ["ONION", "POTATO"]
    assert [t["args"]["crop"] for t in out["tool"]] == ["ONION", "POTATO"]


def test_fuzzy_span_resolves_a_misspelled_crop():
    out = parse("tamatr ka rate Lahore mein", NOW)  # 'tamatr' is not an exact alias -> fuzzy to TOMATO
    assert out["slots"]["crop"]["id"] == "TOMATO" and out["intent"] == "PRICE_NOW"


def test_alert_message_keeps_quantity_null():
    # the threshold sits after the crop, so it is never read as a quantity (quantity stays null, as gold wants)
    out = parse("Gujranwala mein aloo 2000 se upar jaye to mujhe bata dena", NOW)
    assert out["slots"]["quantity"] is None
    assert out["tool"]["args"]["threshold"] == 2000 and out["tool"]["args"]["direction"] == "ABOVE"


def test_stop_is_detected_whole_message_only():
    assert parse("STOP", NOW)["intent"] == "STOP"
    assert parse("band karo", NOW)["tool"] == {"name": "stop", "args": {}}
    assert parse("Lahore mein pyaz ka rate", NOW)["intent"] != "STOP"  # 'stop' not present


# --- regression floor: overall D9 scores must not silently drop below the first measured numbers (D-031) ------------
# First measured (2026-11-27): intent 100%, critical-slot text 100% / voice 96.7%, tool 100%, clarify-AMB 100%,
# unneeded-clarify 0%, OOS redirect 100%. Floors are set a few points below, so a later change that regresses fails.
FLOOR = {
    "intent accuracy (all)": (98.0, "min"),
    "critical-slot exact match (text)": (97.0, "min"),
    "critical-slot exact match (voice)": (93.0, "min"),
    "clarification asked on AMB": (95.0, "min"),
    "unnecessary clarifications on clear items": (5.0, "max"),
    "out-of-scope requests redirected": (100.0, "min"),
    "correct tool": (97.0, "min"),
}


def test_regression_floor_on_the_benchmark():
    rows, parsed_by_id = score(NOW)
    mx = {k: v for k, (v, _thr) in metrics(rows, parsed_by_id).items()}
    for name, (bound, kind) in FLOOR.items():
        value = mx[name]
        if kind == "min":
            assert value >= bound, f"{name} = {value:.1f}% dropped below floor {bound}%"
        else:
            assert value <= bound, f"{name} = {value:.1f}% rose above ceiling {bound}%"


# --- task 14.1: a burst of messages is one turn (parse_burst, D-063) --------------------------------------------------------
from mandi.parse import parse_burst  # noqa: E402


@pytest.mark.parametrize("text", ["Lahore mein pyaz ka aaj ka rate kya hai?", "stop", "help", "kya haal hai",
                                  "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"])
def test_one_text_burst_is_parse(text):
    assert parse_burst([text], date(2025, 12, 18)) == (parse(text, date(2025, 12, 18)),
                                                       {"intent": 0, "crop": 0, "place": 0, "quantity": 0, "horizon": 0})


def test_burst_slots_come_from_the_messages_that_set_them():
    p, won = parse_burst(["mere paas 50 mann pyaz hai", "kahan bechun?", "Okara se"], date(2025, 12, 18))
    assert (p["outcome"], p["tool"]) == ("ANSWER", {"name": "best_mandis", "args": {
        "crop": "ONION", "origin": "OKARA", "quantity_kg": 2000}})
    assert won == {"intent": 1, "crop": 0, "quantity": 0, "place": 2}


def test_a_later_place_corrects_the_earlier_one():
    p, won = parse_burst(["pyaz ka rate okara", "nahi Lahore"], date(2025, 12, 18))
    assert p["tool"] == {"name": "price_now", "args": {"crop": "ONION", "mandi": "LAHORE"}} and won["place"] == 1


def test_burst_without_an_intent_is_the_joined_parse():
    texts = ["pyaz", "Lahore", "50 mann"]
    assert parse_burst(texts)[0] == parse("\n".join(texts))


# --- D-070: "andaza" names a forecast; without a time phrase the horizon is asked -----------------------------------------

def test_andaza_without_a_time_phrase_asks_the_horizon():
    p = parse("Lahore mein tamatar ka andaza?", date(2026, 1, 13))
    assert (p["intent"], p["outcome"], p["clarify_slot"]) == ("FORECAST", "CLARIFY", "horizon")


def test_andaza_with_an_autocorrected_time_phrase_answers_h7():
    p = parse("Lahore mein tamatar ka angle hafte ka andaza?", date(2026, 1, 13))
    assert (p["intent"], p["outcome"], p["slots"]["horizon"]) == ("FORECAST", "ANSWER", {"kind": "DAYS", "h": 7})


def test_a_rate_question_is_still_price_now():
    assert parse("Lahore mein tamatar ka rate?", date(2026, 1, 13))["intent"] == "PRICE_NOW"


@pytest.mark.parametrize("text", ["andazan tamatar ka rate Okara kitna hai", "tamatar ka rate Okara andaz se batao",
                                  "Okara mein tamatar ka andazan rate"])
def test_andazan_roughly_is_not_a_forecast_word(text):
    """Review of D-070: "andazan" / "andaz se" = roughly; a price question stays PRICE_NOW (whole-word "andaza" only)."""
    assert parse(text, date(2026, 1, 13))["intent"] == "PRICE_NOW"


# --- 16.2 (D-074): no intent word, but an out-of-coverage place or crop ---------------------------------------------------

@pytest.mark.parametrize("text", ["Hyderabad mein pyaz?", "Karachi tamatar?", "kapas?", "Quetta mein aloo"])
def test_naming_an_uncovered_place_or_crop_is_out_of_coverage_without_an_intent_word(text):
    p = parse(text)
    assert (p["intent"], p["outcome"], p["tool"]) == ("PRICE_NOW", "OUT_OF_COVERAGE", None)


@pytest.mark.parametrize("text", ["Lahore mein pyaz?", "Fertilizer kab daalun?", "mausam kaisa hai"])
def test_a_covered_or_unnamed_bare_message_stays_other(text):
    assert parse(text)["intent"] == "OTHER"  # unchanged: the LLM may route it, else the scope redirect


def test_a_follow_up_keeps_the_stored_intent_for_an_uncovered_crop():
    assert parse("aur kapas?", default_intent="FORECAST")["intent"] == "FORECAST"  # default_intent wins, as before


# --- 17.2: "kal ... ho ga" split future verb (V12 / V18 live in 15.3), "gandhe" oblique crop alias (V30) -----------------
@pytest.mark.parametrize("text", ["Lahore mein kal tamatar ka rate kya ho ga", "لاہور میں کل ٹماٹر کا ریٹ کیا ہو گا",
                                  "kal pyaz Okara mein kitne ki ho gi"])
def test_kal_with_a_split_future_verb_is_tomorrow(text):
    p = parse(text)
    assert p["intent"] == "FORECAST" and p["slots"]["horizon"] == {"kind": "DAYS", "h": 1}


@pytest.mark.parametrize("text", ["Okara mein gandhe ka rate", "اوکاڑا میں گندھے کا ریٹ"])
def test_oblique_gandhe_is_onion(text):
    assert parse(text)["slots"]["crop"]["id"] == "ONION"


@pytest.mark.parametrize("span", ["okara mandi", "Okara ki mandi", "okara wali mandi", "اوکاڑا کی منڈی"])
def test_llm_place_span_with_mandi_still_resolves(span):  # 17.2 grounding probe PROBE-02
    from mandi.parse import from_spans
    p = from_spans("PRICE_NOW", crop="aloo", place=span)
    assert p["slots"]["place"]["canonical"] == "OKARA" and p["outcome"] == "ANSWER"


def test_an_unknown_place_with_mandi_stays_unknown():
    from mandi.parse import from_spans
    assert from_spans("PRICE_NOW", crop="aloo", place="Block mandi")["slots"]["place"]["status"] == "UNKNOWN"


# --- D-082: rate / where-to-sell phrasings without a rate word (17.2 live probe sent after a forecast) -----------------
# Without an intent word of its own, a message inherited the stored FORECAST (14.2 follow-ups), so after one forecast
# these got 7-day ranges, and "aaj" then left every later turn on "Kitne din?".
@pytest.mark.parametrize("text, intent", [
    ("Lahore mein tamatar kitne ka chal raha hai", "PRICE_NOW"), ("okara mandi aloo ka kya scene hai", "PRICE_NOW"),
    ("Sahiwal tomato kya chal raha", "PRICE_NOW"), ("bhai Kasur ki mandi mein aaloo kitne mein bik rahe hain", "PRICE_NOW"),
    ("what is tomato going for in Faisalabad", "PRICE_NOW"), ("Sargodha pyaz bhaav", "PRICE_NOW"),
    ("Lahore ki mandi mein aaj tamatar kis daam bika", "PRICE_NOW"), ("Faisalabad pyaz kitne ka hai", "PRICE_NOW"),
    ("Sahiwal mein piyaz ki mandi kaisi hai aaj", "PRICE_NOW"), ("Faisalabad mein tamatar ka kya haal hai", "PRICE_NOW"),
    ("Sahiwal mein pyaz aaj?", "PRICE_NOW"),
    ("Okara se 50 mann pyaz hai, sab se zyada paisa kidhar milega", "WHERE_TO_SELL"),
    ("mere paas 40 mann tamatar Okara mein, kidhar le ke jaun", "WHERE_TO_SELL"),
    # unchanged: a future horizon still wins over a rate phrase; "andaza" still asks the horizon
    ("agle hafte Lahore mein tamatar kitne ka hoga", "FORECAST"), ("aaj ka andaza Lahore pyaz", "FORECAST"),
])
def test_rate_phrasings_have_an_intent_of_their_own(text, intent):
    from mandi.parse import has_intent_word
    assert parse(text, NOW)["intent"] == intent
    assert has_intent_word([text])  # so a stored FORECAST is not inherited (handlers._turn)


# D-088: the live scenario-2 Scribe transcript of rehearsal #3 spelt "bechoon" as بھیجوں. Without the stem the message had
# no intent word, so after s1 it inherited the stored PRICE_NOW (a rate card for Okara, no F2 list for s3).
@pytest.mark.parametrize("text", ["میرے پاس پچاس من پیاز ہے، اوکاڑہ میں کہاں بھیجوں؟",
                                  "میرے پاس پچاس من پیاز ہے، اوکاڑہ میں کہاں بیچوں؟"])
def test_urdu_script_sell_verb_spellings_are_where_to_sell(text):
    from mandi.parse import has_intent_word
    assert has_intent_word([text])
    for default in (None, "PRICE_NOW"):
        p = parse(text, NOW, default_intent=default)
        assert p["intent"] == "WHERE_TO_SELL" and p["outcome"] == "ANSWER"
        assert p["tool"]["args"] == {"crop": "ONION", "origin": "OKARA", "quantity_kg": 2000}


@pytest.mark.parametrize("text", ["kitne din", "kitne mann", "salam kya haal hai", "kaise hain aap", "aaj kya haal hai",
                                  "aaj?", "Sahiwal mein?", "lahore tamatar"])
def test_answers_greetings_and_bare_follow_ups_have_no_intent_word(text):
    from mandi.parse import has_intent_word
    assert not has_intent_word([text])  # bot-question answers, greetings, and 14.2 follow-ups keep their old path
