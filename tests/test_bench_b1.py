"""Task 15.3: the benchmark-run scorers (scripts/bench_b1.py, scripts/stt_bench.py). Pure: no DB, no network."""
import json
from datetime import UTC, date, datetime
from pathlib import Path

from scripts import bench_b1, stt_bench
from scripts.score_parser import _field_ok

ROOT = Path(__file__).resolve().parent.parent
DAY = date(2026, 12, 1)  # any December day: the MONTH horizons in gold (Feb, Mar, Apr) resolve to 2027 (SPEC §2.5)
MT = {it["id"]: it for it in map(json.loads, (ROOT / "data/benchmark/multiturn.jsonl").read_text(encoding="utf-8").splitlines())}
VOICE = stt_bench.gold_items()


def _mt(item_id):
    return bench_b1.score_multiturn_item(MT[item_id], datetime(2026, 12, 1, 5, tzinfo=UTC))


def test_multiturn_follow_up_reference_and_stop_hit():
    for i in ("M-FU-01", "M-FU-09", "M-FU-18", "M-CMD-09"):  # crop switch, position ref, bori correction, STOP
        assert _mt(i)["target_ok"], i


def test_multiturn_known_miss_is_scored_as_a_miss():
    r = _mt("M-CMD-07")  # "meri alerts dikhao": no LIST action in the parser (D-068)
    assert not r["target_ok"] and not r["alert_action_ok"]


def test_reference_past_the_list_is_not_answered():
    it = MT["M-FU-09"]
    parsed, after = bench_b1.bot_turn("5 number wali ki tafseel", it["context"][-1]["state_after"], ["LAHORE"],
                                      datetime(2026, 12, 1, 5, tzinfo=UTC))
    assert parsed is None and after == it["context"][-1]["state_after"]


def test_llm_arm_retries_a_429_and_never_falls_back_to_rules(monkeypatch):
    from app import turn
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    answer = {"candidates": [{"content": {"parts": [{"functionCall": {"name": "update_query", "args": {
        "intent": "PRICE_NOW", "crop": "pyaz", "place": "Lahore"}}}]}}], "usageMetadata": {"totalTokenCount": 7}}
    calls, waits = [], []

    def post(body, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise turn.LLMError("HTTP 429", 429)
        return answer

    monkeypatch.setattr(turn, "_post", post)
    r = bench_b1.llm_once("Lahore mein pyaz ka rate", DAY, wait=waits.append)
    assert r["tries"] == 2 and waits == [30] and r["tokens"] == [7] and turn._rule_only_until == 0.0
    assert r["parsed"]["tool"] == {"name": "price_now", "args": {"crop": "ONION", "mandi": "LAHORE"}}

    monkeypatch.setattr(turn, "_post", lambda b, t: (_ for _ in ()).throw(turn.LLMError("HTTP 429", 429)))
    r = bench_b1.llm_once("Lahore mein pyaz ka rate", DAY, tries=2, wait=waits.append)
    assert r["parsed"] is None and r["error"] == "HTTP 429"


def test_a_failed_llm_run_misses_even_an_out_of_scope_item():
    gold = json.loads(next(x for x in (ROOT / "data/benchmark/text.jsonl").read_text(encoding="utf-8").splitlines()
                           if '"T-OOS-03"' in x))["gold"]
    assert not any(_field_ok(f, bench_b1.FAILED, gold) for f in ("intent", "crop", "outcome", "tool"))


def test_stt_score_from_a_transcript():
    it = VOICE["V06"]
    good = stt_bench.score_voice(it["gold_transcript"]["roman"], True, it, DAY)
    assert good["A_ok"] and good["crit_ok"] and good["usable"] and good["wer"] == 0.0
    urdu = stt_bench.score_voice(it["gold_transcript"]["urdu"], True, it, DAY)
    assert urdu["wer"] == 0.0  # scored against the Urdu-script gold
    no_place = stt_bench.score_voice("mere paas sau mann aloo hai, kahan bechoon", True, it, DAY)
    assert not no_place["A_ok"] and 0 < no_place["wer"] < 1
    assert not stt_bench.score_voice("", False, it, DAY)["A_ok"]
    assert not stt_bench.usable("मेरे पास आलू", True)  # Devanagari: the parser cannot read it


def test_controls_and_report_never_pass_what_was_not_measured():
    assert stt_bench.invented("<noise>", True) and not stt_bench.invented("", False)
    rules = {"metrics": {"intent accuracy (text)": 100.0, "critical-slot exact match (text)": 100.0,
                         "critical-slot exact match (voice)": 96.7, "clarification asked on AMB": 100.0,
                         "unnecessary clarifications on clear items": 0.0, "out-of-scope requests redirected": 100.0,
                         "correct tool": 100.0}}
    mt = {"followup_target_pct": 95.0, "commands_pct": 50.0, "stop_ok": True}
    rows = bench_b1.criteria(rules, mt, None, None, None)
    assert all(s != "PASS" for a, n, v, t, s in rows if a in ("A", "E", "F") or "e2e" in n or "controls" in n)
    assert {s for a, n, *_, s in rows if a == "A" or "script usable" in n} == {"PENDING-PHASE-2"}
