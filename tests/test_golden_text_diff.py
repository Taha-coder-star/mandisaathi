"""D-092: golden_text_diff lets wording change but not a number inside the text, nor any fact outside it."""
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
