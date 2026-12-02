# Benchmark run #1 (task 15.3)

S-DEMO day 2026-12-11; e2e clock DEMO_AS_OF = 2026-12-12T10:00:00+05:00. Method: D-071. Scripts: `scripts/bench_b1.py` (rules, multiturn, llm, e2e, report), `scripts/stt_bench.py` (voice, phase 2), `scripts/score_parser.py`. Thresholds: file 05 §5 = file 10 §6. Synthetic benchmark, demo data (synthetic).

**In-sample caveat.** The rule parser and the follow-up engine were developed against these very items (7.1, 9.4, 14.2, D-070), so the rule numbers are in-sample, not an estimate of accuracy on new farmer messages. The LLM arm is not tuned on them.

| Area | Criterion | Value | Threshold | Status |
|---|---|---|---|---|
| A | voice items, all critical slots transcribed: scribe (overall) | 90.0% | >= 85% | PASS |
| A | same, QUIET items only: scribe | 100.0% | >= 90% | PASS |
| B | script usable by the parser: scribe | 100.0% | >= 95% | PASS |
| A | WER / CER (reported, not gating): scribe | 0.24 / 0.21 | - | REPORTED |
| A | voice items, all critical slots transcribed: gemini (overall) | 60.0% | >= 85% | FAIL |
| A | same, QUIET items only: gemini | 50.0% | >= 90% | FAIL |
| B | script usable by the parser: gemini | 90.0% | >= 95% | FAIL |
| A | WER / CER (reported, not gating): gemini | 0.35 / 0.20 | - | REPORTED |
| B | invented content on silence / music controls (pipeline: pre-check, then STT) | 0 | 0 | PASS |
| B | intent accuracy, text (rules) | 100.0% | >= 95% | PASS |
| C | critical-slot exact match, text (rules) | 100.0% | >= 95% | PASS |
| C | critical-slot exact match, voice gold transcripts (rules; parser only, not e2e) | 96.7% | >= 90% (reference) | REPORTED |
| C | critical-slot exact match, voice end-to-end (best STT + rules) | 90.0% | >= 90% | PASS |
| C | voice-vs-paired-text gap | 0.0 pts | <= 7 points | PASS |
| D | clarification asked on designed-ambiguous items (rules) | 100.0% | >= 90% | PASS |
| D | unnecessary clarifications on clear items (rules) | 0.0% | <= 10% | PASS |
| D | out-of-scope requests redirected (parser outcome) | 100.0% | 100% | PASS |
| D | out-of-scope requests redirected (e2e reply text) | 100.0% | 100% | PASS |
| D | correct tool selected (rules, parse) | 100.0% | >= 95% | PASS |
| D | correct tool selected (e2e, logged tool calls) | 100.0% | >= 95% | PASS |
| D | out-of-scope requests redirected (e2e, rules + LLM on CLARIFY/OTHER) | 100.0% | 100% | PASS |
| D | numbers in replies not in a tool result (e2e text; 0 LLM-framed replies) | 0 | 0 | NOT MEASURED (no reply was LLM-framed: template-only replies cannot carry one) |
| D | forecasts sent for uncovered series (e2e; 4 sent; uncovered asked: T-RU-04, T-MX-08) | 0 | 0 | PASS |
| D | correct target on the 20 follow-up turns | 95.0% | >= 90% | PASS |
| D | alert commands + STOP (10; no file 05 threshold) | 50.0% | - (STOP never-cut) | REPORTED |
| E | text latency p50 / p90, laptop sim (handle_turn only) | 0.14 s / 0.20 s | <= 4 s / <= 7 s | NOT MEASURED (live; sim excludes webhook, 1.5 s debounce, worker poll, Meta delivery) |
| E | text latency of the 7 LLM turns, laptop sim + real gemini-flash-lite-latest | median 1.4 s, max 2.8 s | (inside p90 <= 7 s) | NOT MEASURED (live) |
| E | text latency p50 / p90, LIVE on the VM (n = 8: rule-path out-of-scope replies only, debounce included; LLM turns not measured live) | 3.4 s / 3.9 s | <= 4 s / <= 7 s | PASS |
| E | voice latency p50 / p90, LIVE on the VM (n = 11 notes of 4.7-7.6 s; max 3.57 s) | 2.5 s / 3.3 s | <= 7 s / <= 10 s | PASS |
| F | LLM + STT cost per turn on the paid option | - | <= $0.01 | NOT MEASURED (free tiers, $0 billed; 531 tokens per LLM call) |
| - | reply-quality rubric (1-5, 2 raters, 20 replies) | - | - | NOT MEASURED (task 17.2) |

## D9 (parser pick)

D9: rules 100.0% vs LLM (gemini-flash-lite-latest, 3 runs) mean 94.2% / worst 92.5% on text critical-slot match; LLM beats rules by >= 5 points: no; LLM passes C: no -> **rules primary, LLM only for messages the rules cannot parse** (no change to production).

| LLM run | text crit-slot | voice-gold crit-slot | intent (text) | correct tool | failed calls |
|---|---|---|---|---|---|
| 1 | 95.0% | 93.3% | 82.5% | 84.5% | 0 of 70 |
| 2 | 92.5% | 96.7% | 80.0% | 81.0% | 0 of 70 |
| 3 | 95.0% | 96.7% | 80.0% | 84.5% | 0 of 70 |

The LLM can only produce PRICE_NOW / FORECAST / WHERE_TO_SELL / OUTLOOK (`SPAN_INTENTS`): ALERT, STOP and HELP are rule-only by design (RFC §9), so its intent and tool scores miss those items. With rules at 100% in-sample, the D9 '+5 points' bar cannot be reached by any LLM.

## Voice subset (phase 2)

- scribe: n 10 (quiet 4), A misses V30, STT time p50 1032 ms.
- gemini: n 10 (quiet 4), A misses V06, V15, V21, V30, STT time p50 1211 ms.
- Voice end-to-end (production chain: Scribe, else Gemini, + rules): misses V30; paired items V06, V09, V15, V24.
- Controls: pre-check {'C-SIL-01': 'SILENT', 'C-MUS-01': 'SILENT'}; forced to each STT anyway (not the pipeline): C-SIL-01 scribe -> ''; C-SIL-01 gemini -> '00:01'; C-MUS-01 scribe -> 'Only now get web hosting for up to 73% off. Everything you n'; C-MUS-01 gemini -> 'Only now can web hosting for up to 73% off everything you ne'.
- Item-to-note mapping and the live replies per note: D-071.

## D10 (STT pick)

D10: Scribe v2 passes A (90.0%) -> **Scribe v2 stays primary**, Gemini fallback. faster-whisper not evaluated in FYP-I (no adapter, no audio set, VM latency fit unknown).

## Regressions vs the D-031 baseline (results/D9)

none: per-item, per-field identical; rule misses now: V30.

## Multi-turn

Follow-ups 95.0% (20); misses: M-FU-14. Commands 50.0% (10); misses: M-CMD-04, M-CMD-05, M-CMD-06, M-CMD-07, M-CMD-08. A target is right only when the state after, the tool call, the outcome, the clarify slot and the intent (and alert action) all equal gold. Scored on the rule path (`bot_turn` mirrors `app.handlers._text_turn`), LLM off. An alert whose `set_alert` args match counts although the bot first asks [Haan]/[Nahi] (D-068 opt-in).

## E2E text on S-DEMO

40 text items through `app.handlers.handle_turn`, one fresh throwaway farmer each, LLM fallback off (no key: the 429 rule-only mode); 0 LLM calls, one reply each: True. Tool misses: none; OOS misses: none. Latency is the laptop sim's handle_turn time (p50 / p90 above), not inbound-to-reply.

Per-item files: `rules/parser_items.csv`, `multiturn_items.csv`, `llm_items.csv` (+ raw `llm_runs.jsonl`), `e2e_items.csv` + `e2e_llm_items.csv` (rules + LLM, `e2e --llm`), `stt_items.csv` (phase 2). Failing categories are ticketed in PENDING.md ("15.3 benchmark failures").
