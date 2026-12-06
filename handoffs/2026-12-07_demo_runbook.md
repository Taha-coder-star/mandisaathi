# Demo-day runbook: Mon 7 Dec 2026, 08:00 to 11:30 (jury slot 11:30)

One phone only. The Meta number is a TEST number: jurors cannot message it from their own phones. Hand them the demo phone.
EC2 browser terminal, always `cd ~/mandisaathi`. S-DEMO day `2026-12-05` (bot clock `DEMO_AS_OF=2026-12-07T09:00+05:00`).
Dump `~/sdemo-20261205.dump`. The rate date on screen is 5 Dec: say so (D-089).

## Which tag runs today (decided Sun 6 Dec evening, D-095; supersedes the D-093 NO-GO)
- The live bot runs `fyp1-demo-5` (= demo-4 + follow-up fixes `3 wali` / `<mandi> ki tafseel`, D-096; phone-checked 6 Dec 18:12) with `CROP_QA=1` (onion ON, reachable only by sending `salahkar`; `mandi` goes back). Owner deviation: the onion agent failed its blind tests (v1 8/24, v2 8/24); the review fixes in demo-4 (D-094) are post-eval and UNSCORED. Say both to the jury.
- Market path: parse output identical to main before the fixes (5044 inputs, D-094). Rehearsal #7 passed on `fyp1-demo-3`, not demo-4: re-run the phone dry run on demo-4 before the slot.
- Onion is shown separately: a local prototype demo on the laptop (`handoffs/2026-12-06_onion_local_demo.md`), then the results slide (`handoffs/2026-12-07_jury_card.md`).

## Timeline
| Time | Do | Pass when |
|---|---|---|
| 08:00 | `git describe --tags` | `fyp1-demo-5` |
| 08:05 | `grep '^CROP_QA=' .env` | `CROP_QA=1` |
| 08:05 | `grep -c '^TEAM_ALERT_NUMBERS=.' .env` | 0 (team alarm off, D-090) |
| 08:10 | `curl -s https://3-13-120-80.sslip.io/health` | `{"status":"ok","db":"ok"}` |
| 08:10 | `sudo docker compose logs --since 12h worker \| grep -c -E '503\|429'` | 0, or explained |
| 08:15 | `sudo sh scripts/demo_reset.sh ~/sdemo-20261205.dump 2026-12-05` (WITH sudo) | `coverage check: OK`, `demo_reset: done`, exit 0 |
| 08:20 | `sh ~/verify_part_a.sh` (WITHOUT sudo) | all OK |
| 08:25 | `python -m scripts.freeze_hash verify` (as in the rehearsal file) | OK |
| 08:30 | M0 canary on the phone: send s1 only | replies as in the rehearsal #7 script |
| 08:50 | `sudo sh scripts/demo_reset.sh ~/sdemo-20261205.dump 2026-12-05` again (clears consent; s1 must be the first message) | exit 0 |
| 09:00 to 11:00 | Phone: Do Not Disturb on, WhatsApp open, battery above 80%, on charger, data works. Recordings ready on the laptop (`D:/fyp-dumps/recordings-18.4/`, including the onion prototype recording). Laptop: Docker and `mandi-test-pg` running, onion demo command tested. | |
| 11:00 | Send nothing from the phone. Last `/health` check. | ok |
| 11:30 | Demo | |

Gemini free-tier quota resets at 13:00 PKT (midnight Pacific). Sunday's tests and this morning share one quota day, so keep LLM use light: no extra tests after the 08:30 canary. Weekend billing with a spending cap was enabled (D-093 O1.3). [unverified: still on today]

## Demo order (phone script: `handoffs/2026-12-05_rehearsal7_script.md`, on PR #120 until merged)
1. s1 first message: `Assalam o alaikum, Lahore mein pyaz ka aaj ka rate kya hai?` (consent first, then the rate).
2. s2 voice note: pachaas mann pyaz, Okara, kahan bechoon.
3. s3a `Aur tamatar?`, s3b `2 number wali mandi ka agle hafte ka andaza?`, s3c `Nahi, 100 bori hain`, then tap [50 kg].
4. On the VM after s2+s3: `m4_check live` (command in the rehearsal file), expect `M4 (live): PASS`.
5. s5 a to e (guardrails), then `s5_check live`, expect `Scenario 5 (live): PASS`.
6. s4 alert goes LAST among market scenarios (the trigger changes the Lahore tomato rate): one [Haan] tap, then `sudo sh scripts/demo_trigger_alert.sh 2026-12-05`.
7. Onion on the phone (D-095): send `salahkar`, then `piyaz par thrips aa gaye hain`, `piyaz ko yuriya kitni deni hai` (refusal), then `mandi` to go back. Then the results slide (`handoffs/2026-12-07_jury_card.md`). Backup if live onion misbehaves: the laptop prototype demo (`handoffs/2026-12-06_onion_local_demo.md`).
8. Hand the phone to the jury with the "Try these" card. Afterwards send `STOP` and check the counts (rehearsal file).


## Fallbacks
| Trouble | Action |
|---|---|
| Gemini 429/503, a "Maaf kijiye" reply, or any reply over 10 s | Switch A (D-084, D-090): `sed -i 's/^GEMINI_API_KEY=/#184#GEMINI_API_KEY=/' .env`, then `sudo docker compose up -d --force-recreate web worker`; `grep -c '^GEMINI_API_KEY=.' .env` = 0. Rule-only: s1 to s5 still pass (5d gets the same scope redirect). Gemini STT is also off, so voice relies on Scribe. Restore afterwards with the reverse `sed`. |
| Voice note fails (Gemini STT writes Devanagari, D-090) | Send s2 as text: `Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?`, or play the s2 recording. |
| Phone, WhatsApp or VM down | Play the 18.4 screen recordings (R-20). They exist on one laptop only (second laptop skipped, D-084). |
| Laptop or Docker fails for the onion prototype | Play the onion screen recording; if none, go straight to the results slide. |

## If the onion agent misbehaves (market still fine)
`sed -i 's/^CROP_QA=.*/CROP_QA=0/' .env && sudo docker compose up -d --force-recreate web worker`. Onion is then shown only locally.

## If `fyp1-demo-5` misbehaves
First try `fyp1-demo-4` (same steps, `CROP_QA=1` kept; only the D-096 follow-ups differ). If that also fails, fall back to `fyp1-demo-3` WITH `CROP_QA=0` (demo-3 has the unfixed onion code):
```sh
cd ~/mandisaathi
sed -i 's/^CROP_QA=.*/CROP_QA=0/' .env
git fetch --tags && git checkout fyp1-demo-3
sudo docker compose up -d --build
sudo sh scripts/demo_reset.sh ~/sdemo-20261205.dump 2026-12-05
sh ~/verify_part_a.sh                  # no sudo
curl -s https://3-13-120-80.sslip.io/health
```
Last resort: same steps with `fyp1-demo-2` (VM-verified, D-089).

## After the demo
Restore `TEAM_ALERT_NUMBERS` in the VM `.env` (D-090), and `GEMINI_API_KEY` if Switch A was used. Send `STOP` on the phone.
