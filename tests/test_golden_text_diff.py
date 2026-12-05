"""D-092: golden_text_diff lets wording change but not a number or name inside the text, nor any fact outside it."""
import pytest

from scripts.golden_text_diff import compare

OLD = {"reply": {"buttons": ["F1"], "text": "Rate Rs 5,500 se upar"}, "threshold_per_mann": 5500}


def test_wording_only_change_passes():
    new = {"reply": {"buttons": ["F1"], "text": "Rate bataye hue Rs 5,500 se upar"}, "threshold_per_mann": 5500}
    assert compare(OLD, new) == (1, [], [])


def test_a_number_changed_inside_the_text_fails():
    new = {"reply": {"buttons": ["F1"], "text": "Rate Rs 5,600 se upar"}, "threshold_per_mann": 5500}
    changed, other, nums = compare(OLD, new)
    assert changed == 1 and other == [] and nums


def test_a_fact_or_button_id_change_is_non_text():
    new = {"reply": {"buttons": ["F2"], "text": "Rate Rs 5,500 se upar"}, "threshold_per_mann": 5600}
    assert len(compare(OLD, new)[1]) == 2


@pytest.mark.parametrize("old, new", [
    ("1. Okara: Rs 3,562\n2. Sahiwal: Rs 3,573", "1. Okara: Rs 3,573\n2. Sahiwal: Rs 3,562"),  # two rows swapped
    ("Pyaz · Lahore · 5 Dec · Demo data (synthetic)", "Pyaz · Multan · 5 Dec · Demo data (synthetic)"),
    ("Pyaz · Lahore · 5 Dec · Demo data (synthetic)", "Pyaz · Lahore · 5 Nov · Demo data (synthetic)"),
    ("Rs 5,500 se upar chala gaya.", "Rs 5,500 se neeche chala gaya."),
    ("Pyaz · Lahore · 5 Dec · Demo data (synthetic)", "Pyaz · Lahore · 5 Dec"),
])
def test_a_swapped_number_or_changed_name_inside_the_text_fails(old, new):
    assert compare({"text": old}, {"text": new})[2]


def test_a_button_title_dropped_is_non_text():
    assert compare({"confirm_buttons_plan": ["Haan", "Nahi"]}, {"confirm_buttons_plan": ["Haan"]})[1]
