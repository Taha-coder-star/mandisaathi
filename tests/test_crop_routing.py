"""Crop-mode routing (R1a, D-093; plan v3.1 Sec. 3.7). In the crop agent's mode (parse(crop=True)) a crop question goes
to the crop agent (CROP_INFO) and a market question to the market path; market mode (crop=False) is unchanged.
Rules: a sell verb or a price/rate word (or a mandi word) is a market word; a place name counts only together with one;
month and "agle hafte" words do not pull a crop question into OUTLOOK/FORECAST; "kitni/kitne/kitna" is a dose word only
next to a treatment word. These tests assert the route (intent, CROP_INFO kind), never the reply wording."""
import pytest

from mandi.parse import parse, parse_burst
from tests.test_parser import NOW


def kind(text):
    """The crop-mode route: the CROP_INFO kind (ANSWER = the RAG search), else the market intent."""
    p = parse(text, NOW, crop=True)
    return p["tool"]["args"]["kind"] if p["intent"] == "CROP_INFO" else p["intent"]


@pytest.mark.parametrize("text", [
    "Okara mein paneeri peeli hai",  # place alone does not make it a market question
    "October mein paneeri",  # month word: not OUTLOOK
    "November mein paneeri lagaun?",
    "agle hafte paneeri muntaqil karun?",  # "agle hafte": not FORECAST
    "3 din se patte peele ho rahe hain piyaz ke",  # "3 din": not FORECAST
    "December mein piyaz ki kataai kab karun",
    "paneeri kitne din mein tayyar hoti hai",  # "kitne" alone: not DOSE
    "piyaz ki aabpashi kitni dafa karun",  # "kitni" alone: not DOSE
    "Lahore mein thrips ka hamla hai",  # place + pest
    "Sahiwal mein piyaz ki ganthi gal rahi hai",
    "Fertilizer kab daalun?",  # s5 5d: the crop agent's in crop mode (D-091, CROP_MODE_CHANGES)
    "kal se piyaz ke patte murjha rahe hain",
    "اکتوبر میں پنیری",  # Urdu script: month + nursery
    "اوکاڑہ میں پنیری پیلی ہے",  # Urdu script: place + symptom
    "اگلے ہفتے پنیری منتقل کروں؟",  # Urdu script: "agle hafte"
    "پنیری کتنے دن میں تیار ہوتی ہے",  # Urdu script: "kitne" alone
    "when should I transplant onion nursery in November",  # English: month
    "thrips on my onion crop in Okara",  # English: place
    "thrips on my onion nursery next week",  # English: "next week"
])
def test_crop_question_goes_to_rag(text):
    assert kind(text) == "ANSWER"


@pytest.mark.parametrize("text, intent", [
    ("kab bechoon", "WHERE_TO_SELL"),
    ("rok kar rakhun ya bech doon", "WHERE_TO_SELL"),
    ("piyaz zakheera karun ya bech doon", "WHERE_TO_SELL"),  # storage word + sell verb: market
    ("paneeri bechna hai", "WHERE_TO_SELL"),  # topic word + sell verb: market
    ("Okara mein paneeri bechni hai", "WHERE_TO_SELL"),  # place + sell verb: market
    ("Okara mein piyaz ka rate", "PRICE_NOW"),  # place + price word
    ("piyaz ki kataai ho gayi, Lahore mein bhaao kya hai", "PRICE_NOW"),  # topic + place + price word
    ("agle hafte paneeri ka rate kya hoga", "FORECAST"),  # a price word keeps the horizon
    ("December mein piyaz ki qeemat", "OUTLOOK"),
    ("harvest ke waqt piyaz ka outlook", "OUTLOOK"),  # topic word + outlook word
    ("kataai ke baad piyaz ka forecast", "FORECAST"),  # topic word + forecast word
    ("kataai ke waqt piyaz ka andaza", "FORECAST"),  # topic word + andaza
    ("December mein kataai, us waqt piyaz ka andaza", "OUTLOOK"),
    ("Okara mandi mein piyaz kitne ka bik raha hai", "PRICE_NOW"),
    ("I want to sell my onions", "WHERE_TO_SELL"),  # English sell verb
    ("onion price in Lahore", "PRICE_NOW"),  # English price word
    ("پیاز کب بیچوں", "WHERE_TO_SELL"),  # Urdu script sell verb
    ("اوکاڑہ میں پیاز کا ریٹ", "PRICE_NOW"),  # Urdu script place + rate
])
def test_market_question_in_crop_mode_goes_to_market(text, intent):
    assert kind(text) == intent


@pytest.mark.parametrize("text", [
    "kitni dawai dalun",
    "khaad kitni dalun",
    "spray kitni karun",
    "konsi spray karun paneeri par",
    "khaad ki miqdar batao",
    "spray ka dose kya hai",
    "پیاز پر کتنی کھاد ڈالوں",
    "سپرے کی مقدار بتائیں",
    "which pesticide for thrips",
])
def test_real_dose_question_gets_the_refusal(text):
    assert kind(text) == "DOSE"


@pytest.mark.parametrize("text", [
    "gandum ki kasht kab karun",
    "gandum ki kasht November mein karun?",  # month word: OTHER_CROP, not OUTLOOK
    "agle hafte tamatar ki paneeri lagaun?",  # "agle hafte": OTHER_CROP, not FORECAST
])
def test_other_crop_named(text):
    assert kind(text) == "OTHER_CROP"


@pytest.mark.parametrize("text, intent", [("October mein paneeri", "OUTLOOK"), ("kab bechoon", "WHERE_TO_SELL"),
                                          ("agle hafte paneeri muntaqil karun?", "FORECAST"),
                                          ("paneeri kitne din mein tayyar hoti hai", "OTHER")])
def test_market_mode_parse_is_unchanged(text, intent):
    assert parse(text, NOW)["intent"] == intent  # market mode keeps today's (pre-R1a) route


def test_burst_last_text_routes():
    p, _won = parse_burst(["piyaz ka rate okara", "agle hafte paneeri muntaqil karun?"], NOW, crop=True)
    assert (p["intent"], p["tool"]["args"]["kind"]) == ("CROP_INFO", "ANSWER")


# --- R1-CURATED (D-093) ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, want", [
    ("bimari chal rahi hai", "ASK_CROP"),  # "chal rahi" is not a rate word in crop mode (no crop named: CQ-7)
    ("piyaz mein bimari chal rahi hai", "ANSWER"),
    ("paneeri karate", "ANSWER"),  # a price word only at a word start
    ("paneeri ka rate", "PRICE_NOW"), ("paneeri ke rates", "PRICE_NOW"),  # still market
    ("paneeri kitne ki chal rahi hai", "PRICE_NOW"),  # "kitne ki" keeps it a price question
    ("kitni baar pani dena hai piyaz ko", "ANSWER"),  # glossary words are farming words: pani, water, godi, جڑ
    ("How often should I water onions?", "ANSWER"), ("godi kab karni hai", "ANSWER"), ("پیاز کی جڑ گل رہی ہے", "ANSWER"),
    ("thrips ka ilaaj kya hai", "ANSWER"),  # a plain treatment question gets the passage, not the refusal
    ("gandum ko pani kab dena hai", "OTHER_CROP"), ("cotton pink bollworm control", "OTHER_CROP"),
    ("thrips ke liye kaunsi dawai kitni dalun", "DOSE"),
])
def test_r1_curated_crop_mode_routes(text, want):
    assert kind(text) == want


@pytest.mark.parametrize("text, want", [  # crop mode, as on origin/main: everyday words, alerts, horizons, rate phrases
    ("piyaz tayyar hai 3000 se upar jaye to batana", "ALERT"), ("paneeri 3000 se upar jaye to batana", "ALERT"),
    ("piyaz store kar loon ya agle hafte ka intezar karun", "FORECAST"), ("okara tak truck ka kira kitna", "OTHER"),
    ("sun bhai", "OTHER"), ("bed", "OTHER"), ("os", "OTHER"), ("haan pani", "OTHER"),
    ("agle hafte barish ke baad piyaz ka kya hoga", "FORECAST"), ("December mein thand zyada hai piyaz ka kya hoga", "OUTLOOK"),
    ("ganthi ka kya chal raha hai", "PRICE_NOW"), ("paneeri kaisi chal rahi hai", "PRICE_NOW"),
    ("paneeri chal rahi hai kya", "PRICE_NOW"), ("piyaz kya chal raha hai", "PRICE_NOW"),
])
def test_r1_curated_crop_mode_keeps_market_and_chat(text, want):
    assert kind(text) == want


@pytest.mark.parametrize("text, want", [  # the onion named, no market word: the crop agent (it abstains on these)
    ("pyaz khane ke faide", "ANSWER"), ("pyaz ka halwa", "ANSWER"), ("پیاز کھانے کے فائدے", "ANSWER"),
    ("is onion good for diabetes", "ANSWER"), ("aur piyaz?", "ANSWER"),
    ("Sahiwal mein pyaz aaj?", "PRICE_NOW"), ("Lahore mein pyaz ka rate", "PRICE_NOW"),  # a time phrase or a price word
    ("agle hafte piyaz ka kya hoga", "FORECAST"), ("December mein piyaz ka kya hoga", "OUTLOOK"),  # stay market
    ("pyaz 3000 se upar jaye to batana", "ALERT"), ("kab bechoon piyaz", "WHERE_TO_SELL"),
    ("gandum aur pyaz", "OTHER_CROP"), ("aur tamatar?", "OTHER_CROP"), ("salam", "OTHER"),
    # (another crop named, v2: its reply; no crop at all: as before)
])
def test_r1_curated_onion_named_goes_to_the_crop_agent(text, want):
    assert kind(text) == want


@pytest.mark.parametrize("text", ["pyaz khane ke faide", "پیاز کھانے کے فائدے", "aur piyaz?"])
def test_r1_curated_onion_named_market_mode_unchanged(text):
    assert parse(text, NOW)["intent"] == "OTHER"


@pytest.mark.parametrize("text, intent", [  # market mode: the intents origin/main gives
    ("bimari chal rahi hai", "PRICE_NOW"), ("piyaz kya chal raha hai", "PRICE_NOW"), ("paneeri karate", "PRICE_NOW"),
    ("pani dena hai", "OTHER"), ("thrips ka ilaaj kya hai", "OTHER"), ("paneeri 3000 se upar jaye to batana", "ALERT")])
def test_r1_curated_market_mode_unchanged(text, intent):
    assert parse(text, NOW)["intent"] == intent
