"""Task 15.2 alert service (RFC C14 §7, file 06 §3, file 10 scenario 4; DECISIONS.md D-068).

DONE condition (file 11, 15.2): crossing → 1 alert; second crossing same day → none; SUSPECT row → none; STOP removes;
outside window → template path. Also: hysteresis, farmer cap, template budget, stale rate, the chat opt-in and the batch
hook. Each DB test gets a throwaway database and a stub gateway (tests/test_handlers.py), so nothing reaches WhatsApp.
"""
from datetime import date, datetime, time, timedelta

import psycopg
import pytest

from app import crypto, gateway, handlers, render
from app.migrate import migrate
from app.worker import Job, run_one
from mandi import alerts, batch
from mandi.gazetteer import load_gazetteer
from mandi.price import PKT, by_id, is_trading_day
from tests.test_handlers import ENC_KEY, NUMBER, StubGateway, seed_turn

D1, D2 = date(2026, 1, 13), date(2026, 1, 14)  # two trading days (asserted below)
CROP, MANDI, T = "TOMATO", "LAHORE", 2500       # file 10 scenario 4: Tamatar · Lahore · Rs 2,500 fi mann se upar
ABOVE_100KG, BELOW_100KG = 6500, 6000           # Rs 2,600 / Rs 2,400 fi mann: past T / back > 3% under it (2,425)


@pytest.fixture
def url(db, monkeypatch):
    migrate(db)
    monkeypatch.setenv("WA_NUMBER_ENC_KEY", ENC_KEY)
    return db


@pytest.fixture
def conn(url):
    """A migrated throwaway database with the gazetteer loaded (crop / mandi rows for the price_obs foreign keys)."""
    with psycopg.connect(url, autocommit=True) as c:
        load_gazetteer(c)
        yield c


@pytest.fixture
def gw(monkeypatch):
    return StubGateway(monkeypatch)


def as_of(d: date) -> datetime:
    return datetime.combine(d + timedelta(1), time(10), PKT)  # the morning after market day d


def put(conn, avg, d=D1, flag="OK", crop=CROP, mandi=MANDI):
    """One SYN row for market day d (min/max = avg ∓ 100 PKR/100 kg), published at 18:00 PKT that day; re-putting the same
    day replaces its numbers (a 'move' inside one day). Returns obs_id."""
    return conn.execute(
        "INSERT INTO price_obs (source, mandi_id, crop_id, market_date, reported_at, min_pkr100kg, max_pkr100kg,"
        " avg_pkr100kg, unit_raw, value_raw, outlier_flag, raw_ref, raw_sha256)"
        " VALUES ('SYN', %s, %s, %s, %s, %s, %s, %s, 'PKR/100kg', %s, %s, 't', 'h')"
        " ON CONFLICT (source, mandi_id, crop_id, grade, market_date) DO UPDATE SET min_pkr100kg = EXCLUDED.min_pkr100kg,"
        " max_pkr100kg = EXCLUDED.max_pkr100kg, avg_pkr100kg = EXCLUDED.avg_pkr100kg, outlier_flag = EXCLUDED.outlier_flag"
        " RETURNING obs_id",
        (mandi, crop, d, datetime.combine(d, time(18), PKT), avg - 100, avg + 100, avg, avg, flag)).fetchone()[0]


def farmer(conn, user="US.A", inbound_ago=timedelta(minutes=5)):
    conn.execute("INSERT INTO wa_user (user_key, consent_at, last_inbound_at) VALUES (%s, now(), now() - %s)"
                 " ON CONFLICT (user_key) DO UPDATE SET last_inbound_at = EXCLUDED.last_inbound_at", (user, inbound_ago))
    return user


def sub(conn, user="US.A", crop=CROP, mandi=MANDI, threshold=T, direction="ABOVE", armed=True, lang="ru"):
    return conn.execute(
        "INSERT INTO subscription (user_key, crop_id, mandi_id, direction, threshold_per_mann, armed, lang, to_enc,"
        " opted_in_at, confirm_wamid) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now(), 'wamid.OPTIN') RETURNING id",
        (user, crop, mandi, direction, threshold, armed, lang, crypto.encrypt(ENC_KEY, NUMBER))).fetchone()[0]


def evaluate(conn, d=D1):
    return alerts.evaluate(conn, d, as_of(d), log=lambda s: None)


def run_jobs(conn):
    while run_one(conn) is not None:
        pass


def events(conn, user="US.A"):
    return conn.execute("SELECT status, channel, obs_id FROM alert_event WHERE user_key = %s ORDER BY id", (user,)).fetchall()


def armed(conn, sid):
    return conn.execute("SELECT armed FROM subscription WHERE id = %s", (sid,)).fetchone()[0]


@pytest.fixture
def tpl(monkeypatch):
    """Records send_template calls (the stub gateway records text / buttons only)."""
    calls = []

    def send_template(to, name, lang, components=None):
        calls.append((to, name, lang, components))
        return f"wamid.TPL{len(calls)}"
    monkeypatch.setattr(gateway, "send_template", send_template)
    return calls


def test_the_test_days_are_trading_days():
    assert is_trading_day(D1) and is_trading_day(D2) and is_trading_day(D1 + timedelta(1))


# --- pure rules ---------------------------------------------------------------------------------------------------------

def test_the_rules_come_from_the_frozen_ps_v1_block():
    cfg = alerts.config()
    assert (cfg["rearm_pct"], cfg["max_per_subscription_per_day"], cfg["max_per_farmer_per_day"], cfg["from_suspect"]) == (
        0.03, 1, 3, False)
    assert cfg["daily_template_budget"] > 0


@pytest.mark.parametrize("armed_, value, direction, expected", [
    (True, 2501, "ABOVE", (True, False)),    # crossed: fire, disarm
    (True, 2500, "ABOVE", (False, True)),    # on the number is not above it
    (False, 2600, "ABOVE", (False, False)),  # disarmed: no second alert while it stays up
    (False, 2426, "ABOVE", (False, False)),  # back under, but not 3% under (2,425): still disarmed
    (False, 2425, "ABOVE", (False, True)),   # 3% back: re-armed
    (True, 1999, "BELOW", (True, False)),
    (False, 2059, "BELOW", (False, False)),  # BELOW re-arms at >= 2,060
    (False, 2060, "BELOW", (False, True)),
])
def test_hysteresis(armed_, value, direction, expected):
    threshold = 2500 if direction == "ABOVE" else 2000
    assert alerts.step(armed_, value, threshold, direction, 0.03) == expected


def test_compared_value_is_the_per_mann_number_a_farmer_sees():
    assert alerts.value_per_mann(by_id_stub(6250)) == render.per_mann(6250) == 2500
    assert alerts.value_per_mann(by_id_stub(6251.3)) == render.per_mann(6251.3) == 2501


def by_id_stub(avg):
    from mandi.price import Price
    return Price(1, CROP, MANDI, "SYN", None, D1, None, None, avg, 1, False)


# --- DONE condition -----------------------------------------------------------------------------------------------------

def test_done_crossing_sends_one_alert_with_the_crossing_rows_numbers(conn, gw):
    sid = sub(conn, farmer(conn))
    obs = put(conn, ABOVE_100KG)
    assert evaluate(conn)["alerts"] == 1
    run_jobs(conn)
    expected = render.alert_text(by_id(conn, obs, as_of(D1)), "ABOVE", T, "ru").text
    assert gw.sends == [(NUMBER, expected)]
    assert expected.startswith("Alert: Tamatar · Lahore · Rs 2,560–2,640 fi mann (40 kg) · 13 Jan · Demo data (synthetic)")
    assert "Rs 2,500 fi mann se upar" in expected
    assert events(conn) == [("sent", "text", obs)] and armed(conn, sid) is False
    log = conn.execute("SELECT direction, intent, validator_result FROM message_log WHERE user_key = 'US.A'").fetchall()
    assert log == [("out", "ALERT", {"used": "template_only", "attempts": []})]  # no LLM-written number


def test_done_second_crossing_the_same_day_sends_nothing(conn, gw):
    sid = sub(conn, farmer(conn))
    put(conn, ABOVE_100KG)
    evaluate(conn)
    assert evaluate(conn)["alerts"] == 0               # the same trigger again
    put(conn, BELOW_100KG)                             # back 3% under: re-armed ...
    assert evaluate(conn)["rearmed"] == 1 and armed(conn, sid) is True
    put(conn, ABOVE_100KG)                             # ... and over again, still the same day
    assert evaluate(conn)["alerts"] == 0
    assert armed(conn, sid) is False                   # that crossing is consumed: no alert tomorrow from it
    run_jobs(conn)
    assert len(gw.sends) == 1 and len(events(conn)) == 1
    assert conn.execute("SELECT count(*) FROM job WHERE kind = 'alert'").fetchone()[0] == 1


def test_done_a_suspect_row_never_alerts(conn, gw):
    sub(conn, farmer(conn))
    put(conn, BELOW_100KG, d=D1)
    put(conn, ABOVE_100KG, d=D2, flag="SUSPECT")       # the crossing is only in a SUSPECT row
    assert evaluate(conn, D2)["alerts"] == 0
    run_jobs(conn)
    assert gw.sends == [] and events(conn) == []


def test_done_stop_removes_the_subscription_and_the_queued_alert(conn, gw):
    farmer(conn, "US.F")
    sub(conn, user="US.F")
    put(conn, ABOVE_100KG)
    assert evaluate(conn)["alerts"] == 1                # queued, not sent yet
    handlers.handle_turn(conn, seed_turn(conn, "STOP", user="US.F"))
    run_jobs(conn)
    assert gw.sends == [(NUMBER, handlers.STOP_TEXT)]   # the STOP confirmation only, no alert after it
    for table in ("subscription", "alert_event", "wa_user", "outbound_message"):
        assert conn.execute(f"SELECT count(*) FROM {table} WHERE user_key = 'US.F'").fetchone()[0] == 0, table
    assert conn.execute("SELECT count(*) FROM job WHERE kind = 'alert'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM stop_tally").fetchone()[0] == 1  # the anonymous count stays


def test_done_outside_the_window_the_alert_is_the_approved_template(conn, gw, tpl):
    sub(conn, farmer(conn, inbound_ago=timedelta(hours=30)))
    put(conn, ABOVE_100KG)
    evaluate(conn)
    run_jobs(conn)
    assert gw.sends == []                               # never free-form text outside the window
    values = ["Tamatar", "Lahore", "6,500", "6,250", "13 Jan 2026", "Demo data (synthetic)"]
    assert tpl == [(NUMBER, "price_alert", "ur", [{"type": "body", "parameters": [{"type": "text", "text": v} for v in values]}])]
    assert events(conn)[0][:2] == ("sent", "template")
    body = conn.execute("SELECT body FROM outbound_message WHERE user_key = 'US.A'").fetchone()[0]
    assert (body["type"], body["name"], body["lang"], body["values"]) == ("template", "price_alert", "ur", values)


def test_english_farmer_gets_the_english_template(conn, gw, tpl):
    sub(conn, farmer(conn, inbound_ago=timedelta(days=3)), lang="en")
    put(conn, ABOVE_100KG)
    evaluate(conn)
    run_jobs(conn)
    assert tpl[0][2] == "en" and tpl[0][3][0]["parameters"][0]["text"] == "Tomato"


# --- caps, budget, stale ------------------------------------------------------------------------------------------------

def test_at_most_three_alerts_per_farmer_per_day(conn, gw):
    farmer(conn)
    mandis = ["LAHORE", "MULTAN", "OKARA", "SAHIWAL"]
    sids = [sub(conn, mandi=m) for m in mandis]
    for m in mandis:
        put(conn, ABOVE_100KG, mandi=m)
    out = evaluate(conn)
    assert (out["alerts"], out["capped"]) == (3, 1)
    assert [armed(conn, s) for s in sids] == [False, False, False, True]  # the capped one may alert on a later day
    run_jobs(conn)
    assert len(gw.sends) == 3


def test_template_budget_reached_skips_the_alert_and_keeps_it_armed(conn, gw, tpl, monkeypatch):
    cfg = {**alerts.config(), "daily_template_budget": 1}
    monkeypatch.setattr(alerts, "config", lambda: cfg)
    farmer(conn, "US.A", timedelta(days=2))
    farmer(conn, "US.B", timedelta(days=2))
    s1, s2 = sub(conn, user="US.A"), sub(conn, user="US.B")
    put(conn, ABOVE_100KG)
    assert evaluate(conn)["alerts"] == 2
    run_jobs(conn)
    assert len(tpl) == 1
    statuses = {u: events(conn, u)[0][0] for u in ("US.A", "US.B")}
    assert sorted(statuses.values()) == ["sent", "skipped_budget"]
    skipped = s1 if statuses["US.A"] == "skipped_budget" else s2
    assert armed(conn, skipped) is True


def test_a_stale_rate_never_alerts(conn, gw):
    sub(conn, farmer(conn))
    put(conn, ABOVE_100KG, d=D1 - timedelta(days=10))
    out = evaluate(conn)
    assert (out["alerts"], out["no_rate"]) == (0, 1)


def test_rows_published_after_as_of_are_not_seen(conn, gw):
    sub(conn, farmer(conn))
    put(conn, BELOW_100KG, d=D1)
    put(conn, ABOVE_100KG, d=D2)                        # published D2 18:00, after the D1 evaluation's as_of
    assert evaluate(conn, D1)["alerts"] == 0


# --- chat opt-in (file 10 scenario 4) -----------------------------------------------------------------------------------

S4 = "Jab Lahore mein tamatar 2500 se upar jaye to mujhe batana"


def _ask(conn, gw):
    if not conn.execute("SELECT 1 FROM price_obs").fetchone():
        put(conn, BELOW_100KG)                          # the pair has a rate (an uncovered pair is not asked)
    handlers.handle_turn(conn, seed_turn(conn, S4))
    expected = render.alert_confirm(CROP, MANDI, "ABOVE", T, "ru")
    assert gw.sends[-1] == (NUMBER, expected.text) and gw.buttons[-1] == expected.buttons
    assert expected.text.startswith("Tamatar · Lahore · Rs 2,500 fi mann se upar: alert lagayein?")
    assert [b["title"] for b in expected.buttons] == ["Haan", "Nahi"]
    assert conn.execute("SELECT count(*) FROM subscription").fetchone()[0] == 0  # nothing stored before [Haan]


def test_opt_in_haan_stores_an_armed_subscription(conn, gw, monkeypatch):
    monkeypatch.setenv("DEMO_AS_OF", as_of(D1).isoformat())
    put(conn, BELOW_100KG)                              # Rs 2,400: under the number
    _ask(conn, gw)
    tap = seed_turn(conn, "AL_YES", mtype="interactive")
    handlers.handle_turn(conn, tap)
    wamid_in = conn.execute("SELECT payload->'message'->>'id' FROM inbound_event WHERE turn_job_id = %s",
                            (tap.id,)).fetchone()[0]
    row = conn.execute("SELECT crop_id, mandi_id, direction, threshold_per_mann, armed, lang, confirm_wamid, to_enc"
                       " FROM subscription").fetchone()
    assert row[:7] == (CROP, MANDI, "ABOVE", T, True, "ru", wamid_in)
    assert crypto.decrypt(ENC_KEY, row[7]) == NUMBER
    assert gw.sends[-1] == (NUMBER, render.alert_set(CROP, MANDI, "ABOVE", T, "ru").text)


def test_opt_in_typed_haan_works_too(conn, gw):
    _ask(conn, gw)
    handlers.handle_turn(conn, seed_turn(conn, "haan"))
    assert conn.execute("SELECT count(*) FROM subscription").fetchone()[0] == 1


def test_opt_in_nahi_stores_nothing(conn, gw):
    _ask(conn, gw)
    handlers.handle_turn(conn, seed_turn(conn, "AL_NO", mtype="interactive"))
    assert conn.execute("SELECT count(*) FROM subscription").fetchone()[0] == 0
    assert gw.sends[-1] == (NUMBER, render.alert_declined("ru").text)


def test_opt_in_question_is_dropped_by_another_question(conn, gw):
    _ask(conn, gw)
    handlers.handle_turn(conn, seed_turn(conn, "Lahore mein pyaz ka rate"))
    handlers.handle_turn(conn, seed_turn(conn, "AL_YES", mtype="interactive"))  # too late: no question pending
    assert conn.execute("SELECT count(*) FROM subscription").fetchone()[0] == 0


def test_opt_in_when_already_past_the_number_starts_disarmed(conn, gw, monkeypatch):
    """S-DEMO's Lahore tomato is already above Rs 2,500 (D-066): no alert at opt-in, only on a real crossing (D-068)."""
    monkeypatch.setenv("DEMO_AS_OF", as_of(D1).isoformat())
    put(conn, ABOVE_100KG)
    _ask(conn, gw)
    handlers.handle_turn(conn, seed_turn(conn, "AL_YES", mtype="interactive"))
    assert conn.execute("SELECT armed FROM subscription").fetchone()[0] is False
    assert evaluate(conn)["alerts"] == 0


def test_asking_again_replaces_the_threshold(conn, gw):
    farmer(conn)
    for t in (2500, 2700):
        alerts.subscribe(conn, "US.A", CROP, MANDI, "ABOVE", t, "ru", "enc", "wamid.X", datetime.now(PKT), as_of(D1))
    assert conn.execute("SELECT threshold_per_mann FROM subscription WHERE active").fetchall() == [(2700,)]
    assert conn.execute("SELECT count(*) FROM subscription WHERE NOT active").fetchone()[0] == 1


# --- batch hook ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("fails", [False, True])
def test_batch_evaluates_alerts_only_after_a_successful_run(url, monkeypatch, fails):
    calls = []

    def fake_run(conn, day, spec, model, log=print):
        if fails:
            raise RuntimeError("source down")
        return {}
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DEMO_AS_OF", as_of(D1).isoformat())
    monkeypatch.setattr(batch, "run", fake_run)
    monkeypatch.setattr(alerts, "evaluate", lambda conn, day, as_of, log=print: calls.append((day, as_of)) or {"errors": 0})
    rc = batch.main(["--day", "2025-12-01"])
    assert (rc, calls) == ((1, []) if fails else (0, [(date(2025, 12, 1), as_of(D1))]))


def test_batch_exits_1_when_a_subscription_failed(url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(batch, "run", lambda conn, day, spec, model, log=print: {})
    monkeypatch.setattr(alerts, "evaluate", lambda conn, day, as_of, log=print: {"errors": 1})
    assert batch.main(["--day", "2025-12-01"]) == 1


# --- review fixes (D-068 review) ----------------------------------------------------------------------------------------

def put_min_max(conn, lo, hi, d=D1):
    """A row without an average (min / max only)."""
    return conn.execute(
        "INSERT INTO price_obs (source, mandi_id, crop_id, market_date, reported_at, min_pkr100kg, max_pkr100kg,"
        " avg_pkr100kg, unit_raw, value_raw, outlier_flag, raw_ref, raw_sha256)"
        " VALUES ('SYN', %s, %s, %s, %s, %s, %s, NULL, 'PKR/100kg', %s, 'OK', 't', 'h') RETURNING obs_id",
        (MANDI, CROP, d, datetime.combine(d, time(18), PKT), lo, hi, lo)).fetchone()[0]


def alert_job(conn, user="US.A"):
    jid, payload = conn.execute("SELECT id, payload FROM job WHERE kind = 'alert' AND user_key = %s ORDER BY id DESC",
                                (user,)).fetchone()
    return Job(jid, "alert", user, payload, 1)


def test_template_rate_is_the_compared_value_when_the_average_is_missing(conn, gw, tpl):
    """avg NULL, min 6,000, max 7,000: the mean 6,500 (Rs 2,600 fi mann) crossed, so the template says 6,500, not 6,000."""
    sub(conn, farmer(conn, inbound_ago=timedelta(hours=30)))
    put_min_max(conn, 6000, 7000)
    assert evaluate(conn)["alerts"] == 1
    run_jobs(conn)
    assert [p["text"] for p in tpl[0][3][0]["parameters"]][2:4] == ["6,500", "6,250"]
    logged = conn.execute("SELECT text_or_transcript FROM message_log WHERE direction = 'out'").fetchone()[0]
    assert logged.startswith("[price_alert template, ur] Tamatar | Lahore | 6,500 | 6,250")  # what was really sent


def test_a_subscription_deleted_or_failing_mid_run_does_not_stop_the_others(conn, gw, monkeypatch):
    """STOP between the list and the row (the batch has no farmer lock), and one row that raises: the rest still alert."""
    for u in ("US.A", "US.B", "US.C"):
        sub(conn, user=farmer(conn, u))
    put(conn, ABOVE_100KG)
    one = alerts._evaluate_one
    seen = []

    def racing(conn_, sid, *a):
        seen.append(sid)
        if len(seen) == 1:
            conn_.execute("DELETE FROM wa_user WHERE user_key = 'US.A'")  # the STOP lands first: cascade removes the row
        if len(seen) == 2:
            raise RuntimeError("bad row")
        return one(conn_, sid, *a)
    monkeypatch.setattr(alerts, "_evaluate_one", racing)
    out = evaluate(conn)
    assert (out["gone"], out["errors"], out["alerts"]) == (1, 1, 1)
    assert events(conn, "US.C") == [("queued", None, conn.execute("SELECT obs_id FROM price_obs").fetchone()[0])]


def test_a_newer_message_after_the_check_still_gets_the_confirmation(conn, gw, monkeypatch):
    """The subscription is stored only together with its "Alert lag gaya" reply: never stored and left unconfirmed."""
    _ask(conn, gw)
    check = handlers._check_newer
    arrived = []

    def check_then_arrive(conn_, job, supersede):
        check(conn_, job, supersede)
        if not arrived:  # passes the check, then the farmer types again before the send
            arrived.append(seed_turn(conn, "Lahore mein pyaz ka rate"))
    monkeypatch.setattr(handlers, "_check_newer", check_then_arrive)
    handlers.handle_turn(conn, seed_turn(conn, "AL_YES", mtype="interactive"))
    stored = conn.execute("SELECT count(*) FROM subscription").fetchone()[0]
    confirmed = gw.sends[-1] == (NUMBER, render.alert_set(CROP, MANDI, "ABOVE", T, "ru").text)
    assert (stored, confirmed) == (1, True)


def test_a_superseded_answer_stores_nothing(conn, gw, monkeypatch):
    """[Haan] then a new question before the reply: the turn re-runs with both, the opt-in is dropped, nothing stored."""
    _ask(conn, gw)
    arrived = []

    def mark_read(mid, typing=True):
        if not arrived:
            arrived.append(seed_turn(conn, "Lahore mein pyaz ka rate"))
    monkeypatch.setattr(gateway, "mark_read", mark_read)
    handlers.handle_turn(conn, seed_turn(conn, "haan"))
    assert conn.execute("SELECT count(*) FROM subscription").fetchone()[0] == 0
    assert all("Alert lag gaya" not in body for _, body in gw.sends)


def test_retry_after_a_retryable_send_sends_once(conn, gw):
    sub(conn, farmer(conn))
    put(conn, ABOVE_100KG)
    evaluate(conn)
    job = alert_job(conn)
    gw.result = gateway.SendRetryable("HTTP 503")
    with pytest.raises(gateway.SendRetryable):
        handlers.handle_alert(conn, job)
    gw.result = "wamid.OUT"
    handlers.handle_alert(conn, job)
    handlers.handle_alert(conn, job)                     # a re-claim after it was sent: nothing more
    assert len(gw.sends) == 2 and events(conn)[0][:2] == ("sent", "text")  # one failed attempt, one send
    assert conn.execute("SELECT count(*) FROM outbound_message WHERE status <> 'failed'").fetchone()[0] == 1


def test_retry_after_the_window_closed_goes_the_template_way(conn, gw, tpl):
    sub(conn, farmer(conn))
    put(conn, ABOVE_100KG)
    evaluate(conn)
    job = alert_job(conn)
    gw.result = gateway.SendRetryable("HTTP 503")
    with pytest.raises(gateway.SendRetryable):
        handlers.handle_alert(conn, job)
    farmer(conn, inbound_ago=timedelta(hours=30))         # the backoff ran past the window
    handlers.handle_alert(conn, job)
    assert len(tpl) == 1 and events(conn)[0][:2] == ("sent", "template")


def test_text_refused_outside_the_window_falls_back_to_the_template(conn, gw, tpl):
    sub(conn, farmer(conn))
    put(conn, ABOVE_100KG)
    evaluate(conn)
    gw.result = gateway.SendPermanent("HTTP 400 (code=131047 subcode=None)")
    run_jobs(conn)
    assert len(gw.sends) == 1 and len(tpl) == 1 and events(conn)[0][:2] == ("sent", "template")
    assert conn.execute("SELECT seq, status FROM outbound_message ORDER BY seq").fetchall() == [(1, "failed"), (2, "sent")]


def test_template_budget_counts_the_real_day_not_the_batch_day(conn, gw, tpl, monkeypatch):
    cfg = {**alerts.config(), "daily_template_budget": 1}
    monkeypatch.setattr(alerts, "config", lambda: cfg)
    sub(conn, user=farmer(conn, "US.A", timedelta(days=2)))
    put(conn, ABOVE_100KG, d=D1)
    evaluate(conn, D1)
    run_jobs(conn)
    sub(conn, user=farmer(conn, "US.B", timedelta(days=2)))
    put(conn, ABOVE_100KG, d=D2)
    assert evaluate(conn, D2)["alerts"] == 1                 # US.B, on another batch day
    run_jobs(conn)
    assert len(tpl) == 1 and events(conn, "US.B")[0][0] == "skipped_budget"


def test_a_back_filled_day_sends_no_alerts(conn, gw):
    sub(conn, farmer(conn))
    put(conn, ABOVE_100KG)
    out = alerts.evaluate(conn, D1, as_of(D1 + timedelta(days=10)), log=lambda s: None)
    assert out["alerts"] == 0 and events(conn) == []


def test_a_new_number_drops_the_old_queued_alert_and_can_alert_the_same_day(conn, gw):
    farmer(conn)
    alerts.subscribe(conn, "US.A", CROP, MANDI, "ABOVE", 2500, "ru", crypto.encrypt(ENC_KEY, NUMBER), "wamid.X",
                     datetime.now(PKT), as_of(D1))
    put(conn, ABOVE_100KG)                                   # Rs 2,600
    assert evaluate(conn)["alerts"] == 1
    alerts.subscribe(conn, "US.A", CROP, MANDI, "ABOVE", 2700, "ru", crypto.encrypt(ENC_KEY, NUMBER), "wamid.Y",
                     datetime.now(PKT), as_of(D1))
    run_jobs(conn)
    assert gw.sends == []                                    # the 2,500 alert is not sent once 2,700 replaced it
    put(conn, 7000)                                          # Rs 2,800: past the new number, the same batch day
    assert evaluate(conn)["alerts"] == 1
    run_jobs(conn)
    assert len(gw.sends) == 1 and "Rs 2,700 fi mann se upar" in gw.sends[0][1]


def test_the_number_is_whole_rupees_and_above_zero():
    a = {"crop": CROP, "mandi": MANDI, "direction": "ABOVE"}
    assert handlers._alert_args({**a, "threshold": 2500.5})["threshold"] == 2501
    assert handlers._alert_args({**a, "threshold": 0}) is None
    assert handlers._alert_args({**a, "threshold": 0.4}) is None
    assert handlers._alert_args(a) is None


def test_an_uncovered_pair_is_not_asked(conn, gw):
    handlers.handle_turn(conn, seed_turn(conn, S4))          # no Lahore tomato rate at all
    assert gw.sends[-1] == (NUMBER, render.compose(render.unknown("ru"), None)[0].text)
    handlers.handle_turn(conn, seed_turn(conn, "AL_YES", mtype="interactive"))
    assert conn.execute("SELECT count(*) FROM subscription").fetchone()[0] == 0


def test_the_question_turn_logs_ask_alert_not_a_subscription(conn, gw):
    _ask(conn, gw)
    calls = conn.execute("SELECT tool_calls_json FROM message_log WHERE direction = 'in' AND intent = 'ALERT'").fetchone()[0]
    assert [c["name"] for c in calls] == ["ask_alert"]


def test_ps_v1_per_subscription_cap_other_than_1_is_refused(monkeypatch, tmp_path):
    f = tmp_path / "ps.yaml"
    f.write_text("alerts: {rearm_pct: 0.03, max_per_subscription_per_day: 2, max_per_farmer_per_day: 3,"
                 " from_suspect: false, daily_template_budget: 100}\n", encoding="utf-8")
    monkeypatch.setattr(alerts, "PARAMS", f)
    alerts.config.cache_clear()
    try:
        with pytest.raises(ValueError, match="max_per_subscription_per_day"):
            alerts.config()
    finally:
        alerts.config.cache_clear()


def test_stop_racing_an_uncommitted_alert_job_leaves_no_job_with_the_farmer_key(url, conn, gw):
    """evaluate (no farmer lock) has inserted alert_event + job but not committed when STOP deletes the farmer's jobs:
    the wa_user delete waits for it, and the second job delete then removes the new job (never-cut: STOP deletes all)."""
    import threading
    farmer(conn, "US.F")
    sid = sub(conn, user="US.F")
    obs = put(conn, ABOVE_100KG)
    stop = seed_turn(conn, "STOP", user="US.F")
    with psycopg.connect(url) as other:                      # evaluate's transaction, held open
        ev = other.execute("INSERT INTO alert_event (subscription_id, user_key, alert_day, obs_id) VALUES (%s, 'US.F', %s, %s)"
                           " RETURNING id", (sid, D1, obs)).fetchone()[0]
        other.execute("INSERT INTO job (kind, user_key, payload) VALUES ('alert', 'US.F', %s)",
                      (psycopg.types.json.Jsonb({"alert_event_id": ev}),))
        with psycopg.connect(url, autocommit=True) as worker:
            t = threading.Thread(target=handlers.handle_turn, args=(worker, stop))
            t.start()
            t.join(2)
            assert t.is_alive()                              # blocked on the wa_user delete
            other.commit()
            t.join(10)
            assert not t.is_alive()
    assert conn.execute("SELECT count(*) FROM job WHERE user_key = 'US.F'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM alert_event").fetchone()[0] == 0


def test_a_rerun_does_not_consume_a_budget_skipped_crossing(conn, gw, tpl, monkeypatch):
    cfg = {**alerts.config(), "daily_template_budget": 0}
    monkeypatch.setattr(alerts, "config", lambda: cfg)
    sid = sub(conn, farmer(conn, inbound_ago=timedelta(days=2)))
    put(conn, ABOVE_100KG)
    evaluate(conn)
    run_jobs(conn)
    assert events(conn)[0][0] == "skipped_budget" and armed(conn, sid) is True
    evaluate(conn)                                           # the same batch day again ("already done" still evaluates)
    assert armed(conn, sid) is True                          # still armed: it can alert on a later day


def test_a_replaced_numbers_queued_alert_is_superseded_and_not_counted(conn, gw):
    farmer(conn)
    alerts.subscribe(conn, "US.A", CROP, MANDI, "ABOVE", 2500, "ru", crypto.encrypt(ENC_KEY, NUMBER), "wamid.X",
                     datetime.now(PKT), as_of(D1))
    put(conn, ABOVE_100KG)
    evaluate(conn)
    alerts.subscribe(conn, "US.A", CROP, MANDI, "ABOVE", 2700, "ru", crypto.encrypt(ENC_KEY, NUMBER), "wamid.Y",
                     datetime.now(PKT), as_of(D1))
    assert [e[0] for e in events(conn)] == ["superseded"]
    for m in ("MULTAN", "OKARA", "SAHIWAL"):                 # three more today: the superseded one is not in the cap
        sub(conn, mandi=m)
        put(conn, ABOVE_100KG, mandi=m)
    assert evaluate(conn)["alerts"] == 3


# --- alert follow-ups by chat (D-073) -----------------------------------------------------------------------------------

def test_a_new_number_by_chat_asks_again_and_replaces_the_subscription(conn, gw):
    _ask(conn, gw)
    handlers.handle_turn(conn, seed_turn(conn, "AL_YES", mtype="interactive"))
    # crop and mandi come from the stored question
    handlers.handle_turn(conn, seed_turn(conn, "agar 2700 se upar chala jaye to message karna"))
    expected = render.alert_confirm(CROP, MANDI, "ABOVE", 2700, "ru")
    assert gw.sends[-1] == (NUMBER, expected.text) and gw.buttons[-1] == expected.buttons
    handlers.handle_turn(conn, seed_turn(conn, "AL_YES", mtype="interactive"))
    assert conn.execute("SELECT threshold_per_mann FROM subscription WHERE active").fetchall() == [(2700,)]
    assert conn.execute("SELECT count(*) FROM subscription WHERE NOT active").fetchone()[0] == 1


def test_an_alert_after_a_price_answer_asks_for_that_crop_and_mandi(conn, gw):
    put(conn, BELOW_100KG)
    handlers.handle_turn(conn, seed_turn(conn, "Lahore mein tamatar ka rate"))
    handlers.handle_turn(conn, seed_turn(conn, "2700 se upar jaye to batana"))
    assert gw.sends[-1] == (NUMBER, render.alert_confirm(CROP, MANDI, "ABOVE", 2700, "ru").text)
    log = conn.execute("SELECT intent, tool_calls_json FROM message_log WHERE direction = 'out' ORDER BY id DESC LIMIT 1").fetchone()
    assert log == ("ALERT", [{"name": "ask_alert", "args": {"crop": CROP, "mandi": MANDI, "direction": "ABOVE", "threshold": 2700}}])


def test_an_alert_number_with_no_stored_question_still_asks_the_crop(conn, gw):
    handlers.handle_turn(conn, seed_turn(conn, "2700 se upar jaye to batana"))
    assert gw.sends[-1][1] == render.clarify("crop", "ru").text
