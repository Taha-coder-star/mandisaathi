"""Task 14.2 (D-064): follow-ups from the stored question, pure part (app/followup.py).

Cases come from file 10 scenario 3 (3a–3c) and file 06 §4.1, with phrasings of my own; not from the held-out multi-turn
benchmark (D-044). A message without an intent word is given here as its slots (`from_spans` with the stored intent),
which is what the parser hook gives in Phase B; messages with an intent word go through `parse` itself.
"""
from datetime import UTC, date, datetime

import pytest

from app import followup as fu
from app.state import apply, snapshot
from mandi.parse import alert_terms, from_spans, parse

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
TODAY = date(2026, 12, 11)


def spans(intent, **kw):
    return from_spans(intent, now=TODAY, **kw)["slots"]


def own(text):
    p = parse(text, TODAY)
    return (None if p["intent"] == "OTHER" else p["intent"]), p["slots"]


def turn(state, text, slots=None, **kw):
    """One follow-up turn: (Followup, state after its patches)."""
    intent, s = own(text) if slots is None else (None, slots)
    f = fu.merge(intent, s, state, text, NOW, **kw)
    return f, (apply(state, f.patches, "text", NOW) if f else state)


def scenario_2():
    p = parse("Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?", TODAY)
    s = p["slots"]
    return apply({}, [{"slot": "intent", "op": "set", "raw": None, "value": p["intent"]},
                      {"slot": "crop", "op": "set", "raw": s["crop"]["raw"], "value": s["crop"]["id"]},
                      {"slot": "place", "op": "set", "raw": s["place"]["raw"], "value": {
                          "canonical": "OKARA", "status": "RESOLVED", "role": "ORIGIN", "mandi_ids": ["OKARA"]}},
                      {"slot": "quantity", "op": "set", "raw": s["quantity"]["raw"], "value": {
                          "value": 50, "unit": "MANN", "value_kg": 2000}}], "text", NOW)


def price_state(crop_raw, place_raw):
    p = parse(f"{place_raw} mein {crop_raw} ka rate", TODAY)
    s = p["slots"]
    return apply({}, [{"slot": "intent", "op": "set", "raw": None, "value": "PRICE_NOW"},
                      {"slot": "crop", "op": "set", "raw": crop_raw, "value": s["crop"]["id"]},
                      {"slot": "place", "op": "set", "raw": place_raw, "value": {
                          "canonical": s["place"]["canonical"], "status": "RESOLVED", "role": "MANDI",
                          "mandi_ids": [s["place"]["canonical"]]}}], "text", NOW)


# --- file 10 scenario 3, end to end on the pure layer --------------------------------------------------------------------

def test_scenario_3a_crop_switch_keeps_origin_and_quantity():
    f, s = turn(scenario_2(), "Aur tamatar?", spans("WHERE_TO_SELL", crop="tamatar"))
    assert f.patches == [{"slot": "crop", "op": "set", "raw": "tamatar", "value": "TOMATO"}]  # no intent patch
    assert f.parsed["outcome"] == "ANSWER"
    assert f.parsed["tool"] == {"name": "best_mandis", "args": {"crop": "TOMATO", "origin": "OKARA", "quantity_kg": 2000}}
    assert snapshot(s) == {"intent": "WHERE_TO_SELL", "crop": "TOMATO", "place": {"canonical": "OKARA", "role": "ORIGIN"},
                           "quantity_kg": 2000, "horizon": None}


def test_scenario_3b_position_reference_forecasts_that_mandi_and_stores_only_the_horizon():
    s3a = turn(scenario_2(), "Aur tamatar?", spans("WHERE_TO_SELL", crop="tamatar"))[1]
    ref = fu.find_ref("2 number wali mandi ka agle hafte ka andaza?")
    assert ref == fu.Ref(2, "2 number", "ka agle hafte ka andaza?")
    intent, slots = own(ref.rest)
    assert intent == "FORECAST" and slots["place"] is None  # cutting the span out stops "wali" being read as a place
    f = fu.merge(intent, slots, s3a, ref.rest, NOW, ref=ref, ref_mandi="FAISALABAD")
    assert f.parsed["tool"] == {"name": "get_forecast", "args": {"crop": "TOMATO", "mandi": "FAISALABAD", "h": 7}}
    assert f.patches == [{"slot": "horizon", "op": "set", "raw": None, "value": {"kind": "DAYS", "h": 7}}]
    s = apply(s3a, f.patches, "text", NOW)
    assert snapshot(s)["intent"] == "WHERE_TO_SELL" and snapshot(s)["place"]["canonical"] == "OKARA"


def test_scenario_3c_bori_correction_asks_the_weight_then_reruns_f2():
    s3b = apply(turn(scenario_2(), "Aur tamatar?", spans("WHERE_TO_SELL", crop="tamatar"))[1],
                [{"slot": "horizon", "op": "set", "raw": None, "value": {"kind": "DAYS", "h": 7}}], "text", NOW)
    f, s = turn(s3b, "Nahi, 100 bori hain", spans("WHERE_TO_SELL", quantity="100 bori"))
    assert f.patches == [{"slot": "quantity", "op": "correct", "raw": "100 bori",
                          "value": {"value": 100, "unit": "BORI", "value_kg": None}}]
    assert (f.parsed["outcome"], f.parsed["clarify_slot"], f.parsed["tool"]) == ("CLARIFY", "quantity_unit", None)
    assert snapshot(s)["quantity_kg"] is None  # never assumed
    f, s = turn(s, "50 kg", spans("WHERE_TO_SELL", quantity="50 kg"), bori_open=True)  # the [50 kg] tap's text
    assert f.bori == {"count": 100, "bag_kg": 50, "kg": 5000}
    assert f.parsed["tool"] == {"name": "best_mandis", "args": {"crop": "TOMATO", "origin": "OKARA", "quantity_kg": 5000}}
    assert snapshot(s)["quantity_kg"] == 5000 and s["quantity"]["corrected_from"]["value"]["value_kg"] is None


def test_bag_weight_only_while_the_bori_question_is_open():
    s = turn(scenario_2(), "nahi 20 bori", spans("WHERE_TO_SELL", quantity="20 bori"))[1]
    f = turn(s, "60", spans("WHERE_TO_SELL", quantity="60"))[0]  # question not open: "60" is a unit-less quantity
    assert f.bori is None and f.parsed["clarify_slot"] == "quantity_unit"
    f = turn(s, "60", spans("WHERE_TO_SELL", quantity="60"), bori_open=True)[0]  # [Doosra] then "60"
    assert f.bori == {"count": 20, "bag_kg": 60, "kg": 1200} and f.parsed["tool"]["args"]["quantity_kg"] == 1200
    assert turn(scenario_2(), "60 kg", spans("WHERE_TO_SELL", quantity="60 kg"), bori_open=True)[0].bori is None  # no bori


# --- file 06 §4.1 shapes ------------------------------------------------------------------------------------------------

def test_place_add_answers_every_mandi_in_order():
    f, s = turn(price_state("aloo", "Sahiwal"), "Lahore ka bhi batao", spans("PRICE_NOW", place="Lahore"))
    assert f.patches[0]["op"] == "add"
    assert f.parsed["tool"] == [{"name": "price_now", "args": {"crop": "POTATO", "mandi": "SAHIWAL"}},
                                {"name": "price_now", "args": {"crop": "POTATO", "mandi": "LAHORE"}}]
    assert snapshot(s)["place"]["canonical"] == "SAHIWAL"


def test_place_add_under_where_to_sell_is_that_mandis_detail_card():
    f = turn(scenario_2(), "Lahore ka bhi", spans("WHERE_TO_SELL", place="Lahore"))[0]
    assert f.parsed["tool"] == {"name": "best_mandis", "args": {"crop": "ONION", "origin": "OKARA", "quantity_kg": 2000,
                                                                "mandi": "LAHORE"}}


def test_place_switch_keeps_the_origin_role_and_quantity():
    f, s = turn(scenario_2(), "Kasur se?", spans("WHERE_TO_SELL", place="Kasur"))
    assert f.parsed["tool"]["args"] == {"crop": "ONION", "origin": "KASUR", "quantity_kg": 2000}
    assert snapshot(s)["place"] == {"canonical": "KASUR", "role": "ORIGIN"}


def test_quantity_correction():
    f, s = turn(scenario_2(), "nahi, 80 mann", spans("WHERE_TO_SELL", quantity="80 mann"))
    assert f.patches[0]["op"] == "correct" and f.parsed["tool"]["args"]["quantity_kg"] == 3200
    assert s["quantity"]["corrected_from"]["value"]["value_kg"] == 2000


def test_horizon_change_is_stored_as_a_forecast():
    f, s = turn(price_state("pyaz", "Lahore"), "agle hafte?")
    assert [p["slot"] for p in f.patches] == ["intent", "horizon"]
    assert f.parsed["tool"] == {"name": "get_forecast", "args": {"crop": "ONION", "mandi": "LAHORE", "h": 7}}
    assert snapshot(s)["intent"] == "FORECAST"


def test_crop_switch_on_a_forecast_keeps_the_horizon():
    s = turn(price_state("pyaz", "Lahore"), "agle hafte?")[1]
    f = turn(s, "aur aloo", spans("FORECAST", crop="aloo"))[0]
    assert f.parsed["tool"] == {"name": "get_forecast", "args": {"crop": "POTATO", "mandi": "LAHORE", "h": 7}}


def test_reference_word_decides_the_tool():
    s = scenario_2()
    r = fu.find_ref("pehli wali ka rate batao")
    intent, slots = own(r.rest)
    f = fu.merge(intent, slots, s, r.rest, NOW, ref=r, ref_mandi="SAHIWAL")
    assert f.parsed["tool"] == {"name": "price_now", "args": {"crop": "ONION", "mandi": "SAHIWAL"}} and f.patches == []
    r = fu.find_ref("3 number ki tafseel")
    intent, slots = own(r.rest)
    f = fu.merge(intent, slots, s, r.rest, NOW, ref=r, ref_mandi="LAHORE")
    assert f.parsed["tool"] == {"name": "best_mandis", "args": {"crop": "ONION", "origin": "OKARA", "quantity_kg": 2000,
                                                                "mandi": "LAHORE"}}
    assert f.parsed["intent"] == "WHERE_TO_SELL" and f.patches == []


def test_missing_slot_still_asks():
    f = turn(price_state("pyaz", "Lahore"), "kal ka?", spans("PRICE_NOW", horizon="kal"))[0]
    assert f.parsed["outcome"] == "CLARIFY" and f.parsed["clarify_slot"] == "horizon"
    s = apply({}, [{"slot": "intent", "op": "set", "raw": None, "value": "WHERE_TO_SELL"}], "text", NOW)
    f = turn(s, "tamatar", spans("WHERE_TO_SELL", crop="tamatar"))[0]
    assert f.parsed["clarify_slot"] == "place"


@pytest.mark.parametrize("state, text, slots", [
    ({}, "aur tamatar?", None),  # nothing stored: not a follow-up
    ("s2", "Lahore mein aloo ka rate", None),  # a complete new question
    ("s2", "theek hai shukriya", None),  # nothing to follow up
    ("s2", "aur kya haal hai", None),
])
def test_not_a_follow_up(state, text, slots):
    st = scenario_2() if state == "s2" else state
    intent, s = own(text)
    assert fu.merge(intent, s, st, text, NOW) is None


@pytest.mark.parametrize("text, pos", [
    ("2 number wali ki tafseel", 2), ("number 3 ka rate", 3), ("pehli wali", 1), ("doosri wali mandi ka andaza", 2),
    ("the second one", 2), ("دوسری والی منڈی کا ریٹ", 2), ("teen no wali", 3), ("1 number wali ki tafseel", 1),
    ("3 wali ki tafseel", 3), ("1 wali", 1), ("2 wala ki tafseel", 2), ("2 والی کی تفصیل", 2),
])
def test_find_ref(text, pos):
    assert fu.find_ref(text).position == pos


@pytest.mark.parametrize("text", ["50 mann pyaz", "nahi, 2 mann", "doosri mandi", "pehle wala", "no 2 mann", "2 bori",
                                  "50 wali bori", "100 wala bag", "4 wali", "10 wali ki tafseel", "3 one"])
def test_find_ref_ignores(text):
    assert fu.find_ref(text) is None


def test_ops_and_bag_weight():
    assert fu.ops("Nahi, 100 bori hain") == (True, False) and fu.ops("Lahore ka bhi") == (False, True)
    assert fu.ops("abhi nahi") == (False, False)
    assert [fu.bag_weight(t) for t in ("50 kg", "60", "100 kilo", "2.5", "300 kg", "5 mann")] == [50, 60, 100, None, None, None]


def test_tap_text():
    assert [fu.tap_text(b) for b in ("BAG_50", "BAG_100", "DETAIL_1", "CROP:TOMATO", "PLACE:LAHORE")] == [
        "50 kg", "100 kg", "1 number wali ki tafseel", "Tamatar", "Lahore"]
    assert [fu.tap_text(b) for b in ("BAG_OTHER", "ALERT", "TRANSPORT", "REF:LAHORE", "CROP:NOPE", "PLACE:NOPE")] == [None] * 6
    assert fu.find_ref(fu.tap_text("DETAIL_1")).position == 1
    assert own(fu.tap_text("F1"))[1]["horizon"] == {"kind": "DAYS", "h": 1}


# --- alert follow-ups (D-073; phrasings of my own, not the held-out M-CMD items) -------------------------------------------

def alert_state(text="Okara mein aloo 2000 se upar jaye to batana"):
    p = parse(text, TODAY)
    from app.handlers import _patches
    return apply({}, _patches(p), "text", NOW)


def alert_turn(state, text):
    d, t = alert_terms([text])
    return turn(state, text, direction=d, threshold=t)


def test_alert_terms_reads_the_direction_and_number_of_an_alert_message_only():
    assert alert_terms(["agar 2400 se upar chala jaye to message karna"]) == ("ABOVE", 2400)
    assert alert_terms(["pyaz ka rate", "isay 900 se neeche kar do"]) == ("BELOW", 900)
    assert alert_terms(["aur tamatar?"]) == (None, None)


def test_a_new_number_after_an_alert_keeps_crop_and_mandi_and_is_set_threshold():
    f, s = alert_turn(alert_state(), "agar 2400 se upar chala jaye to message karna")
    assert f.patches == []  # the number is not a state slot; intent, crop and place stay
    assert f.parsed["tool"] == {"name": "set_alert", "args": {"crop": "POTATO", "mandi": "OKARA", "direction": "ABOVE",
                                                              "threshold": 2400}}
    assert (f.parsed["intent"], f.parsed["outcome"], f.parsed["alert_action"]) == ("ALERT", "ANSWER", "SET_THRESHOLD")


def test_a_new_direction_after_an_alert_is_read_too():
    f, _ = alert_turn(alert_state(), "isay 1500 se neeche kar do")
    assert f.parsed["tool"]["args"] == {"crop": "POTATO", "mandi": "OKARA", "direction": "BELOW", "threshold": 1500}


def test_an_alert_after_a_price_question_subscribes_for_its_crop_and_mandi():
    f, s = alert_turn(price_state("pyaz", "Lahore"), "3000 se upar jaye to batana")
    assert f.patches == [{"slot": "intent", "op": "set", "raw": None, "value": "ALERT"}]
    assert f.parsed["tool"]["args"] == {"crop": "ONION", "mandi": "LAHORE", "direction": "ABOVE", "threshold": 3000}
    assert f.parsed["alert_action"] == "SUBSCRIBE" and s["intent"]["value"] == "ALERT"


def test_an_alert_after_where_to_sell_watches_the_origin_as_a_mandi():
    f, _ = alert_turn(scenario_2(), "4000 se upar jaye to batana")
    assert f.parsed["tool"]["args"]["mandi"] == "OKARA" and f.parsed["slots"]["place"]["role"] == "MANDI"


def test_an_alert_with_a_crop_switch_is_a_new_subscription():
    f, _ = alert_turn(alert_state(), "tamatar 3000 se upar ho to batana")
    assert f.parsed["tool"]["args"] == {"crop": "TOMATO", "mandi": "OKARA", "direction": "ABOVE", "threshold": 3000}
    assert f.parsed["alert_action"] == "SUBSCRIBE"


def test_an_alert_with_bhi_and_a_new_mandi_is_on_that_mandi_only():
    f, s = alert_turn(alert_state(), "Lahore mein bhi 3000 se upar chala jaye to message karna")
    assert f.parsed["tool"]["args"] == {"crop": "POTATO", "mandi": "LAHORE", "direction": "ABOVE", "threshold": 3000}
    assert f.parsed["alert_action"] == "SUBSCRIBE"  # a second subscription: the Okara one is not replaced
    assert s["place"]["value"]["canonical"] == "LAHORE" and s["place"]["value"]["mandi_ids"] == ["LAHORE"]


def test_no_number_or_a_position_is_not_an_alert_follow_up():
    assert alert_turn(alert_state(), "aur tamatar?")[0] is None  # an alert needs its own number: the normal path asks
    ref = fu.find_ref("2 number wali 3000 se upar ho to batana")
    f = fu.merge("ALERT", parse(ref.rest, TODAY)["slots"], alert_state(), "x", NOW, ref=ref, ref_mandi="SAHIWAL",
                 direction="ABOVE", threshold=3000)
    assert f is None


def test_find_named_is_the_position_of_a_listed_mandi_by_its_detail_word():
    shown = ["OKARA", "SAHIWAL", "FAISALABAD"]
    r, m = fu.find_named("Sahiwal ki tafseel", shown)
    assert (r.position, r.raw, r.rest, m) == (2, "Sahiwal", "ki tafseel", "SAHIWAL")
    assert fu.find_named("Faisalabad ka hisaab", shown)[0].position == 3
    r, _ = fu.find_named("Pyaz 50 mann Okara se 1. Okara 2. Sahiwal 3. Faisalabad Sahiwal ki tafseel", shown)
    assert r.position == 2 and r.rest.endswith("3. Faisalabad ki tafseel")
    assert fu.find_named("Lahore ki tafseel", shown) is None      # not in the list
    assert fu.find_named("Sahiwal ka rate", shown) is None        # no detail word
