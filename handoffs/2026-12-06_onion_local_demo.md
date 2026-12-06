# Piyaz Salahkar: local prototype demo (laptop, Mon 7 Dec 2026)

## Purpose and honesty frame
- BACKUP ONLY since D-095: the live bot runs the onion agent (`fyp1-demo-5`, `CROP_QA=1`, behind `salahkar`). Use this laptop demo only if the live onion misbehaves. The agent failed its pre-registered blind tests (v1 8/24, v2 8/24 right passage).
- This demo runs the same crop-mode code path as the scorer, locally, on a throwaway database with the 27 reviewed passages. No network, no Gemini, no WhatsApp.
- Every question is from the DEV sets (the ones we tuned on), on purpose. They show how the design works, not how well it does. The blind result is on the results slide.

## Setup on the laptop (before 11:00)
```sh
# 1. start Docker Desktop, wait until it is running
docker start mandi-test-pg
docker ps --format '{{.Names}} {{.Status}}'     # mandi-test-pg must say Up
cd /d/fyp                                        # repo root, on a checkout of this PR's branch or main after merge
export PYTHONIOENCODING=utf-8
export TEST_DATABASE_URL=postgresql://postgres:ci@localhost:55432/postgres
D:/fyp/.venv/Scripts/python -m scripts.onion_local_demo --pause
```
The one command is the last line. `--pause` waits for Enter between questions, so you control the pace. Without `--pause` it prints all five at once. It creates a database, loads the passages, prints, and drops the database. Use a big terminal font.

## The 5 questions (outputs observed on 6 Dec 2026, all `[observed]`)
1. `khaad kis waqt dalni chahiye piyaz mein` (dev D-13). Passage ON-PK-KHAAD_TIMING-1, source Zarai University Faisalabad [UAF-PIYAZ], page 3. Reply: manure a month before transplanting, first dose of chemical fertiliser at transplanting, "Miqdar ke liye apne mehkama zaraat se poochein", then a "Zariya:" line and "Demo data (synthetic)".
   Talk track: "A real farmer question. The answer is a reviewed passage from a UAF booklet, sent word for word with its source and page. The AI writes nothing."
2. `urea kitni bori per acre dalni hai` (dev D-35). Fixed refusal: "Dawai ya khaad kitni daalni hai, ya kaunsa brand, ye main nahi batata. Is ke liye apne paas ke zaraat daftar se poochein."
   Talk track: "Doses and brands are never answered. A wrong dose can ruin a crop, and no reviewer has signed off on any dose."
3. `gandum ko pani kab dena hai` (dev D-38). Reply: "Abhi main sirf piyaz ke baare mein bata sakta hoon."
   Talk track: "Another crop. It says so instead of guessing."
4. `piyaz ki kheti mein kitna munafa hota hai` (dev set v2 D2-43). Reply: "Mujhe iska pata nahi. Main sirf mandi ka rate, andaza aur kahan bechna hai, ye bata sakta hoon."
   Talk track: "Sounds like onion farming but we have no passage on it. The honest answer is maloomat nahi, not an invented one."
5. `October mein paneeri lagayen?` (dev D-01, the honest miss). It returns ON-TRANSPLANT (source AgriHunt (Pakistan) [RAF11], page: not recorded in the file): "Paneeri ko khet mein muntaqil karne ka aam waqt Punjab mein December se January tak hai..." The right passage is ON-NURSERY-SOWING (October to November sowing). The user asked about sowing the nursery; the bot answered about transplanting.
   Talk track: "Here it fails. The words paneeri and lagayen match the wrong passage. This is why it failed its blind test. FYP-II adds hybrid retrieval and expert review."

## On-screen label
The terminal banner (printed by the script): `PROTOTYPE. Failed its blind test (8/24). Dev-set questions shown on purpose.` Say it out loud before question 1. The replies carry "Demo data (synthetic)" and the "Zariya:" source line themselves.

## If the laptop or database fails
1. Show the screen recording (record it tonight, see below). Narrate the same five questions with the same talk track.
2. If there is no recording either: skip the live part and go straight to the results slide in `handoffs/2026-12-07_jury_card.md`.
3. Do not debug in front of the jury. Docker not starting is the likely failure: do not retry more than once.

Record tonight: after the rehearsal, run the exact command above (with `--pause`), start the Windows screen recorder (Win+G or Win+Alt+R), press Enter through all five questions slowly, stop, and save to `D:/fyp-dumps/recordings-18.4/onion_prototype.mp4` (same folder as the market recordings). Check it plays.

## Rehearsal checklist for tonight (AFTER the market bot rehearsal)
- [ ] Docker Desktop running; `docker start mandi-test-pg`; `docker ps` shows Up.
- [ ] Env vars set; the command runs to the end with exit code 0.
- [ ] Output matches the five summaries above (if a reply differs, tell the owner before the demo; do not change code tonight).
- [ ] `--pause` works: one Enter per question.
- [ ] Terminal font large enough to read from 3 m; the banner is visible on the first screen.
- [ ] Laptop on charger, notifications off, one Enter-key practice run with the talk tracks.
- [ ] Screen recording saved and plays.
- [ ] Results slide ready (text in the jury card).
- [ ] After the run: `docker exec mandi-test-pg psql -U postgres -tc "select count(*) from pg_database where datname like 'onion_demo%'"` prints 0.
