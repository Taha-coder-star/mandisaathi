"""AI turn engine, the only LLM caller (C5, task 11.2; RFC §1 p3, §9, §13; file 05 §7 D9; DECISIONS.md D-054).

Runs only when the rule parse is incomplete (CLARIFY) or found no intent (OTHER). The model sees the message and an
intent-scoped set of strict tools. Lookups (`resolve_crop`, `resolve_place`) answer it; it finishes with `update_query`
(raw spans copied from the message, re-resolved in code by `parse.from_spans`) or `out_of_scope`. At most MAX_ITER
model calls, TIMEOUT_S per call, TURN_S per turn (framing included). Text without a tool call never reaches the farmer:
it is the scope redirect. Any failure falls back to the rule parse, or to `render.retry` when the rules found no
intent; HTTP 429 switches the worker to rule-only for RULE_ONLY_S. The framing sentence goes through render.compose.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import NamedTuple

from app.privacy import real_user_mode
from mandi.gazetteer import norm
from mandi.parse import SPAN_INTENTS, from_spans
from mandi.resolve import resolve_crop, resolve_place

log = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_DEFAULT = "gemini-flash-latest"  # file 05 P1; GEMINI_MODEL overrides (VM: gemini-flash-lite-latest, D-035)
TIMEOUT_S = 8.0      # per model call (RFC §13)
TURN_S = 12.0        # per turn, routing + framing (RFC §13)
PHONE = re.compile(r"\+?\d(?:[\s-]?\d){9,}")  # 10+ digits: a phone number, never a quantity, rate or date (17.4)
MAX_ITER = 3         # model calls in the tool loop (RFC §1)
RULE_ONLY_S = 600.0  # after a 429 (RFC §13, file 09 R-26)

# shortcut: per-process flag; one worker container today (docker-compose.yml), move to the DB if workers scale out
_rule_only_until = 0.0

OUT_OF_SCOPE = {"intent": "OTHER", "slots": {"crop": None, "place": None, "quantity": None, "horizon": None},
                "tool": None, "outcome": "OUT_OF_SCOPE", "clarify_slot": None}

ROUTE_PROMPT = (
    "You route one WhatsApp message from a Punjab farmer for MandiSaathi, a mandi crop price service. Use tools only. "
    "Usually call update_query at once; use resolve_crop or resolve_place only when you cannot tell which words are a "
    "crop or a place (every reply costs the farmer seconds). update_query: copy the farmer's own words for crop, "
    "place, quantity and time, and leave out anything they did not say; never invent, translate or convert a name or "
    "number. Call out_of_scope when the message is not about mandi "
    "rates, a price forecast, where to sell, or a harvest-month outlook (for example farming advice, weather, chat).")
FRAME_PROMPT = (
    "You are MandiSaathi, an AI assistant for Punjab farmers. Write ONE short, friendly sentence in {lang} that goes "
    "before the answer the user gives you and says you are an AI assistant. Never write a digit, a number word, a "
    "price, a date, a place or crop name, a promise or advice. Plain text, one line.")
LANG = {"ru": "Roman Urdu (Urdu in Latin letters)", "ur": "Urdu script", "en": "English"}


class LLMError(Exception):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


class Turn(NamedTuple):
    parsed: dict | None  # the parse to answer from; None -> render.retry (no usable answer)
    framer: Callable | None  # facts Reply -> framing callable for render.compose; None -> template only
    trace: dict  # {"used": rule|rule_only|llm|fallback, "calls": [tool names], "error": str} (logged, no text)


def _post(body: dict, timeout: float) -> dict:
    """Model adapter (Gemini free tier, FYP-I). The key goes in a header; vendor error bodies are never kept."""
    model = os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT
    req = urllib.request.Request(GEMINI_URL.format(model=model), data=json.dumps(body).encode(), method="POST",
                                 headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise LLMError(f"HTTP {e.code}", e.code) from None
    except OSError as e:  # URLError, TimeoutError, connection errors
        raise LLMError("timeout" if isinstance(getattr(e, "reason", e), TimeoutError) else "network") from None
    except ValueError:
        raise LLMError("bad json") from None


def _call(body: dict, deadline: float, clock: Callable[[], float]) -> dict:
    global _rule_only_until
    left = deadline - clock()
    if left <= 0.5:
        raise LLMError("turn budget")
    try:
        return _post(body, min(TIMEOUT_S, left))
    except LLMError as e:
        if e.status == 429:
            _rule_only_until = clock() + RULE_ONLY_S
            log.warning("LLM 429: rule-only for %d s", RULE_ONLY_S)
        raise


def _lookup(r) -> dict:
    return {"status": r.status, "candidates": list(r.ids)}


LOOKUPS: dict[str, Callable[..., dict]] = {
    "resolve_crop": lambda raw: _lookup(resolve_crop(raw)),
    "resolve_place": lambda raw: _lookup(resolve_place(raw)),
}


def _decls(tools: dict, intents: list[str]) -> list[dict]:
    span = {"type": "string", "description": "the farmer's words, copied exactly"}
    out = [{"name": n, "description": f"Look up a {n.split('_')[1]} name the farmer wrote.",
            "parameters": {"type": "object", "properties": {"raw": span}, "required": ["raw"]}} for n in tools]
    out.append({"name": "update_query", "description": "Final step: the farmer's request as words from the message.",
                "parameters": {"type": "object", "required": ["intent"], "properties": {
                    "intent": {"type": "string", "enum": intents}, "crop": span, "place": span,
                    "quantity": span, "horizon": {**span, "description": "time words, e.g. 'agle hafte', a month"}}}})
    out.append({"name": "out_of_scope", "description": "Final step when the message is not about mandi prices.",
                "parameters": {"type": "object", "properties": {}}})
    return out


def _framer(lang: str, deadline: float, clock: Callable[[], float]) -> Callable:
    def framer(facts) -> Callable:
        def framing(reasons: list[str] | None) -> str | None:
            ask = facts.text if not reasons else f"{facts.text}\n\nYour last sentence was rejected for: {', '.join(reasons)}"
            r = _call({"systemInstruction": {"parts": [{"text": FRAME_PROMPT.format(lang=LANG[lang])}]},
                       "contents": [{"role": "user", "parts": [{"text": ask}]}],
                       "generationConfig": {"temperature": 0}}, deadline, clock)
            return "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"]).strip() or None
        return framing
    return framer


def mask(text: str) -> str:
    """File 07 §3: phone numbers are never sent to the LLM. Only the model-bound copy is masked; the rule parse, STOP and
    the stored text see the farmer's words as sent."""
    return PHONE.sub("[number]", text)


def wanted(parsed: dict) -> bool:
    """RFC §9 L1: only when the rule parse is incomplete or found no intent, and a model is configured."""
    return bool(os.environ.get("GEMINI_API_KEY")) and not real_user_mode() and (
        parsed["intent"] == "OTHER" or (parsed["outcome"] == "CLARIFY" and parsed["intent"] in SPAN_INTENTS))


def run(text: str, parsed: dict, lang: str, today, tools: dict | None = None,
        clock: Callable[[], float] = time.monotonic) -> Turn:
    """One farmer turn after the rule parse. `tools` replaces the lookup registry (tests inject stubs)."""
    if not wanted(parsed):
        return Turn(parsed, None, {"used": "rule"})
    fallback = None if parsed["intent"] == "OTHER" else parsed  # the rules found no intent: nothing usable
    if clock() < _rule_only_until:  # rule-only = exactly the no-LLM reply, incl. the scope redirect for OTHER
        return Turn(parsed, None, {"used": "rule_only"})
    deadline, tools = clock() + TURN_S, LOOKUPS if tools is None else tools
    intents = list(SPAN_INTENTS) if parsed["intent"] == "OTHER" else [parsed["intent"]]  # tools chosen in code
    body = {"systemInstruction": {"parts": [{"text": ROUTE_PROMPT}]}, "tools": [{"functionDeclarations": _decls(tools, intents)}],
            "toolConfig": {"functionCallingConfig": {"mode": "ANY"}}, "generationConfig": {"temperature": 0}}
    contents, calls, n_text = [{"role": "user", "parts": [{"text": mask(text)}]}], [], norm(text)
    try:
        for _ in range(MAX_ITER):
            content = _call({**body, "contents": contents}, deadline, clock)["candidates"][0]["content"]
            fcs = [p["functionCall"] for p in content.get("parts", []) if "functionCall" in p]
            if not fcs:  # scope guard: the model never answers in free text
                return Turn(OUT_OF_SCOPE, None, {"used": "llm", "calls": calls + ["(text)"]})
            replies = []
            for fc in fcs:
                name, args = fc["name"], fc.get("args") or {}
                calls.append(name)
                if name == "out_of_scope":
                    return Turn(OUT_OF_SCOPE, None, {"used": "llm", "calls": calls})
                if name == "update_query":
                    if args.get("intent") not in intents:
                        raise ValueError("intent outside the scoped set")
                    spans = {k: v for k in ("crop", "place", "quantity", "horizon")
                             if isinstance(v := args.get(k), str) and norm(v) and norm(v) in n_text}  # said, not invented
                    p = from_spans(args["intent"], **spans, now=today)
                    framer = _framer(lang, deadline, clock) if p["outcome"] == "ANSWER" else None
                    return Turn(p, framer, {"used": "llm", "calls": calls})
                try:
                    out = tools[name](**args) if name in tools else {"error": "no such tool"}
                except TypeError:
                    out = {"error": "bad arguments"}
                replies.append({"functionResponse": {"name": name, "response": out, **({"id": fc["id"]} if "id" in fc else {})}})
            contents += [content, {"role": "user", "parts": replies}]
        err = "iteration cap"
    except LLMError as e:
        err = str(e)
        if e.status == 429:
            fallback = parsed
    except Exception as e:  # never raise to the worker: a retried job would spend free-tier quota again
        err = f"bad response: {type(e).__name__}"
    log.info("LLM turn fell back (%s) after %s", err, calls)
    return Turn(fallback, None, {"used": "fallback", "calls": calls, "error": err})
