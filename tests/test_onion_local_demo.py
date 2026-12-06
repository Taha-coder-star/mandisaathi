"""Smoke test: the local onion demo (scripts/onion_local_demo.py) imports and its default questions are dev-set ones."""
import yaml

from mandi.kb import load as kb_load
from scripts.onion_local_demo import QUESTIONS, provenance
from tests.test_crop_kb import DEV_QUESTIONS


def test_questions_are_dev_set_and_provenance_covers_all_passages():
    dev = {x["q"] for f in ("crop_dev_set.yaml", "crop_dev_set_v2.yaml")
           for x in yaml.safe_load(open(f"tests/{f}", encoding="utf-8"))["items"]} | set(DEV_QUESTIONS.values())
    assert set(QUESTIONS) <= dev
    assert len(provenance()) == len(kb_load.read("onion.yaml")["passages"]) + len(kb_load.read("onion_pk.yaml")["passages"]) == 27
