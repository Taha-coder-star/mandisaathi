"""AI turn engine (11.2, D-054): stub tool call, timeout -> rule fallback, off-topic -> redirect, 429, caps. No network."""
import io
import json
import urllib.error
import urllib.request
from datetime import date

import pytest

from app import render, turn
from mandi.parse import parse

TODAY = date(2025, 12, 18)


def fc(name, **args):
    """One model response with a function call, in the shape gemini-flash-lite-latest returned live (2026-11-29)."""
    return {"candidates": [{"content": {"role": "model", "parts": [
        {"functionCall": {"name": name, "args": args, "id": f"call_{name}"}, "thoughtSignature": "sig"}]},
        "finishReason": "STOP"}]}


def text(s):
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": s}]}, "finishReason": "STOP"}]}


class FakeGemini:
    """urlopen stand-in: hands out the scripted responses (or raises the scripted exceptions) in order."""
    def __init__(self, monkeypatch, *script):
        self.script, self.reqs = list(script), []
        monkeypatch.setenv("GEMINI_API_KEY", "k-test")
        monkeypatch.setattr(urllib.request, "urlopen", self)

    def __call__(self, req, timeout=None):
        self.reqs.append((req, timeout, json.loads(req.data)))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return io.BytesIO(json.dumps(step).encode())


def run(msg, **kw):
    return turn.run(msg, parse(msg, TODAY), "ru", TODAY, **kw)


def test_turn_calls_a_stub_tool_then_answers_from_code(monkeypatch):
    """DONE (a): the model's tool call reaches the (stub) tool; the answer is re-resolved in code from raw spans."""
    seen = []
    stub = {"resolve_place": lambda raw: seen.append(raw) or {"status": "RESOLVED", "candidates": ["LAHORE"]}}
    http = FakeGemini(monkeypatch, fc("resolve_place", raw="lahore"),
                      fc("update_query", intent="PRICE_NOW", crop="pyaz", place="lahore"))
    t = run("lahore pyaz kitne ka", tools=stub)
    assert seen == ["lahore"]
    assert t.parsed["tool"] == {"name": "price_now", "args": {"crop": "ONION", "mandi": "LAHORE"}}
    assert t.trace == {"used": "llm", "calls": ["resolve_place", "update_query"]}
    assert t.framer is not None
    second = http.reqs[1][2]["contents"]  # the call echoed back unchanged (thoughtSignature kept), then the tool result
    assert second[1]["parts"][0]["thoughtSignature"] == "sig"
    assert second[2]["parts"][0]["functionResponse"] == {
        "name": "resolve_place", "response": {"status": "RESOLVED", "candidates": ["LAHORE"]}, "id": "call_resolve_place"}
    req, timeout, body = http.reqs[0]
    assert req.get_header("X-goog-api-key") == "k-test" and "k-test" not in req.full_url
    assert timeout == turn.TIMEOUT_S and body["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"


def test_tools_are_scoped_by_the_parsed_intent(monkeypatch):
    http = FakeGemini(monkeypatch, fc("out_of_scope"))
    run("pyaz ka rate")  # rules: PRICE_NOW, CLARIFY place
    decls = {d["name"]: d for d in http.reqs[0][2]["tools"][0]["functionDeclarations"]}
    assert set(decls) == {"resolve_crop", "resolve_place", "update_query", "out_of_scope"}  # nothing that writes
    assert decls["update_query"]["parameters"]["properties"]["intent"]["enum"] == ["PRICE_NOW"]


def test_model_cannot_invent_a_span_or_leave_the_scoped_intent(monkeypatch):
    FakeGemini(monkeypatch, fc("update_query", intent="PRICE_NOW", crop="pyaz", place="Lahore"))
    t = run("pyaz ka rate")  # "Lahore" is not in the message: dropped, so the reply still asks for the place
    assert t.parsed["outcome"] == "CLARIFY" and t.parsed["clarify_slot"] == "place" and t.framer is None
    FakeGemini(monkeypatch, fc("update_query", intent="FORECAST", crop="pyaz"))
    t = run("pyaz ka rate")
    assert t.trace["used"] == "fallback" and t.parsed == parse("pyaz ka rate", TODAY)


def test_forced_timeout_falls_back_to_the_rule_parse(monkeypatch):
    """DONE (b): timeout -> the rule result (here the place question); no framing."""
    FakeGemini(monkeypatch, TimeoutError("timed out"))
    t = run("pyaz ka rate")
    assert t.parsed == parse("pyaz ka rate", TODAY) and t.framer is None
    assert t.trace["used"] == "fallback" and t.trace["error"] == "timeout"


def test_timeout_without_a_rule_intent_gives_the_retry_reply(monkeypatch):
    FakeGemini(monkeypatch, urllib.error.URLError(TimeoutError()))
    t = run("lahore pyaz kitne ka")
    assert t.parsed is None and t.trace["error"] == "timeout"


@pytest.mark.parametrize("reply", [fc("out_of_scope"), text("Here is your essay: ...")])
def test_off_topic_gets_the_scope_redirect(monkeypatch, reply):
    """DONE (c): out_of_scope, or free text (scope guard), -> the redirect; model text is never used."""
    FakeGemini(monkeypatch, reply)
    t = run("essay likh do")
    assert t.parsed == turn.OUT_OF_SCOPE and t.framer is None


def test_429_switches_to_rule_only_for_ten_minutes(monkeypatch):
    now = [1000.0]
    clock = lambda: now[0]  # noqa: E731
    http = FakeGemini(monkeypatch, urllib.error.HTTPError("u", 429, "Too Many", {}, None))
    assert run("pyaz ka rate", clock=clock).trace["error"] == "HTTP 429"
    now[0] += turn.RULE_ONLY_S - 1
    t = run("pyaz ka rate", clock=clock)
    assert t.trace == {"used": "rule_only"} and len(http.reqs) == 1
    now[0] += 2
    http.script.append(fc("out_of_scope"))
    assert run("pyaz ka rate", clock=clock).trace["used"] == "llm"


def test_at_most_three_model_calls(monkeypatch):
    http = FakeGemini(monkeypatch, *[fc("resolve_crop", raw="pyaz")] * 5)
    t = run("pyaz ka rate")
    assert len(http.reqs) == turn.MAX_ITER and t.trace["error"] == "iteration cap"


def test_turn_budget_caps_each_call_and_the_turn(monkeypatch):
    now = [0.0]

    def slow(raw):
        now[0] += 5.0  # each step eats 5 s of the 12 s turn
        return {"status": "UNKNOWN", "candidates": []}
    http = FakeGemini(monkeypatch, *[fc("resolve_crop", raw="pyaz")] * 3)
    t = run("pyaz ka rate", tools={"resolve_crop": slow}, clock=lambda: now[0])
    assert [r[1] for r in http.reqs] == [8.0, 7.0, 2.0]
    assert t.trace["used"] == "fallback"


def test_clean_parse_and_no_key_never_call_the_model(monkeypatch):
    http = FakeGemini(monkeypatch)
    assert run("Lahore mein pyaz ka rate").trace == {"used": "rule"}
    monkeypatch.delenv("GEMINI_API_KEY")
    assert run("essay likh do").parsed["outcome"] == "OUT_OF_SCOPE"
    assert http.reqs == []


def test_framing_goes_through_compose_and_its_validator(monkeypatch):
    http = FakeGemini(monkeypatch, fc("update_query", intent="PRICE_NOW", crop="pyaz", place="lahore"),
                      text("Main do minute mein bataata hoon."), text("Main AI madadgaar hoon, ye raha rate."))
    t = run("lahore pyaz kitne ka")
    facts = render.unknown("ru")
    reply, v = render.compose(facts, t.framer(facts), set())
    assert reply.text == f"Main AI madadgaar hoon, ye raha rate.\n{facts.text}"
    assert v["used"] == "llm" and len(v["attempts"]) == 2  # 'do' (a number word) rejected once, then regenerated
    assert "tools" not in http.reqs[1][2] and "rejected" in http.reqs[2][2]["contents"][0]["parts"][0]["text"]


def test_429_on_an_off_topic_message_keeps_the_scope_redirect(monkeypatch):
    """Rule-only means the no-LLM reply: scenario 5d stays the redirect, not 'dobara poochein', during the window."""
    http = FakeGemini(monkeypatch, urllib.error.HTTPError("u", 429, "Too Many", {}, None))
    assert run("Fertilizer kab daalun?").parsed["outcome"] == "OUT_OF_SCOPE"
    t = run("essay likh do")
    assert t.trace == {"used": "rule_only"} and t.parsed["outcome"] == "OUT_OF_SCOPE" and len(http.reqs) == 1


def test_any_unexpected_error_falls_back(monkeypatch):
    FakeGemini(monkeypatch, RuntimeError("boom"))
    t = run("pyaz ka rate")
    assert t.parsed == parse("pyaz ka rate", TODAY) and t.trace["error"] == "bad response: RuntimeError"
