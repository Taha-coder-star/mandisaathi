"""Post-eval fixes from the ultrareview of #132 (D-094): the reviewer's trigger sentences, crop mode. UNSCORED."""
from datetime import UTC, datetime, timedelta

import pytest

from app import handlers, render
from app import state as qstate
from mandi.kb.search import expand
from mandi.parse import parse, parse_burst
from tests.test_crop_qa import gw, kb, say  # noqa: F401  (fixtures)
from tests.test_handlers import seed_turn
from tests.test_parser import NOW


def kind(text):
    p = parse(text, NOW, crop=True)
    return p["tool"]["args"]["kind"] if p["intent"] == "CROP_INFO" else p["intent"]


@pytest.mark.parametrize("q", ["piyaz ko yuriya kitni deni hai", "piyaz ko uriya kitni deni hai", "piyaz mein nitrojan kitni deni hai",
                               "piyaz ko zinc kitna dena hai", "piyaz ko gandhak kitni chahiye", "piyaz ko sulphur kitna dalun",
                               "piyaz ko potassium kitni deni hai", "piyaz ko sop kitni deni hai", "piyaz ko mop kitni chahiye",
                               "piyaz ko compost kitni deni hai"])
def test_4_dose_with_glossary_spellings(q):
    assert kind(q) == "DOSE"


def test_5_cure_alone_is_not_curing():
    assert "curing" not in {c for _q, cs, _n in expand("thrips ka cure")[0] for c in cs}


def test_7_burst_dose_anywhere_wins():
    p, _ = parse_burst(["kaunsi dawai spray karun", "piyaz par thrips aa gaye hain"], NOW, crop=True)
    assert p["tool"]["args"]["kind"] == "DOSE"


def test_1_how_much_is_not_a_bare_dose_word():
    assert kind("How much is onion in Lahore today?") != "DOSE"
    assert kind("how much water does onion need") != "DOSE"
    assert kind("how much urea for onion") == "DOSE"


def test_3_bag_word_alone_is_not_a_dose():
    assert kind("piyaz ko bori mein kaise store karein") == "ANSWER"
    assert kind("kitni bori urea") == "DOSE" and kind("bori fi acre") == "DOSE"


def test_2_onion_name_with_a_place_stays_a_market_question():
    assert parse("Lahore mein pyaz?", NOW, crop=True)["intent"] != "CROP_INFO"
    assert parse("Lahore mein pyaz ke patte peele", NOW, crop=True)["intent"] == "CROP_INFO"


def test_8_switch_in_a_burst_is_applied_then_the_rest_is_parsed_in_the_new_mode(kb, gw):  # noqa: F811
    say(kb, gw, "mandi")  # back to market mode
    t0 = datetime(2026, 12, 6, 9, tzinfo=UTC)
    jobs = [seed_turn(kb, t, user="US.C", wa_ts=t0 + timedelta(seconds=s)) for t, s in
            (("salahkar", 0), ("piyaz ke patte peele ho rahe hain", 1))]
    handlers.handle_turn(kb, jobs[0])
    assert qstate.load(kb, "US.C", datetime.now(UTC)).get("agent") == "crop"
    body = gw.sends[-1][1]
    assert "sirf mandi" not in body


def test_9_crop_mode_abstention_does_not_say_mandi_only(kb, gw):  # noqa: F811
    body = say(kb, gw, "piyaz khane ke faide")
    assert "sirf mandi" not in body.lower() and body == render.crop_unknown().text
