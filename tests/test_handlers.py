"""Turn handler (tasks 5.1 + 6.2) and status handler: replies go out once and idempotently; first contact gets consent;
a burst is one turn; STOP deletes the farmer; status webhooks move outbound forward only (RFC C3, C12, §13).

Each test gets a throwaway database (`db` in conftest.py) and stubs the gateway, so no WhatsApp call leaves the process.
The live "echo on all 3 phones; sent → delivered → read" check runs on the VM with the real token (see D-021).
"""
import re
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from cryptography.fernet import Fernet
from psycopg.types.json import Jsonb

from app import crypto, gateway, handlers, render, speech
from app import state as qstate
from app.migrate import migrate
from app.worker import Job, run_one
from mandi import forecast
from mandi.decide import distance, f2
from mandi.gazetteer import load_gazetteer
from mandi.price import PKT, price_now

ENC_KEY = Fernet.generate_key().decode()
NUMBER = "923001234567"


@pytest.fixture
def url(db, monkeypatch):
    migrate(db)
    monkeypatch.setenv("WA_NUMBER_ENC_KEY", ENC_KEY)
    return db


@pytest.fixture
def conn(url):
    with psycopg.connect(url, autocommit=True) as c:
        yield c


class StubGateway:
    """Records mark_read / send_text / send_buttons calls; a send returns a WAMID or raises a preset error.
    sends holds (to, body) for both kinds; buttons holds the button lists of send_buttons calls."""
    def __init__(self, monkeypatch, send_result="wamid.OUT"):
        self.reads, self.sends, self.buttons, self.result = [], [], [], send_result
        monkeypatch.setattr(gateway, "mark_read", lambda mid, typing=True: self.reads.append((mid, typing)))
        monkeypatch.setattr(gateway, "send_text", self._send)
        monkeypatch.setattr(gateway, "send_buttons", self._send_buttons)

    def _send_buttons(self, to, body, buttons, footer=None):
        self.buttons.append(buttons)
        return self._send(to, body)

    def _send(self, to, body):
        self.sends.append((to, body))
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result if len(self.sends) == 1 else f"{self.result}.{len(self.sends)}"  # outbound wamid is UNIQUE


@pytest.fixture
def gw(monkeypatch):
    return StubGateway(monkeypatch)


@pytest.fixture(autouse=True)
def runs_are_current(monkeypatch):
    """These tests seed forecast runs with fixed past dates and answer at the wall clock, so by the 16.3 rule every run
    would be stale; they test other things. The stale-run line itself is tested in tests/test_freshness.py (D-075)."""
    from mandi import forecast
    monkeypatch.setattr(forecast, "run_stale", lambda run, as_of: False)


_n = iter(range(1, 10_000))


def seed_turn(conn, text="aloo ka rate", mtype="text", with_enc=True, user="US.F", consented=True, wa_ts=None):
    """Insert an inbound message event + its turn job; return the Job the worker would hand the handler."""
    wamid_in = f"wamid.IN{next(_n)}"
    message = {"id": wamid_in, "type": mtype, "from": "HASHED"}
    if mtype == "text":
        message["text"] = {"body": text}
    if mtype == "audio":
        message["audio"] = {"id": "MEDIA1", "mime_type": "audio/ogg; codecs=opus", "voice": True}
    if mtype == "interactive":  # a reply-button tap; text = the button id
        message["interactive"] = {"type": "button_reply", "button_reply": {"id": text, "title": text}}
    payload = {"metadata": {"display_phone_number": "15551914461"}, "message": message}
    if with_enc:
        payload["from_enc"] = crypto.encrypt(ENC_KEY, NUMBER)
    if consented:  # most tests are about the reply, not the consent gate
        conn.execute("INSERT INTO wa_user (user_key, consent_at) VALUES (%s, now()) ON CONFLICT DO NOTHING", (user,))
    eid = conn.execute(
        # received 10 s ago: past the 14.1 debounce window, so handle_turn answers at once
        "INSERT INTO inbound_event (dedup_key, kind, user_key, wa_ts, payload, received_at)"
        " VALUES (%s,'message',%s,%s,%s, now() - interval '10 seconds') RETURNING id",
        (wamid_in, user, wa_ts, Jsonb(payload)),
    ).fetchone()[0]
    jid = conn.execute(
        "INSERT INTO job (kind, user_key, payload) VALUES ('turn',%s,%s) RETURNING id", (user, Jsonb({"event_id": eid}))
    ).fetchone()[0]
    return Job(jid, "turn", user, {"event_id": eid}, 1)


def outbound(conn, job_id, seq=handlers.REPLY_SEQ):
    """(status, wamid, body text, last_error) or None."""
    return conn.execute(
        "SELECT status, wamid, body->>'text', last_error FROM outbound_message WHERE job_id=%s AND seq=%s", (job_id, seq)
    ).fetchone()


# --- turn handler: send path ------------------------------------------------------------------------------------------

ASK_PLACE = render.clarify("place", "ru").text  # reply to the default "aloo ka rate" (no place yet, 10.1)


def test_text_turn_sends_and_logs(conn, gw):
    job = seed_turn(conn)
    handlers.handle_turn(conn, job)
    assert gw.reads == [("wamid.IN1", True)]                 # read receipt + typing on the inbound message
    assert gw.sends == [(NUMBER, ASK_PLACE)]                 # decrypted recipient, the place question
    assert outbound(conn, job.id) == ("sent", "wamid.OUT", ASK_PLACE, None)


def test_non_text_message_gets_the_fixed_roman_urdu_reply(conn, gw):
    job = seed_turn(conn, mtype="image")
    handlers.handle_turn(conn, job)
    assert gw.sends == [(NUMBER, render.unsupported_type("ru").text)]  # no English "Echo: ..." (D-092)
    assert gw.sends[0][1].startswith("Main sirf likha hua message ya voice note samajhta hoon.")


def test_voice_note_is_downloaded_checked_and_deleted(conn, gw, monkeypatch, tmp_path):
    f = tmp_path / "note.ogg"
    f.write_bytes(b"x" * 42)  # not audio: the 8.1 pre-check stops it before any STT call (tests/test_speech.py has the rest)
    monkeypatch.setattr(gateway, "download_media", lambda mid: str(f) if mid == "MEDIA1" else None)
    handlers.handle_turn(conn, seed_turn(conn, mtype="audio"))
    assert gw.sends == [(NUMBER, speech.FAILED_TEXT)]
    assert not f.exists()  # audio is never kept (OPS §3)


def test_voice_note_retryable_download_reraises_before_any_send(conn, gw, monkeypatch):
    def boom(mid):
        raise gateway.SendRetryable("HTTP 503")
    monkeypatch.setattr(gateway, "download_media", boom)
    job = seed_turn(conn, mtype="audio")
    with pytest.raises(gateway.SendRetryable):
        handlers.handle_turn(conn, job)
    assert gw.sends == [] and outbound(conn, job.id) is None  # nothing recorded, so the retry starts clean


def test_rerun_does_not_resend(conn, gw):
    job = seed_turn(conn)
    handlers.handle_turn(conn, job)
    handlers.handle_turn(conn, job)  # a re-claim after the lease, say
    assert len(gw.sends) == 1
    assert outbound(conn, job.id)[0] == "sent"
    # ...and the state is saved once: version 1, one patch-log row (task 7.2)
    assert conn.execute("SELECT version FROM query_state WHERE user_key = 'US.F'").fetchone() == (1,)
    assert conn.execute("SELECT version, turn_job_id FROM query_patch_log WHERE user_key = 'US.F'").fetchall() == [(1, job.id)]


# --- query state (task 7.2) -------------------------------------------------------------------------------------------

def test_each_turn_writes_one_patch_log_row_and_bumps_the_version(conn, gw):
    jobs = []
    for text in ("pyaz ka rate", "tamatar ka rate"):
        jobs.append(seed_turn(conn, text))
        handlers.handle_turn(conn, jobs[-1])
    rows = conn.execute(
        "SELECT version, patch, message_id, turn_job_id FROM query_patch_log WHERE user_key = 'US.F' ORDER BY id"
    ).fetchall()
    assert [(v, [(x["slot"], x["value"]) for x in p], j) for v, p, _, j in rows] == [
        (1, [("intent", "PRICE_NOW"), ("crop", "ONION")], jobs[0].id),
        (2, [("intent", "PRICE_NOW"), ("crop", "TOMATO")], jobs[1].id)]  # parser output as patches (10.1)
    assert all(m.startswith("wamid.IN") for _, _, m, _ in rows)
    state, version = conn.execute("SELECT state, version FROM query_state WHERE user_key = 'US.F'").fetchone()
    assert qstate.snapshot(state)["crop"] == "TOMATO" and version == 2


def test_state_idle_over_30_days_is_reset_on_load(conn, gw):
    conn.execute("INSERT INTO wa_user (user_key, consent_at) VALUES ('US.F', now())")
    conn.execute("INSERT INTO query_state (user_key, state, version, updated_at) VALUES ('US.F', %s, 4, now() - interval '31 days')",
                 (Jsonb({"crop": {"value": "ONION"}}),))
    qstate.open_clarification(conn, "US.F", "place", [], None, datetime.now(UTC) - timedelta(days=31))
    handlers.handle_turn(conn, seed_turn(conn, "hello"))  # a turn with no patches, so only the reset shows
    assert conn.execute("SELECT state, version FROM query_state WHERE user_key = 'US.F'").fetchone() == ({}, 5)
    assert conn.execute("SELECT count(*) FROM pending_clarification").fetchone() == (0,)


def test_recent_state_is_kept_on_load(conn, gw):
    conn.execute("INSERT INTO wa_user (user_key, consent_at) VALUES ('US.F', now())")
    conn.execute("INSERT INTO query_state (user_key, state, updated_at) VALUES ('US.F', %s, now() - interval '29 days')",
                 (Jsonb({"crop": {"value": "ONION"}}),))
    handlers.handle_turn(conn, seed_turn(conn, "hello"))  # no patches
    assert conn.execute("SELECT state FROM query_state WHERE user_key = 'US.F'").fetchone() == ({"crop": {"value": "ONION"}},)


def test_no_from_enc_is_a_noop(conn, gw):
    job = seed_turn(conn, with_enc=False)  # BSUID-only sender, no number to reply to (D-013)
    handlers.handle_turn(conn, job)
    assert gw.sends == [] and outbound(conn, job.id) is None


def test_retryable_clears_the_row_and_reraises_then_succeeds(conn, monkeypatch):
    gw = StubGateway(monkeypatch, send_result=gateway.SendRetryable("HTTP 503"))
    job = seed_turn(conn)
    with pytest.raises(gateway.SendRetryable):
        handlers.handle_turn(conn, job)
    assert outbound(conn, job.id) is None  # intent cleared so the worker's backoff retry starts clean
    monkeypatch.setattr(gateway, "send_text", lambda to, body: (gw.sends.append((to, body)), "wamid.RETRY")[1])
    handlers.handle_turn(conn, job)
    assert outbound(conn, job.id) == ("sent", "wamid.RETRY", ASK_PLACE, None)


def test_permanent_marks_failed_and_never_retries(conn, monkeypatch):
    gw = StubGateway(monkeypatch, send_result=gateway.SendPermanent("HTTP 400 (code=131)"))
    job = seed_turn(conn)
    handlers.handle_turn(conn, job)  # no raise: retrying cannot help
    status, wamid, _body, err = outbound(conn, job.id)
    assert status == "failed" and wamid is None and "SendPermanent" in err
    handlers.handle_turn(conn, job)
    assert len(gw.sends) == 1  # not resent


def test_ambiguous_stays_pending_and_never_resends(conn, monkeypatch):
    gw = StubGateway(monkeypatch, send_result=gateway.SendAmbiguous("timeout"))
    job = seed_turn(conn)
    handlers.handle_turn(conn, job)  # no raise: maybe delivered
    status, wamid, _body, err = outbound(conn, job.id)
    assert status == "pending" and wamid is None and "SendAmbiguous" in err
    handlers.handle_turn(conn, job)
    assert len(gw.sends) == 1  # never blind-resent (RFC §13)


def test_mark_read_failure_does_not_stop_the_reply(conn, monkeypatch):
    gw = StubGateway(monkeypatch)
    monkeypatch.setattr(gateway, "mark_read", lambda mid, typing=True: (_ for _ in ()).throw(gateway.SendRetryable("x")))
    job = seed_turn(conn)
    handlers.handle_turn(conn, job)
    assert gw.sends == [(NUMBER, ASK_PLACE)] and outbound(conn, job.id)[0] == "sent"


# --- orchestrator skeleton (task 6.2 DONE: consent, burst = 1 turn, STOP deletes) ---------------------------------------

FARMER_TABLES = ("wa_user", "query_state", "inbound_event", "outbound_message", "job",
                 "query_patch_log", "answer_shown", "pending_clarification",  # task 7.2, migration 004
                 "message_log")  # task 8.1, migration 005


def count_for(conn, user):
    """Rows still keyed to this farmer, per table."""
    return {t: conn.execute(f"SELECT count(*) FROM {t} WHERE user_key = %s", (user,)).fetchone()[0] for t in FARMER_TABLES}


def test_first_contact_gets_consent_then_reply_and_only_once(conn, gw):
    handlers.handle_turn(conn, seed_turn(conn, user="US.NEW", consented=False))
    assert gw.sends == [(NUMBER, handlers.CONSENT_TEXT), (NUMBER, ASK_PLACE)]
    assert conn.execute("SELECT consent_at IS NOT NULL FROM wa_user WHERE user_key = 'US.NEW'").fetchone() == (True,)
    handlers.handle_turn(conn, seed_turn(conn, "pyaz", user="US.NEW", consented=False))
    # consent shown once; a bare crop now follows up the stored question (14.2): it still has no place, so ask it
    assert gw.sends[2:] == [(NUMBER, ASK_PLACE)]


def test_burst_of_three_pending_messages_is_one_turn(conn, gw):
    """Task 14.1 DONE (file 11): a 3-message burst gets 1 reply reflecting all 3 (each message parsed alone, merged)."""
    t0 = datetime(2026, 11, 30, 9, tzinfo=UTC)
    # stored out of WhatsApp order (webhooks can arrive late): the turn must read them by wa_ts
    burst = (("kahan bechun?", 2), ("mere paas 50 mann pyaz hai", 0), ("Okara se", 5))
    jobs = [seed_turn(conn, text, wa_ts=t0 + timedelta(seconds=s)) for text, s in burst]
    while run_one(conn):
        pass
    # one reply, the WHERE_TO_SELL answer for all 3 (no place rows here, so the no-candidate reply names crop + origin)
    assert gw.sends == [(NUMBER, render.no_mandi("ONION", "OKARA", "ru").text)]
    assert conn.execute("SELECT DISTINCT status FROM job").fetchall() == [("done",)]
    assert conn.execute("SELECT DISTINCT turn_job_id FROM inbound_event").fetchall() == [(jobs[0].id,)]
    assert conn.execute("SELECT version FROM query_state WHERE user_key = 'US.F'").fetchone() == (1,)
    assert conn.execute("SELECT last_inbound_at FROM wa_user WHERE user_key = 'US.F'").fetchone() == (t0 + timedelta(seconds=5),)
    st = state_of(conn)
    assert (st["intent"]["value"], st["crop"]["value"], st["place"]["value"]["canonical"], st["quantity"]["value"]["value_kg"]
            ) == ("WHERE_TO_SELL", "ONION", "OKARA", 2000)


def test_burst_without_any_intent_word_is_parsed_as_one_text(conn, gw):
    for text in ("pyaz", "Lahore", "50 mann"):  # file 09 R-01's burst: no intent word, so still one out-of-scope reply
        seed_turn(conn, text)
    while run_one(conn):
        pass
    assert gw.sends == [(NUMBER, render.out_of_scope("ru").text)]


def received_now(conn, *texts, user="US.F"):
    """Seed text messages received just now (inside the 14.1 quiet window); returns their jobs."""
    jobs = [seed_turn(conn, t, user=user) for t in texts]
    conn.execute("UPDATE inbound_event SET received_at = now() WHERE id = ANY(%s)", ([j.payload["event_id"] for j in jobs],))
    return jobs


def test_text_inside_the_quiet_window_is_left_for_a_later_job(conn, gw):
    job, = received_now(conn, "aloo ka rate")
    handlers.handle_turn(conn, job)
    assert gw.sends == [] and gw.reads == []
    assert conn.execute("SELECT processed_at, turn_job_id FROM inbound_event").fetchall() == [(None, None)]  # not taken
    conn.execute("UPDATE inbound_event SET received_at = now() - interval '2 seconds'")  # 1.5 s of quiet
    handlers.handle_turn(conn, job)
    assert gw.sends == [(NUMBER, ASK_PLACE)]


def test_burst_cap_answers_after_4_s_even_while_texts_keep_coming(conn, gw):
    first = seed_turn(conn, "aloo ka rate")
    conn.execute("UPDATE inbound_event SET received_at = now() - interval '4 seconds'")
    received_now(conn, "Lahore")  # a new text, under 1.5 s old: the cap, not the quiet window, decides
    handlers.handle_turn(conn, first)
    assert len(gw.sends) == 1 and conn.execute("SELECT count(DISTINCT turn_job_id) FROM inbound_event").fetchone() == (1,)


def test_a_retried_job_never_skips(conn, gw):
    job = seed_turn(conn, "aloo ka rate")
    conn.execute("UPDATE inbound_event SET processed_at = now(), turn_job_id = %s", (job.id,))  # claimed by attempt 1
    received_now(conn, "Lahore")
    handlers.handle_turn(conn, job._replace(attempts=2))
    assert len(gw.sends) == 1  # a skip here would be marked done by the worker and the claimed message never answered


def test_message_arriving_before_the_send_reruns_the_turn_once(mandi_db, gw, monkeypatch):
    """File 09 R-01 (b): supersede-before-send. "Lahore" arrives while "aloo ka rate" is being answered."""
    conn = mandi_db
    put_price(conn, "POTATO", "LAHORE", 5000)
    job = seed_turn(conn, "aloo ka rate")
    arrivals = []

    def mark_read(mid, typing=True):  # runs inside the turn, after the claim
        if not arrivals:
            arrivals.append(seed_turn(conn, "Lahore"))
    monkeypatch.setattr(gateway, "mark_read", mark_read)
    handlers.handle_turn(conn, job)
    assert gw.sends == [(NUMBER, render.price(price_now(conn, "POTATO", "LAHORE", datetime.now(UTC)), "ru").text)]
    assert conn.execute("SELECT count(*) FROM outbound_message").fetchone() == (1,)  # the dropped draft left no row
    assert conn.execute("SELECT DISTINCT turn_job_id FROM inbound_event").fetchall() == [(job.id,)]
    assert [r[1] for r in log_rows(conn)] == [None, "PRICE_NOW", "PRICE_NOW"]  # the parse on the turn's last message only
    assert conn.execute("SELECT version FROM query_state WHERE user_key = 'US.F'").fetchone() == (1,)
    handlers.handle_turn(conn, arrivals[0])  # its own job finds the message taken
    assert len(gw.sends) == 1


def test_stop_confirms_and_deletes_the_farmer(conn, gw):
    handlers.handle_turn(conn, seed_turn(conn, user="US.GONE", consented=False))  # consent + reply, state + patch log saved
    now = datetime.now(UTC)  # rows the echo turn cannot write yet (7.2 tables), so STOP is proven to delete them too
    qstate.record_answer(conn, "US.GONE", "F2", "run-1", ["LAHORE", "OKARA"], "wamid.ANS", now)
    qstate.open_clarification(conn, "US.GONE", "place", ["OKARA", "LAHORE"], "wamid.Q", now)
    insert_outbound(conn, wamid="wamid.OTHER", user="US.OTHER")  # another farmer's data must survive
    assert all(count_for(conn, "US.GONE")[t] > 0 for t in ("query_patch_log", "answer_shown", "pending_clarification"))
    job = seed_turn(conn, "STOP!", user="US.GONE", consented=False)
    handlers.handle_turn(conn, job)
    assert gw.sends[-1] == (NUMBER, handlers.STOP_TEXT)
    assert count_for(conn, "US.GONE") == dict.fromkeys(FARMER_TABLES, 0)
    assert conn.execute("SELECT message_count FROM stop_tally").fetchall() == [(2,)]  # anonymous count only
    assert conn.execute("SELECT user_key, payload FROM job WHERE id = %s", (job.id,)).fetchone() == (None, {})
    assert count_for(conn, "US.OTHER")["outbound_message"] == 1
    handlers.handle_turn(conn, job._replace(user_key=None))  # re-claim after STOP: nothing to do
    assert len(gw.sends) == 3


def test_stop_as_first_message_skips_consent(conn, gw):
    handlers.handle_turn(conn, seed_turn(conn, "band karo", user="US.S", consented=False))
    assert gw.sends == [(NUMBER, handlers.STOP_TEXT)]
    assert count_for(conn, "US.S")["wa_user"] == 0


@pytest.mark.parametrize("text,stop", [("STOP", True), (" Band  karo ", True), ("بند کرو", True), ("stop!!", True),
                                       ("stop alert", False), ("band", False), ("pyaz ka rate", False)])
def test_stop_words_whole_message_only(text, stop):
    assert handlers._is_stop({"type": "text", "text": {"body": text}}) is stop


def test_retry_after_consent_does_not_resend_consent(conn, monkeypatch):
    sent = []

    def send(to, body):
        sent.append(body)
        if len(sent) == 2:  # consent accepted, then the reply hits a 503
            raise gateway.SendRetryable("HTTP 503")
        return f"wamid.{len(sent)}"
    monkeypatch.setattr(gateway, "mark_read", lambda mid, typing=True: None)
    monkeypatch.setattr(gateway, "send_text", send)
    job = seed_turn(conn, user="US.R", consented=False)
    with pytest.raises(gateway.SendRetryable):
        handlers.handle_turn(conn, job)
    handlers.handle_turn(conn, job)  # the worker's retry
    assert sent == [handlers.CONSENT_TEXT, ASK_PLACE, ASK_PLACE]
    assert conn.execute("SELECT version FROM query_state WHERE user_key = 'US.R'").fetchone() == (1,)


# --- task 10.1: PRICE_NOW end to end (parser → state → price service → renderer → gateway), D-047 ----------------------

@pytest.fixture
def mandi_db(conn):
    load_gazetteer(conn)  # crop / mandi rows for the price_obs foreign keys
    return conn


def put_price(conn, crop, mandi, avg, market_date=None):
    """One OK SYN row, min/max = avg -/+ 100 PKR/100 kg, published a minute ago (so price_now(now) sees it)."""
    now = datetime.now(UTC)
    conn.execute(
        "INSERT INTO price_obs (source, mandi_id, crop_id, market_date, reported_at, min_pkr100kg, max_pkr100kg,"
        " avg_pkr100kg, unit_raw, value_raw, outlier_flag, raw_ref, raw_sha256)"
        " VALUES ('SYN', %s, %s, %s, %s, %s, %s, %s, 'PKR/100kg', %s, 'OK', 't', 'h')",
        (mandi, crop, market_date or now.astimezone(PKT).date(), now - timedelta(minutes=1), avg - 100, avg + 100, avg, avg))


def log_rows(conn, user="US.F"):
    return conn.execute("SELECT direction, intent, tool_calls_json, validator_result FROM message_log WHERE user_key = %s"
                        " ORDER BY id", (user,)).fetchall()


def test_done_scenario_1_consent_then_price_template_with_buttons(mandi_db, gw):
    conn = mandi_db
    put_price(conn, "ONION", "LAHORE", 7000)  # 6,900–7,100 PKR/100 kg = Rs 2,760–2,840 fi mann
    handlers.handle_turn(conn, seed_turn(conn, "Assalam o alaikum, Lahore mein pyaz ka aaj ka rate kya hai?",
                                         user="US.S1", consented=False))
    expected = render.price(price_now(conn, "ONION", "LAHORE", datetime.now(UTC)), "ru")  # the oracle: the seeded row
    assert gw.sends == [(NUMBER, handlers.CONSENT_TEXT), (NUMBER, expected.text)]  # consent once, then the price
    body = gw.sends[1][1]
    assert body.startswith("Pyaz · Lahore · Rs 2,760–2,840 fi mann (40 kg) · ") and "Demo data (synthetic)" in body
    assert gw.buttons == [expected.buttons] and [b["id"] for b in gw.buttons[0]] == ["F1", "F2", "ALERT"]
    (d_in, i_in, t_in, v_in), (d_out, i_out, _, v_out) = log_rows(conn, "US.S1")
    assert (d_in, i_in, t_in, v_in) == ("in", "PRICE_NOW", [{"name": "price_now", "args": {"crop": "ONION", "mandi": "LAHORE"}}], None)
    assert (d_out, i_out, v_out) == ("out", "PRICE_NOW", {"used": "template_only", "attempts": []})  # no LLM-written number
    state = conn.execute("SELECT state FROM query_state WHERE user_key = 'US.S1'").fetchone()[0]
    assert qstate.snapshot(state) == {"intent": "PRICE_NOW", "crop": "ONION", "place": {"canonical": "LAHORE", "role": "MANDI"},
                                      "quantity_kg": None, "horizon": {"kind": "TODAY"}}
    body_json = conn.execute("SELECT body FROM outbound_message WHERE user_key = 'US.S1' AND seq = 1").fetchone()[0]
    assert body_json["type"] == "buttons" and body_json["buttons"] == expected.buttons


def test_price_now_without_a_rate_says_so_and_sends_no_number(mandi_db, gw):
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Multan mein tamatar ka rate"))
    assert gw.sends == [(NUMBER, render.price(None, "ru", "TOMATO", "MULTAN").text)] and gw.buttons == []
    assert "rate abhi nahi mila" in gw.sends[0][1] and not any(c.isdigit() for c in gw.sends[0][1])


def test_two_crops_get_both_rates_in_one_message(mandi_db, gw):
    put_price(mandi_db, "ONION", "LAHORE", 7000)
    put_price(mandi_db, "POTATO", "LAHORE", 4000)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore mein pyaz aur aloo ka rate"))
    body = gw.sends[0][1]
    lines = body.split("\n")
    assert lines[0].startswith("Pyaz · Lahore") and lines[1].startswith("Aloo · Lahore") and len(lines) == 2
    assert all(line.endswith(" · Demo data (synthetic)") for line in lines)  # date + source on every rate (never cut)


def test_stale_rate_gets_the_stale_line(mandi_db, gw):
    put_price(mandi_db, "ONION", "LAHORE", 7000, market_date=datetime.now(UTC).date() - timedelta(days=10))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore mein pyaz ka rate"))
    assert "Aaj ka rate nahi mila" in gw.sends[0][1]


def test_demo_as_of_pins_the_rate_to_the_demo_day(mandi_db, gw, monkeypatch):
    """S-DEMO (D-065): DEMO_AS_OF is the reply's data clock, so a row published after it is not visible yet."""
    put_price(mandi_db, "ONION", "LAHORE", 7000)  # published a minute ago: after the pinned day
    mandi_db.execute(
        "INSERT INTO price_obs (source, mandi_id, crop_id, market_date, reported_at, min_pkr100kg, max_pkr100kg,"
        " avg_pkr100kg, unit_raw, value_raw, outlier_flag, raw_ref, raw_sha256)"
        " VALUES ('SYN', 'LAHORE', 'ONION', '2025-12-11', '2025-12-11 18:00+05', 5900, 6100, 6000, 'PKR/100kg', 6000, 'OK', 't', 'h')")
    monkeypatch.setenv("DEMO_AS_OF", "2025-12-12T10:00")
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore mein pyaz ka rate"))
    pinned = price_now(mandi_db, "ONION", "LAHORE", datetime(2025, 12, 12, 10, tzinfo=PKT))
    assert pinned.market_date.isoformat() == "2025-12-11" and not pinned.stale
    assert gw.sends == [(NUMBER, render.price(pinned, "ru").text)] and "Rs 2,360–2,440" in gw.sends[0][1]


@pytest.mark.parametrize("text, lang", [("onion rate in Lahore", "en"), ("لاہور میں پیاز کا ریٹ کیا ہے", "ur")])
def test_reply_language_follows_the_message(mandi_db, gw, text, lang):
    put_price(mandi_db, "ONION", "LAHORE", 7000)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, text))
    assert gw.sends == [(NUMBER, render.price(price_now(mandi_db, "ONION", "LAHORE", datetime.now(UTC)), lang).text)]


def test_ambiguous_place_asks_with_candidate_buttons_and_is_not_stored(conn, gw):
    handlers.handle_turn(conn, seed_turn(conn, "Khan mein pyaz ka rate"))
    assert [b["id"] for b in gw.buttons[0]] == ["PLACE:DGKHAN", "PLACE:RYKHAN"]
    state = conn.execute("SELECT state FROM query_state WHERE user_key = 'US.F'").fetchone()[0]
    assert "place" not in state and state["crop"]["value"] == "ONION"  # only RESOLVED slots become state


def test_unknown_place_says_maloomat_nahi_and_missing_place_only_asks(conn, gw):
    handlers.handle_turn(conn, seed_turn(conn, "Chak Jhumra mandi mein pyaz ka rate"))  # a place named, not found
    handlers.handle_turn(conn, seed_turn(conn, "Bhalwal mein aloo ka rate"))             # no place span found
    assert gw.sends == [(NUMBER, render.clarify("place", "ru", unknown_place=True).text),
                        (NUMBER, render.clarify("place", "ru").text)]
    assert gw.sends[0][1].startswith("Is jagah ka mujhe pata nahi.")  # file 03 §4.3, D-045


@pytest.mark.parametrize("text, reply", [
    ("Hyderabad mein pyaz ka rate", render.out_of_coverage("ru")),        # outside Punjab
    ("Multan mein kapaas ka bhaao", render.out_of_coverage("ru")),        # crop not covered
    ("mausam kaisa hai", render.out_of_scope("ru")),                      # not a mandi question
    ("help", render.help_text("en")),
    ("Lahore mein kal pyaz ka rate kya hoga", render.no_forecast(None, "ru", "ONION", "LAHORE")),  # FORECAST, no run (13.1)
    ("Lahore mein pyaz ka agle 30 din ka andaza", render.clarify("horizon", "ru")),  # the run holds h = 1..7 only
])
def test_other_outcomes_get_their_fixed_template(conn, gw, text, reply):
    handlers.handle_turn(conn, seed_turn(conn, text))
    assert gw.sends == [(NUMBER, reply.text)]


def test_voice_turn_without_a_transcript_writes_no_patches(conn, gw, monkeypatch, tmp_path):
    f = tmp_path / "note.ogg"
    f.write_bytes(b"x" * 42)
    monkeypatch.setattr(gateway, "download_media", lambda mid: str(f))
    handlers.handle_turn(conn, seed_turn(conn, mtype="audio"))
    assert gw.sends == [(NUMBER, speech.FAILED_TEXT)]  # unreadable audio: the fixed reply, no parse (13.2, D-061)
    assert conn.execute("SELECT patch FROM query_patch_log WHERE user_key = 'US.F'").fetchone() == ([],)


# --- status handler (forward-only) ------------------------------------------------------------------------------------

def insert_outbound(conn, wamid="wamid.OUT", status="sent", user="US.F"):
    jid = conn.execute("INSERT INTO job (kind, user_key) VALUES ('turn',%s) RETURNING id", (user,)).fetchone()[0]
    conn.execute(
        "INSERT INTO outbound_message (job_id, seq, user_key, wamid, body, status) VALUES (%s,0,%s,%s,%s,%s)",
        (jid, user, wamid, Jsonb({"type": "text", "text": "hi"}), status),
    )
    return wamid


def seed_status(conn, wamid, st, errors=None):
    status = {"id": wamid, "status": st, "recipient_id": "HASHED"}
    if errors:
        status["errors"] = errors
    payload = {"metadata": {"display_phone_number": "15551914461"}, "status": status}
    eid = conn.execute(
        "INSERT INTO inbound_event (dedup_key, kind, user_key, payload) VALUES (%s,'status','US.F',%s) RETURNING id",
        (f"{wamid}:{st}:{next(_n)}", Jsonb(payload)),
    ).fetchone()[0]
    jid = conn.execute(
        "INSERT INTO job (kind, user_key, payload) VALUES ('status','US.F',%s) RETURNING id", (Jsonb({"event_id": eid}),)
    ).fetchone()[0]
    return Job(jid, "status", "US.F", {"event_id": eid}, 1)


def current(conn, wamid):
    return conn.execute("SELECT status, last_error FROM outbound_message WHERE wamid=%s", (wamid,)).fetchone()


def test_status_advances_sent_delivered_read(conn):
    w = insert_outbound(conn, status="sent")
    for st in ("delivered", "read"):
        handlers.handle_status(conn, seed_status(conn, w, st))
    assert current(conn, w)[0] == "read"


def test_status_never_regresses(conn):
    w = insert_outbound(conn, status="read")
    handlers.handle_status(conn, seed_status(conn, w, "delivered"))  # out-of-order / duplicate
    assert current(conn, w)[0] == "read"


def test_status_failed_is_terminal(conn):
    w = insert_outbound(conn, status="sent")
    handlers.handle_status(conn, seed_status(conn, w, "failed", errors=[{"code": 131026}]))
    assert current(conn, w) == ("failed", "meta error code=131026")
    handlers.handle_status(conn, seed_status(conn, w, "delivered"))  # a late delivered must not revive it
    assert current(conn, w)[0] == "failed"


def test_status_for_unknown_wamid_is_a_noop(conn):
    insert_outbound(conn, wamid="wamid.KNOWN", status="sent")
    handlers.handle_status(conn, seed_status(conn, "wamid.GHOST", "delivered"))  # no row: must not error
    assert current(conn, "wamid.KNOWN")[0] == "sent"


# --- 11.2 AI turn engine through handle_turn (D-054) ---
from tests.test_turn import FakeGemini, fc  # noqa: E402
from tests.test_turn import text as said  # noqa: E402


def test_llm_turn_answers_a_message_the_rules_missed(mandi_db, gw, monkeypatch):
    put_price(mandi_db, "ONION", "LAHORE", 7000)
    FakeGemini(monkeypatch, fc("update_query", intent="PRICE_NOW", crop="pyaz", place="lahore"),
               said("Main AI madadgaar hoon, ye raha aaj ka rate."))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "lahore pyaz"))
    facts = render.price(price_now(mandi_db, "ONION", "LAHORE", datetime.now(UTC)), "ru")
    assert gw.sends == [(NUMBER, f"Main AI madadgaar hoon, ye raha aaj ka rate.\n{facts.text}")]  # facts from the template
    (_, i_in, t_in, _), (_, _, _, v_out) = log_rows(mandi_db)
    assert i_in == "PRICE_NOW" and t_in == [{"name": "price_now", "args": {"crop": "ONION", "mandi": "LAHORE"}}]
    assert v_out["used"] == "llm"


def test_llm_timeout_sends_the_rule_reply(mandi_db, gw, monkeypatch):
    FakeGemini(monkeypatch, TimeoutError())
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "pyaz ka rate"))
    assert gw.sends == [(NUMBER, render.clarify("place", "ru").text)]
    FakeGemini(monkeypatch, TimeoutError())
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "lahore pyaz", user="US.G"))
    assert gw.sends[1] == (NUMBER, render.retry("ru").text)


def test_llm_off_topic_gets_the_redirect_not_model_text(mandi_db, gw, monkeypatch):
    FakeGemini(monkeypatch, said("Sure! Here is your essay about cricket."))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "essay likh do"))
    assert gw.sends == [(NUMBER, render.out_of_scope("ru").text)]


# --- task 13.1: FORECAST + WHERE_TO_SELL end to end (parser → forecast reader / F2 engine → renderer), D-060 -------------
from tests.test_forecast import put_run  # noqa: E402


def no_osrm(monkeypatch) -> list:
    """Any OSRM call fails (and is recorded): no test reaches the public router."""
    calls = []

    def down(*a, **k):
        calls.append(a)
        raise OSError("OSRM down")
    monkeypatch.setattr(distance.urllib.request, "urlopen", down)
    return calls


def test_done_scenario_2_text_where_to_sell(mandi_db, gw, monkeypatch):
    conn, issue = mandi_db, date(2025, 12, 19)  # Fri; the delay-1 arrival day (Sat) trades too
    osrm = no_osrm(monkeypatch)
    distance.load(conn)  # the cached OSRM snapshot (data/distance_cache.csv)
    fc = {m: put_run(conn, "ONION", m, issue, p50) for m, p50 in
          (("OKARA", 7000), ("SAHIWAL", 7100), ("KASUR", 7050), ("LAHORE", 9000))}
    job = seed_turn(conn, "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?")
    handlers.handle_turn(conn, job)
    # the oracle: f2 on the inserted rows, read for each mandi's arrival day (sell day issue + delay)
    km = dict(conn.execute("SELECT mandi_id, road_km::float FROM distance WHERE origin_key = 'OKARA' AND mandi_id = ANY(%s)",
                           (list(fc),)).fetchall())
    want = {(m, f2.delay_days(k)): fc[m][issue + timedelta(f2.delay_days(k))] for m, k in km.items()}
    w = f2.where_to_sell("ONION", "OKARA", 50, km, want, "R-20251218")
    expected = render.where_to_sell(w, "ru")
    assert gw.sends == [(NUMBER, expected.text)] and osrm == []
    lines = gw.sends[0][1].split("\n")
    p10, _, p90 = fc["LAHORE"][issue + timedelta(1)]  # 130 km: arrives the next day
    assert lines[0] == "Pyaz · 50 mann · Okara se"
    assert lines[1].startswith(f"1. Lahore: Rs {render.rs(render.per_mann(p10))}–{render.rs(render.per_mann(p90))} fi mann ·")
    assert [x[:3] for x in lines[1:4]] == ["1. ", "2. ", "3. "] and "kharcha nikaal kar ≈ Rs " in lines[2]
    assert lines[4].startswith("Lahore paas wali mandi se ≈ Rs ") and lines[5].startswith("Kharcha: gaadi ka kiraya Rs ")
    assert lines[5].endswith("commission 6% · Demo data (synthetic)")
    assert [b["id"] for b in gw.buttons[0]] == ["DETAIL_1", "TRANSPORT", "ALERT"]
    (_, i_in, t_in, _), (_, i_out, _, v_out) = log_rows(conn)
    call = {"name": "best_mandis", "args": {"crop": "ONION", "origin": "OKARA", "quantity_kg": 2000}}
    assert (i_in, t_in) == ("WHERE_TO_SELL", [call])
    assert (i_out, v_out) == ("WHERE_TO_SELL", {"used": "template_only", "attempts": []})
    shown = conn.execute("SELECT kind, run_id, positions, reply_wamid FROM answer_shown WHERE user_key = 'US.F'").fetchall()
    assert shown == [("F2", "R-20251218", [r["mandi_id"] for r in w["rows"]], "wamid.OUT")]
    handlers.handle_turn(conn, job)  # a re-claim: no second send, no second answer_shown row
    assert len(gw.sends) == 1 and conn.execute("SELECT count(*) FROM answer_shown").fetchone() == (1,)


def test_done_scenario_3b_text_forecast_next_week(mandi_db, gw):
    issue = date(2025, 12, 2)
    put_run(mandi_db, "ONION", "LAHORE", date(2025, 12, 1), 5000)  # an older run: never read
    rows = put_run(mandi_db, "ONION", "LAHORE", issue)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore mein pyaz ka agle hafte ka andaza?"))
    p10, p50, p90 = rows[issue + timedelta(6)]  # h = 7 -> issue + 6 (a Monday)
    f = {"crop_id": "ONION", "mandi_id": "LAHORE", "h": 7, "p10": p10, "p50": p50, "p90": p90, "reasons": []}
    body = gw.sends[0][1]
    assert gw.sends == [(NUMBER, render.forecast(f, "ru").text)]
    assert body.startswith("Pyaz · Lahore · agle 7 din ka andaza\n")
    assert (f"Rs {render.rs(render.per_mann(p10))}–{render.rs(render.per_mann(p90))} fi mann (80% andaza) · beech ka andaza"
            f" Rs {render.rs(render.per_mann(p50))}") in body
    assert "Ye andaza hai, waada nahi." in body and body.endswith("Demo data (synthetic)")
    assert [b["id"] for b in gw.buttons[0]] == ["F2", "ALERT", "OTHER_MANDI"]
    (_, i_in, t_in, _), (_, _, _, v_out) = log_rows(mandi_db)
    assert (i_in, t_in) == ("FORECAST", [{"name": "get_forecast", "args": {"crop": "ONION", "mandi": "LAHORE", "h": 7}}])
    assert v_out["used"] == "template_only"


def test_forecast_gate_closed_says_andaza_nahi_with_the_latest_rate(mandi_db, gw):
    put_run(mandi_db, "ONION", "LAHORE", date(2025, 12, 2), eligible=False)  # rows exist, the series is not eligible
    put_price(mandi_db, "ONION", "LAHORE", 7000)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore mein pyaz ka agle hafte ka andaza?"))
    expected = render.no_forecast(price_now(mandi_db, "ONION", "LAHORE", datetime.now(UTC)), "ru", "ONION", "LAHORE")
    assert gw.sends == [(NUMBER, expected.text)]
    assert "data poora nahi" in gw.sends[0][1] and "Rs 2,760–2,840 fi mann (40 kg)" in gw.sends[0][1]


def test_where_to_sell_without_a_candidate_says_so_without_numbers(mandi_db, gw, monkeypatch):
    no_osrm(monkeypatch)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"))
    body = gw.sends[0][1]
    assert gw.sends == [(NUMBER, render.no_mandi("ONION", "OKARA", "ru").text)] and gw.buttons == []
    assert body.startswith("Pyaz · Okara se 150 km ke andar") and not re.search(r"\d", body.replace("150", ""))
    assert mandi_db.execute("SELECT count(*) FROM answer_shown").fetchone() == (0,)


def test_osrm_failure_gives_the_no_candidate_reply(mandi_db, gw, monkeypatch):
    osrm = no_osrm(monkeypatch)
    put_run(mandi_db, "ONION", "OKARA", date(2025, 12, 19))  # eligible, but no cached distance: OSRM is asked and fails
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"))
    assert len(osrm) == 1 and gw.sends == [(NUMBER, render.no_mandi("ONION", "OKARA", "ru").text)]
    assert mandi_db.execute("SELECT count(*) FROM distance").fetchone() == (0,)  # a failure is never cached


# --- task 13.2: voice end to end (STT in the turn → the same pipeline; echo-confirm), D-061 ----------------------------------
S2 = "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"  # file 10 scenario 2


def by_voice(monkeypatch, tmp_path, text, meta=None) -> list:
    """Every voice note downloads to a temp file and transcribes to `text` (None: no transcript, `meta` says why).
    Returns the paths speech.transcribe was called with."""
    calls = []

    def download(mid):
        f = tmp_path / f"n{next(_n)}.ogg"
        f.write_bytes(b"")
        return str(f)

    def transcribe(path):
        calls.append(path)
        return text, meta or {"precheck": "OK", "attempts": []}
    monkeypatch.setattr(gateway, "download_media", download)
    monkeypatch.setattr(speech, "transcribe", transcribe)
    return calls


def s2_runs(conn, monkeypatch):
    """The scenario 2 forecast rows (as in the 13.1 text test), the cached road km, and no OSRM."""
    no_osrm(monkeypatch)
    distance.load(conn)
    for m, p50 in (("OKARA", 7000), ("SAHIWAL", 7100), ("KASUR", 7050), ("LAHORE", 9000)):
        put_run(conn, "ONION", m, date(2025, 12, 19), p50)


def state_of(conn, user="US.F"):
    return conn.execute("SELECT state FROM query_state WHERE user_key = %s", (user,)).fetchone()[0]


def test_done_scenario_2_voice_gets_the_same_reply_as_text(mandi_db, gw, monkeypatch, tmp_path):
    conn = mandi_db
    s2_runs(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, S2, user="US.T"))  # the text turn: the oracle
    by_voice(monkeypatch, tmp_path, S2)
    handlers.handle_turn(conn, seed_turn(conn, mtype="audio"))
    assert gw.sends[1] == gw.sends[0] and gw.buttons[1] == gw.buttons[0]  # same reply text + buttons, Roman Urdu
    assert gw.sends[1][1].startswith("Pyaz · 50 mann · Okara se\n1. ")  # quantity echoed in the header (R-03)
    (_, i_in, t_in, _), (_, i_out, _, v_out) = log_rows(conn)
    call = {"name": "best_mandis", "args": {"crop": "ONION", "origin": "OKARA", "quantity_kg": 2000}}
    assert (i_in, t_in, i_out, v_out["used"]) == ("WHERE_TO_SELL", [call], "WHERE_TO_SELL", "template_only")
    assert conn.execute("SELECT modality, text_or_transcript FROM message_log WHERE user_key = 'US.F' AND direction = 'in'"
                        ).fetchall() == [("voice", S2)]
    state = state_of(conn)
    assert {state[s]["source"] for s in ("intent", "crop", "place", "quantity")} == {"voice"} and "confirm" not in state
    assert conn.execute("SELECT count(*) FROM answer_shown WHERE user_key = 'US.F'").fetchone() == (1,)


def test_urdu_script_transcript_gets_a_roman_urdu_reply(mandi_db, gw, monkeypatch, tmp_path):
    put_price(mandi_db, "ONION", "LAHORE", 7000)
    by_voice(monkeypatch, tmp_path, "لاہور میں پیاز کا ریٹ کیا ہے")  # typed, this text is answered in Urdu script
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, mtype="audio"))
    assert gw.sends == [(NUMBER, render.price(price_now(mandi_db, "ONION", "LAHORE", datetime.now(UTC)), "ru").text)]


def test_implausible_quantity_by_voice_asks_first_then_haan_answers(mandi_db, gw, monkeypatch, tmp_path):
    conn, said = mandi_db, S2.replace("pachaas", "5000")
    s2_runs(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, said, user="US.T"))  # typed: answered at once (no echo-confirm for text)
    by_voice(monkeypatch, tmp_path, said)
    handlers.handle_turn(conn, seed_turn(conn, mtype="audio"))
    assert gw.sends[1] == (NUMBER, "Aapne kaha: pyaz, Okara, 5,000 mann. Sahi?\nDemo data (synthetic)")
    assert gw.buttons[1] == [{"id": "VC_YES", "title": "Haan"}, {"id": "VC_NO", "title": "Badlein"}]
    assert conn.execute("SELECT count(*) FROM answer_shown WHERE user_key = 'US.F'").fetchone() == (0,)  # no F2 yet
    (_, i_in, t_in, _), _ = log_rows(conn)
    assert (i_in, t_in) == ("WHERE_TO_SELL", [])  # no tool ran
    state = state_of(conn)
    assert state["confirm"]["tool"]["args"]["quantity_kg"] == 200000 and state["quantity"]["confirmed"] is False
    handlers.handle_turn(conn, seed_turn(conn, "VC_YES", mtype="interactive"))  # [Haan]
    assert gw.sends[2] == gw.sends[0] and gw.buttons[2] == gw.buttons[0]  # the F2 answer, as typed
    state = state_of(conn)
    assert "confirm" not in state and all(state[s]["confirmed"] for s in ("intent", "crop", "place", "quantity"))
    assert conn.execute("SELECT count(*) FROM answer_shown WHERE user_key = 'US.F'").fetchone() == (1,)
    assert log_rows(conn)[-1][1] == "WHERE_TO_SELL"


def test_typed_haan_also_confirms(mandi_db, gw, monkeypatch, tmp_path):
    no_osrm(monkeypatch)
    by_voice(monkeypatch, tmp_path, S2.replace("pachaas", "5000"))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, mtype="audio"))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Haan!"))
    assert gw.sends[1] == (NUMBER, render.no_mandi("ONION", "OKARA", "ru").text)  # answered (no forecast rows here)


def test_badlein_clears_the_heard_slots_and_another_message_drops_the_question(mandi_db, gw, monkeypatch, tmp_path):
    no_osrm(monkeypatch)
    by_voice(monkeypatch, tmp_path, S2.replace("pachaas", "5000"))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, mtype="audio"))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "VC_NO", mtype="interactive"))  # [Badlein]
    assert gw.sends[1] == (NUMBER, render.voice_retell("ru").text)
    assert gw.sends[1][1] == "Theek hai. Dobara bol kar ya likh kar bata dein.\nDemo data (synthetic)"
    assert state_of(mandi_db) == {}  # every slot the note set is cleared
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, mtype="audio"))  # asked again ...
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore mein pyaz ka rate"))  # ... and answered with a new question
    assert gw.sends[3] == (NUMBER, render.price(None, "ru", "ONION", "LAHORE").text)
    assert "confirm" not in state_of(mandi_db)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "VC_YES", mtype="interactive"))  # a late tap: nothing pending
    assert gw.sends[4] == (NUMBER, render.unknown("ru").text)  # no echo for taps any more (14.2)


def test_fuzzy_place_by_voice_asks_first_but_not_by_text(mandi_db, gw, monkeypatch, tmp_path):
    no_osrm(monkeypatch)
    said = S2.replace("Okara", "Okaraa")  # fuzzy match, not an exact alias
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, said, user="US.T"))
    by_voice(monkeypatch, tmp_path, said)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, mtype="audio"))
    assert gw.sends == [(NUMBER, render.no_mandi("ONION", "OKARA", "ru").text),
                        (NUMBER, render.voice_confirm(["ONION"], "OKARA", 50, "ru").text)]
    assert gw.sends[1][1].startswith("Aapne kaha: pyaz, Okara, 50 mann. Sahi?")


def test_fuzzy_crop_by_voice_asks_first(mandi_db, gw, monkeypatch, tmp_path):
    no_osrm(monkeypatch)
    by_voice(monkeypatch, tmp_path, S2.replace("pyaz", "pyaaaz"))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, mtype="audio"))
    assert gw.sends == [(NUMBER, render.voice_confirm(["ONION"], "OKARA", 50, "ru").text)]


@pytest.mark.parametrize("meta, reply", [({"precheck": "SILENT", "attempts": []}, speech.SILENT_TEXT),
                                         ({"precheck": "TOO_SHORT"}, speech.TOO_SHORT_TEXT),
                                         ({"precheck": "OK", "attempts": [{"outcome": "error"}]}, speech.FAILED_TEXT)])
def test_note_without_a_transcript_gets_the_fixed_reply_and_no_parse(conn, gw, monkeypatch, tmp_path, meta, reply):
    job = seed_turn(conn, mtype="audio")
    conn.execute("INSERT INTO query_state (user_key, state) VALUES ('US.F', %s)", (Jsonb({"crop": {"value": "ONION"}}),))
    monkeypatch.setattr(handlers, "parse_burst", lambda *a: pytest.fail("parsed a turn with no text"))
    by_voice(monkeypatch, tmp_path, None, meta)
    handlers.handle_turn(conn, job)
    assert gw.sends == [(NUMBER, reply)] and state_of(conn) == {"crop": {"value": "ONION"}}
    assert conn.execute("SELECT patch FROM query_patch_log WHERE user_key = 'US.F'").fetchone() == ([],)


def test_note_cut_at_120_s_says_so_before_the_answer(conn, gw, monkeypatch, tmp_path):
    by_voice(monkeypatch, tmp_path, "aloo ka rate", {"precheck": "OK", "truncated": True, "attempts": []})
    handlers.handle_turn(conn, seed_turn(conn, mtype="audio"))
    assert gw.sends == [(NUMBER, f"{speech.TRUNCATED_NOTE}\n{ASK_PLACE}")]


@pytest.mark.parametrize("said", ["Stop.", "بند کرو۔"])
def test_spoken_stop_deletes_the_farmer(conn, gw, monkeypatch, tmp_path, said):
    handlers.handle_turn(conn, seed_turn(conn, "pyaz ka rate", user="US.GONE"))
    by_voice(monkeypatch, tmp_path, said)
    handlers.handle_turn(conn, seed_turn(conn, mtype="audio", user="US.GONE"))
    assert gw.sends[-1] == (NUMBER, handlers.STOP_TEXT)
    assert count_for(conn, "US.GONE") == dict.fromkeys(FARMER_TABLES, 0)


def test_done_voice_then_quick_text_the_final_state_reflects_the_text(mandi_db, gw, monkeypatch, tmp_path):
    """Task 14.1 DONE (file 09 R-02): a typed correction sent while the note is being transcribed wins, without a second
    STT call, and the typed place is never echo-confirmed."""
    conn = mandi_db
    put_price(conn, "ONION", "LAHORE", 7000)
    calls = by_voice(monkeypatch, tmp_path, "pyaz ka rate okara")
    stt = speech.transcribe

    def transcribe(path):  # the farmer types the correction during STT
        seed_turn(conn, "nahi Lahore")
        return stt(path)
    monkeypatch.setattr(speech, "transcribe", transcribe)
    handlers.handle_turn(conn, seed_turn(conn, mtype="audio"))
    assert gw.sends == [(NUMBER, render.price(price_now(conn, "ONION", "LAHORE", datetime.now(UTC)), "ru").text)]
    assert conn.execute("SELECT count(*) FROM outbound_message").fetchone() == (1,) and len(calls) == 1
    st = state_of(conn)
    assert (st["place"]["value"]["canonical"], st["place"]["source"]) == ("LAHORE", "text")
    assert (st["crop"]["value"], st["crop"]["source"]) == ("ONION", "voice")


# --- task 14.2: follow-ups end to end (file 10 scenario 3, file 06 §4.1, file 09 R-04), D-064 ------------------------------
ISSUE = date(2025, 12, 19)  # Fri, as scenario 2 above: the delay-1 arrival day trades too
P50 = {"ONION": {"OKARA": 7000, "SAHIWAL": 7100, "KASUR": 7050, "LAHORE": 9000},
       "TOMATO": {"OKARA": 5000, "SAHIWAL": 5600, "FAISALABAD": 6400, "PAKPATTAN": 5200}}


def f2_db(conn, monkeypatch):
    """Cached distances + one run for every series in P50; returns {crop: {mandi: {target: (p10, p50, p90)}}}."""
    no_osrm(monkeypatch)
    distance.load(conn)
    return {c: {m: put_run(conn, c, m, ISSUE, p) for m, p in ms.items()} for c, ms in P50.items()}


def f2_oracle(conn, fc, crop, mann):
    km = dict(conn.execute("SELECT mandi_id, road_km::float FROM distance WHERE origin_key = 'OKARA' AND mandi_id = ANY(%s)",
                           (list(fc[crop]),)).fetchall())
    want = {(m, f2.delay_days(k)): fc[crop][m][ISSUE + timedelta(f2.delay_days(k))] for m, k in km.items()}
    return f2.where_to_sell(crop, "OKARA", mann, km, want, "R-20251218"), km


def detail_oracle(fc, km, crop, m, mann):
    return f2.detail(crop, "OKARA", m, mann, km[m], fc[crop][m][ISSUE + timedelta(f2.delay_days(km[m]))], "R-20251218")


def no_llm(monkeypatch) -> list:
    """A model is configured, so an LLM turn would call it; record any call (follow-ups must be answered by rules)."""
    calls = []

    def post(body, timeout):
        calls.append(body)
        raise handlers.turn.LLMError("no model in tests")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(handlers.turn, "_post", post)
    return calls


def test_done_scenario_3_follow_ups_end_to_end(mandi_db, gw, monkeypatch):
    """Task 14.2 DONE shape (file 10 scenario 3): 2 → 3a crop switch → 3b position 2 of the 3a list, mandi echoed,
    F1 h = 7 → 3c '100 bori' asks the bag weight → [50 kg] → 5,000 kg = 125 mann echoed, F2 re-run. No LLM call."""
    conn, llm = mandi_db, no_llm(monkeypatch)
    fc = f2_db(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"))
    onion, _ = f2_oracle(conn, fc, "ONION", 50)
    assert gw.sends[0][1] == render.where_to_sell(onion, "ru").text

    handlers.handle_turn(conn, seed_turn(conn, "Aur tamatar?"))  # 3a
    tomato, km = f2_oracle(conn, fc, "TOMATO", 50)
    assert gw.sends[1][1] == render.where_to_sell(tomato, "ru").text
    assert gw.sends[1][1].startswith("Tamatar · 50 mann · Okara se\n")

    handlers.handle_turn(conn, seed_turn(conn, "2 number wali mandi ka agle hafte ka andaza?"))  # 3b
    m2 = tomato["rows"][1]["mandi_id"]
    assert m2 != onion["rows"][1]["mandi_id"]  # the lists differ at 2: a literal R-04 would ask here
    f = forecast.get_forecast(conn, "TOMATO", m2, 7)
    name = render.place_name(m2, "ru")
    assert gw.sends[2][1] == render.ref_echo(2, m2, render.forecast(f, "ru"), "ru").text
    assert gw.sends[2][1].startswith(f"2 number: {name}\nTamatar · {name} ·")

    handlers.handle_turn(conn, seed_turn(conn, "Nahi, 100 bori hain"))  # 3c
    assert gw.sends[3][1] == render.clarify("quantity_unit", "ru").text
    assert [b["id"] for b in gw.buttons[-1]] == ["BAG_50", "BAG_100", "BAG_OTHER"]
    assert qstate.pending(conn, "US.F", datetime.now(UTC))["slot"] == "quantity_unit"
    handlers.handle_turn(conn, seed_turn(conn, "BAG_50", mtype="interactive"))  # [50 kg]
    tomato125, _ = f2_oracle(conn, fc, "TOMATO", 125)
    assert gw.sends[4][1] == render.bori_echo(100, 50, 5000, render.where_to_sell(tomato125, "ru"), "ru").text
    assert gw.sends[4][1].startswith("100 bori × 50 kg = 5,000 kg = 125 mann\nTamatar · 125 mann · Okara se\n")
    assert qstate.pending(conn, "US.F", datetime.now(UTC)) is None

    assert qstate.snapshot(state_of(conn)) == {"intent": "WHERE_TO_SELL", "crop": "TOMATO", "place": {
        "canonical": "OKARA", "role": "ORIGIN"}, "quantity_kg": 5000, "horizon": {"kind": "DAYS", "h": 7}}
    assert conn.execute("SELECT crop_id FROM answer_shown ORDER BY answer_id").fetchall() == [
        ("ONION",), ("TOMATO",), ("TOMATO",)]
    assert llm == [] and all(render.SYNTH in body for _, body in gw.sends)
    assert not any("Echo" in body for _, body in gw.sends)


def test_cross_answer_question_then_ref_tap_answers_the_kept_message(mandi_db, gw, monkeypatch):
    """R-04 (D-064 reading): two recent tomato lists with different mandis at 2 → ask with 2 buttons; the tap answers."""
    conn = mandi_db
    fc = f2_db(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, "Okara se 50 mann tamatar kahan bechoon"))
    tomato, km = f2_oracle(conn, fc, "TOMATO", 50)
    first = [r["mandi_id"] for r in tomato["rows"]]
    qstate.record_answer(conn, "US.F", "F2", "R-20251218", [first[0], first[2], first[1]], "wamid.X", datetime.now(UTC),
                         "TOMATO")
    handlers.handle_turn(conn, seed_turn(conn, "2 number wali ki tafseel"))
    assert gw.sends[1][1] == render.ref_ask(2, [first[2], first[1]], "ru").text
    assert [b["id"] for b in gw.buttons[-1]] == [f"REF:{first[2]}", f"REF:{first[1]}"]
    handlers.handle_turn(conn, seed_turn(conn, f"REF:{first[1]}", mtype="interactive"))
    d = detail_oracle(fc, km, "TOMATO", first[1], 50)
    assert gw.sends[2][1] == render.ref_echo(2, first[1], render.f2_detail(d, "ru"), "ru").text
    assert "ask_ref" not in state_of(conn) and qstate.snapshot(state_of(conn))["quantity_kg"] == 2000


def test_three_wali_and_a_listed_mandi_name_give_that_mandis_detail_card(mandi_db, gw, monkeypatch):
    """D-096: "3 wali ki tafseel", "<mandi 2> ki tafseel" and "<mandi 3> ka hisaab" = the F2 detail card (no list asked,
    even with the list pasted into the message); a mandi not in the list is not a position."""
    conn = mandi_db
    fc = f2_db(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, "Okara se 50 mann tamatar kahan bechoon"))
    tomato, km = f2_oracle(conn, fc, "TOMATO", 50)
    ms = [r["mandi_id"] for r in tomato["rows"]]
    names = [render.place_name(m, "ru") for m in ms]
    pasted = "Tamatar 50 mann Okara se " + " ".join(f"{i}. {n}" for i, n in enumerate(names, 1))
    for text, pos in (("3 wali ki tafseel", 3), (f"{names[1]} ki tafseel", 2), (f"{names[2]} ka hisaab", 3),
                      (f"{pasted} {names[1]} ki tafseel", 2)):
        handlers.handle_turn(conn, seed_turn(conn, text))
        d = detail_oracle(fc, km, "TOMATO", ms[pos - 1], 50)
        assert gw.sends[-1][1] == render.ref_echo(pos, ms[pos - 1], render.f2_detail(d, "ru"), "ru").text, text
    assert qstate.snapshot(state_of(conn))["intent"] == "WHERE_TO_SELL"
    assert qstate.snapshot(state_of(conn))["place"] == {"canonical": "OKARA", "role": "ORIGIN"}


def test_reference_without_a_recent_list_asks_for_the_mandi(mandi_db, gw, monkeypatch):
    f2_db(mandi_db, monkeypatch)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "2 number wali ki tafseel"))  # nothing stored, nothing shown
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore mein pyaz ka rate", user="US.G"))  # a price: no list
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "pehli wali ka rate", user="US.G"))
    assert gw.sends[0][1] == gw.sends[2][1] == render.ref_lost("ru").text


def test_doosra_then_a_typed_bag_weight_and_the_detail_button(mandi_db, gw, monkeypatch):
    conn = mandi_db
    fc = f2_db(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, "Okara se 30 bori tamatar kahan bechoon"))  # a fresh question with bori
    assert gw.sends[0][1] == render.clarify("quantity_unit", "ru").text
    handlers.handle_turn(conn, seed_turn(conn, "BAG_OTHER", mtype="interactive"))  # [Doosra]
    assert gw.sends[1][1] == render.clarify("bag_kg", "ru").text
    handlers.handle_turn(conn, seed_turn(conn, "60 kg"))
    w, km = f2_oracle(conn, fc, "TOMATO", 45)  # 30 × 60 kg = 1,800 kg = 45 mann
    assert gw.sends[2][1] == render.bori_echo(30, 60, 1800, render.where_to_sell(w, "ru"), "ru").text
    handlers.handle_turn(conn, seed_turn(conn, "DETAIL_1", mtype="interactive"))  # [1 ki tafseel]
    m = w["rows"][0]["mandi_id"]
    assert gw.sends[3][1] == render.ref_echo(1, m, render.f2_detail(detail_oracle(fc, km, "TOMATO", m, 45), "ru"), "ru").text


def test_place_add_crop_tap_and_fixed_taps(mandi_db, gw):
    put_price(mandi_db, "POTATO", "SAHIWAL", 4000)
    put_price(mandi_db, "POTATO", "LAHORE", 4200)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Sahiwal mein aloo ka rate"))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore ka bhi batao"))
    now = datetime.now(UTC)
    both = render.join([render.price(price_now(mandi_db, "POTATO", m, now), "ru") for m in ("SAHIWAL", "LAHORE")])
    assert gw.sends[1][1] == both.text
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "rate batao", user="US.G"))  # no crop: the crop buttons
    assert gw.buttons[-1][0]["id"].startswith("CROP:")
    put_price(mandi_db, "TOMATO", "LAHORE", 3000)
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Lahore", user="US.G"))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "CROP:TOMATO", mtype="interactive", user="US.G"))
    assert gw.sends[-1][1] == render.price(price_now(mandi_db, "TOMATO", "LAHORE", datetime.now(UTC)), "ru").text
    for tap, want in (("ALERT", render.alert_how("ru")), ("TRANSPORT", render.not_yet("ru")),
                      ("OTHER_MANDI", render.clarify("place", "ru")), ("REF:LAHORE", render.ref_lost("ru"))):
        handlers.handle_turn(mandi_db, seed_turn(mandi_db, tap, mtype="interactive"))
        assert gw.sends[-1][1] == want.text, tap
    assert "Jab Lahore mein tamatar 5500 se upar jaye to mujhe batana" in render.alert_how("ru").text  # the typed way (D-092)


def test_scenario_3b_with_an_autocorrected_or_missing_time_phrase(mandi_db, gw, monkeypatch):
    """D-070 (the 15.4 live run typed "angle hafte"): an autocorrected "agle" still answers the position's forecast; no
    time phrase at all asks "kitne din?" and the bare answer ("agle hafte") is about the same position, not the origin."""
    conn, llm = mandi_db, no_llm(monkeypatch)
    fc = f2_db(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"))
    handlers.handle_turn(conn, seed_turn(conn, "Aur tamatar?"))
    tomato, _ = f2_oracle(conn, fc, "TOMATO", 50)
    m2 = tomato["rows"][1]["mandi_id"]
    want = render.ref_echo(2, m2, render.forecast(forecast.get_forecast(conn, "TOMATO", m2, 7), "ru"), "ru").text

    handlers.handle_turn(conn, seed_turn(conn, "2 number wali mandi ka angle hafte ka andaza?"))
    assert gw.sends[-1][1] == want

    # another farmer, no horizon stored yet (the first one's "angle hafte" stored h 7, so it would not be asked)
    u = "US.G"
    handlers.handle_turn(conn, seed_turn(conn, "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?", user=u))
    handlers.handle_turn(conn, seed_turn(conn, "Aur tamatar?", user=u))
    handlers.handle_turn(conn, seed_turn(conn, "2 number wali mandi ka andaza?", user=u))
    assert gw.sends[-1][1] == render.clarify("horizon", "ru").text
    handlers.handle_turn(conn, seed_turn(conn, "agle hafte", user=u))
    assert gw.sends[-1][1] == want                       # Sahiwal (position 2), not the stored origin Okara
    handlers.handle_turn(conn, seed_turn(conn, "agle hafte", user=u))  # the hold is for one turn only: a plain follow-up
    assert not gw.sends[-1][1].startswith("2 number:")
    assert llm == []


def test_a_new_question_after_the_horizon_question_is_not_glued_to_the_position(mandi_db, gw, monkeypatch):
    conn = mandi_db
    no_llm(monkeypatch)
    f2_db(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"))
    handlers.handle_turn(conn, seed_turn(conn, "2 number wali mandi ka andaza?"))
    handlers.handle_turn(conn, seed_turn(conn, "Lahore mein aloo ka agle hafte ka andaza"))
    assert not gw.sends[-1][1].startswith("2 number:")


def test_a_bare_andaza_after_an_answer_asks_only_the_horizon(mandi_db, gw, monkeypatch):
    """Review of D-070: "aur andaza?" after a tomato answer is a follow-up of the stored question: it asks "kitne din?",
    not "kaunsi fasal?"; the answer then forecasts the stored crop and place."""
    conn = mandi_db
    no_llm(monkeypatch)
    f2_db(conn, monkeypatch)
    handlers.handle_turn(conn, seed_turn(conn, "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"))
    handlers.handle_turn(conn, seed_turn(conn, "aur andaza?"))
    assert gw.sends[-1][1] == render.clarify("horizon", "ru").text


# --- 16.2 (D-074): scenario 5b without an intent word, LLM configured ----------------------------------------------------

def test_scenario_5b_uncovered_place_gets_the_coverage_reply_and_no_llm_turn(conn, gw, monkeypatch):
    llm = FakeGemini(monkeypatch)  # an empty script: any LLM call would fail the test
    handlers.handle_turn(conn, seed_turn(conn, "Hyderabad mein pyaz?"))
    assert gw.sends == [(NUMBER, render.out_of_coverage("ru").text)] and llm.reqs == []
    assert not re.search(r"\d", gw.sends[0][1])


def test_an_uncovered_follow_up_keeps_the_stored_question(mandi_db, gw):
    """D-074 review: "aur kapas?" after an F2 list gets the coverage reply and must not turn the stored WHERE_TO_SELL into
    PRICE_NOW (the promotion is the parse's, not a word the farmer said), so "aur tamatar?" is still a list."""
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "Mere paas 50 mann pyaz hai Okara mein, kahan bechoon?"))
    handlers.handle_turn(mandi_db, seed_turn(mandi_db, "aur kapas?"))
    assert gw.sends[-1] == (NUMBER, render.out_of_coverage("ru").text)
    state = mandi_db.execute("SELECT state FROM query_state WHERE user_key = 'US.F'").fetchone()[0]
    assert state["intent"]["value"] == "WHERE_TO_SELL" and state["crop"]["value"] == "ONION"
