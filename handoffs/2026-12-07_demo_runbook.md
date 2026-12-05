# Demo-day runbook: Mon 7 Dec 2026, 08:00 to 11:30 (jury slot 11:30)

One phone only. The Meta number is a TEST number: jurors cannot message it from their own phones. Hand them the demo phone.
EC2 browser terminal, always `cd ~/mandisaathi`. S-DEMO day `2026-12-05` (bot clock `DEMO_AS_OF=2026-12-07T09:00+05:00`).
Dump `~/sdemo-20261205.dump`. The rate date on screen is 5 Dec: say so (D-089).

## Which tag runs today (decided Sun 6 Dec, GO/NO-GO, D-093)
- Path A: `fyp1-demo-4`, `CROP_QA=1` (onion on). Only if Sunday's GO passed and O7.4 (12 crop + 3 market messages) was 15/15.
- Path B: `fyp1-demo-3`, `CROP_QA` unset or 0 (onion off; market demo plus the onion slide). Rehearsal #7 passed on this tag.
- Chosen path (write before 08:00): ______

## Timeline
| Time | Do | Pass when |
|---|---|---|
| 08:00 | `git describe --tags` | the tag of the chosen path |
| 08:05 | `grep '^CROP_QA=' .env` | Path A: `CROP_QA=1`. Path B: empty or 0 |
| 08:05 | `grep -c '^TEAM_ALERT_NUMBERS=.' .env` | 0 (team alarm off, D-090) |
| 08:10 | `curl -s https://3-13-120-80.sslip.io/health` | `{"status":"ok","db":"ok"}` |
| 08:10 | `sudo docker compose logs --since 12h worker \| grep -c -E '503\|429'` | 0, or explained |
| 08:15 | `sudo sh scripts/demo_reset.sh ~/sdemo-20261205.dump 2026-12-05` (WITH sudo) | `coverage check: OK`, `demo_reset: done`, exit 0 |
| 08:20 | `sh ~/verify_part_a.sh` (WITHOUT sudo) | all OK |
| 08:25 | `python -m scripts.freeze_hash verify` (as in the rehearsal file) | OK |
| 08:30 | M0 canary on the phone: send s1; Path A also `salahkar`, one onion question, then `mandi` | replies as in the rehearsal #7 script |
| 08:50 | `sudo sh scripts/demo_reset.sh ~/sdemo-20261205.dump 2026-12-05` again (clears consent; s1 must be the first message) | exit 0 |
| 09:00 to 11:00 | Phone: Do Not Disturb on, WhatsApp open, battery above 80%, on charger, data works. Recordings ready on the laptop (`D:/fyp-dumps/recordings-18.4/`). | |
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
7. Onion (Path A only). Send `salahkar`. Then 3 to 4 phone-tested onion questions: CT fills after E1.
   One dose question (expect the fixed refusal): CT fills after E1. One off-topic question (expect "maloomat nahi"): CT fills after E1.
   Then send `mandi` to return to the market agent.
8. Hand the phone to the jury with the "Try these" card. Afterwards send `STOP` and check the counts (rehearsal file).

If the phone was last in salahkar mode, send `mandi` before s5.

## Fallbacks
| Trouble | Action |
|---|---|
| Gemini 429/503, a "Maaf kijiye" reply, or any reply over 10 s | Switch A (D-084, D-090): `sed -i 's/^GEMINI_API_KEY=/#184#GEMINI_API_KEY=/' .env`, then `sudo docker compose up -d --force-recreate web worker`; `grep -c '^GEMINI_API_KEY=.' .env` = 0. Rule-only: s1 to s5 still pass (5d gets the same scope redirect). Gemini STT is also off, so voice relies on Scribe. Restore afterwards with the reverse `sed`. |
| Voice note fails (Gemini STT writes Devanagari, D-090) | Send s2 as text: `Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?`, or play the s2 recording. |
| Phone, WhatsApp or VM down | Play the 18.4 screen recordings (R-20). They exist on one laptop only (second laptop skipped, D-084). |
| Onion misbehaves or is slow | Send `mandi`, continue with the market, show the onion slide instead. |
| Any Path A check fails | Rollback below. |

## Rollback to `fyp1-demo-3` (onion off). Chain: demo-4, demo-3, demo-2.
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

## Path A deploy (Sunday's O7; repeat the checks today if the VM was touched)
```sh
git fetch --tags && git checkout fyp1-demo-4
grep -q '^CROP_QA=' .env && sed -i 's/^CROP_QA=.*/CROP_QA=1/' .env || echo 'CROP_QA=1' >> .env
sudo docker compose up -d --build
sudo sh scripts/demo_reset.sh ~/sdemo-20261205.dump 2026-12-05
sh ~/verify_part_a.sh                  # no sudo
```
Also check: migration 011 applied, passage count equals D-093, Tier A count 17. [unverified: figures come from the v3.1 breakdown O7.3, not from the repo]

## After the demo
Restore `TEAM_ALERT_NUMBERS` in the VM `.env` (D-090), and `GEMINI_API_KEY` if Switch A was used. Send `STOP` on the phone.
