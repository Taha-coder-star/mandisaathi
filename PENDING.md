# What is missing (open items)

Last updated: Mon 30 Nov 2026. Plan: `plan3/pdf/11_Execution_Plan.pdf` (Day 1 = Mon 23 Nov, Mon–Fri).
Decisions: `DECISIONS.md` (next free ID: D-066; D-046 is the benchmark freeze, D-052 the G2 record). Remove a line here when it is done, in the same PR.

## Done so far
Days 1–5 complete; gate M1 passed (D-026). Day 6: 6.1 resolver, 6.2 orchestrator, 6.3 features merged. Day 7: 7.1 rule parser (D-031), 7.2 query state manager (D-032), 7.3 baselines E2 (D-033) merged. Day 8: 8.1 speech service DONE live 2026-11-28 (D-035); 8.2 price service + coverage refresh DONE (D-036); 8.3 ps_v1 DONE (D-041, supervisor approved 2026-11-28). Day 10: 10.1 PRICE_NOW end to end DONE (D-047, live 2026-11-29, 4.0 s); 10.2 gate G1 passed (D-048, supervisor approved 2026-11-28; crop list frozen); 10.4 F3 wheat panel + B-C / B-LY baselines DONE (D-050, `results/E4_baselines.*`, T7 tested). Day 11: 11.1 F1 LightGBM v0 (D-053), 11.2 AI turn engine (D-054), 11.3 F2 engine v0 (D-055) DONE. Day 12: 12.1 batch pipeline DONE (D-056; VM run 2026-11-29: R-20251218 OK, 180 forecast rows, 2.4 s). Day 9: 9.1 renderer + validator DONE (D-037); 9.2 E1 final + crop list proposal DONE (D-043, realism PASSED); 9.3 lockbox rehearsal sealed (D-038–D-040; folders in `D:/fyp/data/lockbox/`, back them up outside the repo, never open before the witnessed rehearsal). 12.2 E5 F2 backtest DONE (D-057, `results/E5.*`: PROP − NEAREST +17.6 PKR/100 kg [+14.5, +21.0] on SYN; in `make results`). 12.3 F3 QR v0 + power note DONE (D-058, `results/E4.*`, `E4_power.md`: S3 +0.245 [+0.109, +0.335] on SYN with the 5-block undercoverage caveat; ranges too narrow, F3 offline in FYP-I); D-050 confirmed by Taha (2026-11-29). 13.4 gate G3 passed (D-062): CI job `results` regenerates every E2–E5 file byte-identical on Linux (Python 3.12, `constraints/results.txt`); tag `g3` goes on the 13.4 merge commit.
6.4 voice benchmark: items, gold and tooling merged (PR #33, D-030); **recordings cut (D-051)**; 6.2 STOP live check passed with the 10.1 check (2026-11-29).

## 0. Tasks 9.4 / 6.4: voice recordings CUT (D-051, 2026-11-29)
The 35 voice notes (30 + 5 controls) are **not** being recorded. Decided by the project owner; the accent / multi-speaker limit
is told to the jury and goes on a slide. Items, gold and tooling stay in `data/benchmark/` (`voice.jsonl`, `controls.jsonl`,
`speakers.csv`, `scripts/voice_pull.py`) so recordings can be added in FYP-II. 9.4 is closed by the freeze PR (10.3) under D-051:
text 40 + multi-turn 30 + voice gold lines (no audio) hashed as D-046.

## 1. Task 14.2 live check (D-064): the DONE condition
File 11: **scenario 3 (3a–3c) passes on live data.** Code merged = this PR. Steps:
1. **Pre-flight (VM, before the phone run):** scenario 3b needs at least 2 tomato mandis in the 3a list.
   `cd ~/mandisaathi && sudo docker compose exec postgres psql -U mandi -d mandi -c "select c.crop_id, d.mandi_id, round(d.road_km) km from series_coverage c join distance d on d.mandi_id = c.mandi_id and d.origin_key = 'OKARA' where c.eligible_f1 and c.crop_id in ('ONION','TOMATO') and d.road_km <= 150 order by 1, 3"`
   Pass: TOMATO and ONION each have ≥ 2 rows. If not, pick another origin from the eligible list (file 11 risk 9); never edit data.
2. **Deploy:** `git checkout main && git pull`, `sudo docker compose up -d --build`, `sudo docker compose logs migrate` shows `applied ['007_answer_shown_crop']`, `/health` ok.
3. **Phone, in this order, one chat:**
   - "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?" → onion F2 (as before).
   - **3a** "Aur tamatar?" → starts "Tamatar · 50 mann · Okara se", tomato top 3.
   - **3b** "2 number wali mandi ka agle hafte ka andaza?" → first line "2 number: <mandi at 2 in the 3a list>", then the tomato F1 range for that mandi ("agle 7 din" or 6) or "data kaafi nahi". No question asked.
   - **3c** "Nahi, 100 bori hain" → "Ek bori kitne kg ki hai?" [50 kg] [100 kg] [Doosra] → tap **[50 kg]** → "100 bori × 50 kg = 5,000 kg = 125 mann" + tomato F2 "Tamatar · 125 mann · Okara se".
   - Pass: all four as written, "Demo data (synthetic)" on every reply, no "Echo:".
4. **DB check:** `select kind, crop_id, positions from answer_shown order by answer_id desc limit 3` → F2 rows for TOMATO, TOMATO, ONION (newest first); `select state->'quantity'->'value'->>'value_kg', state->'intent'->>'value' from query_state` for that user → 5000, WHERE_TO_SELL.
5. Then D-064 → CONFIRMED with the evidence (docs PR), and this section is removed.

## 2. Other open items
| Item | Needed by | What to do |
|---|---|---|
| 8.4 lit review: check ≥ 15 rows myself (D-042) | 8.4 DONE; before 18.1 | Open `docs/lit_review.md`; for each row read the abstract (link in `Cite check`), fix the annotation if needed, set `Read` to `abstract`/`full`. Check row 14's "10–16%" figure first. |
| Sealed-year rule (D-056, agreed by Taha 2026-11-29) | before the first `--demo` load | If the synthetic holdout's witnessed opening scores a model, do it before any `--demo` day is loaded. **Blocks 14.3's S-DEMO load (D-065)**: decide, then record it in D-065 or the opening's own decision. |
| AWS credit end date (D-009) | — | Check Billing → Credits; fallback Oracle Always-Free. |
| D-002 user-agent contact email | FYP-II only | Choose before any AMIS fetching. |

## 1. Task 14.3 S-DEMO: code merged-ready, load and VM timing open (D-065)
Code, tests and a laptop proxy run are in D-065 (dev-end dump restored in 10–13 s, coverage OK). Left, in order:
- [ ] **Gate:** settle the D-056 sealed-year row in §2 (no `--demo` day is loaded until then).
- [ ] **S-DEMO load (laptop dry run of 15.1):** scratch Postgres 16 (never the test DB), `python -m app.migrate`, `python -m mandi.gazetteer`,
  `python -m mandi.decide.distance load`, dev reload with `--until 2025-12-18` (D-059), `--requalify-all`, `--day 2025-12-18`, then
  every **calendar** day 2025-12-19 … 2026-12-11 with `--demo` inside the `mandisaathi` image (commands: `docs/plans/14.3_sdemo_prep_plan.md`),
  `pg_dump -Fc` to `D:/fyp-dumps/` (never in git), `python -m scripts.check_demo_coverage 2026-12-11`, put the numbers in D-065.
- [ ] **VM:** the dump must reach `~/mandisaathi` (browser terminal only: choose a route) or be generated on the VM by the same loop;
  set `DEMO_AS_OF=2026-12-12T10:00+05:00` in the VM `.env`, `sudo sh scripts/demo_reset.sh <dump>`, record the seconds (< 120) in D-065,
  mark 14.3 DONE. Note: the reset overwrites the VM DB and clears every user (consent shown again on first message).

## 3. Next plan tasks (critical path)
Day 8 onward per file 11.
7.3 left for its consumers (D-033): 12.2 (E5) imports `f1eval.folds_for`/`score_rows`, `devdata.price_rows`, `baselines.BASELINES` and `harness.predict_folds` (embargo = h, not D-016's h−1), and adds its script to the `Makefile` `results` target (G3, 13.4). 8.3 wrote `params/ps_v1.yaml` (D-041; `f1_eval` unchanged); the rerun of `make results` after the `ps_v1` tag (E2 was pre-freeze) and the G3 canonical bytes (D-014) are closed by D-062: CI reran it on a post-`ps_v1` commit, every file byte-identical, E2.csv sha256 a8b7af9b… on Linux, the same as D-033's Windows value. SYN-NULL is for F1 false-skill checks only (D-034): 12.2 (E5) runs on SYN; 11.1 also runs a deliberately leaky model on SYN-NULL, which must beat naive (proves the check still has power). 8.2 left for its consumers (D-036): 12.1 calls `price.refresh_coverage` in the batch, writes `outlier_flag` and flips a SUSPECT row back to OK when the next quote confirms it; 9.1/10.1 use `price.price_now` (stale line when `stale`, `None` → maloomat nahi); the S-DEMO `as_of` is `DEMO_AS_OF` (D-065), set in the VM `.env` for the demo (18.2). 9.1 left for 10.1 (D-037): pick the reply language, send `Reply.buttons` with `gateway.send_buttons`, add `message_log.validator_result` and store `compose`'s result, pass the payload's place ids (incl. F2 origin) as `allowed`. 11.2 left for its consumers (D-054): 13.1 passes forecast/F2 facts to `compose` with `t.framer`; 14.2 adds query-state context to the LLM turn; 13.2 sends voice transcripts through `turn.run` (done, D-061); 16.2 scenario 5d uses the scope redirect; 17.1 re-tests 429 → rule-only; LLM turns run ~6–12 s on the free tier: before the demo, count the file 10 scenario messages that parse CLARIFY/OTHER (each is an LLM turn; R-26 allows ≤ 10). Scenario 5d always is one. 11.3 left for its consumers (D-055): 13.1 reads `forecast` rows for the arrival day (sell day + `f2.delay_days(km)`; the table has no h = 0, so pick the sell day as h = 1 or later) and calls `distance.candidates` then `f2.where_to_sell`, `None` → maloomat nahi; 12.2 (E5) uses `distance.load` (no OSRM) and the `commission`/`transport_scale`/`spoilage_scale` keywords; from Sahiwal, Lahore is beyond 150 km road distance. 12.1 left for its consumers (D-056): 13.1 reads forecasts of `batch.current_run(conn)` (newest run_id), target_date = issue + h − 1 on trading days only; "Ukara" is a reviewed Okara alias since D-059; the training rows stay generator rows ≤ dev end. 7.2 left for its consumers: parser output → state patches and `record_answer` after a ranked send (9.1/10.x/14.2), see D-032.

## 4. Task 10.1 live check: DONE 2026-11-29 (D-047). Repeat once on the S-DEMO load of 11 Dec (15.1)
File 11: **scenario 1 passes on a team phone on live data, ≤ 7 s.** Code and tests: D-047. Do this after the 10.1 PR is
merged. It also replaces the "6.2 live check" row in §2 (its expected reply is no longer an echo).
- [x] **Deploy on the VM** (`~/mandisaathi`): `git pull`, `sudo docker compose up -d --build`; migrate applies 003–006.
- [x] **Data:** check what the bot will answer from:
  `sudo docker compose exec postgres psql -U mandi -d mandi -c "SELECT market_date, min_pkr100kg, max_pkr100kg,
  reported_at FROM price_obs WHERE crop_id='ONION' AND mandi_id='LAHORE' AND outlier_flag='OK' AND source <> 'SYN-NULL'
  AND reported_at <= now() ORDER BY market_date DESC, reported_at DESC, obs_id DESC LIMIT 1"` (the same filter as
  `price.price_now`: rows published in the future are not visible yet). If that row is older than 2 trading days the
  reply carries the stale line; if there is none it says "taaza rate abhi maujood nahi". Load/extend the data if needed.
- [x] **Scenario 1** from a team phone that has never written to the bot (or after STOP): send
  `Assalam o alaikum, Lahore mein pyaz ka aaj ka rate kya hai?`. Expect: the consent text **once**, then
  `Pyaz · Lahore · Rs X–Y fi mann (40 kg) · <date> · Demo data (synthetic)` with 3 buttons. X, Y = the newest OK row's
  min/max × 0.4, rounded half up; the date = its market_date.
- [x] **≤ 7 s** (webhook received → Meta accepted the reply): `SELECT i.received_at, m.created_at,
  m.created_at - i.received_at FROM inbound_event i JOIN message_log m ON m.user_key = i.user_key AND m.direction = 'out'
  AND m.created_at >= i.received_at WHERE i.kind = 'message' ORDER BY i.id DESC, m.id LIMIT 1`. Not
  `outbound_message.status_at`: delivered/read webhooks overwrite it.
- [x] **No LLM number:** the `message_log` `out` row has `validator_result` = `{"used": "template_only", ...}`.
- [x] **STOP** (the 6.2 check): send STOP → confirmation, then `SELECT count(*) FROM wa_user` drops by one.
- [x] Record the result (reply text, seconds) in D-047, set it CONFIRMED, tick 10.1 DONE here.
- **Do not** use a phone that still has 6.4 voice notes waiting to be pulled for the STOP step.
- **Expected until 14.2, not 10.1 bugs:** (1) answering the bot's question by typing ("aloo ka rate" → "Kis shehar…?"
  → "Lahore") gets the out-of-scope reply: each turn is answered from its own parse. (2) Tapping any button (the 3 price
  buttons, the place-candidate buttons) gets "Echo: received a interactive message": button replies are wired in
  14.2 (13.1 wired typed FORECAST / WHERE_TO_SELL only, D-060).

## 5. Task 10.3 gate G2 freeze (Fri 4 Dec): checklist (D-049)
DONE = git tag `ps_v1` exists and every artefact below is present. **Tag last.**
| Artefact | State | Left |
|---|---|---|
| `ps_v1` final + S1–S5 | done (D-041 CONFIRMED, on `main` via PR #55) | — |
| Lockbox rehearsed | done (D-038–D-040) | — |
| L1–L6 | pass in CI | — |
| T6 lockbox hash | CI no-op | owner runs `pytest tests/test_lockbox.py` + `python scripts/lockbox.py verify` where `D:/fyp/data/lockbox/` is; paste output in the freeze PR |
| T7 (F3 timing) | done: `tests/test_f3.py` pipeline poisoning + pipeline leak control (10.4, D-050) | — |
| T8 (CPI) | decision: not wired in FYP-I | — |
| Spec + seed hash | recorded in D-052 | — |
| Benchmark hash (D-046) | recorded; voice cut (D-051) | — |
| Guard test | `test_frozen_files_still_match_the_recorded_hashes` | — |
| `git tag -a ps_v1` | — | on the freeze PR's merge commit, then `git push origin ps_v1` |

Owner steps left: T6 laptop output into D-052; merge; back up `data/lockbox/` outside the repo; tag + push `ps_v1` last.
