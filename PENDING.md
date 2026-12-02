# What is missing (open items)

Last updated: Wed 2 Dec 2026. Plan: `plan3/pdf/11_Execution_Plan.pdf` (Day 1 = Mon 23 Nov, Mon–Fri).
Decisions: `DECISIONS.md` (next free ID: D-077; D-076 = 17.1 channel failure paths (CONFIRMED); D-075 = 16.3 data failure paths (PROPOSED); D-074 = 16.2 scenario 5 (PROPOSED, live check §2e); D-073 = alert follow-up (PR #87); D-072 = 16.1 scenario 4 trigger (PR #86; PROPOSED, live check §2d); D-071 = 15.3 benchmark run #1 (CONFIRMED); D-068 = 15.2 (PR #83), D-069 = 15.4 M4, D-070 = "agle hafte" spellings; D-046 is the benchmark freeze, D-052 the G2 record). Remove a line here when it is done, in the same PR.

## Done so far
Days 1–5 complete; gate M1 passed (D-026). Day 6: 6.1 resolver, 6.2 orchestrator, 6.3 features merged. Day 7: 7.1 rule parser (D-031), 7.2 query state manager (D-032), 7.3 baselines E2 (D-033) merged. Day 8: 8.1 speech service DONE live 2026-11-28 (D-035); 8.2 price service + coverage refresh DONE (D-036); 8.3 ps_v1 DONE (D-041, supervisor approved 2026-11-28). Day 10: 10.1 PRICE_NOW end to end DONE (D-047, live 2026-11-29, 4.0 s); 10.2 gate G1 passed (D-048, supervisor approved 2026-11-28; crop list frozen); 10.4 F3 wheat panel + B-C / B-LY baselines DONE (D-050, `results/E4_baselines.*`, T7 tested). Day 11: 11.1 F1 LightGBM v0 (D-053), 11.2 AI turn engine (D-054), 11.3 F2 engine v0 (D-055) DONE. Day 12: 12.1 batch pipeline DONE (D-056; VM run 2026-11-29: R-20251218 OK, 180 forecast rows, 2.4 s). Day 9: 9.1 renderer + validator DONE (D-037); 9.2 E1 final + crop list proposal DONE (D-043, realism PASSED); 9.3 lockbox rehearsal sealed (D-038–D-040; folders in `D:/fyp/data/lockbox/`, back them up outside the repo, never open before the witnessed rehearsal). 12.2 E5 F2 backtest DONE (D-057, `results/E5.*`: PROP − NEAREST +17.6 PKR/100 kg [+14.5, +21.0] on SYN; in `make results`). 12.3 F3 QR v0 + power note DONE (D-058, `results/E4.*`, `E4_power.md`: S3 +0.245 [+0.109, +0.335] on SYN with the 5-block undercoverage caveat; ranges too narrow, F3 offline in FYP-I); D-050 confirmed by Taha (2026-11-29). 13.4 gate G3 passed (D-062): CI job `results` regenerates every E2–E5 file byte-identical on Linux (Python 3.12, `constraints/results.txt`); tag `g3` goes on the 13.4 merge commit. Day 14: 14.3 S-DEMO prep DONE (D-065; VM reset 18 s, coverage OK, S-DEMO R-20261211). Day 15: 15.1 S-DEMO frozen (D-066): dump sha256 8543841d… tagged `s-demo`, `DEMO_AS_OF=2026-12-12T10:00+05:00`, golden answers `demo/golden/s1–s5` from `scripts/expected_answers.py` (hash group `golden`); open from it for 16.1: S4's 2,500 threshold is already crossed on S-DEMO. F2 closed-arrival-day fix (D-067): a load reaching a closed mandi sells on the next trading day, so S-DEMO F2 lists have 3 mandis; golden answers regenerated (new `golden` hash), `expected_answers.py` takes `--day`/`--dump` + `DEMO_AS_OF`, `demo_reset.sh` needs the day argument. 15.2 alert service DONE (D-068 CONFIRMED: VM live check passed, PR #83 merged 2026-12-02): migration 008 `subscription` + `alert_event`, opt-in [Haan]/[Nahi], `mandi.alerts.evaluate` as batch step 7, worker job `alert` (text in the 24 h window, `price_alert` template outside it, template budget), STOP deletes both tables. 15.3 benchmark run #1 DONE (D-071, PR #85, `results/B1/`): D9 rules primary (LLM 94.2% mean / 92.5% worst vs rules 100% text critical slots, in-sample), D10 Scribe v2 primary (A 90%, Gemini 60%), voice e2e 90%, live voice p50 2.5 s / p90 3.3 s; failures ticketed in §2c. 17.1 channel failure paths DONE (D-076, `tests/test_failure_paths.py`): dead-lettered jobs alert the team (`TEAM_ALERT_NUMBERS`), a dead turn gets "Dobara poochein" once (not after a sent or ambiguous reply, not outside the 24 h window), STT both-fail alerts the team at most once per 10 min.
6.4 voice benchmark: items, gold and tooling merged (PR #33, D-030); **recordings cut (D-051)**; 6.2 STOP live check passed with the 10.1 check (2026-11-29).

## 0. Tasks 9.4 / 6.4: voice recordings CUT (D-051, 2026-11-29)
The 35 voice notes (30 + 5 controls) are **not** being recorded. Decided by the project owner; the accent / multi-speaker limit
is told to the jury and goes on a slide. Items, gold and tooling stay in `data/benchmark/` (`voice.jsonl`, `controls.jsonl`,
`speakers.csv`, `scripts/voice_pull.py`) so recordings can be added in FYP-II. 9.4 is closed by the freeze PR (10.3) under D-051:
text 40 + multi-turn 30 + voice gold lines (no audio) hashed as D-046.

## 2. Other open items
| Item | Needed by | What to do |
|---|---|---|
| 8.4 lit review: check ≥ 15 rows myself (D-042) | 8.4 DONE; before 18.1 | Open `docs/lit_review.md`; for each row read the abstract (link in `Cite check`), fix the annotation if needed, set `Read` to `abstract`/`full`. Check row 14's "10–16%" figure first. |
| Synthetic holdout witnessed opening (D-056; settled 2026-11-30 in D-065: procedure only, no model scored; the `--demo` load is allowed) | rehearsal (9.3 procedure) | Run the witnessed opening as a procedure check only (hash, CI read-guard, witnessed opening); the real FYP-II lockbox gets the full scored opening. |
| VM back to main after #77 / the 15.1 PR / the D-067 F2 fix / the 15.2 PR (D-065, D-066, D-067, D-068) | 16.1 (Taha) | Browser terminal: `cd ~/mandisaathi && grep '^DEMO_AS_OF=' .env` (must print `DEMO_AS_OF=2026-12-12T10:00+05:00`), `git checkout main && git pull`, `sudo docker compose up -d --build`, `sudo docker compose logs migrate` (after the 15.2 merge it applies `008_alerts`; on a later restart `0 pending`), `curl -s https://3-13-120-80.sslip.io/health`. The S-DEMO DB stays (no reset needed). |
| VM `.env`: `TEAM_ALERT_NUMBERS` (D-075) | after the 16.3 merge | Team phone numbers (E.164, comma-separated) for the freshness alarm; blank = no alarm text (log + exit code only). Migration 009 applies on the next `up`. |
| AWS credit end date (D-009) | — | Check Billing → Credits; fallback Oracle Always-Free. |
| D-002 user-agent contact email | FYP-II only | Choose before any AMIS fetching. |

## 2b. Task 15.4 gate M4: PASSED 2026-12-02 (D-069)
Sim 5/5 on the laptop and live run #2 on the VM, every check PASS (voice reply 3.2 s). Run #1 failed only 3b ("angle hafte"
autocorrect), fixed in D-070, which reaches the VM with the 15.4 merge. To re-check before the demo (e.g. after the S-DEMO re-date): follow
`handoffs/2026-12-02_15.4_M4_live_check.md` (voice note, scenario 3 texts, [50 kg], then `m4_check live`).
Use a phone with no mandi list in the last 24 h (R-04). 15.3 (benchmark run #1) is Taha's.

## 2d. Task 16.1 scenario 4: live check on the VM (D-072)
Code and tests done (PR #86, branch `task-16.1-alerts-demo`); DONE = scenario 4 passes on S-DEMO, live. Golden: `demo/golden/s4.json`. **Taha runs it:** full steps in `handoffs/2026-12-02_16.1_VM_steps.md`.
- [ ] **Deploy the branch** (`~/mandisaathi`): `git fetch && git checkout task-16.1-alerts-demo && git pull`, `sudo docker compose up -d --build`; `grep '^DEMO_AS_OF=' .env` must print `DEMO_AS_OF=2026-12-12T10:00+05:00`.
- [ ] **Reset:** `sudo sh scripts/demo_reset.sh <sdemo dump> 2026-12-11` (also removes Taha's 15.2 test subscription at Rs 5,000, which the trigger row would cross too).
- [ ] **Opt-in** from a team phone: `Jab Lahore mein tamatar 5500 se upar jaye to mujhe batana` → consent text once, then `Tamatar · Lahore · Rs 5,500 fi mann se upar: alert lagayein?` [Haan] [Nahi] → tap [Haan] → "Alert lag gaya …".
- [ ] **Trigger:** `sudo sh scripts/demo_trigger_alert.sh 2026-12-11` → `QC OK`, `1 alert(s) queued`. The phone gets exactly the s4 `alert.reply.text`: `Alert: Tamatar · Lahore · Rs 5,383–6,057 fi mann (40 kg) · 12 Dec · Demo data (synthetic)` / `Rate aap ki had Rs 5,500 fi mann se upar chala gaya.`
- [ ] **Again:** the same command → `0 alert(s) queued`; no second message on the phone. `sudo docker compose exec postgres psql -U mandi -d mandi -c "SELECT alert_day, status, channel FROM alert_event"` → one row `2026-12-12 | sent | text`.
- [ ] **STOP** → confirmation; then `SELECT (SELECT count(*) FROM wa_user), (SELECT count(*) FROM subscription), (SELECT count(*) FROM alert_event), (SELECT count(*) FROM stop_tally WHERE stopped_on = current_date)` → `0 | 0 | 0 | ≥ 1` (only the anonymous count stays).
- [ ] Record the result in D-072 (CONFIRMED), tick here, then `demo_reset.sh` again before other scenarios (the trigger row makes 12 Dec Lahore tomato the current rate).

## 2e. Task 16.2 scenario 5: live check on the VM (D-074)
Code, tests and the laptop sim done (branch `task-16.2-guardrails`; `python -m scripts.s5_check sim` PASS on the restored S-DEMO). DONE = scenario 5 passes on S-DEMO, live. **Taha runs it:** `handoffs/2026-12-02_16.2_VM_steps.md` (five messages from one phone incl. a 3 s silent voice note, then `python -m scripts.s5_check live` in the batch container). Then set D-074 CONFIRMED and tick here.
Open choice for the owner (D-074): an LLM timeout on 5d gives "Dobara poochein" (D-054), not the scope redirect.

## 2c. 15.3 benchmark failures (benchmark run #1, D-071; `results/B1/README.md`)
One line per failing category; 15.3 (DONE 2026-12-02, both phases) does not fix them.
Re-run the voice part: `python -m scripts.stt_bench --audio-dir D:/fyp-dumps/voice-15.3 --items V03=in95,V06=in103,V09=in111,V12=in139,V15=in127,V18=in131,V21=in143,V24=in147,V27=in155,V30=in163,C-SIL-01=in167,C-MUS-01=in171 --day <S-DEMO day> --force` (transcripts cached in `stt_cache.jsonl` there: no new paid call), `python -m scripts.bench_b1 live --rows D:/fyp-dumps/voice-15.3/vm_rows.txt`, `python -m scripts.bench_b1 report`. Audio never goes into the repo or `data/benchmark/` (`scripts/voice_pull.py` writes there: do not use it as is).
| Category | Items | Owner | Fix |
|---|---|---|---|
| ALERT LIST | M-CMD-07, -08 ("meri alerts dikhao", "show my alerts") | 17.2 (else FYP-II, cut list) | Parsed OTHER → scope redirect. Add LIST words ("alerts dikhao", "my alerts", "meri alerts") → `list_alerts` reading `subscription`. |
| Follow-up "kal ka?" state | M-FU-14 | 17.2 (decision) | The bot asks the horizon (reply, tool and outcome are right) but never stores a bare "kal" (`handlers._patches`), while gold `state_after` holds horizon AMBIGUOUS. Either relabel gold (a D-046 freeze change, recorded) or store it; the reply is unaffected. |
| Live text latency of LLM turns | CLARIFY / OTHER text | 17.2 | Live VM text latency is measured only on rule-path replies (n = 8 out-of-scope replies, p50 3.4 s / p90 3.9 s, `results/B1/live.json`); measure LLM turns (6–12 s in D-054) live against p90 ≤ 7 s. |
| Cost per turn on the paid option | LLM, STT | 17.2 | Free tiers bill $0; price the token counts in `results/B1/llm.json` and STT minutes at the paid rates. |
| Numbers outside tool results: no evidence yet | e2e text, both configs | 17.2 | 0 of 40 replies were LLM-framed (framing runs only on an LLM ANSWER; the 7 LLM turns all clarified or redirected), so the validator was never exercised end to end. In 17.2 add items that the rules leave CLARIFY/OTHER but the LLM completes (or replay the 11.2 live messages) and count digits in accepted framings. |
| "agle din ka andaza" horizon | (not a benchmark item; D-064 tap text) | 17.2 | Now FORECAST (D-070) but "agle din" gives no horizon, so it asks "kitne din?"; read it as h = 1 (the [F1] tap already sends "agle 1 din"). |
| Gemini STT `<noise>` tag | stt_bench smoke (pure tone) | 17.2 | Gemini answered a 3 s tone with `<noise>`, which `speech.strip_tags` keeps (it strips only [..] and (..)) and `sanity` passes: invented content on a music control. Strip `<..>` too; confirm on C-MUS-01 in phase 2. Forced past the pre-check, Gemini also returned "00:01" on the 5 s silent control: drop timestamp-only transcripts too. |
| "kal" + split future verb → horizon question | V12 (in139), V18 (in131) live | 17.2 | Parser, not STT: `_FUTURE` in mandi/parse.py knows "hoga" / "ہوگا" but not "ho ga" / "ہو گا", so "kal kya ho ga" is a bare "kal" → CLARIFY horizon. Scribe writes both spellings. Add the split forms (and "ho gi", "ہو گی"). |
| V30 crop + place | V30 (Scribe and Gemini) | 17.2 | "گندھے" / "gandhe" (oblique of gandha) is not an ONION alias, and "Kot Radha Kishan" does not resolve (the D-031 V30 miss). Add the oblique forms of crop aliases and the place alias; the transcripts were faithful. |
| Gemini STT fails A (fallback only) | V06, V15, V21 | FYP-II (17.2 if cheap) | 60% vs 85%: Devanagari output (V06, unusable by the parser), "kanak" → "Kainat", "Kasur" → "Kausar". Stays the fallback only (D10). Prompt it for Urdu or Roman script only and pass the gazetteer names as hints. |
| Silence pre-check stops a speech-like TV note | C-MUS-01 | 17.2 | The 9 s TV-ad control read as SILENT (good for the control), so the -25 dBFS / 2% gate also stops quiet background speech; a soft-spoken farmer could get "Awaaz nahi aayi". Re-check `ACTIVE_DBFS` / `MIN_ACTIVE` on quiet real speech (the `speech.py` shortcut note). |

## 3. Next plan tasks (critical path)
Day 8 onward per file 11.
7.3 left for its consumers (D-033): 12.2 (E5) imports `f1eval.folds_for`/`score_rows`, `devdata.price_rows`, `baselines.BASELINES` and `harness.predict_folds` (embargo = h, not D-016's h−1), and adds its script to the `Makefile` `results` target (G3, 13.4). 8.3 wrote `params/ps_v1.yaml` (D-041; `f1_eval` unchanged); the rerun of `make results` after the `ps_v1` tag (E2 was pre-freeze) and the G3 canonical bytes (D-014) are closed by D-062: CI reran it on a post-`ps_v1` commit, every file byte-identical, E2.csv sha256 a8b7af9b… on Linux, the same as D-033's Windows value. SYN-NULL is for F1 false-skill checks only (D-034): 12.2 (E5) runs on SYN; 11.1 also runs a deliberately leaky model on SYN-NULL, which must beat naive (proves the check still has power). 8.2 left for its consumers (D-036): 12.1 calls `price.refresh_coverage` in the batch, writes `outlier_flag` and flips a SUSPECT row back to OK when the next quote confirms it; 9.1/10.1 use `price.price_now` (stale line when `stale`, `None` → maloomat nahi); the S-DEMO `as_of` is `DEMO_AS_OF` (D-065), set in the VM `.env` for the demo (18.2). 9.1 left for 10.1 (D-037): pick the reply language, send `Reply.buttons` with `gateway.send_buttons`, add `message_log.validator_result` and store `compose`'s result, pass the payload's place ids (incl. F2 origin) as `allowed`. 11.2 left for its consumers (D-054): 13.1 passes forecast/F2 facts to `compose` with `t.framer`; 14.2 adds query-state context to the LLM turn; 13.2 sends voice transcripts through `turn.run` (done, D-061); 16.2 scenario 5d uses the scope redirect; 17.1 re-tested 429 → rule-only through `handle_turn` (D-076, `tests/test_failure_paths.py`); LLM turns run ~6–12 s on the free tier: before the demo, count the file 10 scenario messages that parse CLARIFY/OTHER (each is an LLM turn; R-26 allows ≤ 10). Scenario 5d always is one. 11.3 left for its consumers (D-055): 13.1 reads `forecast` rows for the arrival day (sell day + `f2.delay_days(km)`; the table has no h = 0, so pick the sell day as h = 1 or later) and calls `distance.candidates` then `f2.where_to_sell`, `None` → maloomat nahi; 12.2 (E5) uses `distance.load` (no OSRM) and the `commission`/`transport_scale`/`spoilage_scale` keywords; from Sahiwal, Lahore is beyond 150 km road distance. 12.1 left for its consumers (D-056): 13.1 reads forecasts of `batch.current_run(conn)` (newest run_id), target_date = issue + h − 1 on trading days only; "Ukara" is a reviewed Okara alias since D-059; the training rows stay generator rows ≤ dev end. 15.2 left for 16.1 (D-068): closed by D-072 (number 5,500; `demo_trigger_alert.sh` = loader → QC → `alerts.evaluate` for the `DEMO_AS_OF` day, no next-day batch run); the [Alert lagayein] tap still answers `not_yet` (cut list). 7.2 left for its consumers: parser output → state patches and `record_answer` after a ranked send (9.1/10.x/14.2), see D-032.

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
