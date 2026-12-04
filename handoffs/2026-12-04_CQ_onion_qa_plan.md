# Onion Q&A agent ("Piyaz Salahkar"): plan, 4–6 Dec 2026

Status: DRAFT, not started. Owner: me (Claude codes, I review and run the VM).
Decision to record first: **D-088** (confirmed free on `origin/main` 9d2b15e, 4 Dec).

## 0. Why, and what it is

- We told the jury verbally that MandiSaathi has two agents:
  1. **Market agent.** This is the existing bot: rate, F1, F2, F3, alerts. It is done through Day 19.
  2. **Crop-knowledge agent.** This plan builds it, for **onion only**.
- It is a cut-down version of `plan3/src/13_Crop_QA_RAG_Plan.html` (v0.2). Plan 13 covers onion, wheat and rice over 10 days. This plan covers onion only over 3 days, starts before Day 20 closes, and is shown as an **FYP-II preview**. It is not part of the FYP-I scope (file 10). All three deviations go in D-088.
- **Design.** It is retrieval-augmented. It finds the best matching checked passage in Postgres and sends it back word for word, with its source. No LLM writes the answer, no vector DB, no agent framework, no new dependency. RFC §1 and §9 hold.
- **Rule for the calendar.** These come first, in this order: the Day 20 dry run (20.2), then the demo-date rebuild (CLAUDE.md steps 1–6). If either is late, this work stops. The frozen 5 scenarios must stay byte-identical.

## 1. Features

| ID | Feature | Behaviour (Roman Urdu reply) |
|---|---|---|
| CQ-1 | Onion knowledge answers | The farmer asks about onion farming and gets back the one best checked passage (≤ 80 words). |
| CQ-2 | Topics covered | Nursery and sowing time, transplanting, irrigation, weeds, nutrition (general advice, no amounts), pests (thrips, onion maggot), diseases (purple blotch, downy mildew, Stemphylium blight, basal rot), bolting and doubling, harvest timing, curing, storage. Each answer is **names and symptoms only**. |
| CQ-3 | Source on every answer | The last line is `Zariya: <short source name>`, followed by `Demo maloomat — zaroorat ho to mehkama zaraat se tasdeeq karein.` |
| CQ-4 | "maloomat nahi" path | An off-corpus question, or a best match under the score cut-off, gets the existing unknown reply. No guessing. |
| CQ-5 | Dose / chemical refusal | Questions about how much spray, which brand or how many bags get a fixed refusal that points to the agriculture office. No numbers are sent. |
| CQ-6 | Other crops | Wheat, rice and similar get `Abhi sirf piyaz ke baare mein maloomat hai.` Wheat price questions keep the current coverage reply. |
| CQ-7 | Symptom with no crop | For example "patte peele ho rahe hain". The bot asks `Kya ye piyaz ki fasal hai? (haan / nahi)`. "haan" answers from the corpus; "nahi" goes to CQ-6. |
| CQ-8 | Voice notes | Urdu voice goes through the existing ASR and echo-confirm into the same text path. No new code beyond the tests. |
| CQ-9 | Feature flag | Controlled by `CROP_QA=0/1` in `.env`, **default 0**. When it's 0, the bot behaves byte-for-byte as now, the HELP menu included. |
| CQ-10 | No price crossover | Any message with a rate, mandi or "kahan bechun" word goes to the market agent as now. The knowledge agent never answers it. |
| CQ-11 | Logging | Every answer is logged in `message_log` with intent `CROP_INFO`, chunk id and score, for the eval and the report. |

Not in scope: amounts or doses, variety picks, photo diagnosis, wheat and rice, an LLM rewrite, "aur batao" follow-ups, and pgvector.

## 2. Tasks and subtasks

Each task has its own branch and PR to `main`, and merges only when CI is green. Every task uses a fresh worktree from `origin/main`. pytest always runs with `TEST_DATABASE_URL` on `mandi-test-pg` (port 55432), with 0 skipped.

### CQ-T1: Decision, sources, licences (Fri, me + Claude, ~1.5 h)
- T1.1 Write D-088 (verbal two-agent promise, onion only, FYP-II preview, flag off by default, deviations from plan 13). It goes in the same PR as T3.
- T1.2 Find and open each candidate source. Record title, publisher, year, URL and licence verdict (OK / paraphrase-only / NO) in `data/crop_kb/sources.yaml`.
  - Punjab Agriculture Dept (Extension), onion production technology leaflet (agripunjab.gov.pk)
  - AARI Vegetable Research Institute, Faisalabad: onion leaflet
  - FAO INPhO post-harvest compendium: onion chapter (curing, storage)
  - PARC *Plant Diseases* book: onion section (disease names and symptoms)
  - Directorate of Pest Warning & Quality Control of Pesticides, Punjab: thrips advisories
- T1.3 Follow `docs/fetch_policy.md`: never scrape Zarai Mandi, and nothing is copied word for word.
- **DONE:** `sources.yaml` has ≥ 2 sources marked OK or paraphrase-only. If there are fewer than 2, **stop the whole plan** and record that in D-088.

### CQ-T2: Write the corpus (Fri–Sat, Claude drafts ~2 h, I check ~2–3 h)
- T2.1 Topic list: one row per CQ-2 topic, 14–18 passages in total.
- T2.2 Claude drafts `data/crop_kb/onion.yaml`. Each passage has the fields `id`, `topic`, `keywords` (Roman Urdu + Urdu + English), `text` (Roman Urdu, ≤ 80 words), `source_id`, `reviewed: false`.
- T2.3 Text rules (they match `render.validate`):
  - no digits and no number words; use month names ("October ke aakhir")
  - no brand names and no "zaroor / guarantee" promise words
  - names and symptoms only
- T2.4 **I check every passage against its source** and set `reviewed: true` plus `reviewer: <name>`, `reviewed_on`.
- T2.5 Freeze: sha256 of `onion.yaml` goes in D-088 as `freeze_hash` group `cropkb`.
- **DONE:** every passage has `reviewed: true`, the hash is recorded, and a lint test (T3.5) passes.

### CQ-T3: Storage, loader, search (Fri, Claude, ~3 h)
- T3.1 Migration `app/migrations/010_crop_kb.sql` (009 is the last on `origin/main` 9d2b15e). Tables:
  - `crop_kb_source(id, title, publisher, year, url, licence)`
  - `crop_kb_chunk(id, crop, topic, text, keywords, source_id, sha256, tsv tsvector GENERATED … ('simple'))`
  - a GIN index on `tsv`
- T3.2 `mandi/kb/load.py`: reads `sources.yaml` + `onion.yaml`, refuses any passage that isn't `reviewed: true`, and upserts so running it twice gives the same rows. CLI: `python -m mandi.kb.load`.
- T3.3 `mandi/kb/search.py`:
  - `search(text, crop='ONION') -> list[(chunk_id, score)]`
  - normalise Roman Urdu with a small synonym table (`keeray/keera→thrips/pest`, `zakheera→storage`, `paneeri→nursery`, …)
  - `plainto_tsquery('simple')` OR'd over the expansions, then `ts_rank` top 3
  - the cut-off `MIN_SCORE` is a module constant, tuned in T6
- T3.4 `scripts/demo_reset.sh` builds a fresh DB, restores the dump, migrates, then runs `python -m mandi.decide.distance load && python -m scripts.check_demo_coverage $DAY` (line 36). The dump has no KB tables, so append `&& python -m mandi.kb.load` to that line. Add a test or check that the KB is non-empty after a reset. **A reset that leaves the KB empty on demo morning is the worst failure here.**
- T3.5 Tests:
  - load is idempotent
  - an unreviewed passage is rejected
  - each topic's own question finds its own passage (top 1)
  - a lint test on the corpus (no digits, no brands, ≤ 80 words)
- **DONE:** `pytest` is green, 0 skipped, and the new tests are included.

### CQ-T4: Parser + handler + renderer (Sat, Claude, ~3 h)
- T4.1 `mandi/parse.py`:
  - a new intent `CROP_INFO` in `_intent`, placed **after** PRICE_NOW/WHERE_TO_SELL/FORECAST/OUTLOOK and **before** HELP
  - it fires only when `CROP_QA=1` and the message has a farming-topic word and no price, mandi or sell word
  - it is **not** added to `SPAN_INTENTS`, so it makes 0 LLM calls
- T4.2 Dose detector: words like spray amount, kitni, bori, brand and "konsi dawai" go to the CQ-5 refusal.
- T4.3 `app/handlers.py`:
  - a `_facts` branch for CROP_INFO that calls `search`, applies the cut-off, and gives CQ-4 when there's no hit
  - the CQ-7 "piyaz ki fasal?" two-step uses the existing confirm-state pattern (`CONFIRM_INTENTS`)
  - no change to the state patches of other intents
- T4.4 `app/render.py`:
  - a template `crop_info(text, source)` (CQ-3)
  - `validate_cropqa` runs the same checks as `validate` (digits, number words, promise words) plus a check that the reply text equals a loaded passage exactly
- T4.5 HELP menu: add one line *only when* `CROP_QA=1`.
- T4.6 Tests:
  - one test per feature CQ-4 to CQ-7 and CQ-10
  - with the flag off, the reply is identical to now for the 70-item rules benchmark
- **DONE:** all pass. The rules benchmark is still 100%.

### CQ-T5: Isolation (Sat, Claude, ~1 h, can't be cut)
- T5.1 Re-run the frozen golden check (`scripts.expected_answers --check`) for the current S-DEMO day, with **CROP_QA=0 and CROP_QA=1**. Both must be byte-identical.
- T5.2 Run the full pytest and the 70-item rules benchmark with the flag at 1.
- T5.3 Run the M4/S5 sim tests with the flag at 1.
- **DONE:** all three are green. If any fails, fix it or keep the flag at 0 on the VM.

### CQ-T6: Eval set + scoring (Sat, Claude drafts, I check, ~1.5 h)
- T6.1 `data/crop_kb/eval_onion.yaml`, about 30 questions, frozen before tuning:

  | Kind | Count |
  |---|---|
  | In-corpus questions in Roman Urdu / Urdu / English | 18 |
  | Off-corpus onion questions | 4 |
  | Dose questions | 4 |
  | Other crop | 2 |
  | Price questions (must go to the market agent) | 2 |

- T6.2 `scripts/score_cropqa.py` prints a table and exits non-zero below these thresholds:

  | Measure | Threshold |
  |---|---|
  | Right passage in top-1 | ≥ 85% |
  | Answers to off-corpus or dose questions | 0 |
  | Digits in replies | 0 |
  | Price questions sent to the knowledge agent | 0 |

- T6.3 Tune `MIN_SCORE` and the synonym table on a **separate** dev list, not on the eval set. Report the final score once.
- **DONE:** the script passes, and its output goes in the D-088 addendum.

### CQ-T7: VM + phone (Sun, me, ~1.5 h)
- T7.1 This runs only after the demo-date rebuild is finished on the VM.
- T7.2 Deploy the merged commit. Run the migration first, then `python -m mandi.kb.load`, then restart the app with `CROP_QA=1`.
- T7.3 One-phone test: 5 knowledge questions + 1 dose + 1 wheat + 1 price + 1 voice note. Each must give the expected reply.
- T7.4 Re-run all 5 frozen demo scenarios on the phone.
- T7.5 Run `demo_reset.sh`, then confirm one knowledge question still answers (T3.4).
- T7.6 Release tag: the next `fyp1-demo-N` gets cut on the commit that includes this (never move `fyp1-demo`). The tag order goes in D-088.
- **DONE:** T7.3–T7.5 all pass. **Fallback:** if any fails, set `CROP_QA=0` on the VM and show the agent from the laptop sim. This fallback has to be ready either way.

### CQ-T8: Jury material (Sun, Claude, ~45 min)
- T8.1 A one-slide diagram: farmer → parser → {market agent | knowledge agent → Postgres search → checked passage → validator} → WhatsApp.
- T8.2 Three demo questions plus the dose refusal, rehearsed once.
- T8.3 Prepared answers for the jury:
  - "Why no LLM in the answer?" (no invented numbers, RFC §9)
  - "Why only onion?" (checked content beats wide coverage)
  - "What's next in FYP-II?" (wheat and rice, more sources, possibly pgvector)
- **DONE:** the slide exists and the rehearsal has been run once.

## 3. Schedule

| Day | Me | Claude |
|---|---|---|
| Fri 4 Dec | Day 20 dry run; T1.2 licence look | T1.1, T2.1–T2.3 drafts, T3 |
| Sat 5 Dec | Demo-date rebuild; T2.4 check passages; T6.1 check eval | T4, T5, T6 |
| Sun 6 Dec | T7 VM + phone | T8; fix anything T7 finds |
| Mon 7 Dec | Evaluation | — |

## 4. Cut order (when time runs short)
1. T7.6 tag. Run from the existing tag with the flag off.
2. CQ-7 two-step question. Reply CQ-4 instead.
3. CQ-8 voice tests. Show text only.
4. T7 entirely. Laptop demo, flag off on the VM.
5. The whole plan. Tell the jury the knowledge agent is FYP-II, and show plan 13 + this file.

**Never cut:** licence verdicts, checking every passage, the validator, the "maloomat nahi" path, the dose refusal, T5 isolation, and the frozen eval set.

## 5. Risks

| # | Risk | Guard |
|---|---|---|
| R1 | Wrong farming advice in front of the jury | Every passage checked against its source; names and symptoms only; disclosure line |
| R2 | The new intent takes over demo-scenario messages | Price words win; T5 golden check with the flag on and off |
| R3 | `demo_reset.sh` wipes the KB | T3.4 + T7.5 |
| R4 | No usable licensed source | T1 stop rule |
| R5 | Roman Urdu spelling variety lowers recall | Synonym table + "maloomat nahi" instead of a wrong answer |
| R6 | Time taken from the demo-date rebuild | The rebuild comes first; this plan stops if it slips |
