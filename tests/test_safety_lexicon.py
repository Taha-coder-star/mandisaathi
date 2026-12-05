import pytest
import yaml

from mandi.kb.safety import _PATH, is_safety, treatment_intent

TAG = ["2 ml per litre", "Mancozeb chirkein", "imidacloprid ka spray karein", "ek acre mein 500 gm dalein",
       "lambda-cyhalothrin 10 ml", "Glyphosate se jari booti maren", "2.5 g/L paani mein ghol kar", "5 ppm",
       "dose 3 fi acre", "copper oxychloride mix karein", "50 kg urea", "confidor lagayen"]
NO_TAG = ["spray", "spray karein", "mix", "dose", "Piyaz ki paneeri kab lagani chahiye?",
          "patton par jamni dhabbe hain", "chirkao kab karna hai", "Ganthi ko dhoop se bachayein",
          "mehkama zaraat se rabta karein", "downy mildew thande mausam mein hoti hai",
          "bohat se kisan 2 baar pani dete hain", "zakheera mein ganthi sar rahi hai"]
INTENT = ["Thrips ka ilaj kya hai?", "kaunsi dawai chirkein", "piyaz mein keera hai kya dalein", "how to control thrips",
          "پتوں کے دھبوں کا علاج بتائیں", "what to spray on onion"]
NOT_INTENT = ["Piyaz ki paneeri kab lagani chahiye?", "patton par jamni dhabbe kyun hain", "piyaz kab pak kar tayyar hoti hai",
              "zakheera kaise karein", "ganthi phat kyun jati hai", "پیاز کے پتے پیلے کیوں ہیں"]


@pytest.mark.parametrize("t", TAG)
def test_tags(t):
    assert is_safety(t)


@pytest.mark.parametrize("t", NO_TAG)
def test_not_tags(t):
    assert not is_safety(t)


@pytest.mark.parametrize("t", INTENT)
def test_intent(t):
    assert treatment_intent(t)


@pytest.mark.parametrize("t", NOT_INTENT)
def test_not_intent(t):
    assert not treatment_intent(t)


def test_lexicon_shape():
    d = yaml.safe_load(_PATH.read_text(encoding="utf-8"))
    assert len(d["active_ingredients"]) >= 80 and all(isinstance(x, str) for x in d["active_ingredients"])
    assert {"spray", "mix", "dose", "chirkao", "chirkein", "ghol"} <= set(d["context_words"])
