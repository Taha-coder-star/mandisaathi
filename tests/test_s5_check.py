"""Task 16.2 (D-074): the scenario 5 checker's pure parts (the sim itself runs on a restored S-DEMO, see D-074)."""
import json

from app import speech
from scripts import s5_check as s5

G = s5.load_golden()


def test_steps_follow_the_golden_order_and_5c_is_the_voice_note():
    st = s5.steps(G)
    assert [s["id"] for s in st] == ["5a", "5b", "5c", "5d", "5e"]
    assert [s["kind"] for s in st] == ["text", "text", "voice", "text", "text"]
    assert st[2]["want"]["text"] == speech.SILENT_TEXT and st[1]["send"] == "Hyderabad mein pyaz?"


def test_the_generated_note_is_silent_to_the_real_precheck():
    path = s5.silent_note()
    try:
        verdict, meta, _, _ = speech.precheck(path)
        assert verdict == "SILENT" and meta["duration_s"] >= 2.9
    finally:
        import os
        os.remove(path)


def results(**texts):
    return [{"step": k, "pass": True, "got": {"text": t, "buttons": []}} for k, t in texts.items()]


def test_common_checks_catch_a_digit_an_stt_attempt_and_an_llm_reply():
    good = results(**{k: G[k]["reply"]["text"] for k in ("5a", "5b", "5d", "5e")})
    logs = {"5c": {"stt_meta": {"precheck": "SILENT", "attempts": []}},
            **{k: {"validator": "template_only", "tools": []} for k in ("5a", "5b", "5d", "5e")}}
    assert all(ok for _, ok, _ in s5._common_checks(good, logs))
    bad = results(**{**{k: G[k]["reply"]["text"] for k in ("5a", "5b", "5e")}, "5d": "Urea 50 kg daalein"})
    worse = {**logs, "5c": {"stt_meta": {"precheck": "OK", "attempts": [{"provider": "scribe"}]}},
             "5d": {"validator": "llm", "tools": []}}
    failed = [name for name, ok, _ in s5._common_checks(bad, worse) if not ok]
    assert len(failed) == 3 and json.dumps(failed)  # number, STT attempt, LLM-written reply
