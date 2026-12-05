"""Task 16.3 (D-075): data failure paths, by fault injection. DONE (file 11): "Fault-injection tests produce the defined
behaviour". The defined behaviour (file 01, file 08 C13, file 09 R-08 / R-28 / R-29):
  * a failed batch day keeps the last run current, and replies say it is stale (forecast / F2: the stale-run line; price:
    the stale-rate line after 2 trading days);
  * a SUSPECT row is excluded (price reply, F1 features, alerts);
  * a freshness alarm reaches the team once per day.
The batch runs for real on the generator feed (tests/test_batch.py's preload), with the fault injected into it."""
from datetime import date, datetime, time, timedelta

import psycopg
import pytest

from app import gateway, handlers, render
from app.migrate import migrate
from mandi import alerts, batch, forecast, freshness
from mandi.features import fs_s
from mandi.gazetteer import load_gazetteer
from mandi.ingest import loader
from mandi.price import PKT, price_now
from scripts import make_synthetic as ms
from tests import test_batch as tb

D = tb.D  # Thu 12 Jun 2025 (dev period); D - 1 is the last good run
TEAM = "+920000000001,+920000000002"


def at(d: date, hour: int) -> datetime:
    return datetime.combine(d, time(hour), PKT)


# --- pure: the stale-run rule and its line ----------------------------------------------------------------------------

@pytest.mark.parametrize("as_of, stale", [
    (at(D + timedelta(1), 11), False),  # run R-D answers on D+1
    (at(D + timedelta(2), 9), False),   # D+1's run is due by 10:00 on D+2 (NFR-4): not yet late
    (at(D + timedelta(2), 10), True),   # 10:00 sharp: due
    (at(D + timedelta(2), 11), True),   # past 10:00 on D+2 and still R-D: a batch day failed or was skipped
    (at(D + timedelta(5), 11), True),
])
def test_a_run_is_stale_once_the_next_days_run_is_overdue(as_of, stale):
    assert forecast.run_stale(batch.run_id(D), as_of) is stale


def test_no_run_is_not_stale_and_the_line_names_the_last_data_day():
    assert forecast.run_stale(None, at(D, 11)) is False
    r = render.stale_run(render.Reply("Pyaz · Lahore · agle din ka andaza", []), D, "ru")
    assert r.text.endswith("\nNaya data nahi aaya; ye andaza 12 Jun tak ke data se bana hai.")


# --- the batch, fault-injected ------------------------------------------------------------------------------------------

@pytest.fixture
def conn(db, tmp_path, monkeypatch):
    migrate(db)
    monkeypatch.setenv("DATABASE_URL", db)
    with psycopg.connect(db, autocommit=True) as c:
        load_gazetteer(c)
        tb._preload(c, D - timedelta(fs_s.HISTORY_DAYS), D - timedelta(2), tmp_path)
        batch.requalify(c)
        yield c


@pytest.fixture
def team(monkeypatch):
    """Records the alarm texts (the stub gateway of the bot tests records turn replies only)."""
    sent = []
    monkeypatch.setenv("TEAM_ALERT_NUMBERS", TEAM)
    monkeypatch.setattr(gateway, "send_text", lambda to, body: sent.append((to, body)) or f"wamid.ALARM{len(sent)}")
    return sent


def main_for(day: date, as_of: datetime, monkeypatch) -> int:
    monkeypatch.setenv("DEMO_AS_OF", as_of.isoformat())  # the data clock the freshness check and the alerts read
    return batch.main(["--day", day.isoformat()])


def facts(conn, intent: str, *calls: dict, as_of: datetime) -> str:
    """The bot's reply text for an answered parse with these tool args (handlers._facts, the turn's one entry point)."""
    name = {"FORECAST": "get_forecast", "WHERE_TO_SELL": "best_mandis"}[intent]
    tool = [{"name": name, "args": c} for c in calls]
    parsed = {"outcome": "ANSWER", "intent": intent, "tool": tool[0] if len(tool) == 1 else tool, "slots": {}}
    return handlers._facts(conn, parsed, "ru", as_of)[0].text


LINE = "\nNaya data nahi aaya; ye andaza 11 Jun tak ke data se bana hai."


def an_eligible_series(conn) -> tuple[str, str]:
    return conn.execute("SELECT crop_id, mandi_id FROM forecast ORDER BY crop_id, mandi_id LIMIT 1").fetchone()


def test_a_failed_day_keeps_the_last_run_marks_replies_stale_and_alarms_the_team_once(conn, team, monkeypatch):
    assert main_for(D - timedelta(1), at(D, 11), monkeypatch) == 0 and team == []  # a good run: fresh, no alarm
    monkeypatch.setattr(batch, "load_day", lambda *a: loader.LoadResult())  # the source delivers nothing on a trading day
    assert main_for(D, at(D + timedelta(1), 11), monkeypatch) == 1
    assert batch.current_run(conn) == batch.run_id(D - timedelta(1))  # the last good run stays current
    assert conn.execute("SELECT status FROM data_health ORDER BY id DESC LIMIT 1").fetchone()[0] == "FAILED"
    assert [to for to, _ in team] == TEAM.split(",") and "FAILED" in team[0][1] and "R-20250611" in team[0][1]
    assert main_for(D, at(D + timedelta(1), 12), monkeypatch) == 1 and len(team) == 2  # the retry: no second alarm today
    assert conn.execute("SELECT status, sent FROM ops_alarm").fetchall() == [("FAILED", 2)]

    crop, mandi = an_eligible_series(conn)
    args = {"crop": crop, "mandi": mandi, "h": 1}
    fresh = facts(conn, "FORECAST", args, as_of=at(D, 11))  # the day after the last good run
    late = facts(conn, "FORECAST", args, as_of=at(D + timedelta(2), 11))  # D's run failed, D+1's is overdue
    assert "Naya data nahi aaya" not in fresh and late == fresh + LINE
    p = price_now(conn, crop, mandi, at(D + timedelta(2), 11))  # Sat: the newest rate is Wed's, 3 trading days old
    assert p.market_date == D - timedelta(1) and "Aaj ka rate nahi mila" in render.price(p, "ru").text
    res = freshness.check(conn, at(D + timedelta(2), 11))
    assert res["status"] == "FAILED" and len(res["reasons"]) == 3  # failed day, stale run, stale rate


def test_where_to_sell_from_a_stale_run_carries_the_line_too(conn, monkeypatch):
    main_for(D - timedelta(1), at(D, 11), monkeypatch)
    crop = conn.execute("SELECT crop_id FROM forecast GROUP BY crop_id ORDER BY count(DISTINCT mandi_id) DESC LIMIT 1").fetchone()[0]
    origin = "OKARA"  # a scenario 2 origin: the distance cache covers it
    from mandi.decide import distance
    distance.load(conn)
    args = {"crop": crop, "origin": origin, "quantity_kg": 2000}
    ok, late = (facts(conn, "WHERE_TO_SELL", args, as_of=t) for t in (at(D, 11), at(D + timedelta(3), 11)))
    assert ok.startswith(render.crop_name(crop, "ru")) and late == ok + LINE  # an F2 list
    parsed = {"outcome": "ANSWER", "intent": "WHERE_TO_SELL", "tool": {"name": "best_mandis", "args": args}, "slots": {}}
    mandi = handlers._facts(conn, parsed, "ru", at(D, 11))[2]["rows"][-1]["mandi_id"]  # a mandi on the list
    detail = {**args, "mandi": mandi}  # "N number wali ki tafseel": the F2 detail card
    ok_d, late_d = (facts(conn, "WHERE_TO_SELL", detail, as_of=t) for t in (at(D, 11), at(D + timedelta(3), 11)))
    assert late_d == ok_d + LINE


def test_two_crops_get_the_stale_line_once(conn, monkeypatch):
    main_for(D - timedelta(1), at(D, 11), monkeypatch)
    (c1, m), = conn.execute("SELECT crop_id, mandi_id FROM forecast ORDER BY crop_id, mandi_id LIMIT 1").fetchall()
    c2 = conn.execute("SELECT crop_id FROM forecast WHERE mandi_id = %s AND crop_id <> %s LIMIT 1", (m, c1)).fetchone()[0]
    text = facts(conn, "FORECAST", {"crop": c1, "mandi": m, "h": 1}, {"crop": c2, "mandi": m, "h": 1},
                 as_of=at(D + timedelta(3), 11))
    assert text.count("Naya data nahi aaya") == 1 and text.endswith(LINE)


def test_a_typo_row_in_the_feed_is_suspect_and_excluded_everywhere(conn, monkeypatch):
    main_for(D - timedelta(1), at(D, 11), monkeypatch)
    real = ms.day_rows

    def typo_feed(*a, **k):  # every onion quote of day D keyed in x10 (a decimal slip)
        rows = [dict(r) for r in real(*a, **k)]
        for r in rows:
            if r["crop_id"] == "ONION" and r["market_date"] == D.isoformat():
                for c in ("min_raw", "max_raw", "avg_raw"):
                    r[c] = str(float(r[c]) * 10) if r[c] else r[c]
        return rows
    monkeypatch.setattr(ms, "day_rows", typo_feed)
    conn.execute("INSERT INTO wa_user (user_key, consent_at, last_inbound_at) VALUES ('US.T', now(), now())")
    alerts.subscribe(conn, "US.T", "ONION", "LAHORE", "ABOVE", 10_000, "ru", "x", "wamid.T", at(D, 11), at(D, 11))
    assert main_for(D, at(D + timedelta(1), 11), monkeypatch) == 0  # the run itself succeeds
    flags = dict(conn.execute("SELECT outlier_flag, count(*) FROM price_obs WHERE crop_id = 'ONION' AND market_date = %s"
                              " GROUP BY 1", (D,)).fetchall())
    assert flags.get("SUSPECT", 0) > 0 and flags.get("OK", 0) == 0
    typo = conn.execute("SELECT obs_id, outlier_flag FROM price_obs WHERE crop_id = 'ONION' AND mandi_id = 'LAHORE'"
                        " AND market_date = %s", (D,)).fetchone()
    assert typo is not None and typo[1] == "SUSPECT"  # Lahore did quote onion on D: the x10 row exists and is flagged
    p = price_now(conn, "ONION", "LAHORE", at(D + timedelta(1), 11))
    assert p.market_date < D  # D's typo is never the shown rate: the reply shows the last good quote
    assert conn.execute("SELECT count(*) FROM alert_event").fetchone()[0] == 0  # Rs 10,000 crossed only by the typo
    issue = D + timedelta(1)
    hist = batch.history(conn, issue)
    clean = [r for r in hist if not (r["crop_id"] == "ONION" and r["market_date"] == D)]
    assert len(clean) < len(hist)  # the typo rows are in the history the features read
    ev = fs_s.spec_events(tb.spec())
    series = {(c, m) for c, m in conn.execute("SELECT DISTINCT crop_id, mandi_id FROM forecast WHERE crop_id = 'ONION'"
                                              " AND run_id = %s", (batch.run_id(D),))}
    assert series and batch.forecast_rows(tb.model(), hist, issue, series, ev) == batch.forecast_rows(
        tb.model(), clean, issue, series, ev)  # the F1 features skip the SUSPECT rows: as if they were never loaded
    conn.execute("UPDATE price_obs SET outlier_flag = 'OK' WHERE obs_id = %s", (typo[0],))  # positive control: seen if OK
    assert alerts.evaluate(conn, D, at(D + timedelta(1), 11), log=lambda s: None)["alerts"] == 1


def test_a_fresh_state_is_ok_and_sends_nothing(conn, team, monkeypatch):
    assert main_for(D - timedelta(1), at(D, 11), monkeypatch) == 0
    res = freshness.check(conn, at(D, 11))
    assert (res["status"], res["reasons"]) == ("OK", []) and freshness.alarm(conn, res) is None
    assert team == [] and conn.execute("SELECT count(*) FROM ops_alarm").fetchone()[0] == 0


def test_an_alarm_that_reached_nobody_is_tried_again_the_same_day(conn, team, monkeypatch):
    main_for(D - timedelta(1), at(D, 11), monkeypatch)
    res = freshness.check(conn, at(D + timedelta(4), 11))
    monkeypatch.setenv("TEAM_ALERT_NUMBERS", "")
    assert freshness.alarm(conn, res, log=lambda s: None) == 0  # no number configured: the day is not used up
    monkeypatch.setenv("TEAM_ALERT_NUMBERS", TEAM)
    monkeypatch.setattr(gateway, "send_text", lambda to, body: (_ for _ in ()).throw(KeyError("messages")))
    assert freshness.alarm(conn, res, log=lambda s: None) == 0  # an unexpected gateway error: caught, not raised
    sent = []
    monkeypatch.setattr(gateway, "send_text", lambda to, body: sent.append(to) or "wamid.X")
    assert freshness.alarm(conn, res, log=lambda s: None) == 2 and len(sent) == 2
    assert freshness.alarm(conn, res, log=lambda s: None) is None  # reached the team: not again today


def test_a_back_fill_day_runs_no_freshness_check(conn, team, monkeypatch, capsys):
    """Reloading old days (the S-DEMO re-date loop) must not alarm on each early day nor use up today's slot."""
    assert main_for(D - timedelta(1), at(D + timedelta(30), 11), monkeypatch) == 0
    assert team == [] and conn.execute("SELECT count(*) FROM ops_alarm").fetchone()[0] == 0
    assert "freshness check skipped" in capsys.readouterr().out


def test_the_cli_exit_code_and_no_alarm_flag(conn, team, monkeypatch):
    main_for(D - timedelta(1), at(D, 11), monkeypatch)
    monkeypatch.setenv("DEMO_AS_OF", at(D + timedelta(4), 11).isoformat())
    assert freshness.main(["--no-alarm"]) == 1 and team == []
    assert freshness.main([]) == 1 and len(team) == 2
