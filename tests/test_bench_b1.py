"""Task 15.3: the benchmark-run scorers (scripts/bench_b1.py, scripts/stt_bench.py). Pure: no DB, no network."""
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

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


def test_stt_cache_sends_a_note_once(tmp_path, monkeypatch):
    note, cache, calls = tmp_path / "n.ogg", tmp_path / "c.jsonl", []
    note.write_bytes(b"not really audio")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")
    monkeypatch.setattr(stt_bench, "_call_provider", lambda *a: calls.append(a) or {"text": "x", "sane": True, "ms": 1,
                                                                                   "error": ""})
    first = stt_bench.run_provider("scribe", str(note), 3.0, cache)
    assert stt_bench.run_provider("scribe", str(note), 3.0, cache) == first and len(calls) == 1
    stt_bench.run_provider("gemini", str(note), 3.0, cache)  # another provider is another call
    assert len(calls) == 2


def test_live_latency_from_vm_rows():
    rows = "\n".join(["1|t|text|V03||4.0|OOS", "2|t|audio||m|2.0|ok", "3|t|audio||m|3.0|ok", "4|t|audio||m||SILENT",
                      "5|t|text|V06||3.0|OOS"])
    out = bench_b1.live_latency(rows)
    assert out["voice"] == {"n": 2, "p50_s": 2.5, "p90_s": 2.9, "max_s": 3.0}  # the SILENT note had no reply: not counted
    assert out["text"]["n"] == 2 and out["text"]["max_s"] == 4.0


# --- 17.2: run #2 additions (D-079) -------------------------------------------------------------------------------------
# Run #2's probe was rule-OTHER when it ran (results/B2); since D-082 the rules answer 11 of its 12 items. The live
# LLM-latency session (handoffs/2026-12-02_17.2_live_llm_latency.md) uses these instead: bare crop + place, no intent word.
LIVE_LLM_PROBE = ["lahore tamatar", "Okara aloo?", "pyaz Sahiwal", "tamatar Lahore mandi", "Kasur aloo batao",
                  "Sahiwal mein pyaz?", "onion Lahore", "Lahore ki mandi mein tamatar", "Sargodha pyaz ka pata karo",
                  "Faisalabad aloo?", "potato Okara", "Kasur mein tamatar"]


def test_probe_items_are_rule_answered_since_d082_and_the_live_probe_is_left_other():
    from mandi.parse import parse
    items = [json.loads(x) for x in (bench_b1.ROOT / "data/bench2_probe.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [it["id"] for it in items if parse(it["input"])["intent"] == "OTHER"] == ["PROBE-05"]
    assert all(parse(t)["intent"] == "OTHER" for t in LIVE_LLM_PROBE)  # each one is an LLM turn on a fresh phone


def test_rubric_sheet_puts_framed_replies_first_and_is_seeded():
    pool = [{"id": f"x{i}", "input": "q", "reply": "r", "llm_framed": str(i < 3)} for i in range(30)]
    a, b = bench_b1.rubric_sheet([pool]), bench_b1.rubric_sheet([pool])
    assert len(a) == 20 and [r["id"] for r in a[:3]] == ["x0", "x1", "x2"] and a == b


def test_rubric_scores_and_flags_unrated_and_low():
    rows = [{"id": "a", "lang": "5", "range": "", "honesty": "4"}, {"id": "b", "lang": "2", "range": "3", "honesty": "5"},
            {"id": "c", "lang": "", "range": "", "honesty": ""}]
    out = bench_b1.score_rubric(rows)
    assert out["lang"] == {"n": 2, "mean": 3.5, "min": 2} and out["range"]["n"] == 1
    assert out["low"] == ["b"] and out["unrated"] == ["c"]
    rows[0]["lang"] = "6"
    with pytest.raises(ValueError):
        bench_b1.score_rubric(rows)


def test_cost_upper_bound_of_a_voice_turn():
    c = bench_b1.cost_per_turn(531)
    assert c["voice_turn_usd"] < 0.01 and c["llm_usd"] == round(531 * 1.5e-6 * 5, 5)
