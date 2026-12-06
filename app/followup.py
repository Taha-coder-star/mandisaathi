"""Follow-ups from the stored question (task 14.2, RFC C7; file 06 §4.1 + §5, file 10 scenario 3, file 09 R-04;
DECISIONS.md D-064). Pure: no DB, no LLM.

A follow-up changes one part of the farmer's stored question (app/state.py): "aur tamatar?" (crop switch), "Multan ka?"
(place switch), "Lahore ka bhi" (place add), "nahi, 80 mann" (correction), "agle hafte?" (horizon), "2 number wali ..."
(a position in the latest list), the bag weight after the bori question. The caller parses the message (with any
position span cut out by `find_ref`) and passes its own intent word and slots; `merge` turns them into state patches and
builds the tool call from the state after them, with the parser's own clarify and tool rules.

Rules (file 06 §4.1, SPEC §2.4):
- no intent word → the stored intent, and no intent patch; an intent word ("agle hafte?", "aaj ka rate?") is stored;
- a position reference stores only crop / quantity / horizon, never intent or place, so after "2 number wali mandi ka
  agle hafte ka andaza?" (3b) the stored question is still WHERE_TO_SELL and "nahi, 100 bori" (3c) re-runs F2. The word
  decides the tool (D-045): an intent word "rate" → PRICE_NOW, a horizon → FORECAST, otherwise ("tafseel") the F2 detail
  card when the stored question is WHERE_TO_SELL (best_mandis with `mandi`), else PRICE_NOW;
- "nahi" / "no" first → op correct; "bhi" / "also" with a place → op add: PRICE_NOW / FORECAST answer one block per mandi,
  WHERE_TO_SELL the added mandi's detail card (D-064 Q6);
- a bori without weight is stored with value_kg null (F2 waits, the caller asks [50 kg][100 kg][Doosra]); while that
  question is open (`bori_open`), a bare weight ("50 kg", "60") is the bag weight;
- an alert with its own number but no crop or mandi ("agar 2400 se upar chala jaye to message karna",
  "isay 1500 se neeche kar do") takes them from the stored question (D-073): alert_action SET_THRESHOLD after an alert
  question when both come from it, SUBSCRIBE otherwise (after another question, or with a crop / mandi switch). The
  caller asks the usual opt-in question, and alerts.subscribe replaces the old number. An alert needs its own number: a
  message without one ("aur aloo?" after an alert) is not an alert follow-up, and neither is one with a position; "bhi"
  with a mandi is that mandi only (no place add for alerts).
"""
from datetime import datetime
from typing import NamedTuple

from app import render
from app.state import apply
from mandi.gazetteer import norm
from mandi.gazetteer import read as read_gazetteer
from mandi.normalise import quantity as norm_quantity
from mandi.parse import _clarify, _tool
from mandi.resolve import resolve_place


def _n(*words: str) -> set[str]:
    return {norm(w) for w in words}


_NUM = {str(i): i for i in range(1, 10)} | {norm(w): n for w, n in (
    ("ek", 1), ("aik", 1), ("one", 1), ("ایک", 1), ("do", 2), ("two", 2), ("دو", 2), ("teen", 3), ("three", 3), ("تین", 3))}
_ORD = {norm(w): n for ws, n in (("pehli pehla pahli pahla first پہلی پہلا", 1),
                                  ("doosri doosra dusri dusra dosri second دوسری دوسرا", 2),
                                  ("teesri teesra tisri tesri third تیسری تیسرا", 3)) for w in ws.split()}
_NUMBER = _n("number", "nambar", "nmbr", "نمبر")  # "number 2"; after a number also "no" ("2 no wali")
_WALI = _n("wali", "wala", "wale", "vali", "vala", "one", "والی", "والا", "والے")
_MANDI = _n("mandi", "منڈی")
_DETAIL = _n("tafseel", "tafsil", "tafseelat", "hisaab", "hisab", "تفصیل", "حساب")
_NO = _n("nahi", "nahin", "nhi", "nai", "no", "نہیں")
_ALSO = _n("bhi", "also", "too", "بھی")
TOOL_INTENTS = ("PRICE_NOW", "FORECAST", "WHERE_TO_SELL", "OUTLOOK")  # ALERT follow-ups: only with their own number
BAG_KG = (1, 200)  # a plausible bag weight in kg; anything else is not read as the answer to the bori question


class Ref(NamedTuple):
    position: int
    raw: str   # the farmer's words for the position ("2 number")
    rest: str  # the message without the reference words, for the parser ("ka agle hafte ka andaza?")


class Followup(NamedTuple):
    parsed: dict          # parse shape (intent of the tool, slots from the state after, tool, outcome, clarify_slot)
    patches: list[dict]   # what to store (app.state.apply), source chosen by the caller
    bori: dict | None     # {"count", "bag_kg", "kg"} when this turn answered the bori question (render.bori_echo)


def find_ref(text: str) -> Ref | None:
    """A list position: "2 number wali (mandi)", "number 3", "pehli wali", "doosri wali", "the second one", Urdu script.
    A bare ordinal is not one ("doosri mandi" = another mandi, the [Doosri mandi] button; "pehle wala" = undo)."""
    words = text.split()
    toks = [norm(w) for w in words]
    for i, t in enumerate(toks[:-1]):
        nxt = toks[i + 1]
        if t in _NUM and (nxt in _NUMBER or nxt == "no"):
            pos = _NUM[t]
        elif t in _NUMBER and nxt in _NUM:
            pos = _NUM[nxt]
        elif t in _ORD and nxt in _WALI:
            pos = _ORD[t]
        elif t in "123" and len(t) == 1 and nxt in _WALI - {"one"}:  # "3 wali ki tafseel"; "50 wali bori" is a quantity
            pos = int(t)
        else:
            continue
        j = i + 2
        while j < len(toks) and j < i + 4 and toks[j] in _WALI | _MANDI:
            j += 1
        raw = " ".join(w.strip("?,.!؟،") for w in words[i:i + 2])
        return Ref(pos, raw, " ".join(words[:i] + words[j:]))
    return None


def find_named(text: str, shown: list[str]) -> tuple[Ref, str] | None:
    """"Sahiwal ki tafseel", "Faisalabad ka hisaab": a detail word and a mandi of the latest list (`shown`, best first)
    -> (that position, the mandi). The mandi nearest the detail word wins when a pasted list names several. A mandi
    not in the list is not a position (the normal place-add / scope reply)."""
    words = text.split()
    toks = [norm(w) for w in words]
    d = next((i for i, t in enumerate(toks) if t in _DETAIL), None)
    if d is None:
        return None
    best = None
    for i in range(len(toks)):
        for n in (1, 2):
            if not toks[i:i + n] or "" in toks[i:i + n]:
                continue
            r = resolve_place(" ".join(toks[i:i + n]))
            if r.status == "RESOLVED" and r.ids[0] in shown:
                dist = min(abs(i - d), abs(i + n - 1 - d))
                if best is None or dist < best[0]:
                    best = (dist, i, n, r.ids[0])
    if best is None:
        return None
    _, i, n, m = best
    raw = " ".join(w.strip("?,.!؟،") for w in words[i:i + n])
    return Ref(shown.index(m) + 1, raw, " ".join(words[:i] + words[i + n:])), m


def ops(text: str) -> tuple[bool, bool]:
    """(correction: the message starts with "nahi" / "no", addition: it says "bhi" / "also")."""
    toks = norm(text).split()
    return bool(toks) and toks[0] in _NO, any(t in _ALSO for t in toks)


def bag_weight(text: str) -> int | None:
    """The answer to "Ek bori kitne kg ki hai?": a whole number of kg, typed bare or with kg ("60", "50 kg")."""
    q = norm_quantity(text)
    if q is None or q.unit not in ("KG", "NONE") or q.value is None or q.value != int(q.value):
        return None
    return int(q.value) if BAG_KG[0] <= q.value <= BAG_KG[1] else None


def tap_text(button_id: str) -> str | None:
    """A reply-button tap as the words it stands for, so it takes the text path (14.2, D-064 Q3). None: the caller
    handles it (BAG_OTHER, OTHER_MANDI, REF:*, ALERT, TRANSPORT, the 13.2 VC_* confirm)."""
    fixed = {"BAG_50": "50 kg", "BAG_100": "100 kg", "DETAIL_1": "1 number wali ki tafseel",
             "F1": "agle 1 din ka andaza", "F2": "kahan bechoon"}  # the parser has no "agle din" (D-064 gap)
    if button_id in fixed:
        return fixed[button_id]
    kind, _, value = button_id.partition(":")
    if kind == "CROP" and value in read_gazetteer()["crops"]:
        return render.crop_name(value, "ru")
    if kind == "PLACE":
        try:
            return render.place_name(value, "ru")
        except KeyError:
            return None
    return None


def _value(state: dict, slot: str):
    return (state.get(slot) or {}).get("value")


def merge(intent: str | None, slots: dict, state: dict, text: str, now: datetime, *, ref: Ref | None = None,
          ref_mandi: str | None = None, bori_open: bool = False, direction: str | None = None,
          threshold: int | None = None) -> Followup | None:
    """The turn as a follow-up of the stored question, or None (not one: the caller answers the parse as it is).
    intent: the message's own intent word (None when the parser found none); slots: its parse slots (parse shape);
    text: the whole message (for "nahi" / "bhi" / a bag weight); ref + ref_mandi: a position the caller resolved;
    direction + threshold: an ALERT message's own (the parse's set_alert args, else None)."""
    stored = _value(state, "intent")
    if stored is None or isinstance(slots["crop"], list) or intent in ("HELP", "STOP"):
        return None
    if intent == "ALERT" and (ref is not None or threshold is None or direction is None):
        return None  # an alert follow-up carries its own number and direction; a position is not read for alerts
    crops = read_gazetteer()["crops"]
    if (slots["crop"] and slots["crop"]["id"] not in crops) or (slots["place"] or {}).get("status") == "OUT_OF_COVERAGE":
        return None  # out of coverage / unknown crop: the normal reply says so
    correct, add = ops(text)
    old_q = _value(state, "quantity") or {}
    bori_open = bori_open and old_q.get("unit") == "BORI" and old_q.get("value_kg") is None
    bag = bag_weight(text) if bori_open and intent is None and ref is None else None
    if not (ref or bag or any(slots.values()) or intent in (*TOOL_INTENTS, "ALERT")):
        return None  # "theek hai", "shukriya": nothing to follow up ("aur andaza?", "rate?" are: the stored question, D-070)
    msg_crop = [slots["crop"]["id"]] if slots["crop"] else []
    if intent is not None and not (ref or add) and msg_crop and _clarify(
            intent, msg_crop, slots["place"], slots["quantity"], slots["horizon"]) is None:
        return None  # a complete new question

    if ref is not None:
        h = slots["horizon"]
        tool_intent = "PRICE_NOW" if intent == "PRICE_NOW" else "FORECAST" if intent == "FORECAST" or (
            h and h["kind"] == "DAYS") else "DETAIL" if stored == "WHERE_TO_SELL" else "PRICE_NOW"
    else:
        tool_intent = intent or stored
    ti = "WHERE_TO_SELL" if tool_intent == "DETAIL" else tool_intent
    if ti not in TOOL_INTENTS and not (ti == "ALERT" and intent == "ALERT"):
        return None

    patches, op = [], "correct" if correct else "set"
    if intent is not None and ref is None and not (intent == "ALERT" and stored == "ALERT"):  # a new number: no patch
        patches.append({"slot": "intent", "op": "set", "raw": None, "value": intent})
    if slots["crop"]:
        patches.append({"slot": "crop", "op": op, "raw": slots["crop"]["raw"], "value": slots["crop"]["id"]})
    place = slots["place"]
    added = None
    if ti == "ALERT":
        add = False  # "Lahore mein bhi … batana": an alert is on the mandi named, never on the stored one too (D-073)
    if ref is None and place and place["status"] == "RESOLVED":
        mandis = list(resolve_place(place["raw"]).mandi_ids) or [place["canonical"]]
        role = "ORIGIN" if ti == "WHERE_TO_SELL" else "MANDI"
        patches.append({"slot": "place", "op": "add" if add else op, "raw": place["raw"],
                        "value": {"canonical": place["canonical"], "status": "RESOLVED", "role": role, "mandi_ids": mandis}})
        added = place["canonical"] if add else None
    bori, q = None, slots["quantity"]
    if bag:
        kg = old_q["value"] * bag
        patches.append({"slot": "quantity", "op": "correct", "raw": state["quantity"]["raw"],
                        "value": {**old_q, "value_kg": kg, "bag_kg": bag}})
        bori = {"count": old_q["value"], "bag_kg": bag, "kg": kg}
    elif q and q.get("value") is not None:  # a bori without weight is stored too: value_kg null keeps F2 waiting (SPEC §2.4)
        patches.append({"slot": "quantity", "op": op, "raw": q.get("raw"),
                        "value": {"value": q["value"], "unit": q["unit"], "value_kg": q["value_kg"]}})
    h = slots["horizon"]
    if h and h["kind"] != "AMBIGUOUS":
        patches.append({"slot": "horizon", "op": "set", "raw": None, "value": h})

    after = apply(state, patches, "text", now)  # provenance does not matter here; the caller applies with its source
    crop_id, pl, qv = _value(after, "crop"), _value(after, "place"), _value(after, "quantity")
    if ref is not None and tool_intent != "DETAIL":
        p_slot = {"raw": ref.raw, "canonical": ref_mandi, "status": "RESOLVED", "role": "MANDI"}
    elif ref is None and place and place["status"] != "RESOLVED":
        p_slot = place  # an ambiguous / unknown place in this message: the parser's question asks about it
    elif pl:  # an alert watches the stored place as a mandi, whatever its role was (an F2 origin is a mandi too)
        role = "MANDI" if ti == "ALERT" else pl["role"]
        p_slot = {"raw": after["place"]["raw"], "canonical": pl["canonical"], "status": "RESOLVED", "role": role}
    else:
        p_slot = None
    s = {"crop": {"raw": after["crop"]["raw"], "id": crop_id} if crop_id else None, "place": p_slot,
         "quantity": {"raw": after["quantity"]["raw"], **qv} if qv else None,
         "horizon": h if h and h["kind"] == "AMBIGUOUS" else _value(after, "horizon")}
    crop_ids = [crop_id] if crop_id else []
    clarify = _clarify(ti, crop_ids, s["place"], s["quantity"], s["horizon"])
    tool = None if clarify else _tool(ti, crop_ids, s["place"], s["quantity"], s["horizon"], direction, threshold)
    if tool is not None:
        if tool_intent == "DETAIL" or (added and ti == "WHERE_TO_SELL"):
            tool = {**tool, "args": {**tool["args"], "mandi": ref_mandi if ref else added}}
        elif added and ti in ("PRICE_NOW", "FORECAST") and len(pl["mandi_ids"]) > 1:
            tool = [{**tool, "args": {**tool["args"], "mandi": m}} for m in pl["mandi_ids"]]
    parsed = {"intent": ti, "slots": s, "tool": tool, "outcome": "CLARIFY" if clarify else "ANSWER",
              "clarify_slot": clarify}
    if ti == "ALERT":
        # a new number for the same alert; a switched crop or mandi is a new subscription (alerts.subscribe keys on them)
        parsed["alert_action"] = "SET_THRESHOLD" if stored == "ALERT" and not (slots["crop"] or slots["place"]) else "SUBSCRIBE"
    return Followup(parsed, patches, bori)
