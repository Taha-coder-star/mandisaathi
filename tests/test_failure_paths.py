"""Task 17.1 DONE check: channel failure paths (RFC file 08 §4, §13; file 09 R-25 / R-26; DECISIONS.md D-076).

One test per injected fault, end to end through handlers.handle_turn and worker.run_one on a throwaway database, with the
WhatsApp gateway stubbed. Replies are compared with the constants exactly. gateway.notify_team is replaced by a recorder,
so no team text goes through the stub (or the network).
"""
import urllib.error
import urllib.request
from datetime import timedelta

import psycopg
import pytest

from app import gateway, handlers, render, speech, turn
from app import state as qstate
from app.migrate import migrate
from app.worker import MAX_ATTEMPTS, run_one
from tests.test_handlers import ENC_KEY, NUMBER, StubGateway, outbound, seed_turn
from tests.test_speech import Providers, _speechlike, ogg

RETRY = f"{render.RETRY_TEXT}\n{render.SYNTH}"  # render.retry("ru"): every reply carries the synthetic-data line
ASK_PLACE = render.clarify("place", "ru").text  # the rule reply to "aloo ka rate" (no place yet)
NOW = timedelta(0)  # backoff: retry at once


@pytest.fixture
def url(db, monkeypatch):
    migrate(db)
    monkeypatch.setenv("WA_NUMBER_ENC_KEY", ENC_KEY)
    return db


@pytest.fixture
def conn(url):
    with psycopg.connect(url, autocommit=True) as c:
        yield c


@pytest.fixture
def team(monkeypatch):
    texts = []
    monkeypatch.setattr(gateway, "notify_team", lambda text: texts.append(text) or 1)
    return texts


class SeqGateway(StubGateway):
    """StubGateway whose sends return (or raise) the given results in order; the last one repeats."""
    def __init__(self, monkeypatch, *results):
        super().__init__(monkeypatch)
        self.results = list(results)

    def _send(self, to, body):
        self.sends.append((to, body))
        r = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(r, BaseException):
            raise r
        return f"{r}.{len(self.sends)}"  # outbound wamid is UNIQUE


def drain(conn):
    """Run the turn job until nothing is runnable, as the worker does (backoff elapsed at once)."""
    while run_one(conn, backoff=lambda attempt: NOW, on_dead=handlers.on_dead_turn) is not None:
        pass


def job_row(conn, job_id):
    return conn.execute("SELECT status, attempts FROM job WHERE id = %s", (job_id,)).fetchone()


def outbox(conn, job_id):
    return conn.execute("SELECT seq, status, body->>'text' FROM outbound_message WHERE job_id = %s ORDER BY seq",
                        (job_id,)).fetchall()


def test_both_stt_fail(conn, monkeypatch, tmp_path, team):
    """A: both STT providers fail → FAILED_TEXT once, no LLM, one team alert per 10 min."""
    gw = StubGateway(monkeypatch)
    p = Providers(monkeypatch, scribe=speech.STTError("timeout"), gemini=speech.STTError("HTTP 503"))
    src = ogg(tmp_path, _speechlike(4), "src")
    monkeypatch.setattr(gateway, "download_media", lambda mid: (tmp_path / "dl.ogg").write_bytes(open(src, "rb").read())
                        and str(tmp_path / "dl.ogg"))
    llm = []
    monkeypatch.setattr(turn, "run", lambda *a, **k: llm.append(a))

    handlers.handle_turn(conn, seed_turn(conn, mtype="audio"))
    assert gw.sends == [(NUMBER, speech.FAILED_TEXT)]
    assert [c[0] for c in p.calls] == ["scribe", "gemini"]
    assert team == ["MandiSaathi: STT both failed"] and llm == []

    handlers.handle_turn(conn, seed_turn(conn, mtype="audio"))  # a second failure inside 10 min: no second alert
    assert gw.sends == [(NUMBER, speech.FAILED_TEXT)] * 2 and len(team) == 1


def test_send_retry_delivers_once(conn, monkeypatch, team):
    """B: 429/5xx twice, then accepted → one 'sent' row with the normal reply, attempts 3."""
    gw = SeqGateway(monkeypatch, gateway.SendRetryable("HTTP 503"), gateway.SendRetryable("HTTP 429"), "wamid.OUT")
    job = seed_turn(conn)
    drain(conn)
    assert job_row(conn, job.id) == ("done", 3)
    assert outbox(conn, job.id) == [(handlers.REPLY_SEQ, "sent", ASK_PLACE)]
    assert gw.sends == [(NUMBER, ASK_PLACE)] * 3 and team == []


def test_send_down_dead_letters(conn, monkeypatch, team):
    """C: every send retryable → dead after MAX_ATTEMPTS; the fallback is tried once and its failure swallowed."""
    gw = SeqGateway(monkeypatch, gateway.SendRetryable("HTTP 503"))
    job = seed_turn(conn)
    drain(conn)  # no exception reaches the caller
    assert job_row(conn, job.id) == ("dead", MAX_ATTEMPTS)
    assert gw.sends == [(NUMBER, ASK_PLACE)] * MAX_ATTEMPTS + [(NUMBER, RETRY)]
    assert outbox(conn, job.id) == []  # a refused send leaves no row: nothing to resend, no duplicate
    assert team == [f"MandiSaathi: job {job.id} (turn) dead-lettered"]
    assert run_one(conn, backoff=lambda attempt: NOW, on_dead=handlers.on_dead_turn) is None  # never claimed again


@pytest.mark.parametrize("case", ["fresh", "ambiguous", "outside_window"])
def test_poison_turn_gets_fallback(conn, monkeypatch, team, case):
    """D: the handler raises every time → dead; RETRY_TEXT once at FALLBACK_SEQ. No fallback when a reply may have gone
    out (a 'pending' ambiguous row: no blind resend) or when the 24 h window has closed."""
    gw = StubGateway(monkeypatch)

    def poison(*a, **k):
        raise RuntimeError("poison")
    monkeypatch.setattr(qstate, "load", poison)
    job = seed_turn(conn)
    if case == "ambiguous":
        conn.execute("INSERT INTO outbound_message (job_id, seq, user_key, body, status) VALUES (%s, %s, %s, '{}', 'pending')",
                     (job.id, handlers.REPLY_SEQ, job.user_key))
    if case == "outside_window":
        conn.execute("UPDATE wa_user SET last_inbound_at = now() - interval '25 hours'")
        conn.execute("UPDATE inbound_event SET received_at = now() - interval '25 hours'")
    drain(conn)
    assert job_row(conn, job.id) == ("dead", MAX_ATTEMPTS)
    assert team == [f"MandiSaathi: job {job.id} (turn) dead-lettered"]
    if case == "fresh":
        assert gw.sends == [(NUMBER, RETRY)]
        assert outbound(conn, job.id, handlers.FALLBACK_SEQ) == ("sent", "wamid.OUT", RETRY, None)
        handlers.on_dead_turn(conn, job)  # a second call (re-run hook) finds the row sent: no resend
        assert gw.sends == [(NUMBER, RETRY)]
    else:
        assert gw.sends == [] and outbound(conn, job.id, handlers.FALLBACK_SEQ) is None


def test_llm_429_rule_only(conn, monkeypatch, team):
    """E: a CLARIFY-type message wants the LLM; Gemini answers 429 → the rule reply (the place question), and for the next
    10 min no LLM call at all (trace used == rule_only)."""
    gw = StubGateway(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "k-test")  # the autouse _no_llm removed it
    calls = []

    def gemini_429(req, timeout=None):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
    monkeypatch.setattr(urllib.request, "urlopen", gemini_429)
    traces, real_run = [], turn.run
    monkeypatch.setattr(turn, "run", lambda *a, **k: traces.append(t := real_run(*a, **k)) or t)

    handlers.handle_turn(conn, seed_turn(conn, "aloo ka rate"))
    assert len(calls) == 1 and traces[-1].trace["used"] == "fallback" and traces[-1].trace["error"] == "HTTP 429"
    assert gw.sends == [(NUMBER, ASK_PLACE)]  # the 429 fallback is the rule parse, not RETRY_TEXT

    # rule-only is worker-wide: another farmer's same question (no stored state, so no follow-up path) skips the LLM
    handlers.handle_turn(conn, seed_turn(conn, "aloo ka rate", user="US.G"))
    assert len(calls) == 1 and len(traces) == 2 and traces[-1].trace == {"used": "rule_only"}
    assert gw.sends == [(NUMBER, ASK_PLACE)] * 2 and team == []


@pytest.mark.parametrize("kind", ["alert", "status"])
def test_dead_alert_no_farmer_msg(conn, monkeypatch, team, kind):
    """F: a dead alert / status job alerts the team and sends the farmer nothing."""
    gw = StubGateway(monkeypatch)
    seed_turn(conn)  # the farmer exists, inside the window: still no message for a non-turn job
    conn.execute("UPDATE job SET status = 'done'")
    jid = conn.execute("INSERT INTO job (kind, user_key, payload) VALUES (%s, 'US.F', '{}') RETURNING id", (kind,)).fetchone()[0]

    def boom(conn, job):
        raise RuntimeError("boom")
    while run_one(conn, {kind: boom}, backoff=lambda attempt: NOW, on_dead=handlers.on_dead_turn) is not None:
        pass
    assert job_row(conn, jid) == ("dead", MAX_ATTEMPTS)
    assert team == [f"MandiSaathi: job {jid} ({kind}) dead-lettered"]
    assert gw.sends == [] and outbox(conn, jid) == []
