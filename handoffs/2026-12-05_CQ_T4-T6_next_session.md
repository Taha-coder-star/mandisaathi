# Onion Q&A agent: next session, T4 → T5 → T6 (from 5 Dec 2026)

The plan is `handoffs/2026-12-04_CQ_onion_qa_plan.md` (§2 T4–T6). This file only records where things stand and what changed.

## Where things stand (end of 4 Dec)
- Branch `task-cq-onion-qa`, worktree `D:/fyp/.claude/worktrees/task-cq-onion-qa`, PR #106 (open).
- **Owner decision (4 Dec): one branch, one PR for the whole agent. Nothing merges until T1–T6 are done.** Keep committing to this branch. Don't open new worktrees or branches for T4–T6, and don't merge PR #106. At the end, retitle it and update its body.
- DONE: T1 (all 5 sources licence OK, owner verdict; year/url still blank), T2.1–T2.3 (17 draft passages), T3 (migration 010, `mandi/kb/load.py`, `mandi/kb/search.py`, demo_reset step 8, tests). D-088 is PROPOSED. The next free ID is D-089.
- WAITING ON THE OWNER: T2.4. All 17 passages are still `reviewed: false`, so `python -m mandi.kb.load` refuses the corpus. Tests must load the copy built by `reviewed()` in `tests/test_crop_kb.py`, never the real file as-is.

## Deviations already made (don't undo them)
- `demo_reset.sh` loads the KB as **step 8, after web/worker start, only when `.env` has `CROP_QA=1`**, instead of appending it to line 36. With the flag off, the reset is unchanged.
- **`app/migrations/010_crop_kb.sql` is immutable.** Any schema change goes in `011_*.sql`. `message_log.intent` is plain text, so `CROP_INFO` needs no migration.
- `tests/test_crop_kb.py::DEV_QUESTIONS` is the **T6.3 dev list**. Tune `MIN_SCORE` and `SYNONYMS` on it only. The eval set must not reuse those questions.
- `crop_kb_source.short_name` is the `Zariya:` text (no digits).

## T4: parser, handler, renderer
Read first: `mandi/parse.py` (`_intent`, `SPAN_INTENTS`), `app/handlers.py` (`_facts`, `CONFIRM_INTENTS`, confirm-state pattern), `app/render.py` (templates, `validate`, HELP), and how `message_log` is written (`intent`, payload columns).
- `CROP_INFO` comes after PRICE_NOW/WHERE_TO_SELL/FORECAST/OUTLOOK and before HELP. It fires only when `CROP_QA=1`, the message has a farming-topic word and it has no rate, mandi or sell word (CQ-10). It is not added to `SPAN_INTENTS`, so it makes 0 LLM calls.
- Dose detector (CQ-5): spray amount, kitni, bori, brand, "konsi dawai" → fixed refusal pointing to the agriculture office, with no numbers.
- Other crop (CQ-6): `Abhi sirf piyaz ke baare mein maloomat hai.` A wheat *price* question keeps today's coverage reply.
- Symptom with no crop (CQ-7): `Kya ye piyaz ki fasal hai? (haan / nahi)` through the existing confirm state. "haan" → answer; "nahi" → CQ-6.
- Handler: `search()` → top-1 if score ≥ `MIN_SCORE`, otherwise the existing "maloomat nahi" reply (CQ-4). Log intent `CROP_INFO` + chunk id + score (CQ-11).
- Renderer: `crop_info(text, source)` = passage + `Zariya: <short_name>` + `Demo maloomat — zaroorat ho to mehkama zaraat se tasdeeq karein.` `validate_cropqa` = `validate`'s digit, number-word and promise checks + the reply's passage sha256 equals a `crop_kb_chunk.sha256`.
- HELP gets one extra line only when `CROP_QA=1`.
- **Flag off = byte-identical**: the 70-item rules benchmark stays 100%, and existing tests pass unchanged.
- Tests: one each for CQ-4, CQ-5, CQ-6, CQ-7, CQ-10, plus flag-off identity.

## T5: isolation (can't be cut)
- `scripts.expected_answers --check` with `CROP_QA=0` and `CROP_QA=1`: both byte-identical. The S-DEMO day and dump are **parameters**; never hard-code a date (CLAUDE.md). If the owner has finished the demo-date rebuild, use the new day and dump; otherwise use the current ones, and note that T5 must be re-run after the rebuild.
- Full pytest + the rules benchmark + the M4/S5 sim tests (`scripts/m4_check.py`, `scripts/s5_check.py`) with `CROP_QA=1`.

## T6: eval set and scoring
- Draft `data/crop_kb/eval_onion.yaml` (about 30 questions: 18 in-corpus across Roman Urdu/Urdu/English, 4 off-corpus onion, 4 dose, 2 other crop, 2 price). **Stop and ask the owner to check it before any tuning.** Freeze its sha256 in D-088 once they approve.
- `scripts/score_cropqa.py`: top-1 ≥ 85%, 0 answers to off-corpus or dose questions, 0 digits, 0 price questions sent to the KB agent; exit 1 on a miss. Tune on `DEV_QUESTIONS` only and report the eval score once in a D-088 addendum.

## Stop point
Stop after T6, before T7 (VM). Before stopping:
- pytest with `TEST_DATABASE_URL` on mandi-test-pg (55432), 0 skipped
- ruff clean
- push; retitle PR #106 "CQ onion Q&A agent (T1–T6)"
- update memory `task-progress`

No Claude attribution. `CROP_QA` default stays 0. Never touch the frozen goldens, `fyp1-demo` or `s-demo`.
