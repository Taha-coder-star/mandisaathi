"""Renderer + grounding validator (task 9.1, RFC C11; file 06 §2, file 09 R-05/R-06, file 10 scenarios). Choices: D-037.

Every fact (rate, range, rupees, mandi name, date) is put in the reply by a template here, from the tool payload.
The LLM may add ONE framing sentence; `compose` validates it (no digits, no number words in Roman / Urdu script /
English, no mandi or place name the payload did not return, no promise/advice words), asks for it once more with
the reasons, and otherwise sends the template alone. Languages: ru = Roman Urdu, ur = Urdu script, en = English.
Every reply carries "Demo data (synthetic)" (A1). Prices arrive in canonical PKR/100 kg and are shown per mann (40 kg).
Choosing the language and sending buttons/lists is the caller's (10.1).
"""
import functools
import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from mandi.alerts import compared_pkr100kg
from mandi.decide.f2 import RADIUS_KM
from mandi.gazetteer import norm, read
from mandi.normalise import number
from mandi.resolve import place_index

LANGS = ("ru", "ur", "en")
SYNTH = "Demo data (synthetic)"
SOURCE = {"SYN": SYNTH, "AMIS": "AMIS Punjab"}
MAX_BODY, MAX_TEXT, MAX_FRAMING = 1024, 4096, 200  # WhatsApp interactive body / text body (file 06 §1); one short sentence
MONTHS = {"ur": "جنوری فروری مارچ اپریل مئی جون جولائی اگست ستمبر اکتوبر نومبر دسمبر".split()}


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: list[dict] = field(default_factory=list)  # [{"id", "title"}], <= 3, title <= 20 (gateway.send_buttons)


# --- formatting ---------------------------------------------------------------------------------------------------------

def per_mann(pkr100kg) -> int:
    """Canonical PKR/100 kg -> whole rupees per mann (40 kg), half up. Golden answers (expected_answers.py) use this too."""
    return int((Decimal(str(pkr100kg)) * Decimal("0.4")).quantize(Decimal(1), ROUND_HALF_UP))


def rs(n: int) -> str:
    """Pakistani grouping: 147000 -> '1,47,000'; 2850 -> '2,850'."""
    s = str(abs(int(n)))
    if len(s) > 3:
        head, s = s[:-3], s[-3:]
        while head:
            head, s = head[:-2], head[-2:] + "," + s
    return ("-" if n < 0 else "") + s


def day(d: date, lang: str) -> str:
    return f"{d.day} {MONTHS['ur'][d.month - 1]}" if lang == "ur" else d.strftime("%d %b").lstrip("0")


@functools.cache
def _crops() -> dict[str, dict]:
    return read()["crops"]


def crop_name(crop_id: str, lang: str) -> str:
    c = _crops()[crop_id]
    return c["name_ur"] if lang == "ur" else c["name_en"] if lang == "en" else c["aliases"]["COMMON"][0].capitalize()


def place_name(place_id: str, lang: str) -> str:
    row = place_index()[1][place_id]
    return row[2] if lang == "ur" else row[1]


def _covered(lang: str) -> str:
    names = [crop_name(c, lang).lower() if lang != "ur" else crop_name(c, lang) for c, v in _crops().items() if v["covered"]]
    joiner = {"ru": " aur ", "en": " and ", "ur": " اور "}[lang]
    return ", ".join(names[:-1]) + joiner + names[-1]


def _reply(text: str, buttons: list[dict] | None = None) -> Reply:
    return Reply(text if SYNTH in text else f"{text}\n{SYNTH}", buttons or [])


# --- templates ----------------------------------------------------------------------------------------------------------

BUTTONS = {
    "price": {"ru": ["Agle din ka andaza", "Kahan bechoon?", "Alert lagayein"],
              "en": ["Next-day forecast", "Where to sell?", "Set an alert"],
              "ur": ["اگلے دن کا اندازہ", "کہاں بیچوں؟", "الرٹ لگائیں"]},
    "f1": {"ru": ["Kahan bechoon?", "Alert lagayein", "Doosri mandi"],
           "en": ["Where to sell?", "Set an alert", "Another mandi"],
           "ur": ["کہاں بیچوں؟", "الرٹ لگائیں", "دوسری منڈی"]},
    "f2": {"ru": ["1 ka hisaab", "Kiraya badlein", "Alert lagayein"],
           "en": ["Details of 1", "Change transport", "Set an alert"],
           "ur": ["1 کا حساب", "کرایہ بدلیں", "الرٹ لگائیں"]},
    "bori": {"ru": ["50 kg", "100 kg", "Doosra"], "en": ["50 kg", "100 kg", "Other"], "ur": ["50 کلو", "100 کلو", "دوسرا"]},
    "confirm": {"ru": ["Haan", "Badlein"], "en": ["Yes", "Change"], "ur": ["ہاں", "بدلیں"]},
    "alert": {"ru": ["Haan", "Nahi"], "en": ["Yes", "No"], "ur": ["ہاں", "نہیں"]},
}
BUTTON_IDS = {"price": ["F1", "F2", "ALERT"], "f1": ["F2", "ALERT", "OTHER_MANDI"], "f2": ["DETAIL_1", "TRANSPORT", "ALERT"],
              "bori": ["BAG_50", "BAG_100", "BAG_OTHER"], "confirm": ["VC_YES", "VC_NO"], "alert": ["AL_YES", "AL_NO"]}


def _buttons(kind: str, lang: str) -> list[dict]:
    return [{"id": i, "title": t} for i, t in zip(BUTTON_IDS[kind], BUTTONS[kind][lang], strict=True)]


def _range(lo, hi, lang: str, kg: bool = False) -> str:
    """'Rs 2,850–3,000 fi mann' (+ ' (40 kg)' on the price line, file 06 §2.1); one value when only one is known."""
    vals = [per_mann(v) for v in (lo, hi) if v is not None]
    r = "–".join(rs(v) for v in dict.fromkeys(vals))
    out = {"ru": f"Rs {r} fi mann", "en": f"Rs {r} per mann", "ur": f"{r} روپے فی من"}[lang]
    return out + {"ru": " (40 kg)", "en": " (40 kg)", "ur": " (40 کلو)"}[lang] if kg else out


def _price_block(p, lang: str) -> str:
    """p: mandi.price.Price. Scenario 1 line: crop · mandi · range · date · source; stale line per file 06 §2.1."""
    if p.min_pkr100kg is not None and p.max_pkr100kg is not None:
        lo, hi = p.min_pkr100kg, p.max_pkr100kg
    else:  # price_obs keeps at least one of the three
        lo, hi = next(v for v in (p.avg_pkr100kg, p.min_pkr100kg, p.max_pkr100kg) if v is not None), None
    text = (f"{crop_name(p.crop_id, lang)} · {place_name(p.mandi_id, lang)} · {_range(lo, hi, lang, kg=True)}"
            f" · {day(p.market_date, lang)} · {SOURCE.get(p.source, p.source)}")
    if p.stale:
        d = day(p.market_date, lang)
        text += {"ru": f"\nAaj ka rate nahi mila; aakhri rate {d} ka hai.", "en": f"\nNo fresh rate; the last rate is from {d}.",
                 "ur": f"\nآج کا ریٹ نہیں ملا؛ آخری ریٹ {d} کا ہے۔"}[lang]
    return text


def price(p, lang: str, crop_id: str | None = None, mandi_id: str | None = None) -> Reply:
    """PRICE_NOW. p = mandi.price.price_now(...); None -> the 'no rate' line (crop_id/mandi_id name it)."""
    if p is None:
        c, m = crop_name(crop_id, lang), place_name(mandi_id, lang)
        return _reply({"ru": f"{c} · {m}: is mandi ka rate abhi nahi mila.", "en": f"{c} · {m}: no rate for this mandi yet.",
                       "ur": f"{c} · {m}: اس منڈی کا ریٹ ابھی نہیں ملا۔"}[lang])
    return _reply(_price_block(p, lang), _buttons("price", lang))


REASONS = {  # shortcut: provisional codes until C9 (11.2) fixes the list; an unknown code is left out, never guessed
    "ARRIVALS_HIGH": {"ru": "mandi mein maal zyada aa raha hai", "en": "arrivals are high", "ur": "منڈی میں مال زیادہ آ رہا ہے"},
    "ARRIVALS_LOW": {"ru": "mandi mein maal kam aa raha hai", "en": "arrivals are low", "ur": "منڈی میں مال کم آ رہا ہے"},
    "SEASON_LOW": {"ru": "abhi fasal aane ka mausam hai", "en": "harvest season", "ur": "ابھی فصل آنے کا موسم ہے"},
    "RECENT_RISE": {"ru": "pichle dinon rate barha hai", "en": "prices rose recently", "ur": "پچھلے دنوں ریٹ بڑھا ہے"},
    "RECENT_FALL": {"ru": "pichle dinon rate gira hai", "en": "prices fell recently", "ur": "پچھلے دنوں ریٹ گرا ہے"},
}


def forecast(f: dict, lang: str) -> Reply:
    """F1. f: one forecast-table row + h: {crop_id, mandi_id, h, p10, p50, p90, reasons[]} (PKR/100 kg)."""
    c, m, h = crop_name(f["crop_id"], lang), place_name(f["mandi_id"], lang), f["h"]
    span = {"ru": "agle din ka andaza" if h == 1 else f"agle {h} din ka andaza",
            "en": "forecast for tomorrow" if h == 1 else f"forecast for the next {h} days",
            "ur": "اگلے دن کا اندازہ" if h == 1 else f"اگلے {h} دن کا اندازہ"}[lang]
    mid = per_mann(f["p50"])
    line = {"ru": f"{_range(f['p10'], f['p90'], lang)} (80% andaza) · beech ka andaza Rs {rs(mid)}",
            "en": f"{_range(f['p10'], f['p90'], lang)} (80% range) · middle estimate Rs {rs(mid)}",
            "ur": f"{_range(f['p10'], f['p90'], lang)} (80% اندازہ) · درمیانی اندازہ {rs(mid)} روپے"}[lang]
    why = [REASONS[r][lang] for r in f.get("reasons", []) if r in REASONS]
    text = f"{c} · {m} · {span}\n{line}"
    if why:
        text += "\n" + {"ru": "Wajah: ", "en": "Why: ", "ur": "وجہ: "}[lang] + " · ".join(why)
    text += "\n" + {"ru": "Ye andaza hai, waada nahi.", "en": "This is an estimate, not a promise.",
                     "ur": "یہ اندازہ ہے، وعدہ نہیں۔"}[lang]
    return _reply(f"{text} · {SYNTH}", _buttons("f1", lang))


def stale_run(r: Reply, run_day: date, lang: str) -> Reply:
    """16.3 (D-075, file 09 R-28): a forecast / F2 reply from a run older than the schedule (a failed or skipped batch day)
    says so, with the last day of data it uses. The reply itself is unchanged above this line."""
    d = day(run_day, lang)
    line = {"ru": f"Naya data nahi aaya; ye andaza {d} tak ke data se bana hai.",
            "en": f"No new data; this estimate uses data up to {d}.",
            "ur": f"نیا ڈیٹا نہیں آیا؛ یہ اندازہ {d} تک کے ڈیٹا پر ہے۔"}[lang]
    return Reply(f"{r.text}\n{line}", r.buttons)


def no_forecast(p, lang: str, crop_id: str, mandi_id: str) -> Reply:
    """Coverage gate closed (scenario 5e): 'data poora nahi' + the latest rate with its date (or the no-rate line)."""
    head = {"ru": "Is mandi ka andaza dene ke liye data poora nahi; aaj ka rate ye hai:",
            "en": "Not enough data to forecast this mandi; here is the latest rate:",
            "ur": "اس منڈی کا اندازہ دینے کے لیے ڈیٹا پورا نہیں؛ آج کا ریٹ یہ ہے:"}[lang]
    rest = price(p, lang, crop_id, mandi_id)
    return _reply(f"{head}\n{rest.text}", rest.buttons)


def where_to_sell(w: dict, lang: str) -> Reply:
    """F2 (RFC §6, file 06 §2.3). w: {crop_id, origin_id, quantity_mann, nearest_id, transport_per_mann, km, commission_pct,
    rows: [{mandi_id, p10, p90 (PKR/100 kg), net (rupees), gain_vs_nearest (rupees)}] best first, run_id}."""
    c, o = crop_name(w["crop_id"], lang), place_name(w["origin_id"], lang)
    q = rs(w["quantity_mann"])
    lines = [{"ru": f"{c} · {q} mann · {o} se", "en": f"{c} · {q} mann · from {o}", "ur": f"{c} · {q} من · {o} سے"}[lang]]
    for i, r in enumerate(w["rows"][:3], 1):
        after = {"ru": f"kharcha nikaal kar ≈ Rs {rs(r['net'])}", "en": f"after costs ≈ Rs {rs(r['net'])}",
                 "ur": f"خرچہ نکال کر ≈ {rs(r['net'])} روپے"}[lang]
        lines.append(f"{i}. {place_name(r['mandi_id'], lang)}: {_range(r['p10'], r['p90'], lang)} · {after}")
    best, near = w["rows"][0], place_name(w["nearest_id"], lang)
    if best["mandi_id"] == w["nearest_id"]:  # the P10 risk rule kept the nearest mandi on top
        lines.append({"ru": f"Paas wali mandi ({near}) theek hai: door jaane ka faida pakka nahi.",
                      "en": f"The nearest mandi ({near}) is fine: going further has no sure gain.",
                      "ur": f"پاس والی منڈی ({near}) ٹھیک ہے: دور جانے کا فائدہ پکا نہیں۔"}[lang])
    else:
        b, g = place_name(best["mandi_id"], lang), rs(best["gain_vs_nearest"])
        lines.append({"ru": f"{b} paas wali mandi se ≈ Rs {g} zyada deti hai, gaadi ka kiraya de kar bhi.",
                      "en": f"{b} pays ≈ Rs {g} more than the nearest mandi, even after transport.",
                      "ur": f"{b} پاس والی منڈی سے ≈ {g} روپے زیادہ دیتی ہے، گاڑی کا کرایہ دے کر بھی۔"}[lang])
    t, km, cm = rs(w["transport_per_mann"]), rs(w["km"]), w["commission_pct"]
    lines.append({"ru": f"Kharcha: gaadi ka kiraya Rs {t}/mann ({km} km), commission {cm}%",
                  "en": f"Costs: transport Rs {t}/mann ({km} km), commission {cm}%",
                  "ur": f"خرچہ: گاڑی کا کرایہ {t} روپے فی من ({km} کلومیٹر)، کمیشن {cm}%"}[lang])
    return _reply("\n".join(lines) + f" · {SYNTH}", _buttons("f2", lang))


def no_mandi(crop_id: str, origin_id: str, lang: str) -> Reply:
    """F2 found no candidate (no eligible mandi with a forecast and a road distance within the radius, or OSRM down)."""
    c, o, r = crop_name(crop_id, lang), place_name(origin_id, lang), RADIUS_KM
    return _reply({"ru": f"{c} · {o} se {r} km ke andar kisi mandi ka andaza abhi nahi hai.",
                   "en": f"{c} · no mandi forecast within {r} km of {o} yet.",
                   "ur": f"{c} · {o} سے {r} کلومیٹر کے اندر کسی منڈی کا اندازہ ابھی نہیں ہے۔"}[lang])


# --- follow-ups (task 14.2, D-064; file 06 §4–5, file 09 R-04 / R-19, file 10 scenario 3) -------------------------------

def _mann(kg) -> str:
    m = kg / 40
    return rs(int(m)) if m == int(m) else f"{m:.1f}"


def f2_detail(d: dict, lang: str) -> Reply:
    """'N number wali ki tafseel' / [1 ka hisaab]: one mandi's take-home breakdown at the middle estimate (f2.detail)."""
    c, o, m = crop_name(d["crop_id"], lang), place_name(d["origin_id"], lang), place_name(d["mandi_id"], lang)
    q, km, cm = rs(d["quantity_mann"]), rs(d["km"]), d["commission_pct"]
    mid = rs(per_mann(d["p50"]))
    r = {"ru": lambda v: f"Rs {rs(v)}", "en": lambda v: f"Rs {rs(v)}", "ur": lambda v: f"{rs(v)} روپے"}[lang]
    lines = [{"ru": f"{c} · {q} mann · {o} se {m} ({km} km)", "en": f"{c} · {q} mann · from {o} to {m} ({km} km)",
              "ur": f"{c} · {q} من · {o} سے {m} ({km} کلومیٹر)"}[lang],
             {"ru": f"Andaza: {_range(d['p10'], d['p90'], lang)} · beech ka Rs {mid}",
              "en": f"Estimate: {_range(d['p10'], d['p90'], lang)} · middle Rs {mid}",
              "ur": f"اندازہ: {_range(d['p10'], d['p90'], lang)} · بیچ کا {mid} روپے"}[lang],
             {"ru": "Maal ka kul daam ≈ ", "en": "Load value ≈ ", "ur": "مال کا کل دام ≈ "}[lang] + r(d["gross"])]
    names = {"commission": {"ru": f"commission {cm}%", "en": f"commission {cm}%", "ur": f"کمیشن {cm}%"},
             "transport": {"ru": "gaadi ka kiraya", "en": "transport", "ur": "گاڑی کا کرایہ"},
             "fees": {"ru": "mandi ki fees", "en": "market fees", "ur": "منڈی فیس"},
             "spoilage": {"ru": "raaste mein nuqsan", "en": "spoilage on the way", "ur": "راستے میں نقصان"}}
    lines += [f"− {names[k][lang]}: {r(d[k])}" for k in names if d[k]]
    lines.append({"ru": "Kharcha nikaal kar ≈ ", "en": "After costs ≈ ", "ur": "خرچہ نکال کر ≈ "}[lang] + r(d["net"]))
    return _reply("\n".join(lines) + f" · {SYNTH}")


def not_candidate(crop_id: str, origin_id: str, mandi_id: str, lang: str) -> Reply:
    """A detail or 'X ka bhi' for a mandi F2 does not rank (beyond the radius, or no forecast for it)."""
    c, o, m, r = crop_name(crop_id, lang), place_name(origin_id, lang), place_name(mandi_id, lang), RADIUS_KM
    return _reply({"ru": f"{c} · {m}: {o} se {r} km ke andar is mandi ka andaza nahi hai.",
                   "en": f"{c} · {m}: no forecast for this mandi within {r} km of {o}.",
                   "ur": f"{c} · {m}: {o} سے {r} کلومیٹر کے اندر اس منڈی کا اندازہ نہیں ہے۔"}[lang])


def ref_echo(n: int, mandi_id: str, reply: Reply, lang: str) -> Reply:
    """R-04: every reference answer first names the mandi the position resolved to ('2 number: Faisalabad')."""
    head = {"ru": f"{n} number: ", "en": f"Number {n}: ", "ur": f"نمبر {n}: "}[lang] + place_name(mandi_id, lang)
    return Reply(f"{head}\n{reply.text}", reply.buttons)


def bori_echo(count, bag_kg: int, kg, reply: Reply, lang: str) -> Reply:
    """Scenario 3c: the bag weight the farmer tapped, the total and the mann it makes, before the F2 re-run."""
    n, b, t, m = rs(int(count)), rs(bag_kg), rs(int(kg)), _mann(kg)
    head = {"ru": f"{n} bori × {b} kg = {t} kg = {m} mann", "en": f"{n} bags × {b} kg = {t} kg = {m} mann",
            "ur": f"{n} بوری × {b} کلو = {t} کلو = {m} من"}[lang]
    return Reply(f"{head}\n{reply.text}", reply.buttons)


def ref_ask(n: int, mandi_ids: list[str], lang: str) -> Reply:
    """R-04: two recent lists of the same crop have different mandis at position n: ask which, 2 buttons."""
    q = {"ru": f"Dono list mein {n} number par alag mandi hai. Kaunsi?",
         "en": f"The two lists have a different mandi at number {n}. Which one?",
         "ur": f"دونوں لسٹوں میں نمبر {n} پر الگ منڈی ہے۔ کون سی؟"}[lang]
    return _reply(q, [{"id": f"REF:{m}", "title": place_name(m, lang)} for m in mandi_ids[:2]])


def ref_lost(lang: str) -> Reply:
    """A position reference with no list shown in the last 24 h, or past its end."""
    return _reply({"ru": "Wo list ab nahi rahi. Mandi ka naam likhein.",
                   "en": "That list is no longer available. Type the mandi's name.",
                   "ur": "وہ لسٹ اب نہیں رہی۔ منڈی کا نام لکھیں۔"}[lang])


def not_yet(lang: str) -> Reply:
    """A button whose answer is not built in FYP-I ([Kiraya badlein])."""
    return _reply({"ru": "Ye abhi nahi bana. Rate, andaza ya kahan bechna hai, poochein.",
                   "en": "This is not available yet. Ask for a rate, a forecast or where to sell.",
                   "ur": "یہ ابھی نہیں بنا۔ ریٹ، اندازہ یا کہاں بیچنا ہے، پوچھیں۔"}[lang])


def alert_how(lang: str) -> Reply:
    """[Alert lagayein] tap (D-092): how to set an alert by typing; the example parses as ALERT in both scripts."""
    return _reply({"ru": "Alert ke liye aise likhein: 'Jab Lahore mein tamatar 5500 se upar jaye to mujhe batana'",
                   "en": "To set an alert, type for example: 'Jab Lahore mein tamatar 5500 se upar jaye to mujhe batana'",
                   "ur": "الرٹ کے لیے ایسے لکھیں: 'جب لاہور میں ٹماٹر 5500 سے اوپر جائے تو مجھے بتانا'"}[lang])


def unsupported_type(lang: str) -> Reply:
    """An image, sticker, location, document, video ... message (D-092): only text and voice notes are read."""
    return _reply({"ru": "Main sirf likha hua message ya voice note samajhta hoon. Fasal aur mandi ka naam likh kar rate poochein.",
                   "en": "I can only read text messages or voice notes. Type the crop and mandi name to ask for a rate.",
                   "ur": "میں صرف لکھا ہوا پیغام یا وائس نوٹ سمجھتا ہوں۔ فصل اور منڈی کا نام لکھ کر ریٹ پوچھیں۔"}[lang])


# --- threshold alerts (task 15.2, D-068; file 10 scenario 4, file 06 §3) ------------------------------------------------

_SIDE = {"ABOVE": {"ru": "se upar", "en": "above", "ur": "سے اوپر"}, "BELOW": {"ru": "se neeche", "en": "below", "ur": "سے نیچے"}}


def _limit(threshold_per_mann: int, direction: str, lang: str) -> str:
    """'Rs 2,500 fi mann se upar' / 'above Rs 2,500 per mann' / '2,500 روپے فی من سے اوپر'."""
    t, side = rs(threshold_per_mann), _SIDE[direction][lang]
    return {"ru": f"Rs {t} fi mann {side}", "en": f"{side} Rs {t} per mann", "ur": f"{t} روپے فی من {side}"}[lang]


def alert_confirm(crop_id: str, mandi_id: str, direction: str, threshold_per_mann: int, lang: str) -> Reply:
    """Opt-in question (file 10 scenario 4): 'Tamatar · Lahore · Rs 2,500 fi mann se upar: alert lagayein?' [Haan] [Nahi].
    The farmer's own number, not a rate; the demo-data line is added like on every reply."""
    head = f"{crop_name(crop_id, lang)} · {place_name(mandi_id, lang)} · {_limit(threshold_per_mann, direction, lang)}"
    q = {"ru": f"{head}: alert lagayein?", "en": f"{head}: set an alert?", "ur": f"{head}: الرٹ لگائیں؟"}[lang]
    return _reply(q, _buttons("alert", lang))


def alert_set(crop_id: str, mandi_id: str, direction: str, threshold_per_mann: int, lang: str) -> Reply:
    """[Haan]: the subscription is stored. STOP is the only way off in FYP-I (it also deletes the farmer's data)."""
    head = f"{crop_name(crop_id, lang)} · {place_name(mandi_id, lang)} · {_limit(threshold_per_mann, direction, lang)}"
    return _reply({"ru": f"Alert lag gaya: {head}. Rate itna ho jaaye to aap ko message aaye ga. Band karne ke liye STOP likhein.",
                  "en": f"Alert set: {head}. You will get a message when the rate crosses it. Send STOP to stop.",
                  "ur": f"الرٹ لگ گیا: {head}۔ ریٹ اتنا ہو جائے تو آپ کو میسج آئے گا۔ بند کرنے کے لیے STOP لکھیں۔"}[lang])


def alert_declined(lang: str) -> Reply:
    return _reply({"ru": "Theek hai, alert nahi lagaya.", "en": "All right, no alert was set.",
                  "ur": "ٹھیک ہے، الرٹ نہیں لگایا۔"}[lang])


def alert_text(p, direction: str, threshold_per_mann: int, lang: str) -> Reply:
    """The alert inside the 24 h window: the scenario 1 rate line of the row that crossed (its own numbers, date and
    source) under one line naming the farmer's limit. p: mandi.price.Price."""
    head = {"ru": "Alert", "en": "Alert", "ur": "الرٹ"}[lang]
    limit = {"ru": f"Rate aap ke bataye hue {_limit(threshold_per_mann, direction, lang)} chala gaya.",
             "en": f"The rate has gone {_limit(threshold_per_mann, direction, lang)}, your limit.",
             "ur": f"ریٹ آپ کے بتائے ہوئے {_limit(threshold_per_mann, direction, lang)} چلا گیا۔"}[lang]
    return _reply(f"{head}: {_price_block(p, lang)}\n{limit}")


TEMPLATE_LANG = {"ru": "ur", "ur": "ur", "en": "en"}  # the approved 'ur' price_alert body is Roman Urdu (scripts/submit_templates.py)


def alert_template(p, threshold_per_mann: int, lang: str) -> tuple[str, list[str]]:
    """Outside the window: (template language, the 6 body values of the approved price_alert template, {{1}}..{{6}} in
    number order: crop, mandi, rate, limit, date, source). Its body says 'per 100 kg', so the rate and the limit are given
    per 100 kg: the value the alert compared (mandi.alerts.compared_pkr100kg: average, else mean of min / max, else the
    one known value) and the farmer's limit × 2.5, whole rupees, half up."""
    whole = int(compared_pkr100kg(p).quantize(Decimal(1), ROUND_HALF_UP))
    limit = int((Decimal(threshold_per_mann) / Decimal("0.4")).quantize(Decimal(1), ROUND_HALF_UP))
    t = TEMPLATE_LANG[lang]
    crop = crop_name(p.crop_id, "en" if t == "en" else "ru")
    return t, [crop, place_name(p.mandi_id, "en"), rs(whole), rs(limit), p.market_date.strftime("%d %b %Y").lstrip("0"),
               SOURCE.get(p.source, p.source)]


def template_log(lang: str, values: list[str]) -> str:
    """What message_log keeps for a template send: the template, its language and the values sent (not the text body)."""
    return f"[price_alert template, {lang}] " + " | ".join(values)


def clarify(slot: str, lang: str, candidates: list[str] | None = None, unknown_place: bool = False) -> Reply:
    """One question for the first missing slot (parser clarify_slot): crop, place (candidates = AMBIGUOUS place ids;
    unknown_place = a place was named but not found, status UNKNOWN), quantity, quantity_unit ('bori' without weight),
    horizon."""
    if slot == "place" and candidates:
        q = {"ru": "Kaunsi jagah?", "en": "Which place?", "ur": "کون سی جگہ؟"}[lang]
        return _reply(q, [{"id": f"PLACE:{p}", "title": place_name(p, lang)} for p in candidates[:3]])
    if slot == "place" and unknown_place:  # file 03 §4.3: nothing found -> say so, ask for a mandi name (D-092)
        q = {"ru": "Is jagah ka mujhe pata nahi. Paas ki mandi ka naam likhein.",
             "en": "I don't know this place. Type the name of a nearby mandi.",
             "ur": "اس جگہ کا مجھے پتا نہیں۔ پاس کی منڈی کا نام لکھیں۔"}[lang]
        return _reply(q)
    if slot == "crop":
        crops = [c for c, v in _crops().items() if v["covered"]]
        q = {"ru": "Kaunsi fasal?", "en": "Which crop?", "ur": "کون سی فصل؟"}[lang]
        return _reply(q, [{"id": f"CROP:{c}", "title": crop_name(c, lang)} for c in crops[:3]])
    if slot == "quantity_unit":
        q = {"ru": "Ek bori kitne kg ki hai?", "en": "How many kg is one bag?", "ur": "ایک بوری کتنے کلو کی ہے؟"}[lang]
        return _reply(q, _buttons("bori", lang))
    text = {
        "place": {"ru": "Kis shehar ya mandi ka? Shehar ka naam likhein.",
                  "en": "Which city or mandi? Type the city name.",
                  "ur": "کس شہر یا منڈی کا؟ شہر کا نام لکھیں۔"},
        "quantity": {"ru": "Kitna maal hai? Jaise 50 mann.", "en": "How much do you have? For example 50 mann.",
                     "ur": "کتنا مال ہے؟ جیسے 50 من۔"},
        "bag_kg": {"ru": "Ek bori kitne kg ki hai? Number likhein, jaise 60 kg.",  # [Doosra] on the bori question (14.2)
                   "en": "How many kg is one bag? Type a number, for example 60 kg.",
                   "ur": "ایک بوری کتنے کلو کی ہے؟ نمبر لکھیں، جیسے 60 کلو۔"},
        "horizon": {"ru": "Kitne din aage ka andaza chahiye? Kal, 3 din ya agle hafte?",
                    "en": "How many days ahead? Tomorrow, 3 days or next week?",
                    "ur": "کتنے دن آگے کا اندازہ چاہیے؟ کل، 3 دن یا اگلے ہفتے؟"},
    }[slot]
    return _reply(text[lang])


def voice_confirm(crop_ids: list[str], place_id: str | None, mann: float | None, lang: str) -> Reply:
    """Echo-confirm before a tool answer on an unsure voice turn (file 05 §6.4, 13.2, D-061): 'Aapne kaha: pyaz, Okara,
    50 mann. Sahi?' [Haan] [Badlein]. Only the slots given are named; the quantity is the parser's, shown in mann."""
    said = [crop_name(c, lang) if lang == "ur" else crop_name(c, lang).lower() for c in crop_ids]
    if place_id:
        said.append(place_name(place_id, lang))
    if mann is not None:
        q = rs(int(mann)) if mann == int(mann) else f"{mann:g}"
        said.append(f"{q} من" if lang == "ur" else f"{q} mann")
    text = {"ru": f"Aapne kaha: {', '.join(said)}. Sahi?", "en": f"You said: {', '.join(said)}. Correct?",
            "ur": f"آپ نے کہا: {'، '.join(said)}۔ ٹھیک ہے؟"}[lang]
    return _reply(text, _buttons("confirm", lang))


def voice_retell(lang: str) -> Reply:
    """[Badlein] on the echo-confirm: the heard slots are cleared, the farmer says or types them again."""
    return _reply({"ru": "Theek hai. Dobara bol kar ya likh kar bata dein.",
                   "en": "All right. Send the correct details again, by voice or text.",
                   "ur": "ٹھیک ہے۔ دوبارہ بول کر یا لکھ کر بتا دیں۔"}[lang])


def out_of_coverage(lang: str) -> Reply:
    """Crop or place outside coverage (scenarios 5a, 5b): no number."""
    cov = _covered(lang)
    return _reply({"ru": f"Abhi sirf Punjab ki mandiyan aur {cov}.", "en": f"For now only Punjab mandis and {cov}.",
                   "ur": f"ابھی صرف پنجاب کی منڈیاں اور {cov}۔"}[lang])


SCOPE = {"ru": "Main sirf mandi ka rate, andaza aur kahan bechna hai, ye bata sakta hoon.",
         "en": "I can only help with mandi rates, forecasts and where to sell.",
         "ur": "میں صرف منڈی کا ریٹ، اندازہ اور کہاں بیچنا ہے، یہ بتا سکتا ہوں۔"}


def out_of_scope(lang: str) -> Reply:
    """Advice, chat or anything outside the closed intent set (scenario 5d; R-05)."""
    return _reply(SCOPE[lang])


def unknown(lang: str) -> Reply:
    """The fixed 'maloomat nahi' path: a question no tool can answer."""
    head = {"ru": "Mujhe iska pata nahi.", "en": "I don't have this information.", "ur": "مجھے اس کا پتا نہیں۔"}[lang]
    return _reply(f"{head} {SCOPE[lang]}")


RETRY_TEXT = "Maaf karein, abhi jawab nahi de saka. Dobara poochein."  # also the dead-letter fallback (17.1, D-076)


def retry(lang: str) -> Reply:
    """LLM turn failed and the rule parse had no answer either: the fixed 'dobara poochein' (RFC §13, 11.2)."""
    return _reply({"ru": RETRY_TEXT,
                   "en": "Sorry, I could not answer just now. Please ask again.",
                   "ur": "معاف کریں، ابھی جواب نہیں دے سکا۔ دوبارہ پوچھیں۔"}[lang])


def help_text(lang: str, crop: bool = False) -> Reply:
    """HELP: what the bot does, one example question and how to stop (10.1, D-047). No number. crop: the farmer is in
    the crop agent's mode (D-091), which adds one line."""
    ex = {"ru": 'Jaise likhein: "Lahore mein pyaz ka rate". Band karne ke liye STOP likhein.',
          "en": 'For example: "onion rate in Lahore". To stop, send STOP.',
          "ur": 'جیسے لکھیں: "لاہور میں پیاز کا ریٹ"۔ بند کرنے کے لیے STOP لکھیں۔'}[lang]
    return _reply(f"{SCOPE[lang]} {ex}" + (f"\n{CROP_HELP[lang]}" if crop else ""))


# --- onion Q&A agent (D-091; CROP_QA=1 and crop mode only): Roman Urdu like the passages, whatever the farmer's language ---

def crop_mode_on() -> Reply:
    """The switch to the crop agent ("salahkar", D-091)."""
    return _reply("Piyaz Salahkar shuru. Piyaz ki kheti, keeron aur bimariyon ke baare mein poochein. Mandi ka rate poochna"
                  " ho to 'mandi' likhein.")


def market_mode_on() -> Reply:
    """The switch back to the market agent ("mandi" in crop mode, D-091)."""
    return _reply("Mandi agent shuru: rate, andaza aur kahan bechna hai. Fasal ka sawal poochna ho to 'salahkar' likhein.")


CROP_HELP = {"ru": "Piyaz ki kheti, keeron aur bimariyon ka bhi pooch sakte hain (demo).",
             "en": "You can also ask about onion farming (demo).",
             "ur": "پیاز کی کھیتی، کیڑوں اور بیماریوں کا بھی پوچھ سکتے ہیں (ڈیمو)۔"}
ZARIYA = "\nZariya: "
CROP_DISCLOSURE = "Demo: aam salah, zaraat guides se. Apne zaraat daftar se bhi pooch lein."


def crop_info(text: str, source: str) -> Reply:
    """CQ-1/CQ-3: one checked passage word for word, its source and the disclosure."""
    return _reply(f"{text}{ZARIYA}{source}\n{CROP_DISCLOSURE}")


def crop_unknown() -> Reply:
    """CQ-4 in crop mode (D-094): no checked answer; the reply does not claim the bot is mandi-only."""
    return _reply("Is ka koi jaancha hua jawab mere paas nahi. Apne zaraat daftar se poochein. Mandi ka rate poochna ho to"
                  " 'mandi' likhein.")


def crop_unsupported() -> Reply:
    """An image, location ... in crop mode (D-094)."""
    return _reply("Main sirf likha hua message ya voice note samajhta hoon. Piyaz ke baare mein likh kar poochein, ya"
                  " mandi ka rate poochna ho to 'mandi' likhein.")


def crop_dose() -> Reply:
    """CQ-5: no amount, brand or chemical, ever."""
    return _reply("Dawai ya khaad kitni daalni hai, ya kaunsa brand, ye main nahi batata. Is ke liye apne paas ke zaraat daftar"
                  " se poochein.")


def crop_other() -> Reply:
    """CQ-6: another crop's farming question (its price question keeps the coverage reply)."""
    return _reply("Abhi main sirf piyaz ke baare mein bata sakta hoon.")


def crop_ask() -> Reply:
    """CQ-7: a symptom with no crop named; the next "haan" / "nahi" answers it."""
    return _reply("Kya ye piyaz ki fasal hai? (haan / nahi)")


def validate_cropqa(conn, reply_text: str) -> list[str]:
    """Reasons to withhold a crop reply (empty = send): validate's digit, number-word and promise checks on every line (a
    passage is several sentences and may name a region, so not its sentence or place rules), and the passage must be a
    loaded one word for word (its sha256 is a crop_kb_chunk row)."""
    reasons = {r for line in reply_text.splitlines() for r in validate(line)
               if not r.startswith(("UNKNOWN_PLACE", "NOT_ONE_SENTENCE"))}
    passage = reply_text.split(ZARIYA)[0]
    if not conn.execute("SELECT 1 FROM crop_kb_chunk WHERE sha256 = %s",
                        (hashlib.sha256(passage.encode()).hexdigest(),)).fetchone():
        reasons.add("NOT_A_PASSAGE")
    return sorted(reasons)


def join(replies: list[Reply]) -> Reply:
    """Several answers in one message (two crops in one question, T-AMB-06 shape): blocks in order, one demo-data line,
    the first reply's buttons."""
    blocks = [r.text.removesuffix(f"\n{SYNTH}") for r in replies]
    return _reply("\n".join(blocks), replies[0].buttons)


# --- reply language (10.1, D-047) -------------------------------------------------------------------------------------
# One fixed rule, not tuned on the benchmark: Urdu script -> ur; any Roman Urdu function word or Roman crop alias of the
# gazetteer (pyaz, aloo, kanak ...) -> ru; an English word and no Roman Urdu -> en; otherwise ru (most farmers write
# Roman Urdu, file 10 scenario 1).
_ARABIC = re.compile(r"[؀-ۿ]")
_RU_WORDS = frozenset("""mein main ka ki ke kya hai hain hy se ko aur kahan kidhar kitna kitne kab batao bata bataen
    bataein dikhao chahiye karo kro karna kar wala wali wale nahi nahin haan ji bhai mera meri mere paas agle aaj kal
    dasso dass kithay""".split())
_EN_WORDS = frozenset("""the in for what is are of to my me i where should sell price rate rates today tomorrow
    next week when tell show how much please help hello hi""".split())


@functools.cache
def _ru_crop_words() -> frozenset[str]:
    return frozenset(a for c in _crops().values() for group in c["aliases"].values() for a in group if a.isascii())


def pick_lang(text: str) -> str:
    if _ARABIC.search(text):
        return "ur"
    words = set(re.findall(r"[a-z]+", text.casefold()))
    if words & (_RU_WORDS | _ru_crop_words()):
        return "ru"
    return "en" if words & _EN_WORDS else "ru"


# First contact, before the farmer's language is known, so all three languages (file 07 §3). Kept word for word with the
# live Roman Urdu / English text; the Urdu-script paragraph says the same.
CONSENT_TEXT = (
    "MandiSaathi: FAST-NUCES ka student project. Yeh AI assistant hai; rates sirf andaza hain. "
    "Hum aap ka number (encrypted) aur messages 90 din tak rakhte hain. Band karne ke liye \"STOP\" likhein. "
    "Demo data (synthetic).\n"
    "منڈی ساتھی: FAST-NUCES کا اسٹوڈنٹ پراجیکٹ۔ یہ اے آئی اسسٹنٹ ہے؛ ریٹ صرف اندازہ ہیں۔ "
    "ہم آپ کا نمبر (خفیہ) اور میسج 90 دن تک رکھتے ہیں۔ بند کرنے کے لیے \"STOP\" لکھیں۔\n"
    "MandiSaathi is an AI assistant from a FAST-NUCES student project. Prices are estimates. "
    "We keep your number (encrypted) and messages for 90 days. Send STOP to opt out. Demo data (synthetic)."
)
STOP_TEXT = (
    "Aap ka data hata diya gaya hai; ab koi message nahi aaye ga. Dobara shuru karne ke liye koi bhi message bhejein.\n"
    "Your data has been deleted and you will get no more messages. Send any message to start again."
)


# --- grounding validator (LLM framing text only; never the template facts) ----------------------------------------------

_NUM_WORDS = {*"one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty sixty seventy "
              "eighty ninety hundred thousand lakh lac million crore dozen half".split(),
              *(norm(w) for w in "ایک دو تین چار پانچ چھ سات آٹھ نو دس بیس پچاس سو ہزار لاکھ کروڑ".split()),
              *(norm(w) for w in "آدھا ڈیڑھ ڈھائی سوا ساڑھے پونے".split())}
_PROMISE = [norm(p).split() for p in (
    "zaroor", "zarur", "pakka", "pakki", "pakke", "guarantee", "guaranteed", "garanti", "munafa hoga", "yaqeenan",
    "definitely", "promise", "certainly", "sure profit",
    "ضرور", "پکا", "پکی", "گارنٹی", "منافع ہوگا", "یقیناً")]


def validate(text: str, allowed: set[str] = frozenset()) -> list[str]:
    """Reasons to reject one LLM framing sentence (empty list = OK). allowed = place/mandi ids the tool payload returned."""
    reasons = set()
    if re.search(r"\d", text):  # str regex: \d also matches Urdu (۰-۹) and Arabic-Indic digits
        reasons.add("DIGIT")
    toks = norm(text).split()
    # R-06: the parser's own number-word normaliser, so "teen hazaar" / "do sau" fail here exactly as they parse
    for t in toks:
        if not re.search(r"\d", t) and (t in _NUM_WORDS or number(t) is not None):  # digits: DIGIT above
            reasons.add(f"NUMBER_WORD:{t}")
    aliases = place_index()[0]
    for n in range(1, 5):
        for i in range(len(toks) - n + 1):
            span = toks[i:i + n]
            if span in _PROMISE:
                reasons.add(f"PROMISE:{' '.join(span)}")
            ids = aliases.get(" ".join(span))
            if ids and not ids & allowed:
                reasons.add(f"UNKNOWN_PLACE:{' '.join(span)}")
    if "\n" in text.strip() or len(text) > MAX_FRAMING:
        reasons.add("NOT_ONE_SENTENCE")
    return sorted(reasons)


Framing = Callable[[list[str] | None], str | None]


def compose(facts: Reply, framing: Framing | None, allowed: set[str] = frozenset()) -> tuple[Reply, dict]:
    """Framing sentence + facts. framing(reasons) returns one sentence (reasons = None first, then the rejection reasons);
    one regeneration at most, then the template alone. Never raises. Returns (reply, validator_result as JSON)."""
    attempts, reasons = [], None
    for _ in range(2):
        if framing is None:
            break
        try:
            s = framing(reasons)
        except Exception as e:  # an LLM error or timeout must not lose the reply
            attempts.append({"error": type(e).__name__})
            break
        if not s or not s.strip():
            break
        s = s.strip()
        reasons = validate(s, allowed)
        if not reasons and len(s) + 1 + len(facts.text) > (MAX_BODY if facts.buttons else MAX_TEXT):
            reasons = ["TOO_LONG_WITH_FACTS"]
        attempts.append({"text": s[:MAX_FRAMING], "reasons": reasons})
        if not reasons:
            return Reply(f"{s}\n{facts.text}", facts.buttons), {"used": "llm", "attempts": attempts}
    return facts, {"used": "template_only", "attempts": attempts}
