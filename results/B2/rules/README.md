# Rule-based parser (task 7.1) on the benchmark

Scored by `scripts/score_parser.py` on the committed benchmark (40 text + 30 voice, voice input = `gold_transcript.roman`), `now` = 2026-12-11. The file 05 §5 thresholds are shown for reference (results/D9 = the 7.1 baseline, D-031). Per-item results in `parser_items.csv`.

| Metric (file 05 §5) | Value | Threshold |
|---|---|---|
| intent accuracy (text) | 100.0% | >= 95% |
| intent accuracy (all) | 100.0% | - |
| critical-slot exact match (text) | 100.0% | >= 95% |
| critical-slot exact match (voice) | 96.7% | >= 90% |
| clarification asked on AMB | 100.0% | >= 90% |
| unnecessary clarifications on clear items | 0.0% | <= 10% |
| out-of-scope requests redirected | 100.0% | 100% |
| correct tool | 100.0% | >= 95% |

Items with at least one field miss (1): V30.
See D-031 for the known misses and the rules chosen where SPEC does not fix them.

