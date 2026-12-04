# Reply sheet: every Roman Urdu / Urdu-script string the bot sends (Track A0, D-092)

Purpose: T goes through this table and fills the last column (accept / edit / reject) so the bot speaks simple everyday
Punjabi-farmer Urdu (D-092, "simple Urdu"). Nothing here changes code; an accepted row becomes a code edit in a later task.

Source commit: origin/main `ea4084867e1af714759ef015ce3a74075d44e585` (merge of PR #110).
Golden texts: copied verbatim from `demo/golden/*.json` on that commit (rebuilt for the D-089 demo snapshot; files s1 to s5).
Golden s4 alert and confirm come from `alert.reply.text` and `confirm_text_plan`.

Rules used for plain wording:
- Prefer words a farmer says: rate, mandi, bechna, kharcha, maal, message, pata, paas wali. Avoid Persianised or formal words
  (maloomat, maujood, nazdeeki, qareebi, tafseel, sahulat, qeemat, zariya, paigham/paighamaat, yaqeeni, nuqsan stays because it is common).
- Keep every placeholder ({crop}, {lo}, {net} ...), the date + source line, and "Demo data (synthetic)". These are never cut.
- No new numbers, no promise words (pakka only inside a negation, flagged below).
- "keep" = already plain. WhatsApp limits stay: button titles <= 20 chars, interactive body <= 1024.
- Placeholders are named for readability; in code they are f-string variables of the same meaning.

Notes and risks for T:
- Golden rows (G): changing wording means regenerating `demo/golden/*` and the freeze hash (scripts/freeze_hash.py, group "golden"), and M4/S5 re-checks.
- Meta templates (A, price_alert/ur, daily_rates/ur): a wording change needs a new Meta approval, so it is not demo-safe before 7 Dec.
- "pakka" in W (faida pakka nahi) is a judgement call: it sits in the render validator's PROMISE list for LLM framing only, not for templates.
- Harvest outlook (H): there is no template; F3 is offline in FYP-I so OUTLOOK sends the fixed "maloomat nahi" reply. Rows are cross-references.
- Urdu-script (ur) and English (en) are listed only where Urdu or Roman Urdu is involved; English strings are not in scope.
- Replies in Roman Urdu are the default (voice turns always reply ru).

Row counts: P=14, F=24, W=50, H=2, A=15, C=8, E=20, V=10, G=13; total 156.

## Market price

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| P01 | render.py:110 | ru | Rs {lo}–{hi} fi mann | keep |  |
| P02 | render.py:110 | ur | {lo}–{hi} روپے فی من | keep |  |
| P03 | render.py:111 | ru |  (40 kg) | keep |  |
| P04 | render.py:111 | ur |  (40 کلو) | keep |  |
| P05 | render.py:121 | ru | {crop} · {mandi} · Rs {lo}–{hi} fi mann (40 kg) · {date} · {source} | keep (structure fixed: date + source + Demo data (synthetic) never cut) |  |
| P06 | render.py:121 | ur | {crop} · {mandi} · {lo}–{hi} روپے فی من (40 کلو) · {date} · {source} | keep |  |
| P07 | render.py:124 | ru | <br>Taaza rate nahi mila; aakhri rate {date} ka hai. | <br>Aaj ka rate nahi mila; aakhri rate {date} ka hai. |  |
| P08 | render.py:124 | ur | <br>تازہ ریٹ نہیں ملا؛ آخری ریٹ {date} کا ہے۔ | <br>آج کا ریٹ نہیں ملا؛ آخری ریٹ {date} کا ہے۔ |  |
| P09 | render.py:133 | ru | {crop} · {mandi}: is mandi ka taaza rate abhi maujood nahi. | {crop} · {mandi}: is mandi ka rate abhi nahi mila. |  |
| P10 | render.py:133 | ur | {crop} · {mandi}: اس منڈی کا تازہ ریٹ ابھی موجود نہیں۔ | {crop} · {mandi}: اس منڈی کا ریٹ ابھی نہیں ملا۔ |  |
| P11 | render.py:85 | ru | Button: Agle din ka andaza | keep (18 chars; WhatsApp limit 20) |  |
| P12 | render.py:85 | ru | Button: Kahan bechoon? | keep |  |
| P13 | render.py:85 | ru | Button: Alert lagayein | keep |  |
| P14 | render.py:87 | ur | Buttons: اگلے دن کا اندازہ \| کہاں بیچوں؟ \| الرٹ لگائیں | keep |  |

## Forecast

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| F01 | render.py:150 | ru | agle din ka andaza  /  agle {h} din ka andaza | keep |  |
| F02 | render.py:150 | ur | اگلے دن کا اندازہ  /  اگلے {h} دن کا اندازہ | keep |  |
| F03 | render.py:154 | ru | Rs {p10}–{p90} fi mann (80% andaza) · beech ka andaza Rs {mid} | Rs {p10}–{p90} fi mann (80% andaza) · beech ka rate Rs {mid} |  |
| F04 | render.py:154 | ur | {p10}–{p90} روپے فی من (80% اندازہ) · درمیانی اندازہ {mid} روپے | {p10}–{p90} روپے فی من (80% اندازہ) · بیچ کا ریٹ {mid} روپے |  |
| F05 | render.py:160 | ru | Wajah:  | keep |  |
| F06 | render.py:160 | ur | وجہ:  | keep |  |
| F07 | render.py:139 | ru | mandi mein aamad zyada hai | mandi mein maal zyada aa raha hai |  |
| F08 | render.py:139 | ur | منڈی میں آمد زیادہ ہے | منڈی میں مال زیادہ آ رہا ہے |  |
| F09 | render.py:140 | ru | mandi mein aamad kam hai | mandi mein maal kam aa raha hai |  |
| F10 | render.py:140 | ur | منڈی میں آمد کم ہے | منڈی میں مال کم آ رہا ہے |  |
| F11 | render.py:141 | ru | fasal ki aamad ka mausam hai | abhi fasal aane ka mausam hai |  |
| F12 | render.py:141 | ur | فصل کی آمد کا موسم ہے | ابھی فصل آنے کا موسم ہے |  |
| F13 | render.py:142 | ru | pichle dinon rate barha hai | keep |  |
| F14 | render.py:142 | ur | پچھلے دنوں ریٹ بڑھا ہے | keep |  |
| F15 | render.py:143 | ru | pichle dinon rate gira hai | keep |  |
| F16 | render.py:143 | ur | پچھلے دنوں ریٹ گرا ہے | keep |  |
| F17 | render.py:161 | ru | Ye andaza hai, waada nahi. | keep |  |
| F18 | render.py:161 | ur | یہ اندازہ ہے، وعدہ نہیں۔ | keep |  |
| F19 | render.py:170 | ru | Naya data nahi aaya; ye andaza {date} tak ke data par hai. | Naya data nahi aaya; ye andaza {date} tak ke data se bana hai. |  |
| F20 | render.py:170 | ur | نیا ڈیٹا نہیں آیا؛ یہ اندازہ {date} تک کے ڈیٹا پر ہے۔ | keep |  |
| F21 | render.py:178 | ru | Is mandi ka andaza dene ke liye data kaafi nahi; taaza rate ye hai: | Is mandi ka andaza dene ke liye data poora nahi; aaj ka rate ye hai: |  |
| F22 | render.py:178 | ur | اس منڈی کا اندازہ دینے کے لیے ڈیٹا کافی نہیں؛ تازہ ریٹ یہ ہے: | اس منڈی کا اندازہ دینے کے لیے ڈیٹا پورا نہیں؛ آج کا ریٹ یہ ہے: |  |
| F23 | render.py:86 | ru | Buttons (after forecast): Kahan bechoon? \| Alert lagayein \| Doosri mandi | keep |  |
| F24 | render.py:89 | ur | Buttons: کہاں بیچوں؟ \| الرٹ لگائیں \| دوسری منڈی | keep |  |

## Where to sell

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| W01 | render.py:190 | ru | {crop} · {qty} mann · {origin} se | keep |  |
| W02 | render.py:190 | ur | {crop} · {qty} من · {origin} سے | keep |  |
| W03 | render.py:192 | ru | kharche ke baad ≈ Rs {net} | kharcha nikaal kar ≈ Rs {net} |  |
| W04 | render.py:192 | ur | خرچے کے بعد ≈ {net} روپے | خرچہ نکال کر ≈ {net} روپے |  |
| W05 | render.py:197 | ru | Nazdeeki mandi ({nearest}) theek hai: door jaane ka faida yaqeeni nahi. | Paas wali mandi ({nearest}) theek hai: door jaane ka faida pakka nahi. |  |
| W06 | render.py:197 | ur | نزدیکی منڈی ({nearest}) ٹھیک ہے: دور جانے کا فائدہ یقینی نہیں۔ | پاس والی منڈی ({nearest}) ٹھیک ہے: دور جانے کا فائدہ پکا نہیں۔ |  |
| W07 | render.py:202 | ru | {best} nazdeeki mandi se ≈ Rs {gain} zyada deti hai, transport ke baad bhi. | {best} paas wali mandi se ≈ Rs {gain} zyada deti hai, gaadi ka kiraya de kar bhi. |  |
| W08 | render.py:202 | ur | {best} نزدیکی منڈی سے ≈ {gain} روپے زیادہ دیتی ہے، ٹرانسپورٹ کے بعد بھی۔ | {best} پاس والی منڈی سے ≈ {gain} روپے زیادہ دیتی ہے، گاڑی کا کرایہ دے کر بھی۔ |  |
| W09 | render.py:206 | ru | Kharche: transport Rs {t}/mann ({km} km), commission {cm}% | Kharcha: gaadi ka kiraya Rs {t}/mann ({km} km), commission {cm}% |  |
| W10 | render.py:206 | ur | خرچے: ٹرانسپورٹ {t} روپے فی من ({km} کلومیٹر)، کمیشن {cm}% | خرچہ: گاڑی کا کرایہ {t} روپے فی من ({km} کلومیٹر)، کمیشن {cm}% |  |
| W11 | render.py:215 | ru | {crop} · {origin} se {r} km ke andar kisi mandi ka andaza abhi maujood nahi. | {crop} · {origin} se {r} km ke andar kisi mandi ka andaza abhi nahi hai. |  |
| W12 | render.py:215 | ur | {crop} · {origin} سے {r} کلومیٹر کے اندر کسی منڈی کا اندازہ ابھی موجود نہیں۔ | {crop} · {origin} سے {r} کلومیٹر کے اندر کسی منڈی کا اندازہ ابھی نہیں ہے۔ |  |
| W13 | render.py:251 | ru | {crop} · {mandi}: {origin} se {r} km ke andar is mandi ka andaza maujood nahi. | {crop} · {mandi}: {origin} se {r} km ke andar is mandi ka andaza nahi hai. |  |
| W14 | render.py:251 | ur | {crop} · {mandi}: {origin} سے {r} کلومیٹر کے اندر اس منڈی کا اندازہ موجود نہیں۔ | {crop} · {mandi}: {origin} سے {r} کلومیٹر کے اندر اس منڈی کا اندازہ نہیں ہے۔ |  |
| W15 | render.py:233 | ru | {crop} · {qty} mann · {origin} se {mandi} ({km} km) | keep |  |
| W16 | render.py:233 | ur | {crop} · {qty} من · {origin} سے {mandi} ({km} کلومیٹر) | keep |  |
| W17 | render.py:235 | ru | Andaza: Rs {p10}–{p90} fi mann · beech ka Rs {mid} | keep |  |
| W18 | render.py:235 | ur | اندازہ: {p10}–{p90} روپے فی من · درمیانی {mid} روپے | اندازہ: {p10}–{p90} روپے فی من · بیچ کا {mid} روپے |  |
| W19 | render.py:238 | ru | Kul maal ≈ Rs {gross} | Maal ka kul daam ≈ Rs {gross} |  |
| W20 | render.py:238 | ur | کل مال ≈ {gross} روپے | مال کا کل دام ≈ {gross} روپے |  |
| W21 | render.py:239 | ru | − commission {cm}%: Rs {v} | keep |  |
| W22 | render.py:239 | ur | − کمیشن {cm}%: {v} روپے | keep |  |
| W23 | render.py:240 | ru | − transport: Rs {v} | − gaadi ka kiraya: Rs {v} |  |
| W24 | render.py:240 | ur | − ٹرانسپورٹ: {v} روپے | − گاڑی کا کرایہ: {v} روپے |  |
| W25 | render.py:241 | ru | − mandi fees: Rs {v} | − mandi ki fees: Rs {v} |  |
| W26 | render.py:241 | ur | − منڈی فیس: {v} روپے | keep |  |
| W27 | render.py:242 | ru | − raaste mein nuqsan: Rs {v} | keep |  |
| W28 | render.py:242 | ur | − راستے میں نقصان: {v} روپے | keep |  |
| W29 | render.py:244 | ru | Kharche ke baad ≈ Rs {net} | Kharcha nikaal kar ≈ Rs {net} |  |
| W30 | render.py:244 | ur | خرچے کے بعد ≈ {net} روپے | خرچہ نکال کر ≈ {net} روپے |  |
| W31 | render.py:258 | ru | {n} number: {mandi} | keep |  |
| W32 | render.py:258 | ur | نمبر {n}: {mandi} | keep |  |
| W33 | render.py:265 | ru | {count} bori × {bag} kg = {kg} kg = {mann} mann | keep |  |
| W34 | render.py:265 | ur | {count} بوری × {bag} کلو = {kg} کلو = {mann} من | keep |  |
| W35 | render.py:272 | ru | Dono list mein {n} number par alag mandi hai. Kaunsi? | keep |  |
| W36 | render.py:272 | ur | دونوں فہرستوں میں نمبر {n} پر الگ منڈی ہے۔ کون سی؟ | دونوں لسٹوں میں نمبر {n} پر الگ منڈی ہے۔ کون سی؟ |  |
| W37 | render.py:280 | ru | Wo list ab maujood nahi. Mandi ka naam likhein. | Wo list ab nahi rahi. Mandi ka naam likhein. |  |
| W38 | render.py:280 | ur | وہ فہرست اب موجود نہیں۔ منڈی کا نام لکھیں۔ | وہ لسٹ اب نہیں رہی۔ منڈی کا نام لکھیں۔ |  |
| W39 | render.py:91 | ru | Button: 1 ki tafseel | 1 ka hisaab |  |
| W40 | render.py:91 | ru | Button: Transport badlein | Kiraya badlein |  |
| W41 | render.py:91 | ru | Button: Alert lagayein | keep |  |
| W42 | render.py:93 | ur | Buttons: 1 کی تفصیل \| ٹرانسپورٹ بدلیں \| الرٹ لگائیں | 1 کا حساب \| کرایہ بدلیں \| الرٹ لگائیں |  |
| W43 | render.py:94 | ru | Buttons (bori): 50 kg \| 100 kg \| Doosra | keep |  |
| W44 | render.py:94 | ur | Buttons: 50 کلو \| 100 کلو \| دوسرا | keep |  |
| W45 | render.py:372 | ru | Ek bori kitne kg ki hai? | keep |  |
| W46 | render.py:372 | ur | ایک بوری کتنے کلو کی ہے؟ | keep |  |
| W47 | render.py:380 | ru | Ek bori kitne kg ki hai? Number likhein, maslan 60 kg. | Ek bori kitne kg ki hai? Number likhein, jaise 60 kg. |  |
| W48 | render.py:380 | ur | ایک بوری کتنے کلو کی ہے؟ نمبر لکھیں، مثلاً 60 کلو۔ | ایک بوری کتنے کلو کی ہے؟ نمبر لکھیں، جیسے 60 کلو۔ |  |
| W49 | render.py:378 | ru | Kitna maal hai? Maslan 50 mann. | Kitna maal hai? Jaise 50 mann. |  |
| W50 | render.py:378 | ur | کتنا مال ہے؟ مثلاً 50 من۔ | کتنا مال ہے؟ جیسے 50 من۔ |  |

## Harvest outlook

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| H01 | render.py:430 via handlers.py:327 | ru | OUTLOOK (F3) has no template in FYP-I (F3 offline, D-058); the bot sends unknown(): Ye maloomat mere paas nahi. Main sirf mandi ke rate, andaza aur kahan bechna hai, in ke baare mein bata sakta hoon. | Mujhe iska pata nahi. Main sirf mandi ka rate, andaza aur kahan bechna hai, ye bata sakta hoon. |  |
| H02 | render.py:430 via handlers.py:327 | ur | OUTLOOK -> unknown(): یہ معلومات میرے پاس نہیں۔ میں صرف منڈی کے ریٹ، اندازے اور کہاں بیچنا ہے، ان کے بارے میں بتا سکتا ہوں۔ | مجھے اس کا پتا نہیں۔ میں صرف منڈی کا ریٹ، اندازہ اور کہاں بیچنا ہے، یہ بتا سکتا ہوں۔ |  |

## Alerts

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| A01 | render.py:307 | ru | {crop} · {mandi} · Rs {limit} fi mann se upar: alert lagayein? | keep |  |
| A02 | render.py:307 | ur | {crop} · {mandi} · {limit} روپے فی من سے اوپر: الرٹ لگائیں؟ | keep |  |
| A03 | render.py:294 | ru | se upar / se neeche | keep |  |
| A04 | render.py:294 | ur | سے اوپر / سے نیچے | keep |  |
| A05 | render.py:314 | ru | Alert lag gaya: {crop} · {mandi} · Rs {limit} fi mann se upar. Rate is had ko paar kare to paigham aaye ga. Band karne ke liye STOP likhein. | Alert lag gaya: {crop} · {mandi} · Rs {limit} fi mann se upar. Rate itna ho jaaye to aap ko message aaye ga. Band karne ke liye STOP likhein. |  |
| A06 | render.py:314 | ur | الرٹ لگ گیا: {crop} · {mandi} · {limit} روپے فی من سے اوپر۔ ریٹ اس حد کو پار کرے تو پیغام آئے گا۔ بند کرنے کے لیے STOP لکھیں۔ | الرٹ لگ گیا: {crop} · {mandi} · {limit} روپے فی من سے اوپر۔ ریٹ اتنا ہو جائے تو آپ کو میسج آئے گا۔ بند کرنے کے لیے STOP لکھیں۔ |  |
| A07 | render.py:320 | ru | Theek hai, alert nahi lagaya. | keep |  |
| A08 | render.py:320 | ur | ٹھیک ہے، الرٹ نہیں لگایا۔ | keep |  |
| A09 | render.py:327-331 | ru | Alert: {price line}<br>Rate aap ki had Rs {limit} fi mann se upar chala gaya. | Alert: {price line}<br>Rate aap ke bataye hue Rs {limit} fi mann se upar chala gaya. |  |
| A10 | render.py:327-331 | ur | الرٹ: {price line}<br>ریٹ آپ کی حد {limit} روپے فی من سے اوپر چلا گیا۔ | الرٹ: {price line}<br>ریٹ آپ کے بتائے ہوئے {limit} روپے فی من سے اوپر چلا گیا۔ |  |
| A11 | scripts/submit_templates.py:22 (Meta template price_alert/ur, body is Roman Urdu; sent outside 24 h window) | ru | Qeemat alert: {{2}} mandi mein {{1}} ki qeemat ab Rs {{3}} hai, jo aap ki had Rs {{4}} se guzar gayi hai. Tareekh: {{5}}. Zariya: {{6}}. Qeemat fi 100 kg hai.  Footer: Alert band karne ke liye STOP likhein | Rate alert: {{2}} mandi mein {{1}} ka rate ab Rs {{3}} hai, jo aap ke Rs {{4}} se upar chala gaya hai. Tareekh: {{5}}. Source: {{6}}. Rate fi 100 kg hai.  (needs Meta re-approval; footer keep) |  |
| A12 | scripts/submit_templates.py:18 (Meta template price_alert/en) | ru | Price alert: {{1}} at {{2}} mandi is now Rs {{3}} and has crossed your limit of Rs {{4}}. Date: {{5}}. Source: {{6}}. Prices are per 100 kg.  Footer: Reply STOP to stop alerts | keep (English; not Urdu) |  |
| A13 | scripts/submit_templates.py:25 (Meta template daily_rates/ur; digest, FYP-II S4, not sent in FYP-I) | ru | Aaj ke mandi rates ({{1}}):<br>1. {{2}}<br>2. {{3}}<br>3. {{4}}<br>Zariya: {{5}}. Rates fi 100 kg hain. | Aaj ke mandi rates ({{1}}):<br>1. {{2}}<br>2. {{3}}<br>3. {{4}}<br>Source: {{5}}. Rates fi 100 kg hain. |  |
| A14 | render.py:96 | ru | Buttons: Haan \| Nahi | keep |  |
| A15 | render.py:96 | ur | Buttons: ہاں \| نہیں | keep |  |

## Consent / STOP / help

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| C01 | render.py:488-492 (CONSENT_TEXT, Roman Urdu part) | ru | MandiSaathi: FAST-NUCES ka student project. Yeh AI assistant hai; rates sirf andaza hain. Hum aap ka number (encrypted) aur paighamaat 90 din tak rakhte hain. Band karne ke liye "STOP" likhein. Demo data (synthetic). | MandiSaathi: FAST-NUCES ka student project. Yeh AI assistant hai; rates sirf andaza hain. Hum aap ka number (encrypted) aur messages 90 din tak rakhte hain. Band karne ke liye "STOP" likhein. Demo data (synthetic). |  |
| C02 | render.py:488-493 (CONSENT_TEXT, Urdu-script part) | ur | منڈی ساتھی: FAST-NUCES کا اسٹوڈنٹ پراجیکٹ۔ یہ اے آئی اسسٹنٹ ہے؛ ریٹ صرف اندازہ ہیں۔ ہم آپ کا نمبر (خفیہ) اور پیغامات 90 دن تک رکھتے ہیں۔ بند کرنے کے لیے "STOP" لکھیں۔ | منڈی ساتھی: FAST-NUCES کا اسٹوڈنٹ پراجیکٹ۔ یہ اے آئی اسسٹنٹ ہے؛ ریٹ صرف اندازہ ہیں۔ ہم آپ کا نمبر (خفیہ) اور میسج 90 دن تک رکھتے ہیں۔ بند کرنے کے لیے "STOP" لکھیں۔  (note: this Urdu part has no Demo data (synthetic) line; the ru part and the first reply carry it) |  |
| C03 | render.py:494-495 (CONSENT_TEXT, English part) | ru | MandiSaathi is an AI assistant from a FAST-NUCES student project. Prices are estimates. We keep your number (encrypted) and messages for 90 days. Send STOP to opt out. Demo data (synthetic). | keep (English) |  |
| C04 | render.py:497-498 (STOP_TEXT, Roman Urdu part) | ru | Aap ka data mita diya gaya hai; ab koi paigham nahi aaye ga. Dobara shuru karne ke liye koi bhi paigham bhejein. | Aap ka data hata diya gaya hai; ab koi message nahi aaye ga. Dobara shuru karne ke liye koi bhi message bhejein. |  |
| C05 | render.py:497-499 (STOP_TEXT, English part) | ru | Your data has been deleted and you will get no more messages. Send any message to start again. | keep (English) |  |
| C06 | scripts/submit_templates.py:13 (alert template footer) | ru | Alert band karne ke liye STOP likhein | keep |  |
| C07 | render.py:446 | ru | Maslan likhein: "Lahore mein pyaz ka rate". Band karne ke liye STOP likhein.   (HELP, second half; first half = SCOPE row below) | Jaise likhein: "Lahore mein pyaz ka rate". Band karne ke liye STOP likhein. |  |
| C08 | render.py:446 | ur | مثلاً لکھیں: "لاہور میں پیاز کا ریٹ"۔ بند کرنے کے لیے STOP لکھیں۔ | جیسے لکھیں: "لاہور میں پیاز کا ریٹ"۔ بند کرنے کے لیے STOP لکھیں۔ |  |

## Errors / fallback / clarify / out-of-scope

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| E01 | render.py:411-414 | ru | Abhi sirf Punjab ki mandiyan aur {crops}. | keep |  |
| E02 | render.py:411-414 | ur | ابھی صرف پنجاب کی منڈیاں اور {crops}۔ | keep |  |
| E03 | render.py:418 (SCOPE) | ru | Main sirf mandi ke rate, andaza aur kahan bechna hai, in ke baare mein bata sakta hoon. | Main sirf mandi ka rate, andaza aur kahan bechna hai, ye bata sakta hoon. |  |
| E04 | render.py:418 (SCOPE) | ur | میں صرف منڈی کے ریٹ، اندازے اور کہاں بیچنا ہے، ان کے بارے میں بتا سکتا ہوں۔ | میں صرف منڈی کا ریٹ، اندازہ اور کہاں بیچنا ہے، یہ بتا سکتا ہوں۔ |  |
| E05 | render.py:430 (unknown, 'maloomat nahi' path) | ru | Ye maloomat mere paas nahi. {SCOPE} | Mujhe iska pata nahi. {SCOPE (as proposed above)} |  |
| E06 | render.py:430 (unknown) | ur | یہ معلومات میرے پاس نہیں۔ {SCOPE} | مجھے اس کا پتا نہیں۔ {SCOPE} |  |
| E07 | render.py:434 (RETRY_TEXT; dead-letter fallback handlers.py:714) | ru | Maaf kijiye, abhi jawab nahi ban saka. Dobara poochein. | Maaf karein, abhi jawab nahi de saka. Dobara poochein. |  |
| E08 | render.py:437-441 (retry) | ur | معاف کیجیے، ابھی جواب نہیں بن سکا۔ دوبارہ پوچھیں۔ | معاف کریں، ابھی جواب نہیں دے سکا۔ دوبارہ پوچھیں۔ |  |
| E09 | render.py:285-287 (not_yet) | ru | Ye sahulat abhi shuru nahi hui. Rate, andaza ya kahan bechna hai poochein. | Ye abhi nahi bana. Rate, andaza ya kahan bechna hai, poochein. |  |
| E10 | render.py:285-287 (not_yet) | ur | یہ سہولت ابھی شروع نہیں ہوئی۔ ریٹ، اندازہ یا کہاں بیچنا ہے پوچھیں۔ | یہ ابھی نہیں بنا۔ ریٹ، اندازہ یا کہاں بیچنا ہے، پوچھیں۔ |  |
| E11 | render.py:360 | ru | Kaunsi jagah? | keep |  |
| E12 | render.py:360 | ur | کون سی جگہ؟ | keep |  |
| E13 | render.py:363 | ru | Is jagah ki maloomat mere paas nahi. Qareebi mandi ka naam likhein ya location bhejein. | Is jagah ka mujhe pata nahi. Paas ki mandi ka naam likhein ya location bhejein. |  |
| E14 | render.py:363 | ur | اس جگہ کی معلومات میرے پاس نہیں۔ قریبی منڈی کا نام لکھیں یا لوکیشن بھیجیں۔ | اس جگہ کا مجھے پتا نہیں۔ پاس کی منڈی کا نام لکھیں یا لوکیشن بھیجیں۔ |  |
| E15 | render.py:369 | ru | Kaunsi fasal? | keep |  |
| E16 | render.py:369 | ur | کون سی فصل؟ | keep |  |
| E17 | render.py:375 | ru | Kis shehar ya mandi ka? Shehar ka naam likhein ya location bhejein. | keep |  |
| E18 | render.py:375 | ur | کس شہر یا منڈی کا؟ شہر کا نام لکھیں یا لوکیشن بھیجیں۔ | keep |  |
| E19 | render.py:383 | ru | Kitne din aage ka andaza chahiye? Kal, 3 din ya agle hafte? | keep |  |
| E20 | render.py:383 | ur | کتنے دن آگے کا اندازہ چاہیے؟ کل، 3 دن یا اگلے ہفتے؟ | keep |  |

## Voice

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| V01 | speech.py:52 | ru | Paigham bohat chhota tha, dobara bhejein. | Message bohat chhota tha, dobara bhejein. |  |
| V02 | speech.py:53 (SILENT_TEXT; golden 5c) | ru | Awaaz nahi aayi, dobara bhejein. | keep (in golden s5c: a change means regenerating golden + freeze hash) |  |
| V03 | speech.py:54 | ru | Awaaz samajh nahi aayi, likh kar bhej dein. | keep |  |
| V04 | speech.py:55 (TRUNCATED_NOTE) | ru | (Sirf pehle 2 minute sune gaye.) | keep |  |
| V05 | render.py:399 (voice_confirm) | ru | Aapne kaha: {crop}, {place}, {qty} mann. Sahi? | keep |  |
| V06 | render.py:399 (voice_confirm) | ur | آپ نے کہا: {crop}، {place}، {qty} من۔ صحیح؟ | آپ نے کہا: {crop}، {place}، {qty} من۔ ٹھیک ہے؟ |  |
| V07 | render.py:95 | ru | Buttons: Haan \| Badlein | keep |  |
| V08 | render.py:95 | ur | Buttons: ہاں \| بدلیں | keep |  |
| V09 | render.py:406 (voice_retell) | ru | Theek hai. Sahi maloomat bol kar ya likh kar bhejein. | Theek hai. Dobara bol kar ya likh kar bata dein. |  |
| V10 | render.py:406 (voice_retell) | ur | ٹھیک ہے۔ صحیح معلومات بول کر یا لکھ کر بھیجیں۔ | ٹھیک ہے۔ دوبارہ بول کر یا لکھ کر بتا دیں۔ |  |

## Golden replies (verbatim, 2026-12-05 demo snapshot)

| ID | Source (file:line or golden id) | Lang | Now (exact) | Proposed plain wording | T decides |
|---|---|---|---|---|---|
| G01 | golden s1 (demo/golden/s1.json reply.text) | ru | Pyaz · Lahore · Rs 3,307–3,819 fi mann (40 kg) · 5 Dec · Demo data (synthetic) | keep |  |
| G02 | golden s2 (demo/golden/s2.json reply.text) | ru | Pyaz · 50 mann · Okara se<br>1. Okara: Rs 3,562–3,760 fi mann · kharche ke baad ≈ Rs 1,70,866<br>2. Sahiwal: Rs 3,573–3,780 fi mann · kharche ke baad ≈ Rs 1,66,837<br>3. Faisalabad: Rs 3,590–3,832 fi mann · kharche ke baad ≈ Rs 1,55,918<br>Nazdeeki mandi (Okara) theek hai: door jaane ka faida yaqeeni nahi.<br>Kharche: transport Rs 0/mann (0 km), commission 6% · Demo data (synthetic) | Pyaz · 50 mann · Okara se<br>1. Okara: Rs 3,562–3,760 fi mann · kharcha nikaal kar ≈ Rs 1,70,866<br>2. Sahiwal: Rs 3,573–3,780 fi mann · kharcha nikaal kar ≈ Rs 1,66,837<br>3. Faisalabad: Rs 3,590–3,832 fi mann · kharcha nikaal kar ≈ Rs 1,55,918<br>Paas wali mandi (Okara) theek hai: door jaane ka faida pakka nahi.<br>Kharcha: gaadi ka kiraya Rs 0/mann (0 km), commission 6% · Demo data (synthetic) |  |
| G03 | golden s3a (demo/golden/s3a.json reply.text) | ru | Tamatar · 50 mann · Okara se<br>1. Okara: Rs 4,074–4,467 fi mann · kharche ke baad ≈ Rs 1,98,819<br>2. Sahiwal: Rs 4,086–4,501 fi mann · kharche ke baad ≈ Rs 1,93,531<br>3. Lahore: Rs 4,464–4,993 fi mann · kharche ke baad ≈ Rs 1,88,802<br>Nazdeeki mandi (Okara) theek hai: door jaane ka faida yaqeeni nahi.<br>Kharche: transport Rs 0/mann (0 km), commission 6% · Demo data (synthetic) | Tamatar · 50 mann · Okara se<br>1. Okara: Rs 4,074–4,467 fi mann · kharcha nikaal kar ≈ Rs 1,98,819<br>2. Sahiwal: Rs 4,086–4,501 fi mann · kharcha nikaal kar ≈ Rs 1,93,531<br>3. Lahore: Rs 4,464–4,993 fi mann · kharcha nikaal kar ≈ Rs 1,88,802<br>Paas wali mandi (Okara) theek hai: door jaane ka faida pakka nahi.<br>Kharcha: gaadi ka kiraya Rs 0/mann (0 km), commission 6% · Demo data (synthetic) |  |
| G04 | golden s3b (demo/golden/s3b.json reply.text) | ru | 2 number: Sahiwal<br>Tamatar · Sahiwal · agle 7 din ka andaza<br>Rs 4,046–4,687 fi mann (80% andaza) · beech ka andaza Rs 4,286<br>Ye andaza hai, waada nahi. · Demo data (synthetic) | 2 number: Sahiwal<br>Tamatar · Sahiwal · agle 7 din ka andaza<br>Rs 4,046–4,687 fi mann (80% andaza) · beech ka rate Rs 4,286<br>Ye andaza hai, waada nahi. · Demo data (synthetic) |  |
| G05 | golden s3c step 0 (demo/golden/s3c.json steps[0].reply.text) | ru | Ek bori kitne kg ki hai?<br>Demo data (synthetic) | keep |  |
| G06 | golden s3c step 1 (demo/golden/s3c.json steps[1].reply.text) | ru | 100 bori × 50 kg = 5,000 kg = 125 mann<br>Tamatar · 125 mann · Okara se<br>1. Okara: Rs 4,074–4,467 fi mann · kharche ke baad ≈ Rs 4,97,048<br>2. Lahore: Rs 4,464–4,993 fi mann · kharche ke baad ≈ Rs 5,03,204<br>3. Sahiwal: Rs 4,086–4,501 fi mann · kharche ke baad ≈ Rs 4,93,091<br>Nazdeeki mandi (Okara) theek hai: door jaane ka faida yaqeeni nahi.<br>Kharche: transport Rs 0/mann (0 km), commission 6% · Demo data (synthetic) | 100 bori × 50 kg = 5,000 kg = 125 mann<br>Tamatar · 125 mann · Okara se<br>1. Okara: Rs 4,074–4,467 fi mann · kharcha nikaal kar ≈ Rs 4,97,048<br>2. Lahore: Rs 4,464–4,993 fi mann · kharcha nikaal kar ≈ Rs 5,03,204<br>3. Sahiwal: Rs 4,086–4,501 fi mann · kharcha nikaal kar ≈ Rs 4,93,091<br>Paas wali mandi (Okara) theek hai: door jaane ka faida pakka nahi.<br>Kharcha: gaadi ka kiraya Rs 0/mann (0 km), commission 6% · Demo data (synthetic) |  |
| G07 | golden s4 confirm (demo/golden/s4.json confirm_text_plan) | ru | Tamatar · Lahore · Rs 5,500 fi mann se upar: alert lagayein? [Haan] [Nahi] | keep |  |
| G08 | golden s4 alert (demo/golden/s4.json alert.reply.text) | ru | Alert: Tamatar · Lahore · Rs 5,464–5,976 fi mann (40 kg) · 7 Dec · Demo data (synthetic)<br>Rate aap ki had Rs 5,500 fi mann se upar chala gaya. | Alert: Tamatar · Lahore · Rs 5,464–5,976 fi mann (40 kg) · 7 Dec · Demo data (synthetic)<br>Rate aap ke bataye hue Rs 5,500 fi mann se upar chala gaya. |  |
| G09 | golden s5a (demo/golden/s5a.json 5a.reply.text) | ru | Abhi sirf Punjab ki mandiyan aur pyaz, tamatar aur aloo.<br>Demo data (synthetic) | keep |  |
| G10 | golden s5b (demo/golden/s5b.json 5b.reply.text) | ru | Abhi sirf Punjab ki mandiyan aur pyaz, tamatar aur aloo.<br>Demo data (synthetic) | keep |  |
| G11 | golden s5c (demo/golden/s5c.json 5c.reply.text) | ru | Awaaz nahi aayi, dobara bhejein. | keep |  |
| G12 | golden s5d (demo/golden/s5d.json 5d.reply.text) | ru | Main sirf mandi ke rate, andaza aur kahan bechna hai, in ke baare mein bata sakta hoon.<br>Demo data (synthetic) | Main sirf mandi ka rate, andaza aur kahan bechna hai, ye bata sakta hoon.<br>Demo data (synthetic) |  |
| G13 | golden s5e (demo/golden/s5e.json 5e.reply.text) | ru | Is mandi ka andaza dene ke liye data kaafi nahi; taaza rate ye hai:<br>Pyaz · Jhang · Rs 3,521–4,161 fi mann (40 kg) · 4 Dec · Demo data (synthetic) | Is mandi ka andaza dene ke liye data poora nahi; aaj ka rate ye hai:<br>Pyaz · Jhang · Rs 3,521–4,161 fi mann (40 kg) · 4 Dec · Demo data (synthetic) |  |
