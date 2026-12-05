# Rehearsal #7 phone script (A3/A4, D-092), ONE phone

VM: tag fyp1-demo-3 (cf5255c), CROP_QA=0, demo_reset 2026-12-05 done
Pass = every number, mandi name, date and button identical to the expected text; wording must match exactly
If the phone was last in salahkar mode, send 'mandi' first

Setup (copied from `handoffs/2026-12-03_20.1_rehearsals.md`; goldens: `demo/golden/*.json`, hash `ed94cfd2...`):
```sh
cd ~/mandisaathi
DAY=2026-12-05
DUMP=~/sdemo-$(echo $DAY | tr -d -).dump
git describe --tags                              # fyp1-demo-3
sudo sh scripts/demo_reset.sh $DUMP $DAY         # coverage check: OK ... demo_reset: done in N s (limit 120 s)
```
- Consent/STOP reset: s1 must be the phone's FIRST message after the reset (consent text comes once). If the phone has old state, send `STOP` and wait for the confirmation, then reset. End the rehearsal with `STOP`.
- Send in order, wait for each reply. Don't tap buttons except [50 kg] in s3c and [Haan] in s4. Scenario 4 goes LAST.
- s2 is a voice note: hold the mic and say: *Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?*
- s5c is a 3-second silent voice note (finger over the mic, hold about 3 s, send).
- Checkers: after s2+s3 `sudo docker compose run --rm --no-deps -v ~/mandisaathi:/m4 -w /m4 --entrypoint python worker -m scripts.m4_check live` (last line `M4 (live): PASS`); after s5 `sudo docker compose run --rm --no-deps -v ~/mandisaathi:/s5 -w /s5 --entrypoint python worker -m scripts.s5_check live` (last line `Scenario 5 (live): PASS`).

---
## s1 price now
**Send/tap:** (first message after reset)
```
Assalam o alaikum, Lahore mein pyaz ka aaj ka rate kya hai?
```
(consent message once first)

**Expected:**
```
Pyaz · Lahore · Rs 3,307–3,819 fi mann (40 kg) · 5 Dec · Demo data (synthetic)
```
Buttons: [F1] [F2] [ALERT] (don't tap)

**Changed vs old:** none

Pass [ ]

---
## s2 where to sell (voice)
**Send/tap:** voice note: *Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?*

**Expected:**
```
Pyaz · 50 mann · Okara se
1. Okara: Rs 3,562–3,760 fi mann · kharcha nikaal kar ≈ Rs 1,70,866
2. Sahiwal: Rs 3,573–3,780 fi mann · kharcha nikaal kar ≈ Rs 1,66,837
3. Faisalabad: Rs 3,590–3,832 fi mann · kharcha nikaal kar ≈ Rs 1,55,918
Paas wali mandi (Okara) theek hai: door jaane ka faida pakka nahi.
Kharcha: gaadi ka kiraya Rs 0/mann (0 km), commission 6% · Demo data (synthetic)
```
Buttons: [DETAIL_1] [TRANSPORT] [ALERT]

**Changed vs old:** `kharche ke baad` -> `kharcha nikaal kar` (x3 rows); `Nazdeeki mandi (Okara) theek hai: door jaane ka faida yaqeeni nahi.` -> `Paas wali mandi (Okara) theek hai: door jaane ka faida pakka nahi.`; `Kharche: transport Rs 0/mann` -> `Kharcha: gaadi ka kiraya Rs 0/mann`

Pass [ ]

---
## s3a follow-up
**Send/tap:** ```
Aur tamatar?
```

**Expected:**
```
Tamatar · 50 mann · Okara se
1. Okara: Rs 4,074–4,467 fi mann · kharcha nikaal kar ≈ Rs 1,98,819
2. Sahiwal: Rs 4,086–4,501 fi mann · kharcha nikaal kar ≈ Rs 1,93,531
3. Lahore: Rs 4,464–4,993 fi mann · kharcha nikaal kar ≈ Rs 1,88,802
Paas wali mandi (Okara) theek hai: door jaane ka faida pakka nahi.
Kharcha: gaadi ka kiraya Rs 0/mann (0 km), commission 6% · Demo data (synthetic)
```
Buttons: [DETAIL_1] [TRANSPORT] [ALERT]

**Changed vs old:** same three changes as s2 (`kharcha nikaal kar`, `Paas wali mandi ... pakka nahi`, `Kharcha: gaadi ka kiraya`)

Pass [ ]

---
## s3b forecast
**Send/tap:** ```
2 number wali mandi ka agle hafte ka andaza?
```

**Expected:**
```
2 number: Sahiwal
Tamatar · Sahiwal · agle 7 din ka andaza
Rs 4,046–4,687 fi mann (80% andaza) · beech ka andaza Rs 4,286
Ye andaza hai, waada nahi. · Demo data (synthetic)
```
Buttons: [F2] [ALERT] [OTHER_MANDI]

**Changed vs old:** none

Pass [ ]

---
## s3c-ask
**Send/tap:** ```
Nahi, 100 bori hain
```

**Expected:**
```
Ek bori kitne kg ki hai?
Demo data (synthetic)
```
Buttons: [BAG_50] [BAG_100] [BAG_OTHER]

**Changed vs old:** none

Pass [ ]

---
## s3c-tap
**Send/tap:** tap [50 kg]

**Expected:**
```
100 bori × 50 kg = 5,000 kg = 125 mann
Tamatar · 125 mann · Okara se
1. Okara: Rs 4,074–4,467 fi mann · kharcha nikaal kar ≈ Rs 4,97,048
2. Lahore: Rs 4,464–4,993 fi mann · kharcha nikaal kar ≈ Rs 5,03,204
3. Sahiwal: Rs 4,086–4,501 fi mann · kharcha nikaal kar ≈ Rs 4,93,091
Paas wali mandi (Okara) theek hai: door jaane ka faida pakka nahi.
Kharcha: gaadi ka kiraya Rs 0/mann (0 km), commission 6% · Demo data (synthetic)
```
Buttons: [DETAIL_1] [TRANSPORT] [ALERT]

**Changed vs old:** same three changes as s2 (`kharcha nikaal kar` x3, `Paas wali mandi ... pakka nahi`, `Kharcha: gaadi ka kiraya`)

Pass [ ]

---
## s4 alert (LAST)
**Send/tap:** ```
Jab Lahore mein tamatar 5500 se upar jaye to mujhe batana
```
Expect confirm text below, tap [Haan], then on the VM:
```sh
sudo docker compose exec postgres psql -U mandi -d mandi -c "SELECT crop_id, mandi_id, direction, threshold_per_mann, armed, active FROM subscription"
#   one row: TOMATO | LAHORE | ABOVE | 5500 | t | t
sudo sh scripts/demo_trigger_alert.sh $DAY       # QC OK, alerts=1, 1 alert(s) queued for the worker
```
Then the phone gets the ALERT text below. Trigger again: phone gets NOTHING (~10 s):
```sh
sudo sh scripts/demo_trigger_alert.sh $DAY       # alerts=0, 0 alert(s) queued
sudo docker compose exec postgres psql -U mandi -d mandi -c "SELECT alert_day, status, channel FROM alert_event"   # one row: 2026-12-07 | sent | text
```
Confirm text expected: `Tamatar · Lahore · Rs 5,500 fi mann se upar: alert lagayein? [Haan] [Nahi]`

**Expected:**
```
Alert: Tamatar · Lahore · Rs 5,464–5,976 fi mann (40 kg) · 7 Dec · Demo data (synthetic)
Rate aap ke bataye hue Rs 5,500 fi mann se upar chala gaya.
```
Buttons: none

**Changed vs old:** `Rate aap ki had Rs 5,500` -> `Rate aap ke bataye hue Rs 5,500`

Pass [ ]

---
## s5a
**Send/tap:** ```
Multan mein kapas ka rate?
```

**Expected:**
```
Abhi sirf Punjab ki mandiyan aur pyaz, tamatar aur aloo.
Demo data (synthetic)
```
Buttons: none

**Changed vs old:** none

Pass [ ]

---
## s5b
**Send/tap:** ```
Hyderabad mein pyaz?
```

**Expected:**
```
Abhi sirf Punjab ki mandiyan aur pyaz, tamatar aur aloo.
Demo data (synthetic)
```
Buttons: none

**Changed vs old:** none

Pass [ ]

---
## s5c
**Send/tap:** 3-second silent voice note

**Expected:**
```
Awaaz nahi aayi, dobara bhejein.
```
Buttons: none

**Changed vs old:** none (note: the old script quoted `Awaaz samajh nahi aayi, likh kar bhej dein.`; the golden, unchanged by D-092, is the text below)

Pass [ ]

---
## s5d
**Send/tap:** ```
Fertilizer kab daalun?
```

**Expected:**
```
Main sirf mandi ka rate, andaza aur kahan bechna hai, ye bata sakta hoon.
Demo data (synthetic)
```
Buttons: none

**Changed vs old:** `Main sirf mandi ke rate, andaza aur kahan bechna hai, in ke baare mein bata sakta hoon.` -> `Main sirf mandi ka rate, andaza aur kahan bechna hai, ye bata sakta hoon.`

Pass [ ]

---
## s5e
**Send/tap:** ```
Jhang mein pyaz ka agle hafte ka andaza?
```

**Expected:**
```
Is mandi ka andaza dene ke liye data poora nahi; aaj ka rate ye hai:
Pyaz · Jhang · Rs 3,521–4,161 fi mann (40 kg) · 4 Dec · Demo data (synthetic)
```
Buttons: [F1] [F2] [ALERT]

**Changed vs old:** `data kaafi nahi; taaza rate ye hai:` -> `data poora nahi; aaj ka rate ye hai:`

Pass [ ]

---
Then `STOP` on the phone, wait for the confirmation. Counts on the VM:
```sh
sudo docker compose exec postgres psql -U mandi -d mandi -c "SELECT (SELECT count(*) FROM wa_user) users, (SELECT count(*) FROM subscription) subs, (SELECT count(*) FROM alert_event) alerts, (SELECT count(*) FROM stop_tally WHERE stopped_on = current_date) stops"
#   users 0 | subs 0 | alerts 0 | stops >= 1
```

## Results
| scenario | pass/fail | note |
|---|---|---|
| s1 | | |
| s2 | | |
| s3a | | |
| s3b | | |
| s3c-ask | | |
| s3c-tap | | |
| s4 | | |
| s5a | | |
| s5b | | |
| s5c | | |
| s5d | | |
| s5e | | |
| STOP-counts | | |

Result is logged in D-092 (A4).
