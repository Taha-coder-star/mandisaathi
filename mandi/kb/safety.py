"""Safety tagger (D-093 K0): a text that names a chemical or gives a dose must never be served as advice.

Pure functions over data/crop_kb/safety_lexicon.yaml. "spray/mix/dose" alone do not tag (see the lexicon's `rule`).
"""
import functools
import re
from pathlib import Path

import yaml

_PATH = Path(__file__).resolve().parents[2] / "data" / "crop_kb" / "safety_lexicon.yaml"


def _norm(text: str) -> str:
    return " " + re.sub(r"[^\w]+", " ", text.lower()).strip() + " "


@functools.cache
def _lex() -> tuple[tuple[str, ...], re.Pattern, tuple[str, ...]]:
    d = yaml.safe_load(_PATH.read_text(encoding="utf-8"))
    return (tuple(_norm(w) for w in d["active_ingredients"]), re.compile(d["unit_regex"]),
            tuple(_norm(w) for w in d["treatment_intent"]))


def is_safety(text: str) -> bool:
    chems, unit, _ = _lex()
    return bool(unit.search(text.lower())) or any(c in _norm(text) for c in chems)


def treatment_intent(text: str) -> bool:
    return any(w in _norm(text) for w in _lex()[2])
