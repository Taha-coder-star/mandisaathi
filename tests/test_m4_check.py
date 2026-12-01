"""Task 15.4: the M4 checker itself (scripts/m4_check.py). The S-DEMO sim run needs the restored dump, so it is run by
hand (handoffs/2026-12-02_15.4_M4_live_check.md); here: the comparison, the step list from the real golden files, and
the live reader on rows shaped like the VM's after a phone ran the scenario."""
from datetime import timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.migrate import migrate
from app.render import CONSENT_TEXT
from scripts import m4_check


def test_steps_follow_scenarios_2_and_3_from_the_golden_files():
    g = m4_check.load_golden()
    st = m4_check.steps(g)
    assert [s["id"] for s in st] == ["s2", "s3a", "s3b", "s3c.ask", "s3c.tap"]
    assert [s["kind"] for s in st] == ["voice", "text", "text", "text", "tap"]
    assert st[0]["send"] == "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?" and st[4]["send"] == "BAG_50"
    assert st[3]["want"]["buttons"] == ["BAG_50", "BAG_100", "BAG_OTHER"]


def test_compare_is_exact_on_text_and_buttons():
    want = {"text": "1. Okara: Rs 3,606\nDemo data (synthetic)", "buttons": ["DETAIL_1"]}
    assert m4_check.compare(want, dict(want)) == (True, "")
    ok, diff = m4_check.compare(want, {"text": "1. Okara: Rs 3,607\nDemo data (synthetic)", "buttons": ["DETAIL_1"]})
    assert not ok and "-1. Okara: Rs 3,606" in diff and "+1. Okara: Rs 3,607" in diff
    ok, diff = m4_check.compare(want, {"text": want["text"], "buttons": []})
    assert not ok and "buttons" in diff
    assert m4_check.compare(want, None)[0] is False


# --- live reader -----------------------------------------------------------------------------------------------------------

def golden():
    r = lambda t, b=(): {"text": t, "buttons": list(b)}  # noqa: E731
    return {"s2": {"message": "S2 line", "intent": "WHERE_TO_SELL", "reply": r("onion list", ["DETAIL_1"]),
                   "f2": {"crop_id": "ONION", "origin_id": "OKARA", "quantity_kg": 2000}},
            "s3a": {"message": "Aur tamatar?", "reply": r("tomato list")},
            "s3b": {"message": "2 number", "reply": r("sahiwal andaza")},
            "s3c": {"message": "100 bori", "steps": [{"reply": r("bori kg?", ["BAG_50"])},
                                                     {"tap": "BAG_50", "reply": r("125 mann list")}]}}


@pytest.fixture
def conn(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as c:
        yield c


def phone_ran(conn, replies, user="ab12cd34ef", reply_after_s=6.0, slots=("ONION", "OKARA", 2000), used="template_only",
              consent=True):
    """The VM rows after a phone sent the voice note and the follow-ups: the voice inbound + its parse, then each reply
    (outbound_message + its message_log out row, reply_after_s after the voice note for the first one)."""
    conn.execute("INSERT INTO wa_user (user_key, consent_at) VALUES (%s, now())", (user,))
    t0 = conn.execute("SELECT now() - interval '5 minutes'").fetchone()[0]
    conn.execute("INSERT INTO inbound_event (dedup_key, kind, user_key, payload, received_at) VALUES ('wamid.V', 'message',"
                 " %s, %s, %s)", (user, Jsonb({"message": {"id": "wamid.V", "type": "audio", "audio": {"id": "M"}}}), t0))
    crop, origin, kg = slots
    conn.execute("INSERT INTO message_log (user_key, wamid, direction, modality, text_or_transcript, intent, tool_calls_json)"
                 " VALUES (%s, 'wamid.V', 'in', 'voice', 'transcript', 'WHERE_TO_SELL', %s)",
                 (user, Jsonb([{"name": "best_mandis", "args": {"crop": crop, "origin": origin, "quantity_kg": kg}}])))
    job = conn.execute("INSERT INTO job (kind, user_key, payload) VALUES ('turn', %s, '{}') RETURNING id", (user,)).fetchone()[0]
    out = ([{"text": CONSENT_TEXT, "buttons": []}] if consent else []) + replies
    for i, r in enumerate(out):
        at = t0 + timedelta(seconds=reply_after_s + i)
        w = f"wamid.O{i}"
        conn.execute("INSERT INTO outbound_message (job_id, seq, user_key, wamid, body, status, created_at)"
                     " VALUES (%s, %s, %s, %s, %s, 'sent', %s)",
                     (job, i, user, w, Jsonb({"type": "buttons" if r["buttons"] else "text", "text": r["text"],
                                              "buttons": [{"id": b, "title": b} for b in r["buttons"]]}), at))
        if r["text"] != CONSENT_TEXT:
            conn.execute("INSERT INTO message_log (user_key, wamid, direction, modality, text_or_transcript,"
                         " validator_result, created_at) VALUES (%s, %s, 'out', 'text', %s, %s, %s)",
                         (user, w, r["text"], Jsonb({"used": used}), at))


def wants(g):
    return [s["want"] for s in m4_check.steps(g)]


def test_live_passes_when_every_real_reply_equals_the_golden(conn):
    g = golden()
    phone_ran(conn, wants(g))
    checks, results = m4_check.run_live(conn, g, None)
    assert all(r["pass"] for r in results), results
    assert all(ok for _, ok, _ in checks), checks
    assert any("7.0 s" in d for _, _, d in checks)  # to the answer (consent at 6 s, answer 1 s later), not the consent


@pytest.mark.parametrize("kw, failing", [
    ({"reply_after_s": 11.0}, "voice reply"),
    ({"slots": ("ONION", "SAHIWAL", 2000)}, "transcript critical slots"),
    ({"used": "llm"}, "no LLM-written reply"),
])
def test_live_fails_on_slow_voice_wrong_transcript_or_an_llm_reply(conn, kw, failing):
    g = golden()
    phone_ran(conn, wants(g), **kw)
    checks, results = m4_check.run_live(conn, g, None)
    assert all(r["pass"] for r in results)
    assert [n for n, ok, _ in checks if not ok] and all(failing in n for n, ok, _ in checks if not ok)


def test_live_fails_a_step_whose_reply_differs_or_is_missing(conn):
    g = golden()
    got = wants(g)
    got[2] = {"text": "kasur andaza", "buttons": []}
    phone_ran(conn, got[:4])                                  # 3b wrong, the [50 kg] reply never came
    checks, results = m4_check.run_live(conn, g, None)
    assert [r["pass"] for r in results] == [True, True, False, True, False]
    assert any(n == "exactly one reply per step" and not ok for n, ok, _ in checks)


def test_live_picks_the_phone_by_prefix(conn):
    g = golden()
    phone_ran(conn, wants(g), user="ab12cd34ef")
    with pytest.raises(SystemExit):
        m4_check.run_live(conn, g, "zz")
    assert all(r["pass"] for r in m4_check.run_live(conn, g, "ab12")[1])


def test_live_skips_an_alert_sent_between_the_replies(conn):
    """A 15.2 alert (job kind 'alert') reaching the test phone mid-scenario is not taken for a step's reply."""
    g = golden()
    phone_ran(conn, wants(g))
    job = conn.execute("INSERT INTO job (kind, user_key, payload) VALUES ('alert', 'ab12cd34ef', '{}') RETURNING id").fetchone()[0]
    conn.execute("INSERT INTO outbound_message (job_id, seq, user_key, wamid, body, status, created_at) VALUES"
                 " (%s, 1, 'ab12cd34ef', 'wamid.ALERT', %s, 'sent', (SELECT created_at FROM outbound_message"
                 " WHERE wamid = 'wamid.O2'))", (job, Jsonb({"type": "text", "text": "Alert: ..."})))
    checks, results = m4_check.run_live(conn, g, None)
    assert all(r["pass"] for r in results) and all(ok for _, ok, _ in checks)


def test_live_ignores_an_old_voice_note(conn):
    """A run older than --since (e.g. yesterday's passing one) is never re-read: no recent voice note = exit."""
    phone_ran(conn, wants(golden()))
    conn.execute("UPDATE inbound_event SET received_at = received_at - interval '1 day'")
    with pytest.raises(SystemExit, match="no voice note"):
        m4_check.run_live(conn, golden(), None)


def test_sim_is_refused_on_a_db_with_real_farmers(conn):
    assert m4_check.real_farmers(conn) == 0
    conn.execute("INSERT INTO wa_user (user_key, consent_at) VALUES ('M4.SIM.abc', now())")
    assert m4_check.real_farmers(conn) == 0                    # its own throwaway farmer does not count
    conn.execute("INSERT INTO wa_user (user_key, consent_at) VALUES ('9f8e7d6c5b4a', now())")
    assert m4_check.real_farmers(conn) == 1
