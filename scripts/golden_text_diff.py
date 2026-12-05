"""D-092 facts-unchanged proof: a reworded golden set may change reply wording only.

  python -m scripts.golden_text_diff [REF]     compare demo/golden/*.json on disk with REF (default origin/main)

Walks old and new JSON trees together. Keys in TEXT_KEYS (reply `text`, the s4 confirmation text and its button
titles) may change; any other difference (a fact, a button id, a key added or removed) is a non-text change. Inside
each text field the digit runs and the fact words (place and crop names, months, upar/neeche, the synthetic label) must
stay equal and in the same order, so no number or name can change or swap inside the wording.
Exit 1 on any non-text change or number difference.
"""
import calendar
import json
import re
import subprocess
import sys
from pathlib import Path

from app import render
from mandi.resolve import place_index

ROOT = Path(__file__).resolve().parent.parent
FILES = ("s1", "s2", "s3a", "s3b", "s3c", "s4", "s5")
TEXT_KEYS = {"text", "confirm_text_plan", "confirm_buttons_plan"}  # reply ids in "buttons" are facts, not text
DIGITS = re.compile(r"\d+")
_WORDS = {render.SYNTH, "upar", "neeche", "اوپر", "نیچے", *render.MONTHS["ur"], *calendar.month_abbr[1:],
          *(render.crop_name(c, lang) for c in render._crops() for lang in ("ru", "en", "ur")),
          *(n for row in place_index()[1].values() for n in row[1:3])}
FACT_WORDS = re.compile(r"(?<!\w)(" + "|".join(re.escape(w) for w in sorted(filter(None, _WORDS), key=len, reverse=True))
                        + r")(?!\w)", re.I)


def facts(value) -> tuple[list[str], list[str]]:
    """(digit runs, fact words) in order, from a text field (a string or a list of button titles)."""
    s = "\n".join(value) if isinstance(value, list) else str(value)
    return DIGITS.findall(s), [w.casefold() for w in FACT_WORDS.findall(s)]


def compare(old, new, path: str = "") -> tuple[int, list[str], list[str]]:
    """(text fields changed, non-text changes, number problems) between two golden trees."""
    if isinstance(old, dict) and isinstance(new, dict):
        changed, other, nums = 0, [], []
        for k in sorted(old.keys() | new.keys()):
            p = f"{path}.{k}" if path else k
            if k not in old or k not in new:
                other.append(f"{p}: key {'added' if k in new else 'removed'}")
            elif k in TEXT_KEYS:
                if isinstance(old[k], list) != isinstance(new[k], list) or (
                        isinstance(old[k], list) and len(old[k]) != len(new[k])):
                    other.append(f"{p}: {old[k]!r} -> {new[k]!r}")
                elif old[k] != new[k]:
                    changed += 1
                    if facts(old[k]) != facts(new[k]):
                        nums.append(f"{p}: facts {facts(old[k])} -> {facts(new[k])}")
            else:
                c, o, n = compare(old[k], new[k], p)
                changed, other, nums = changed + c, other + o, nums + n
        return changed, other, nums
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        changed, other, nums = 0, [], []
        for i, (a, b) in enumerate(zip(old, new, strict=True)):
            c, o, n = compare(a, b, f"{path}[{i}]")
            changed, other, nums = changed + c, other + o, nums + n
        return changed, other, nums
    return 0, ([] if old == new else [f"{path}: {old!r} -> {new!r}"]), []


def main(argv: list[str]) -> int:
    ref, bad = (argv[1] if len(argv) > 1 else "origin/main"), False
    for name in FILES:
        rel = f"demo/golden/{name}.json"
        old = json.loads(subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=ROOT, check=True,
                                        capture_output=True).stdout.decode("utf-8"))
        new = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        changed, other, nums = compare(old, new)
        bad |= bool(other or nums)
        print(f"{name}: {changed} text fields changed, {len(other)} non-text changes, "
              f"numbers and names {'identical' if not nums else 'DIFFERENT'}")
        for line in other + nums:
            print(f"  {line}")
    print("golden_text_diff: FAIL" if bad else "golden_text_diff: OK, only reply wording changed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
