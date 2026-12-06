"""Rule-based parser (task 7.1; file 05 §3, RFC C6 + §3 steps 4-6 + §9 "Deterministic"; DECISIONS.md D-031).

Pure library: no DB, no LLM, no new dependency. `parse(text)` returns exactly the benchmark gold shape
(SPEC §2.1/§2.5), so scoring is a field-by-field comparison. It reuses the 6.1 resolvers (`mandi.resolve`) and the
5.4 normalisers (`mandi.normalise`); the parser's own job is finding crop/place/quantity spans in a whole message
and choosing intent / outcome / tool. Wiring into handle_turn, the LLM fallback and reply text are later tasks.

Algorithm (file 05 §3.3): STOP -> span finding (exact alias longest-first, fuzzy only on long leftover tokens)
-> quantity -> horizon -> intent (first match wins) -> outcome/clarify (SPEC §2.5) -> tool (ANSWER only).
Where the handoff's suggested keywords disagree with SPEC/gold, SPEC and the gold win (recorded in D-031).
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml

from mandi.gazetteer import norm
from mandi.normalise import horizon as _horizon
from mandi.normalise import number as _number
from mandi.normalise import quantity as _quantity
from mandi.normalise import unit as _unit
from mandi.resolve import resolve_crop, resolve_place

# whole message only; benchmark T-EN-05, T-RU-12. One source of truth: app.handlers imports this set (handoff §3.2).
STOP_WORDS = {"stop", "band karo", "بند کرو"}

PLACE_INTENTS = ("PRICE_NOW", "FORECAST", "WHERE_TO_SELL", "ALERT")  # intents that require a resolved place


def _kw(*words: str) -> list[str]:
    """Normalise keyword/phrase triggers so roman and Urdu-script forms fold the same way a span does (D-031 §1)."""
    return [norm(w) for w in words]


_STOP_NORM = {norm(w) for w in STOP_WORDS}
_PRICE = _kw("rate", "bhaao", "bhao", "price", "qeemat", "ریٹ", "بھاؤ",
              # how farmers ask a rate without a rate word (17.2 live probe after a forecast, D-082); phrases, not "kitne"
              # or "bik" alone ("kitne din" / "kitne mann" answer the bot's own questions), not "kya haal" (a greeting)
              "bhaav", "bhav", "daam", "kitne ka", "kitne ki", "kitne ke", "kitne mein", "chal raha", "chal rahi",
              "chal rahe", "kya scene", "ka haal", "ka kya haal", "mandi kaisi", "bik raha", "bik rahe",
              "bik rahi", "bika", "going for")
# "andaza" (estimate) names a forecast even without a time phrase (D-070): the parser then asks the horizon (_clarify)
# instead of reading the message as another intent, so a time phrase it does not know never yields a different answer
# Whole words only: "andazan" / "andaz se" mean "roughly" ("andazan tamatar ka rate" is a price question).
_FORECAST_KW = _kw("forecast")
_ANDAZA = {norm(w) for w in ("andaza", "andaaza", "andazah", "andaze", "اندازہ", "اندازا", "اندازے")}
_OUTLOOK_KW = _kw("outlook")
_HELP = _kw("help", "madad", "kaise use", "kaise istemal")
# WHERE_TO_SELL: a sell-verb stem, or a "where to sell" phrase. Adds "kahan milega" (T-MX-03/V24) which the handoff
# keyword list misses (D-031 §2); the بیچ stem covers the Urdu-script T-UR-03. بھیج is the Urdu-script "bhej": Scribe
# writes the spoken "bechoon" as بھیجوں on some runs (D-088, rehearsal #3 s2).
_SELL_STEMS = ("bech", "sell", "bhej", norm("بیچ"), norm("بھیج"))
_WHERE_PHRASES = _kw("best mandi", "kis mandi", "kaun si mandi", "kaunsi mandi", "kahan le jaun", "kahan milega", "kithay",
                    "kidhar milega", "kidhar le jaun", "kidhar le ke jaun", "kahan le ke jaun")
# CROP_INFO (onion Q&A agent, D-091; crop mode only: parse(crop=True)): a farming-topic word and no mandi word. A curated list, not the
# corpus keywords: those hold everyday words (waqt, pani, bed, seed) that would take out-of-scope messages. Matching: _has.
_TOPIC = _kw(
    "paneeri", "paneri", "pneeri", "nursery", "kasht", "bijai", "bijaai", "beej", "sowing",  # nursery, sowing
    "muntaqil", "muntaqli", "transplant",  # transplanting
    "aabpashi", "abpashi", "irrigat",  # irrigation
    "jari booti", "booti", "bootiyan", "weeds", "weed", "weeding", "gori",  # weeds
    "khaad", "khad", "fertilizer", "urea", "dap",  # nutrition
    "keera", "keeray", "keeron", "keede", "keeda", "kida", "kide", "thrips", "thrip", "sundi", "maggot", "pest", "pests",
    "bimari", "beemari", "bemari", "disease", "dhabbe", "dhabay", "dhabe", "dhabba", "jhulsao", "phaphoond", "mildew",
    "blotch", "blight",  # pests, diseases
    "gandal", "bolting", "phool", "ganthi", "gathi", "gaanth", "doubling", "phat gayi", "phat gaye", "phat rahi",
    "phat rahe",  # bolting, doubling
    "kataai", "katai", "harvest", "sukhana", "sukhane", "curing", "zakheera", "zakhira", "storage", "godam",
    "spray", "dawai", "dawa", "pesticide", "zehar",
    # symptoms ("gal" / "sar" alone also mean "talk" / "head": only as a verb)
    "patte", "patton", "pattay", "pattey", "patay", "pattiyan", "peele", "peelay", "peela", "peeli", "murjha", "sookh",
    "sookha", "sookhe", "galna", "galne", "gal rahi", "gal raha", "gal rahe", "gal gayi", "gal gaye", "sarna", "sarne", "sar rahi",
    "sar raha", "sar rahe", "sar gayi", "sar gaye",
    "پنیری", "کاشت", "بیج", "بیجائی", "منتقل", "آبپاشی", "جڑی بوٹی", "بوٹیاں", "کھاد", "یوریا", "کیڑا", "کیڑے", "کیڑوں",
    "سنڈی", "بیماری", "دھبے", "دھبہ", "جھلساؤ", "پھپھوند", "گنڈل", "پھول", "گٹھی", "کٹائی", "سکھانا", "ذخیرہ", "گودام",
    "سپرے", "دوائی", "دوا", "زہر", "پتے", "پتوں", "پیلے", "مرجھا", "سوکھ")
# R1-CURATED (D-093), vetted additions from the dev set's routing misses (still curated, not the glossary: that holds
# everyday words like sun, bed, tayyar, intezar, barish): treatment asks, watering phrases, English and Urdu-script words
_TOPIC_R1 = _kw("ilaaj", "ilaj", "elaj", "treatment", "control", "علاج",
                "pani dena", "pani dein", "pani do", "pani lagana", "pani lagayen", "pani kab", "water", "watering",
                "godi", "gudai", "godai", "ghaas", "ghas", "jarh", "jarein", "جڑ", "جڑیں",
                "khodna", "khodni", "khodein", "کھودنا", "کھودنی", "کھودیں", "leaves", "streaks", "rot", "rotting",
                "qisam", "qism", "variety", "varieties", "قسم",  # seed choice has a passage now (onion_pk.yaml)
                # v2: everyday farming words the first list missed (plurals, Urdu script, nutrients, sprouting)
                "bootiyon", "جڑی بوٹیوں", "گوڈی", "گوڈائی", "nitrogen", "phosphorus", "phosphate", "potash", "khuraak", "khurak",
                "خوراک", "sinchai", "سینچائی", "kyari", "کیاری", "dandi", "ڈنڈی", "koonpal", "konpal", "kopal", "کونپل",
                "کونپلیں", "jhulas", "جھلس", "گھاس", "سڑ رہی", "سڑ رہا", "سڑ گئی", "سڑ گیا", "سڑنے", "سڑاند", "گل رہی", "گل رہا",
                "گل گئی", "گل گئے", "fungicide", "insecticide", "herbicide", "weedicide")
# (_NOT_COVERED words, photo diagnosis, also route here: the crop agent answers them "maloomat nahi")
# The onion's own name (glossary crop_aliases, any script) with no market word is the crop agent's too, so an off-topic
# onion question ("pyaz khane ke faide") gets its "maloomat nahi", not the market scope reply (D-093). Not with a time
# phrase: "Sahiwal mein pyaz aaj?" (D-082), "agle hafte piyaz ka kya hoga", "December mein piyaz" stay market questions.
_GLOSSARY = yaml.safe_load((Path(__file__).resolve().parents[1] / "data" / "crop_kb" / "glossary.yaml").read_text(encoding="utf-8"))
_ONION_NAMES = _kw(*_GLOSSARY["crop_aliases"]["ONION"])
# v2: a multi-word term of a topic concept ("khet mein lagana", "double bulbs", "khuraak ki kami") is a farming phrase too. Single
# words stay curated (_TOPIC, _TOPIC_R1): the glossary's everyday single words (sun, bed, os, tayyar) must not take chat.
_GLOSSARY_PHRASES = sorted({norm(t) for c in _GLOSSARY["concepts"] if c["topic"] for t in (*c["en"], *c["ru"], *c["ur"])
                            if len(norm(t).split()) > 1})
# another crop named (Punjab's field crops, vegetables and fruit, any script) is crop_other's too, with no market word and no time
# phrase (v2): the glossary list, not the market gazetteer, so "lehsan" or "گندم" are handled however the resolver sees them
_OTHER_CROPS = _kw(*_GLOSSARY["other_crops"])
_OBLIQUE = ("", "on", "ein", "en", "ay", "ey", "e", "i", "a", "ya", "yan", "yon", "ain", "aan", "وں", "یں", "یاں", "ے")


def _names_other_crop(nt: list[str]) -> bool:
    """A crop name, also in its plural or oblique form ("mirchon", "lehsan ki"), never a longer word that merely starts with it."""
    return any(t[len(c):] in _OBLIQUE for t in nt for c in _OTHER_CROPS if t.startswith(c) and (len(c) >= 4 or t == c))
# crop mode's market words match only at a word start ("karate" is no rate). "chal raha/rahi/rahe" asks a rate (D-082)
# except next to a symptom word: "bimari chal rahi hai" is a crop question. In market mode nothing changes.
_CHAL = [w for w in _PRICE if w.startswith("chal rah")]
_CROP_MARKET = [w for w in _PRICE + _FORECAST_KW + _OUTLOOK_KW + _WHERE_PHRASES if w not in _CHAL]
_MANDI_WORDS = _kw("mandi", "mandiyan", "mandiyon", "market", "منڈی", "منڈیاں", "منڈیوں")
# CQ-5: an amount, a brand or "which spray" gets the fixed refusal. Only _crop_kind (crop mode) reads _DOSE/_HOW_MUCH.
_DOSE = _kw("miqdar", "matra", "dose", "ratio", "nisbat", "dilution", "concentration", "نسبت", "bori", "boriyan", "bag", "bags",
            "brand", "بوری", "مقدار", "برانڈ",
            *(f"{a} {b}" for a in ("konsi", "kaunsi", "konsa", "kaunsa", "kon si", "kaun si", "kon sa", "kaun sa", "which",
                                   "kis", "کون سی", "کونسی")
              for b in ("dawai", "dawa", "spray", "zehar", "pesticide", "medicine", "fungicide", "insecticide", "دوائی", "دوا",
                        "سپرے", "زہر")))  # "which fertilizer" is a plain question (nutrition passage, no amounts)
# R1a (D-093): "kitni/kitne/kitna" is a dose word only with a treatment word ("khaad kitni", not "kitne din mein")
_HOW_MUCH = _kw("kitni", "kitna", "kitne", "کتنی", "کتنا", "کتنے", "how many", "how much")
_TREATMENT = _kw("dawai", "dawa", "spray", "khaad", "khad", "zehar", "pesticide", "medicine", "fertilizer", "urea", "dap",
                 "دوائی", "دوا", "سپرے", "کھاد", "یوریا", "زہر")
# R1-CURATED v2 (D-093): dose-style questions in everyday words. A chemical (dawai, spray, fungicide...) with any amount, unit,
# "dalun" or per-acre word is a dose question; a fertilizer (khaad, urea, dap...) needs an amount or unit ("khaad kitne din baad" is
# timing and gets its passage); an amount with a unit or "dalun" and no treatment word ("kitna dalun") is one too, except for seed.
_CHEMICAL = _kw("dawai", "dawa", "dawaiyan", "dawaiyon", "spray", "sprey", "pesticide", "pesticides", "fungicide", "insecticide",
                "herbicide", "weedicide", "chemical", "zehar", "medicine", "دوائی", "دوا", "دوائیاں", "سپرے", "زہر", "فنگسائیڈ",
                "کیڑے مار", "بوٹی مار")
_FERTILIZER = _kw("khaad", "khad", "fertilizer", "fertiliser", "urea", "dap", "potash", "npk", "nitrogen", "کھاد", "یوریا",
                  "yuriya", "uriya", "urya", "nitrojan", "zinc", "gandhak", "sulphur", "sulfur", "potassium", "sop", "mop",
                  "compost",  # glossary / safety-lexicon spellings (D-094)
                  "ڈی اے پی", "پوٹاش")
_UNITS = _kw("kilo", "kilos", "kg", "kgs", "gram", "grams", "gm", "ml", "litre", "litres", "liter", "liters", "ltr", "tanki",
             "tank", "acre", "acres", "ekar", "ekkar", "kanal", "fi acre", "per acre", "کلو", "گرام", "ملی", "لیٹر", "ٹینکی",
             "ٹنکی", "ایکڑ", "کنال", "فی ایکڑ")
_DAALUN = _kw("dalun", "daalun", "dalni", "daalni", "dalna", "daalna", "dalen", "daalen", "dalein", "daalein", "dalo", "daalo",
              "mix", "milana", "milaun", "milani", "ghol", "gholun", "ڈالوں", "ڈالنی", "ڈالنا", "ڈالیں", "ڈالو", "ملاؤں", "ملانی")
_SEED = _kw("beej", "tukhm", "seed", "seeds", "بیج", "تخم")
_TIME_AMOUNT = re.compile(r"(?:^| )(?:kitn[eia]|کتن[یاے]|how many) "
                          r"(?:din|dino|hafte|haftay|hafta|mahine|mahina|saal|days|weeks|months)"
                          r"(?: |$)")


_DOSE_BARE = _kw("bori", "boriyan", "bag", "bags", "بوری")  # a quantity answer ("Nahi, 100 bori hain") is no dose question by itself
_DOSE_ROUTE = [w for w in _DOSE if w not in _DOSE_BARE]


def _dose(n: str, nt: list[str], route: bool = False) -> bool:
    """CQ-5 (crop mode): an amount, a brand, "which spray", or a treatment question in units. Never "kitne din" for a fertilizer.
    route=True (does this message go to the crop agent at all?) leaves out the bare bag words: they stay a market follow-up."""
    if _has(n, nt, _DOSE_ROUTE if route else _DOSE):
        return True
    amount_any = _has(n, nt, _HOW_MUCH)
    n2 = _TIME_AMOUNT.sub(" ", f" {n} ").strip()  # "kitne din" asks a time, not an amount
    amount = amount_any and _has(n2, n2.split(), _HOW_MUCH)
    unit, daal = _has(n, nt, _UNITS), _has(n, nt, _DAALUN)
    return bool((_has(n, nt, _CHEMICAL) and (amount_any or unit or daal))
                or (_has(n, nt, _FERTILIZER) and (amount or unit))
                or (amount and (unit or daal) and not _has(n, nt, _SEED)))


# CQ-7: a symptom with no crop named is asked about, unless the words are onion's own
_SYMPTOM = _kw("patte", "patton", "pattay", "pattey", "patay", "pattiyan", "peele", "peelay", "peela", "peeli", "dhabbe",
               "dhabay", "dhabe", "dhabba", "keera", "keeray", "keeron", "keede", "keeda", "kida", "kide", "bimari", "beemari",
               "bemari", "murjha", "sookh", "galna", "gal rahi", "gal raha", "gal rahe", "gal gayi", "gal gaye", "sarna",
               "sar rahi", "sar raha", "sar rahe", "sar gayi", "sar gaye",
               "پتے", "پتوں", "پیلے", "دھبے", "کیڑے", "کیڑا", "کیڑوں", "بیماری", "مرجھا", "سوکھ")
_ONION_TERMS = _kw("ganthi", "gathi", "gaanth", "paneeri", "paneri", "pneeri", "gandal", "thrips", "thrip", "blotch",
                   "mildew", "stemphylium", "basal rot", "گٹھی", "پنیری", "گنڈل", "تھرپس")
_FUTURE = {*_kw("hoga", "hogi", "hoge", "rahega", "rahegi", "will", "ہوگا", "ہوگی")}  # tense hint for "kal"/"parson"
_ABOVE = {*_kw("upar", "above", "اوپر")}
_BELOW = {*_kw("neeche", "niche", "below", "نیچے")}
# function words that precede "mandi" without being a place, so "kis mandi" is not read as an unknown place
_NOT_PLACE = {*_kw("kis", "kaun", "kaunsi", "konsi", "best", "is", "us", "ye", "yeh",
                   "wo", "woh", "koi", "har", "meri", "apni", "nearest")}
_EDGE = " \t\r\n،,.?!؟:;\"'()[]"


def _words(text: str) -> list[tuple[str, int, int]]:
    """Whitespace tokens as (text, start, end), so a matched span's raw is an exact substring of the input."""
    return [(m.group(), m.start(), m.end()) for m in re.finditer(r"\S+", text)]


def _raw(text: str, i: int, j: int, words: list[tuple[str, int, int]]) -> str:
    """Original substring spanning words[i..j] (inclusive), trimmed of edge punctuation."""
    return text[words[i][1]:words[j][2]].strip(_EDGE)


def _find(text: str, words: list[tuple[str, int, int]], resolver, used: list[bool], max_n: int) -> list[tuple]:
    """Exact-alias spans, longest n-gram first, each token used once (handoff §3.3). Returns (raw, Resolution, i)."""
    hits = []
    for n in range(max_n, 0, -1):
        for i in range(len(words) - n + 1):
            if any(used[i:i + n]):
                continue
            raw = _raw(text, i, i + n - 1, words)
            if not raw:
                continue
            r = resolver(raw)
            if r.exact and r.status != "UNKNOWN":
                for k in range(i, i + n):
                    used[k] = True
                hits.append((raw, r, i))
    hits.sort(key=lambda h: h[2])
    return hits


def _fuzzy(text: str, words: list[tuple[str, int, int]], resolver, used: list[bool]) -> tuple | None:
    """Fuzzy fill for a still-empty slot: a single leftover token >= 4 chars resolving to one target (not AMBIGUOUS).

    Guarded so a long function word ("kahan" ~ "khan") never invents an AMBIGUOUS place (D-019 short-alias risk).
    """
    for i in range(len(words)):
        if used[i]:
            continue
        raw = _raw(text, i, i, words)
        if len(norm(raw)) < 4:
            continue
        r = resolver(raw)
        if not r.exact and r.status in ("RESOLVED", "OUT_OF_COVERAGE"):
            used[i] = True
            return raw, r, i
    return None


def _mandi_marker(text: str, words: list[tuple[str, int, int]], used: list[bool]) -> str | None:
    """A "<word> mandi" whose <word> did not resolve -> that word is an UNKNOWN place (T-AMB-03 "Block mandi")."""
    for i, w in enumerate(words):
        if norm(w[0]) == "mandi" and i > 0 and not used[i - 1]:
            prev = _raw(text, i - 1, i - 1, words)
            if prev and norm(prev) not in _NOT_PLACE and resolve_place(prev).status == "UNKNOWN":
                return prev
    return None


def _num(d: Decimal | int | None):
    """Decimal -> int when whole (gold uses ints), else float; None stays None."""
    if d is None:
        return None
    d = d if isinstance(d, Decimal) else Decimal(d)
    return int(d) if d == d.to_integral_value() else float(d)


def _is_number(token: str) -> bool:
    return _number(token) is not None


def _quantity_slot(text: str, words: list[tuple[str, int, int]], crop_hits: list[tuple], used: list[bool]) -> dict | None:
    """A quantity is a number-phrase + unit, or a bare number directly before a crop (SPEC §2.5; handoff §3.3).

    Only a span that yields a number is accepted, so a bare unit or Punjabi "ton" (="from") is never a quantity.
    """
    def build(i: int, j: int) -> dict | None:
        raw = _raw(text, i, j, words)
        q = _quantity(raw)
        if q is None or q.value is None:
            return None
        return {"raw": raw, "value": _num(q.value), "unit": q.unit, "value_kg": _num(q.value_kg)}

    for i, w in enumerate(words):  # unit token with the number phrase right before it
        if used[i] or _unit(w[0]) is None:
            continue
        j = i
        while j - 1 >= 0 and _is_number(words[j - 1][0]):
            j -= 1
        if (slot := build(j, i)) is not None:
            return slot
    for _raw_c, _r, ci in crop_hits:  # a bare number directly before a crop (no unit) -> ask (T-AMB-05 "50 pyaz")
        if ci - 1 >= 0 and _is_number(words[ci - 1][0]):
            j = ci - 1
            while j - 1 >= 0 and _is_number(words[j - 1][0]):
                j -= 1
            if (slot := build(j, ci - 1)) is not None:
                return slot
    return None


def _direction(nt: list[str]) -> str | None:
    if any(t in _ABOVE for t in nt):
        return "ABOVE"
    if any(t in _BELOW for t in nt):
        return "BELOW"
    return None


def _threshold(words: list[tuple[str, int, int]], nt_dir: set[str]) -> int | None:
    """The number nearest a direction word (alert items carry exactly one number and no quantity)."""
    dirs = [i for i, w in enumerate(words) if norm(w[0]) in nt_dir]
    nums = [(i, _number(w[0])) for i, w in enumerate(words) if _number(w[0]) is not None]
    if not dirs or not nums:
        return None
    i, v = min(nums, key=lambda p: min(abs(p[0] - d) for d in dirs))
    return _num(v)


def _has(n: str, nt: list[str], words: list[str]) -> bool:
    """A phrase in the message, or a word as a whole token (a word of 6+ letters also as a prefix: "bimariyon")."""
    return any(f" {w} " in f" {n} " if " " in w else any(t == w or (len(w) >= 6 and t.startswith(w)) for t in nt)
               for w in words)


def _crop_market_at(n: str, k: str) -> bool:
    """Crop mode: a market word matches at a word start ("rates"); a phrase matches whole ("kitne ki" is not "kitne kilo")."""
    return bool(re.search(r"(?<!\w)" + re.escape(k) + (r"(?!\w)" if " " in k else ""), n))


def _intent(n: str, nt: list[str], horizon: dict | None, direction: str | None, has_number: bool, crop: bool = False,
            place: bool = False) -> str:
    """First match wins (file 05 §3.3): STOP (handled earlier) -> CROP_INFO (crop mode only, D-091) -> ALERT
    -> WHERE_TO_SELL -> OUTLOOK -> FORECAST -> PRICE_NOW -> HELP -> OTHER. FORECAST needs a *future* DAYS horizon, so an
    AMBIGUOUS "kal" stays PRICE_NOW. CROP_INFO (R1a, D-093) = a topic word and no market word (sell verb, where phrase,
    price, forecast, outlook or andaza word, mandi word), so a month, "agle hafte" or a place alone never takes a crop question.
    R1-CURATED: an alert (a direction and a number) stays ALERT; market words match at a word start (see _CROP_MARKET)."""
    if crop and (_has(n, nt, _TOPIC + _ONION_TERMS + _TOPIC_R1 + _NOT_COVERED + _GLOSSARY_PHRASES) or (
            (_has(n, nt, _ONION_NAMES) or _names_other_crop(nt)) and not place and not horizon)
            or _dose(n, nt, route=True)) and not (
            (direction and has_number) or any(t.startswith(_SELL_STEMS) for t in nt)
            or any(_crop_market_at(n, k) for k in _CROP_MARKET + ([] if _has(n, nt, _SYMPTOM) else _CHAL))
            or any(t in _ANDAZA for t in nt) or any(t in _MANDI_WORDS for t in nt)):
        return "CROP_INFO"
    if direction and has_number:
        return "ALERT"
    if any(t.startswith(_SELL_STEMS) for t in nt) or any(p in n for p in _WHERE_PHRASES):
        return "WHERE_TO_SELL"
    if (horizon and horizon["kind"] == "MONTH") or any(k in n for k in _OUTLOOK_KW):
        return "OUTLOOK"
    if (horizon and horizon["kind"] == "DAYS") or any(k in n for k in _FORECAST_KW):
        return "FORECAST"
    if any(t in _ANDAZA for t in nt) and not any(k in n for k in _PRICE):  # "andaza" alone; a rate word keeps PRICE_NOW
        return "FORECAST"
    if any(k in n for k in _PRICE):
        return "PRICE_NOW"
    if any(k in n for k in _HELP):
        return "HELP"
    return "OTHER"


def _crop_id(r, intent: str) -> str:
    """Map a resolver result to a gold crop id: WHEAT only answers under OUTLOOK; other uncovered crops -> OUT_OF_COVERAGE."""
    if r.status == "OUT_OF_COVERAGE":
        if r.ids[0] == "WHEAT":
            return "WHEAT" if intent == "OUTLOOK" else "OUT_OF_COVERAGE"
        return "OUT_OF_COVERAGE"
    return r.ids[0]


def _place_slot(place_hit: tuple | None, marker: str | None, intent: str) -> dict | None:
    role = "ORIGIN" if intent == "WHERE_TO_SELL" else "MANDI"
    if place_hit is not None:
        raw, r, _ = place_hit
        canonical = r.ids[0] if r.status != "UNKNOWN" and r.ids else None
        return {"raw": raw, "canonical": canonical, "status": r.status, "role": role}
    if marker is not None:
        return {"raw": marker, "canonical": None, "status": "UNKNOWN", "role": role}
    return None


def _clarify(intent: str, crop_ids: list[str], place: dict | None, quantity: dict | None, horizon: dict | None) -> str | None:
    """First missing required slot, in the order crop, place, quantity_unit, horizon (SPEC §2.5)."""
    place_ok = place is not None and place["status"] == "RESOLVED"
    if not crop_ids:
        return "crop"
    if intent in PLACE_INTENTS and not place_ok:
        return "place"
    if intent == "WHERE_TO_SELL" and (quantity is None or quantity["value_kg"] is None):
        return "quantity_unit"
    if intent in ("PRICE_NOW", "FORECAST") and horizon is not None and horizon["kind"] == "AMBIGUOUS":
        return "horizon"
    if intent == "FORECAST" and (horizon is None or horizon["kind"] != "DAYS"):
        return "horizon"
    if intent == "OUTLOOK" and (horizon is None or horizon["kind"] != "MONTH"):
        return "horizon"
    return None


def _tool(intent, crop_ids, place, quantity, horizon, direction, threshold):
    """The §2.5 tool call(s); a list of two when the message named two crops (T-AMB-06)."""
    mandi = place["canonical"] if place else None
    if intent == "PRICE_NOW":
        calls = [{"name": "price_now", "args": {"crop": c, "mandi": mandi}} for c in crop_ids]
    elif intent == "FORECAST":
        calls = [{"name": "get_forecast", "args": {"crop": c, "mandi": mandi, "h": horizon["h"]}} for c in crop_ids]
    elif intent == "WHERE_TO_SELL":
        calls = [{"name": "best_mandis", "args": {"crop": c, "origin": mandi, "quantity_kg": quantity["value_kg"]}} for c in crop_ids]
    elif intent == "OUTLOOK":
        args = {"crop": crop_ids[0], "month": horizon["month"]}
        if place is not None:
            args["mandi"] = mandi
        calls = [{"name": "get_outlook", "args": args}]
    elif intent == "ALERT":
        calls = [{"name": "set_alert", "args": {"crop": crop_ids[0], "mandi": mandi, "direction": direction, "threshold": threshold}}]
    else:  # HELP
        return None
    return calls[0] if len(calls) == 1 else calls


def parse(text: str, now: date | None = None, default_intent: str | None = None, crop: bool = False) -> dict:
    """Parse a whole farmer message into the benchmark gold shape (SPEC §2.1/§2.5). Pure; no DB/LLM/network.
    default_intent (follow-ups, 14.2, D-064): the stored question's intent, used when the message has no intent word of
    its own ("aur tamatar?"), so its slots are read as under that intent. None = the stateless parse (benchmark, D9).
    crop: the farmer is in the crop agent's mode (D-091), the only time CROP_INFO can fire; False = the market agent."""
    if norm(text) in _STOP_NORM:  # whole normalised message is a stop keyword
        return {"intent": "STOP", "slots": {"crop": None, "place": None, "quantity": None, "horizon": None},
                "tool": {"name": "stop", "args": {}}, "outcome": "ANSWER", "clarify_slot": None}

    x = _extract(text, now, crop)
    if x["intent"] == "OTHER" and default_intent:
        x["intent"] = default_intent
    elif x["intent"] == "OTHER" and _names_uncovered(x):
        # "Hyderabad mein pyaz?" (file 10 sc. 5b, D-074): no intent word, but an out-of-coverage place or crop. Read as a
        # price question (as the benchmark labels T-OOS-01/02), so it ends OUT_OF_COVERAGE: the fixed "Abhi sirf Punjab…"
        # reply, no LLM turn. A covered bare question ("Lahore mein pyaz?") stays OTHER (the LLM may route it).
        x["intent"] = "PRICE_NOW"
    if x["intent"] == "CROP_INFO":  # the crop agent (D-091): no slots, so no state patch; the handler searches the KB
        return {"intent": "CROP_INFO", "slots": {"crop": None, "place": None, "quantity": None, "horizon": None},
                "tool": {"name": "crop_kb", "args": {"kind": _crop_kind(text, x["crop_hits"]), "q": text}},
                "outcome": "ANSWER", "clarify_slot": None}
    if x["intent"] in ("HELP", "OTHER"):  # these carry no slots in gold
        outcome = "OUT_OF_SCOPE" if x["intent"] == "OTHER" else "ANSWER"
        return {"intent": x["intent"], "slots": {"crop": None, "place": None, "quantity": None, "horizon": None},
                "tool": None, "outcome": outcome, "clarify_slot": None}
    return _finish(**x)


# plan "not in scope" (handoff CQ table): photo diagnosis gets "maloomat nahi", never a near passage. Variety picks left
# this list with the UAF seed-choice passage (D-093, onion_pk.yaml): they search like any question.
_NOT_COVERED = _kw("photo", "tasveer", "picture", "تصویر", "فوٹو")


def _crop_kind(text: str, crop_hits: list[tuple]) -> str:
    """CROP_INFO's reply kind, first match wins: DOSE (CQ-5 refusal), OTHER_CROP (CQ-6), ASK_CROP (CQ-7: a symptom, no
    crop named, nothing onion's own), NOT_COVERED (out of scope: "maloomat nahi"), else ANSWER (search the onion passages)."""
    n = norm(text)
    nt = n.split()
    if _dose(n, nt, route=True) or (_has(n, nt, _DOSE_BARE) and (_has(n, nt, _UNITS) or _has(n, nt, _HOW_MUCH))) or (
            _has(n, nt, _HOW_MUCH) and _has(n, nt, _TREATMENT) and not _has(n, nt, _FERTILIZER)):
        return "DOSE"
    if any("ONION" not in r.ids for _raw, r, _i in crop_hits) or _names_other_crop(nt):
        return "OTHER_CROP"
    if _has(n, nt, _NOT_COVERED):
        return "NOT_COVERED"
    if not crop_hits and _has(n, nt, _SYMPTOM) and not _has(n, nt, _ONION_TERMS):
        return "ASK_CROP"
    return "ANSWER"


def has_intent_word(texts: list[str], crop: bool = False) -> bool:
    """Whether any text has an intent word of its own. Follow-ups (14.2) need this, not the parse's intent: a bare
    out-of-coverage message is promoted to PRICE_NOW (D-074), which must not replace a stored question's intent."""
    return any(_extract(t, None, crop)["intent"] != "OTHER" for t in texts)


def _names_uncovered(x: dict) -> bool:
    """The message names a place or a crop the bot does not cover (resolver status OUT_OF_COVERAGE)."""
    return (x["place_hit"] is not None and x["place_hit"][1].status == "OUT_OF_COVERAGE") or any(
        r.status == "OUT_OF_COVERAGE" for _raw, r, _i in x["crop_hits"])


def _extract(text: str, now: date | None, crop: bool = False) -> dict:
    """The pieces one message yields (spans, quantity, horizon, direction, intent, threshold): `_finish`'s keyword args."""
    words = _words(text)
    n = norm(text)
    nt = n.split()
    used = [False] * len(words)
    place_hits = _find(text, words, resolve_place, used, 4)
    crop_hits = _find(text, words, resolve_crop, used, 1)
    if not crop_hits and (fz := _fuzzy(text, words, resolve_crop, used)):
        crop_hits = [fz]
    place_hit = place_hits[0] if place_hits else _fuzzy(text, words, resolve_place, used)
    marker = None if place_hit else _mandi_marker(text, words, used)

    quantity = _quantity_slot(text, words, crop_hits, used)
    direction = _direction(nt)
    has_number = any(_is_number(w[0]) for w in words)
    # "ho ga" / "ہو گا": Scribe writes the future verb split as often as joined (V12, V18 live, 15.3)
    future = any(t in _FUTURE for t in nt + [a + b for a, b in zip(nt, nt[1:], strict=False)])
    horizon = _horizon(text, now, future=future)

    intent = _intent(n, nt, horizon, direction, has_number, crop, place=place_hit is not None or marker is not None)
    if intent == "OTHER" and horizon and horizon["kind"] == "TODAY" and (crop_hits or place_hit):
        intent = "PRICE_NOW"  # "Sahiwal mein pyaz aaj?" asks today's rate (D-082); "aaj kya haal hai" stays a greeting
    threshold = _threshold(words, _ABOVE | _BELOW) if intent == "ALERT" else None
    return {"intent": intent, "crop_hits": crop_hits, "place_hit": place_hit, "marker": marker, "quantity": quantity,
            "horizon": horizon, "direction": direction, "threshold": threshold}


def alert_terms(texts: list[str]) -> tuple[str | None, int | None]:
    """(direction, threshold) of the last text that reads as an alert (a direction word and a number), else (None, None).
    For alert follow-ups (D-073: "agar 2400 se upar chala jaye to message karna" takes crop and mandi from the stored question), whose
    parse asks the crop and so carries no set_alert args. The parse shape itself is unchanged (frozen benchmark, D-046)."""
    for t in reversed(texts):
        x = _extract(t, None)
        if x["intent"] == "ALERT" and x["threshold"] is not None:
            return x["direction"], x["threshold"]
    return None, None


BURST_SLOTS = ("crop", "place", "quantity", "horizon")


def parse_burst(texts: list[str], now: date | None = None, default_intent: str | None = None,
                crop: bool = False) -> tuple[dict, dict]:
    """Parse a turn of several messages (task 14.1, D-063): (parse result, {slot or "intent": index of the text that set
    it}). Each text is extracted alone; the last text with an intent other than OTHER gives the intent, the last text
    that has a slot gives it (so "nahi Lahore" after "pyaz ka rate okara" wins), then one `_finish`. A single text, a STOP
    text, or a burst with no intent at all is parsed as today (texts joined), all slots from text 0. default_intent: as in
    `parse`; a burst with no intent word takes it on its last text (14.2, D-064)."""
    whole = {k: 0 for k in ("intent", *BURST_SLOTS)}
    if len(texts) == 1:
        return parse(texts[0], now, default_intent, crop), whole
    xs = [_extract(t, now, crop) for t in texts]
    ii = [i for i, x in enumerate(xs) if x["intent"] != "OTHER"]
    if not ii and default_intent and not any(norm(t) in _STOP_NORM for t in texts):
        xs[-1]["intent"], ii = default_intent, [len(xs) - 1]
    if not ii or any(norm(t) in _STOP_NORM for t in texts):
        return parse("\n".join(texts), now, crop=crop), whole
    win = {"intent": ii[-1]}
    keys = {"crop": ("crop_hits",), "place": ("place_hit", "marker"), "quantity": ("quantity",),
            "horizon": ("horizon",), "direction": ("direction",)}
    for slot, ks in keys.items():
        if hits := [i for i, x in enumerate(xs) if any(x[k] for k in ks)]:
            win[slot] = hits[-1]
    if xs[ii[-1]]["intent"] in ("HELP", "CROP_INFO"):
        res = parse(texts[ii[-1]], now, crop=crop)
        if res["intent"] == "CROP_INFO" and any(  # a dose ask earlier in the burst still gets the refusal (D-094)
                x["intent"] == "CROP_INFO" and _crop_kind(t, x["crop_hits"]) == "DOSE" for t, x in zip(texts, xs, strict=True)):
            res["tool"]["args"]["kind"] = "DOSE"
        return res, win
    pick = xs[ii[-1]] | {k: xs[win[s]][k] if s in win else xs[ii[-1]][k] for s, ks in keys.items() for k in ks}
    return _finish(**pick), {s: i for s, i in win.items() if s != "direction"}


def _finish(intent, crop_hits, place_hit, marker, quantity, horizon, direction, threshold) -> dict:
    """Slots -> outcome / clarify / tool, shared by `parse` and `from_spans`."""
    crop_ids = [_crop_id(r, intent) for _raw_c, r, _i in crop_hits]
    if not crop_hits:
        crop_slot = None
    elif len(crop_hits) == 1:
        crop_slot = {"raw": crop_hits[0][0], "id": crop_ids[0]}
    else:
        crop_slot = [{"raw": h[0], "id": cid} for h, cid in zip(crop_hits, crop_ids, strict=True)]
    place = _place_slot(place_hit, marker, intent)

    if any(c == "OUT_OF_COVERAGE" for c in crop_ids) or (place is not None and place["status"] == "OUT_OF_COVERAGE"):
        outcome, tool, clarify = "OUT_OF_COVERAGE", None, None
    elif (clarify := _clarify(intent, crop_ids, place, quantity, horizon)) is not None:
        outcome, tool = "CLARIFY", None
    else:
        outcome, tool = "ANSWER", _tool(intent, crop_ids, place, quantity, horizon, direction, threshold)

    result = {"intent": intent, "slots": {"crop": crop_slot, "place": place, "quantity": quantity, "horizon": horizon},
              "tool": tool, "outcome": outcome, "clarify_slot": clarify}
    if intent == "ALERT":
        result["alert_action"] = "SUBSCRIBE"
    return result


SPAN_INTENTS = ("PRICE_NOW", "FORECAST", "WHERE_TO_SELL", "OUTLOOK")  # what the LLM may set (11.2); ALERT/STOP stay rule-only


_MANDI_TAIL = re.compile(r"\s+(?:(?:ki|ke|wali|wale|کی|والی)\s+)?(?:mandi|منڈی)$", re.I)


def from_spans(intent: str, crop: str | None = None, place: str | None = None, quantity: str | None = None,
               horizon: str | None = None, now: date | None = None) -> dict:
    """The parse result for an intent + raw spans chosen by the LLM turn (11.2, D-054).

    Code resolves every span with the same resolvers and normalisers as `parse`, so the model never supplies an id
    or a number (RFC §9). A span that resolves to nothing counts as missing and the outcome asks for it.
    """
    if intent not in SPAN_INTENTS:
        raise ValueError(f"intent {intent!r} not settable by the LLM")
    crop_hits = []
    if crop and (r := resolve_crop(crop)).status != "UNKNOWN":
        crop_hits = [(crop, r, -1)]
    place_hit = None
    if place:
        r = resolve_place(place)
        # the model often copies "okara mandi" / "Kasur ki mandi" as the span (17.2 grounding probe): retry without it
        if r.status == "UNKNOWN" and (bare := _MANDI_TAIL.sub("", place.strip())) != place.strip():
            r = resolve_place(bare)
        place_hit = (place, r, -1)
    q = _quantity(quantity) if quantity else None
    q_slot = {"raw": quantity, "value": _num(q.value), "unit": q.unit, "value_kg": _num(q.value_kg)} \
        if q is not None and q.value is not None else None
    h = _horizon(horizon, now, future=intent == "FORECAST") if horizon else None
    return _finish(intent, crop_hits, place_hit, None, q_slot, h, None, None)
