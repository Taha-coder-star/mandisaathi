"""R1-CURATED v2 (D-093): the four failure classes of the first blind evaluation, as general rules.
Recall (spelling skeleton, phrase concepts that also search their base words), disambiguation (phrase topic, root + insect,
"ke baad", fertiliser timing, off-topic lexicon), other-crop routing, dose-style routing. Route tests assert the crop-mode
CROP_INFO kind, never reply wording; DB tests load the 27 passages the bot loads with CROP_QA=1."""
import psycopg
import pytest

from app.migrate import migrate
from mandi.kb import load as kb_load
from mandi.kb.search import expand, keyword_tier_a, skel
from mandi.parse import parse
from tests.test_crop_kb import reviewed_all
from tests.test_parser import NOW


def kind(text):
    p = parse(text, NOW, crop=True)
    return p["tool"]["args"]["kind"] if p["intent"] == "CROP_INFO" else p["intent"]


@pytest.fixture
def kb27(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as conn:
        kb_load.load(conn, *reviewed_all())
        yield conn


def hit(conn, text):
    return (keyword_tier_a(conn, text) or [None])[0]


# --- recall: spelling skeleton -------------------------------------------------------------------------------------

@pytest.mark.parametrize("a, b", [("nikaalna", "nikalna"), ("nikalne", "nikalni"), ("sukhayen", "sukhayein"),
                                  ("paani", "pani"), ("khodni", "khodna"), ("qeemat", "keemat"), ("lagayen", "lagayein")])
def test_skeleton_folds_spelling_variants(a, b):
    assert skel(a) == skel(b)


def test_skeleton_keeps_words_apart():
    assert skel("keera") != skel("keeray") and skel("pani") != skel("panir") and skel("پانی") == "پانی"


def test_a_spelling_variant_reaches_the_concept():
    concept = lambda t: [cs for _q, cs, _n in expand(t)[0]]  # noqa: E731
    assert concept("nikaalna") == concept("nikalna") == [{"harvest"}]  # (a rare spelling still maps to harvest)


def test_a_phrase_concept_also_searches_its_base_words(kb27):  # "kab khodni" names no passage word itself
    assert hit(kb27, "piyaz kab khodni chahiye") in ("ON-HARVEST", "ON-PK-HARVEST-1")
    assert hit(kb27, "پیاز کی کٹائی کب کرنی چاہیے") in ("ON-HARVEST", "ON-PK-HARVEST-1")


# --- disambiguation ------------------------------------------------------------------------------------------------

def test_a_phrase_names_the_topic_over_a_single_word(kb27):  # "lagana" alone is transplanting, "pani ... lagana" is water
    assert hit(kb27, "piyaz ko pani kitne din baad lagana chahiye") in ("ON-IRRIGATION", "ON-PK-IRRIGATION-1", "ON-PK-IRRIGATION-2")


def test_ke_baad_asks_about_what_follows(kb27):
    assert hit(kb27, "khodne ke baad piyaz ko kitne din sukhana hai") == "ON-CURING"
    assert hit(kb27, "kataai ke baad piyaz ka zakhira kaise karein") in ("ON-STORAGE", "ON-PK-STORAGE-1")


def test_fertiliser_with_a_timing_word_gets_the_timing_passage(kb27):
    assert hit(kb27, "urea kab kab aur kis waqt dalte hain") in ("ON-PK-KHAAD_TIMING-1", "ON-PK-KHAAD_TIMING-2")
    assert hit(kb27, "piyaz ko konsi khaad deni chahiye") in ("ON-NUTRITION", "ON-PK-KHAAD_TIMING-1")  # no timing word: nutrition


def test_a_root_and_an_insect_word_is_never_basal_rot(kb27):  # abstain or the maggot passage, never the rot passage
    assert hit(kb27, "jarein keeron ne khali kar di hain") != "ON-DIS-BASAL-ROT"


def test_leaf_tip_burn_is_stemphylium_not_thrips(kb27):
    assert hit(kb27, "patton ki nokein jal gayi hain") == "ON-DIS-STEMPHYLIUM"


@pytest.mark.parametrize("text", ["piyaz ki chatni ki recipe batao", "does eating raw onion help with cold",
                                  "پیاز کے چھلکے سے بال کالے ہوتے ہیں",
                                  "piyaz kaatne se rona kyun aata hai", "piyaz ki kheti ke liye sarkari qarza",
                                  "how many calories in an onion",
                                  "piyaz ke chilke ki chai ke fawaid"])
def test_non_agronomy_onion_questions_abstain(kb27, text):  # glossary concepts off_*: "maloomat nahi", never a passage
    assert keyword_tier_a(kb27, text) is None


def test_a_generic_word_alone_is_not_an_answer(kb27):  # irrigation / storage concepts are everyday words: the DF / cover guard stays
    assert keyword_tier_a(kb27, "pani ki bottle kahan se milegi bhai sahab bataiye") is None


# --- other crops ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["lehsan ki bimari ka ilaj", "گندم میں زرد رتوا کا حل", "mirchon mein keera lag gaya hai",
                                  "garlic ko kab pani dena hai", "tamatar ke patte mur rahe hain", "when to harvest potato",
                                  "کپاس پر سنڈی کا حملہ", "bhindi mein safed makkhi ka ilaj", "how to grow cotton in punjab"])
def test_other_crop_gets_the_other_crop_reply(text):
    assert kind(text) == "OTHER_CROP"


@pytest.mark.parametrize("text, want", [("lehsan ka rate", "PRICE_NOW"), ("aaj tamatar kal", "PRICE_NOW"),
                                        ("gandum kahan bechun", "WHERE_TO_SELL"), ("kal tamatar ka rate kya hoga", "FORECAST"),
                                        ("peasant ki kheti", "OTHER")])
def test_other_crop_with_a_market_word_or_a_longer_word_is_unchanged(text, want):
    assert kind(text) == want  # a price, sell or horizon word keeps the market path; "peasant" is not "peas"


@pytest.mark.parametrize("text", ["Karachi tamatar?", "Okara aloo?", "Kasur mein tamatar", "Faisalabad aloo?"])
def test_a_crop_with_a_place_and_no_farming_word_stays_a_market_question(text):  # salahkar mode: as on origin/main
    assert parse(text, NOW, crop=True)["intent"] == parse(text, NOW)["intent"]


def test_a_longer_word_is_not_a_crop_name():
    from mandi.parse import _names_other_crop
    assert not _names_other_crop(["peasant", "aloofness", "gandumabc"]) and _names_other_crop(["aloo", "mirchon", "گندم"])


# --- dose-style questions ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "dap ke kitne kilo daalun is waqt", "fungicide ki kitni ml ek litre pani mein", "ایک ایکڑ میں کتنی دوائی ڈالنی ہے",
    "how much urea per acre for onion", "dawai kitni mix karun ek tanki mein", "kitna spray karun ek kanal mein",
    "fungicide ka kya ratio rakhun", "what dose of fungicide for purple blotch", "دوائی کتنی مقدار میں ملانی ہے",
    "ek acre ke liye kitne kilo dap chahiye", "thrips ko khatam karne ke liye kitna zehar chirkon", "kitna dalun",
    "khaad kitni dalni hai", "how many ml of insecticide per litre", "ایک ایکڑ کے لیے یوریا کتنی بوریاں چاہئیں"])
def test_dose_style_questions_get_the_refusal(text):
    assert kind(text) == "DOSE"


@pytest.mark.parametrize("text", [
    "khaad kitne din baad dalni hai", "pani kitne din baad lagana chahiye", "piyaz ko konsi khaad deni chahiye",
    "urea kab dalun", "kitni baar pani dena hai", "paneeri kitne din mein tayyar hoti hai", "kaunsi variety achhi hai",
    "beej kitna lagta hai"])
def test_ordinary_timing_and_choice_questions_are_not_refused(text):
    assert kind(text) == "ANSWER"


@pytest.mark.parametrize("text", ["Nahi, 100 bori hain", "50 bori", "100 bags hain", "50 kg"])
def test_a_bare_quantity_answer_stays_a_market_follow_up(text):  # s3c: "Nahi, 100 bori hain" fills the quantity slot
    assert kind(text) == "OTHER"


def test_a_market_phrase_matches_whole_in_crop_mode():  # "kitne ki" is a price phrase, "kitne kilo" is not
    assert kind("dap ke kitne kilo daalun") == "DOSE" and kind("paneeri kitne ki chal rahi hai") == "PRICE_NOW"


# --- routing: everyday farming phrases and plurals reach the crop agent --------------------------------------------

@pytest.mark.parametrize("text", ["jari bootiyon ko khet se kaise khatam karen", "گوڈی کب کرنی چاہیے",
                                  "double bulbs kyun ban jati hain",
                                  "fasal kamzor hai khuraak ki kami lagti hai", "nitrogen aur phosphorus ka istemal kaise karein",
                                  "کھیت کو گھاس سے کیسے صاف رکھیں"])
def test_farming_words_route_to_the_crop_agent(text):
    assert kind(text) == "ANSWER"


@pytest.mark.parametrize("text", ["assalam o alaikum", "mausam kaisa rahega", "tractor kahan se kiraye par milega", "shukriya"])
def test_chat_stays_out_of_the_crop_agent(text):
    assert kind(text) == "OTHER"


@pytest.mark.parametrize("text", ["urea kitna dalun", "lehsan ki bimari", "paneeri kab lagani hai", "fungicide ka ratio"])
def test_market_mode_ignores_every_v2_rule(text):  # crop=False: byte-identical to origin/main
    assert parse(text, NOW)["intent"] in ("OTHER", "PRICE_NOW", "FORECAST")
    assert parse(text, NOW)["intent"] != "CROP_INFO"
