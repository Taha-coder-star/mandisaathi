"""Worker job handlers. Registered in app.worker.HANDLERS.

`handle_turn` is the conversation orchestrator skeleton (task 6.2, RFC C3; choices: DECISIONS.md D-028):
  1. coalesce: take every not-yet-taken message of the farmer (stamped with this job's id), in WhatsApp-timestamp order;
     the other turn jobs of the same burst then find nothing and finish silently;
  2. STOP / "band karo" anywhere in the turn: confirm, then delete the farmer's rows, keeping only an anonymous count;
  3. consent gate: first contact gets the consent + AI disclosure text, then the turn is answered (file 10 scenario 1);
  4. load query_state (reset after 30 days idle), apply the turn's patches, build the reply, save query_state (version + 1)
     with one query_patch_log row, once per turn job (app/state.py, task 7.2, D-032).
Text turns (task 10.1, D-047): the turn's texts, joined in order → rule parser (7.1) → RESOLVED slots as state patches →
the parser's outcome for this turn decides the reply: PRICE_NOW → price service (8.2) → price template (9.1); FORECAST →
forecast reader behind the coverage gate (mandi/forecast.py) → F1 template, or "andaza nahi" + the latest rate;
WHERE_TO_SELL → eligible mandis with road km → F2 engine (11.3) → F2 template, its ranking stored in answer_shown for 14.2
(task 13.1, D-060); CLARIFY, out of coverage / scope and HELP → their fixed templates; ALERT with a number → the opt-in
question, stored as a subscription on [Haan] (15.2, D-068); OUTLOOK → the fixed "maloomat nahi" reply. A CLARIFY or
no-intent parse first goes to the AI turn engine (app/turn.py, 11.2, D-054), which may replace the parse and add a framing
sentence. Every reply goes through render.compose and is logged in message_log with the parser's intent, tool calls and
the validator result. Follow-ups (14.2, D-064): with a stored question, a message that only changes part of it (crop
switch, place switch / add, correction, horizon, "2 number wali", the bag weight after the bori question) is answered
from the state by app/followup.py, never by the LLM; button taps become their words.
Voice turns (task 13.2, D-061; RFC §4 step 4): each note is transcribed inside the turn by app/speech.py (8.1, D-035; file 09
R-02), texts and transcripts joined in order go through the same pipeline, answered in Roman Urdu (RFC D11); a spoken STOP
deletes the farmer like a typed one; no usable transcript → the fixed speech reply. A voice crop / place that was not an exact
alias match, or a quantity outside PLAUSIBLE_MANN, gets the file 05 §6.4 echo-confirm ("Aapne kaha: ... Sahi?" [Haan]
[Badlein]) instead of the answer; the parse waits in query_state under "confirm" for one turn: yes → answered, no → its
slots cleared, anything else drops it. Other message types (image, location, ...) get the fixed unsupported_type reply.
Turn assembly (task 14.1, D-063; file 09 R-01 / R-02): a text burst is debounced (1.5 s quiet, cap 4 s, on received_at);
the burst's messages are parsed one by one and merged (mandi.parse.parse_burst: the last message with a slot wins, and a
slot keeps the modality of the message that set it); a message that arrives before the reply is sent drops the draft and
the turn re-runs once with all messages.

`handle_alert` sends one threshold alert written by mandi.alerts.evaluate (15.2, D-068): a text inside the 24 h window,
the approved price_alert template outside it, within the daily template budget.

`handle_status` advances the matching outbound_message as Meta reports sent → delivered → read (forward-only; never
regresses, never moves past a terminal 'failed').

Send idempotency follows the transactional outbox (RFC §13): one outbound row per (job_id, seq); a row that already
carries a WAMID is a no-op on re-claim; a retryable failure clears the intent so the worker's backoff can try again; an
ambiguous outcome leaves the row 'pending' and is never resent. Choices: DECISIONS.md D-021.
"""
import logging
import os
from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from psycopg.types.json import Jsonb

from app import crypto, followup, gateway, render, speech, turn
from app import state as qstate
from app.ingest import CAP_S, QUIET_S
from app.render import CONSENT_TEXT, STOP_TEXT  # noqa: F401  (tests read them as handlers.*)
from mandi import alerts, forecast
from mandi import price as prices
from mandi.batch import HORIZONS
from mandi.decide import distance, f2
from mandi.gazetteer import norm
from mandi.gazetteer import read as read_gazetteer
from mandi.kb import crop_qa
from mandi.kb.search import keyword_tier_a
from mandi.parse import BURST_SLOTS, STOP_WORDS, alert_terms, has_intent_word, parse, parse_burst  # STOP_WORDS: one stop set (7.1)
from mandi.resolve import resolve_crop, resolve_place

log = logging.getLogger(__name__)

CONSENT_SEQ, REPLY_SEQ = 0, 1  # fixed per turn, so a re-claimed job finds what it already sent
FALLBACK_SEQ = 9  # the dead-letter "Dobara poochein" (17.1, D-076): far above every seq a job sends (0, 1, alert template 2)
# Meta's customer-service window is 24 h after the farmer's last message; a 15 min margin keeps a free-form alert from
# racing its end (outside it Meta refuses free-form text). Wall clock, never DEMO_AS_OF (D-068).
WINDOW = timedelta(hours=23, minutes=45)

# Turn assembly (task 14.1, D-063; file 09 R-01): a text turn waits for QUIET_S without a new text, at most CAP_S after the
# burst's first message; received_at, not wa_ts (whole seconds). The constants live in app/ingest.py, which delays text jobs.

# A job skips when it has claimed nothing yet (a retry must never skip: the worker marks a skipped job done), a pending
# text is under QUIET_S old and the oldest pending message under CAP_S: the job of the burst's newest message answers.
DEBOUNCE_SQL = """
SELECT NOT EXISTS (SELECT 1 FROM inbound_event WHERE turn_job_id = %(job)s)
   AND bool_or(payload->'message'->>'type' = 'text' AND received_at > now() - %(quiet)s * interval '1 second')
   AND min(received_at) > now() - %(cap)s * interval '1 second'
FROM inbound_event WHERE user_key = %(u)s AND kind = 'message' AND processed_at IS NULL
"""
PENDING_SQL = "SELECT 1 FROM inbound_event WHERE user_key = %s AND kind = 'message' AND processed_at IS NULL LIMIT 1"


class _Superseded(Exception):
    """A newer message arrived before the reply was sent: drop the draft and re-run the turn once (file 09 R-01b)."""


def _check_newer(conn, job, supersede: bool) -> None:
    if supersede and conn.execute(PENDING_SQL, (job.user_key,)).fetchone():
        raise _Superseded

# Meta delivery states, in order; 'pending' (not yet sent) ranks 0 so the first 'sent' advances it. 'failed' is terminal.
STATUS_RANK = {"pending": 0, "sent": 1, "delivered": 2, "read": 3}


def _load_payload(conn, event_id: int) -> dict | None:
    row = conn.execute("SELECT payload FROM inbound_event WHERE id = %s", (event_id,)).fetchone()
    return row[0] if row else None


def _voice(conn, user_key: str, msg: dict) -> tuple[str | None, dict]:
    """Transcribe the voice note inside the turn (task 8.1, RFC §4; never its own job, file 09 R-02) and store it in
    message_log. Returns (transcript or None, stt_meta).

    A re-claimed turn finds the row by WAMID and reuses it: no second download, no second STT call (free-tier quota).
    Download SendRetryable propagates so the worker retries the turn (no STT spent yet); STT failures never raise.
    The audio file is deleted right after transcription (OPS §3).
    """
    row = conn.execute("SELECT text_or_transcript, stt_meta FROM message_log WHERE wamid = %s", (msg["id"],)).fetchone()
    if row:
        text, meta = row
    else:
        try:
            path = gateway.download_media(msg["audio"]["id"])
        except gateway.SendPermanent as e:
            log.error("voice %s: download failed (%s)", msg["id"], type(e).__name__)
            text, meta = None, {"precheck": "DOWNLOAD_FAILED", "attempts": []}
        else:
            try:
                text, meta = speech.transcribe(path)
            finally:
                os.remove(path)
        conn.execute(
            "INSERT INTO message_log (user_key, wamid, direction, modality, text_or_transcript, stt_meta)"
            " VALUES (%s, %s, 'in', 'voice', %s, %s) ON CONFLICT (wamid) DO NOTHING",
            (user_key, msg["id"], text, Jsonb(meta)),
        )
    return text, meta


def _turn_text(conn, user_key: str, msgs: list[dict]) -> tuple[list[tuple[str, bool]], str | None, bool]:
    """([(text body or usable transcript, from a voice note)] in message order, the fixed speech reply of the first note
    without a transcript or None, whether a note was cut at 120 s). Notes are transcribed here, in wa_ts order."""
    parts, failed, cut = [], None, False
    for m in msgs:
        if m.get("type") == "text":
            parts.append((m["text"]["body"], False))
        elif m.get("type") == "interactive" and (t := followup.tap_text(_tap_id(m) or "")):
            parts.append((t, False))  # a button tap as the words it stands for (14.2, D-064)
        elif m.get("type") == "audio":
            text, meta = _voice(conn, user_key, m)
            if text:
                parts.append((text, True))
                cut = cut or bool(meta.get("truncated"))
            else:
                failed = failed or speech.reply(None, meta)
    return parts, failed, cut


def _tap_id(msg: dict) -> str | None:
    """The id of a reply-button or list tap, else None."""
    i = msg.get("interactive") or {}
    return (i.get("button_reply") or i.get("list_reply") or {}).get("id")


def _quoted(msgs: list[dict]) -> str | None:
    """WhatsApp's context.id of the newest quoted message in the turn: one of our reply WAMIDs (file 06 §5.2)."""
    return next(((m.get("context") or {}).get("id") for m in reversed(msgs) if (m.get("context") or {}).get("id")), None)


STOP_NORM = {norm(w) for w in STOP_WORDS}  # norm also folds Urdu letter variants an STT may return (13.2)
# the two agents on one number (D-091, CROP_QA=1 only): a whole message switches the farmer's mode (state["agent"])
SALAHKAR = {norm(w) for w in ("salahkar", "salahkaar", "piyaz salahkar", "pyaz salahkar", "fasal agent", "صلاح کار",
                              "سلاحکار", "صلاحکار")}
MANDI_CMD = {norm(w) for w in ("mandi", "mandi agent", "منڈی")}


def _stop(text: str) -> bool:
    return norm(text) in STOP_NORM


def _is_stop(msg: dict) -> bool:
    return msg.get("type") == "text" and _stop(msg["text"]["body"])


def _send(conn, job, seq: int, to: str, body: str, buttons: list[dict] | None = None,
          template: tuple[str, str, list[str]] | None = None) -> str | None:
    """Send one text (or text + reply buttons, or an approved template: (name, language, body values)) through the outbox
    row (job_id, seq). Returns the WAMID once sent (also on a re-claim that finds it sent), else None. Raises
    SendRetryable (worker retries); other failures are kept."""
    existing = conn.execute(
        "SELECT status, wamid FROM outbound_message WHERE job_id = %s AND seq = %s", (job.id, seq)
    ).fetchone()
    if existing:
        status, wamid = existing
        # already sent (crash-safe no-op), or a prior pending/ambiguous we must never blind-resend, or a recorded failure
        if wamid or status != "failed":
            log.info("turn job %s: outbound seq %s already %s; no resend", job.id, seq, status)
        return wamid
    if template:
        name, lang, values = template
        out = {"type": "template", "name": name, "lang": lang, "values": values, "text": body}
    else:
        out = {"type": "buttons", "text": body, "buttons": buttons} if buttons else {"type": "text", "text": body}
    # record the intent BEFORE the network call so a re-claim after a crash sees it and will not double-send (RFC §13)
    conn.execute(
        "INSERT INTO outbound_message (job_id, seq, user_key, body, status) VALUES (%s, %s, %s, %s, 'pending')",
        (job.id, seq, job.user_key, Jsonb(out)),
    )
    try:
        if template:
            params = [{"type": "text", "text": v} for v in values]
            wamid = gateway.send_template(to, name, lang, [{"type": "body", "parameters": params}])
        elif buttons:
            wamid = gateway.send_buttons(to, body, buttons)
        else:
            wamid = gateway.send_text(to, body)
    except gateway.SendRetryable:
        # not accepted; clear the intent so the worker's backoff retry starts clean
        conn.execute("DELETE FROM outbound_message WHERE job_id = %s AND seq = %s", (job.id, seq))
        raise  # worker records a failed attempt and re-queues with backoff (max 5)
    except gateway.SendPermanent as e:
        conn.execute(
            "UPDATE outbound_message SET status = 'failed', last_error = %s WHERE job_id = %s AND seq = %s",
            (f"{type(e).__name__}: {e}"[:500], job.id, seq),
        )
        log.error("turn job %s: permanent send failure; not retried", job.id)  # no fallback reply: out of scope, D-076
        return None
    except gateway.SendAmbiguous as e:
        # maybe delivered: leave the row 'pending' so any re-claim refuses to resend (RFC §13 "no blind resend")
        conn.execute(
            "UPDATE outbound_message SET last_error = %s WHERE job_id = %s AND seq = %s",
            (f"{type(e).__name__}: {e}"[:500], job.id, seq),
        )
        log.error("turn job %s: ambiguous send; left pending, will not resend", job.id)
        return None
    conn.execute(
        "UPDATE outbound_message SET wamid = %s, status = 'sent', status_at = now() WHERE job_id = %s AND seq = %s",
        (wamid, job.id, seq),
    )
    return wamid


# --- parse → state patches → template facts (task 10.1, D-047) -----------------------------------------------------------

STATE_INTENTS = ("PRICE_NOW", "FORECAST", "WHERE_TO_SELL", "OUTLOOK", "ALERT")  # HELP / OTHER / STOP are not stored


def _patches(parsed: dict) -> list[dict]:
    """The turn's RESOLVED slots as state patches (op set). An unknown, ambiguous or out-of-coverage place, a crop list or
    a bare 'kal' is never stored: the reply asks about it instead. A bori without weight is stored with value_kg null
    (14.2, D-064; SPEC §2.4): F2 waits, and the bag-weight answer completes it."""
    s, out = parsed["slots"], []
    if parsed["intent"] in STATE_INTENTS:
        out.append({"slot": "intent", "op": "set", "raw": None, "value": parsed["intent"]})
    crop = s["crop"]
    if isinstance(crop, dict) and crop["id"] in read_gazetteer()["crops"]:
        out.append({"slot": "crop", "op": "set", "raw": crop["raw"], "value": crop["id"]})
    place = s["place"]
    if place and place["status"] == "RESOLVED":
        mandis = list(resolve_place(place["raw"]).mandi_ids) or [place["canonical"]]
        out.append({"slot": "place", "op": "set", "raw": place["raw"], "value": {
            "canonical": place["canonical"], "status": "RESOLVED", "role": place["role"], "mandi_ids": mandis}})
    q = s["quantity"]
    if q and (q.get("value_kg") is not None or (q.get("unit") == "BORI" and q.get("value") is not None)):
        out.append({"slot": "quantity", "op": "set", "raw": q.get("raw"),
                    "value": {"value": q["value"], "unit": q["unit"], "value_kg": q["value_kg"]}})
    h = s["horizon"]
    if h and h["kind"] != "AMBIGUOUS":
        out.append({"slot": "horizon", "op": "set", "raw": None, "value": h})
    return out


def _calls(parsed: dict) -> list[dict]:
    t = parsed["tool"]
    return [] if t is None else t if isinstance(t, list) else [t]


def _answer(conn, intent: str, a: dict, lang: str, now: datetime) -> tuple[render.Reply, set[str], dict | None, str | None]:
    """One tool call -> (reply, place ids it names, the F2 payload or None, the run its forecast numbers came from or None)."""
    if intent == "PRICE_NOW":
        return (render.price(prices.price_now(conn, a["crop"], a["mandi"], now), lang, a["crop"], a["mandi"]), {a["mandi"]},
                None, None)
    if intent == "FORECAST":
        if a["h"] not in HORIZONS:  # "agle 30 din": the run has h = 1..7 only, so ask rather than answer another horizon
            return render.clarify("horizon", lang), set(), None, None
        f = forecast.get_forecast(conn, a["crop"], a["mandi"], a["h"])
        if f is None:
            return render.no_forecast(prices.price_now(conn, a["crop"], a["mandi"], now), lang, a["crop"], a["mandi"]), {
                a["mandi"]}, None, None
        return render.forecast(f, lang), {a["mandi"]}, None, f["run_id"]
    crop, origin = a["crop"], a["origin"]  # WHERE_TO_SELL
    ll = conn.execute("SELECT lat, lon FROM place WHERE place_id = %s", (origin,)).fetchone()
    km = distance.candidates(conn, crop, origin, ll) if ll else {}  # OSRM failure: those mandis are not candidates (logged)
    fcs, run = forecast.f2_forecasts(conn, crop, list(km))
    if (m := a.get("mandi")) is not None:  # "N number wali ki tafseel" / "X ka bhi": one mandi's breakdown (14.2, D-045)
        k = km.get(m)
        fc = fcs.get((m, f2.delay_days(float(k)))) if k is not None else None
        d = f2.detail(crop, origin, m, a["quantity_kg"] / f2.MANN_KG, k, fc, run) if fc else None
        if d is None:
            return render.not_candidate(crop, origin, m, lang), {origin, m}, None, None
        return render.f2_detail(d, lang), {origin, m}, None, run
    w = f2.where_to_sell(crop, origin, a["quantity_kg"] / f2.MANN_KG, km, fcs, run) if km else None
    if w is None:
        log.info("F2 %s from %s: no candidate (%d with road km)", crop, origin, len(km))
        return render.no_mandi(crop, origin, lang), {origin}, None, None
    return render.where_to_sell(w, lang), {origin, w["nearest_id"], *(r["mandi_id"] for r in w["rows"])}, w, run


def _facts(conn, parsed: dict, lang: str, now: datetime, crop: bool = False) -> tuple[render.Reply, set[str], dict | None]:
    """The template reply for this turn's parse, the place ids it may name (validator `allowed`) and the first F2 payload
    (its ranking goes to answer_shown; with two crops the first block's, like render.join's buttons). crop: the crop
    agent's mode (D-091), for HELP's extra line."""
    outcome, intent = parsed["outcome"], parsed["intent"]
    if outcome == "OUT_OF_COVERAGE":
        return render.out_of_coverage(lang), set(), None
    if outcome == "OUT_OF_SCOPE":
        return render.out_of_scope(lang), set(), None
    if outcome == "CLARIFY":
        slot, place = parsed["clarify_slot"], parsed["slots"]["place"]
        if slot == "quantity_unit" and parsed["slots"]["quantity"] is None:
            slot = "quantity"  # no quantity at all: "Kitna maal hai?", not the bag-weight question (14.2)
        cands = list(resolve_place(place["raw"]).ids) if slot == "place" and place and place["status"] == "AMBIGUOUS" else None
        unknown = slot == "place" and place is not None and place["status"] == "UNKNOWN"  # named but not found (D-045)
        return render.clarify(slot, lang, cands, unknown_place=unknown), set(cands or ()), None
    if intent == "HELP":
        return render.help_text(lang, crop), set(), None
    if intent in ("PRICE_NOW", "FORECAST", "WHERE_TO_SELL"):
        res = [_answer(conn, intent, c["args"], lang, now) for c in _calls(parsed)]
        replies = [r for r, _, _, _ in res]
        reply = replies[0] if len(replies) == 1 else render.join(replies)
        run = next((r for _, _, _, r in res if r), None)  # one current run for every block of the turn
        if forecast.run_stale(run, now):  # 16.3 (D-075): a failed / skipped batch day; the line once, under all blocks
            reply = render.stale_run(reply, forecast.run_day(run), lang)
        return reply, set().union(*(a for _, a, _, _ in res)), next((w for _, _, w, _ in res if w), None)
    return render.unknown(lang), set(), None  # OUTLOOK: FYP-II; an ALERT without a number (opt-in: _text_turn, 15.2)


def _crop(conn, a: dict) -> tuple[render.Reply, list[dict]]:
    """A CROP_INFO turn (onion Q&A agent, D-088), never the LLM: the fixed reply for its kind, else the passage
    keyword_tier_a picks (D-093 CURATED), validated, else "maloomat nahi" (CQ-4). Returns (reply, the message_log calls:
    kind, chunk, score and any rejection, CQ-11; never the question, which the inbound row already keeps)."""
    out = {"kind": a["kind"], "chunk": None, "score": None}
    fixed = {"DOSE": render.crop_dose, "OTHER_CROP": render.crop_other, "ASK_CROP": render.crop_ask}
    reply = fixed[a["kind"]]() if a["kind"] in fixed else render.crop_unknown()
    if a["kind"] == "ANSWER" and (hit := keyword_tier_a(conn, a["q"])):
        out["chunk"], out["score"] = hit[0], round(hit[1], 4)
        text, source = conn.execute("SELECT c.text, s.short_name FROM crop_kb_chunk c JOIN crop_kb_source s ON s.id = c.source_id"
                                    " WHERE c.id = %s", (hit[0],)).fetchone()
        reply = render.crop_info(text, source)
        if reasons := render.validate_cropqa(conn, reply.text):
            reply, out["rejected"] = render.crop_unknown(), reasons
    return reply, [{"name": "crop_kb", "args": out}]


# --- voice echo-confirm (task 13.2, D-061; file 05 §6.4, RFC §4 step 4) ---------------------------------------------------

# ASSUMPTION, D-061: 1 mann .. 1,000 mann (40 t, under 3 of ps_v1's largest 375-mann trucks); file 05 §6.4 example 5,000
# mann is implausible
PLAUSIBLE_MANN = (1, 1000)
CONFIRM_INTENTS = ("PRICE_NOW", "FORECAST", "WHERE_TO_SELL")  # the answered tool intents; ALERT joins when 16.1 answers it
YES = {norm(w) for w in ("haan", "han", "ji", "haan ji", "sahi", "yes", "ہاں", "جی")}
NO = {norm(w) for w in ("badlein", "badlo", "nahi", "no", "بدلیں", "نہیں")}


def _unsure(parsed: dict, said: set[str]) -> bool:
    """A tool answer whose spoken (`said`) crop or place raw was not an exact alias match, or whose spoken quantity is
    outside PLAUSIBLE_MANN. A slot the farmer typed is never echoed back (14.1)."""
    if parsed["outcome"] != "ANSWER" or parsed["intent"] not in CONFIRM_INTENTS:
        return False
    s = parsed["slots"]  # ANSWER: crop(s) and a RESOLVED place are present
    crops = s["crop"] if isinstance(s["crop"], list) else [s["crop"]]
    if "crop" in said and not all(resolve_crop(c["raw"]).exact for c in crops):
        return True
    if "place" in said and not resolve_place(s["place"]["raw"]).exact:
        return True
    q = s["quantity"]
    return bool("quantity" in said and q and q.get("value_kg") is not None
                and not PLAUSIBLE_MANN[0] <= q["value_kg"] / f2.MANN_KG <= PLAUSIBLE_MANN[1])


def _confirm_facts(parsed: dict) -> render.Reply:
    calls = _calls(parsed)
    a = calls[0]["args"]
    kg = a.get("quantity_kg")
    return render.voice_confirm([c["args"]["crop"] for c in calls], a.get("mandi") or a.get("origin"),
                                None if kg is None else kg / f2.MANN_KG, "ru")


def _yes_no(msgs: list[dict], text: str | None, kind: str = "confirm") -> bool | None:
    """The answer to a pending question: its yes / no tap (render.BUTTON_IDS[kind]: the echo-confirm's [Haan] [Badlein],
    the alert opt-in's [Haan] [Nahi]), or the whole turn (typed or spoken) yes / no."""
    tap = (msgs[-1].get("interactive") or {}).get("button_reply", {}).get("id")
    ids = render.BUTTON_IDS[kind]
    if tap in ids:
        return tap == ids[0]
    said = norm(text or "")
    return True if said in YES else False if said in NO else None


# --- text and voice turns: parser → state → tool → template (tasks 10.1, 13.2; D-047, D-061) -----------------------------

def _deliver(conn, job, to: str, msgs: list[dict], intent: str | None, calls: list, reply: render.Reply, validator: dict,
             shown: dict | None, now: datetime, supersede: bool, before_send=None) -> None:
    """Log the turn's inbound rows (the parse on the last one), send the reply, log it, and keep an F2 ranking (positions).
    A newer message first raises _Superseded (nothing written yet). before_send(): a write that belongs with this reply
    (the alert subscription), run after the last newer-message check, so a newer message can no longer drop the reply it
    goes with. It is not atomic with the send: a permanent send failure leaves it stored without the reply, and a crash
    or SendRetryable re-runs the turn (state not saved yet), which repeats the write (idempotent) before sending."""
    _check_newer(conn, job, supersede)
    if before_send:
        before_send()
    u, calls = job.user_key, Jsonb(calls)
    logged = [m for m in msgs if m.get("type") in ("text", "audio")]
    for i, m in enumerate(logged):  # the parse belongs to the turn: logged on its last message
        last = i == len(logged) - 1
        if m["type"] == "audio":  # _voice already wrote this row (transcript, stt_meta): ON CONFLICT would drop the parse
            if last:
                conn.execute("UPDATE message_log SET intent = %s, tool_calls_json = %s WHERE wamid = %s",
                             (intent, calls, m["id"]))
            continue
        conn.execute(
            "INSERT INTO message_log (user_key, wamid, direction, modality, text_or_transcript, intent, tool_calls_json)"
            " VALUES (%s, %s, 'in', 'text', %s, %s, %s) ON CONFLICT (wamid) DO NOTHING",
            (u, m["id"], m["text"]["body"], intent if last else None, calls if last else None),
        )
    wamid = _send(conn, job, REPLY_SEQ, to, reply.text, reply.buttons)
    if wamid:
        conn.execute(
            "INSERT INTO message_log (user_key, wamid, direction, modality, text_or_transcript, intent, tool_calls_json,"
            " validator_result) VALUES (%s, %s, 'out', 'text', %s, %s, %s, %s) ON CONFLICT (wamid) DO NOTHING",
            (u, wamid, reply.text, intent, calls, Jsonb(validator)),
        )
        # the ranking 14.2 resolves "2 number wali" against; once per reply (a re-claimed job finds the same wamid)
        if shown and not conn.execute("SELECT 1 FROM answer_shown WHERE reply_wamid = %s", (wamid,)).fetchone():
            qstate.record_answer(conn, u, "F2", shown["run_id"], [r["mandi_id"] for r in shown["rows"]], wamid, now,
                                 shown["crop_id"])


def _only_horizon(text: str) -> bool:
    """A bare time phrase ("agle hafte", "3 din"): a DAYS horizon and no crop or place of its own (a new question is not
    glued onto the kept position message)."""
    p = parse(text, prices.clock().date())
    s = p["slots"]
    return bool(s["horizon"]) and s["horizon"].get("kind") == "DAYS" and not s["crop"] and not s["place"]


def _plain(conn, job, to: str, msgs: list[dict], reply: render.Reply, now: datetime, supersede: bool,
           intent: str | None = None) -> None:
    """A fixed reply with no tool behind it (a question, 'list expired', 'not yet'), logged like any other."""
    reply, validator = render.compose(reply, None)
    _deliver(conn, job, to, msgs, intent, [], reply, validator, None, now, supersede)


def _switch(state: dict, text: str) -> render.Reply | None:
    """The agent switch (D-091; CROP_QA=1 only), the whole message after norm: "salahkar" -> crop mode, "mandi" in crop
    mode -> back to the market agent (in market mode "mandi" is an ordinary message). Changes state; None = no switch."""
    if not crop_qa():
        return None
    if norm(text) in SALAHKAR:
        state["agent"] = "crop"
        return render.crop_mode_on()
    if norm(text) in MANDI_CMD and state.pop("agent", None) == "crop":
        return render.market_mode_on()
    return None


def _split_switch(state: dict, parts: list) -> tuple[render.Reply | None, list]:
    """Every switch text of a burst is applied in order (the last one wins); (its reply, the other parts)."""
    reply, rest = None, []
    for p in parts:
        if r := _switch(state, p[0]):
            reply = r
        else:
            rest.append(p)
    return reply, rest


# Reply-button taps without a text meaning (14.2, D-064 Q3); the rest become words (followup.tap_text). [Doosra] keeps
# the bori question open; [Alert lagayein] explains the typed alert (D-092); [Kiraya badlein] is not served in FYP-I.
TAP_REPLIES = {"BAG_OTHER": lambda lang: render.clarify("bag_kg", lang),
               "OTHER_MANDI": lambda lang: render.clarify("place", lang),
               "ALERT": render.alert_how, "TRANSPORT": render.not_yet}


def _text_turn(conn, job, to: str, msgs: list[dict], parts: list[tuple[str, bool]], voice: bool, cut: bool, state: dict,
               now: datetime, supersede: bool, ref_mandi: str | None = None) -> tuple[dict, list[dict]]:
    """Answer a turn from its texts and transcripts (in order, parsed as a burst: parse_burst, 14.1); returns (state after
    the patches, patches) for the caller's save. A voice turn is answered in Roman Urdu, never pick_lang on a transcript
    (RFC D11); a slot set by a voice note gets source 'voice', one set by a text 'text'; an unsure spoken slot gets the
    echo-confirm instead of the tool answer, its parse kept for the next turn.
    Follow-ups (14.2, D-064): with a stored question, a message that only changes part of it (app/followup.py) is answered
    from the state by rules, never by the LLM; a list position ("2 number wali") is resolved first (R-04 cross-answer
    question, expired list) and echoed with the mandi name; the bori question stays open in pending_clarification.
    ref_mandi: the [REF:<mandi>] tap answering the cross-answer question for this (kept) text."""
    u = job.user_key
    text = "\n".join(p for p, _ in parts)
    lang = "ru" if voice else render.pick_lang(text)
    as_of = prices.clock()  # data clock (DEMO_AS_OF pins it for S-DEMO, D-065); `now` stays real for state TTLs
    today = as_of.date()
    texts, ref = [p for p, _ in parts], None
    for i, p in enumerate(texts):  # the reference words are cut out before parsing ("wali" is not a place)
        if r := followup.find_ref(p):
            ref, texts[i] = r, r.rest
    if ref is None and (state.get("intent") or {}).get("value") == "WHERE_TO_SELL":  # "Sahiwal ki tafseel" (D-096)
        shown = [m for n in (1, 2, 3) if (m := qstate.resolve_position(conn, u, n, now, _quoted(msgs)))]
        for i, p in enumerate(texts):
            if got := followup.find_named(p, shown):
                (ref, ref_mandi), texts[i] = (got[0], got[1]), got[0].rest
                break
    crop = crop_qa() and state.get("agent") == "crop"  # D-091: CROP_INFO only in the crop agent's mode
    rule, won = parse_burst(texts, today, crop=crop)
    stored = (state.get("intent") or {}).get("value")
    ask = qstate.pending(conn, u, now)
    bori_open = bool(ask and ask["slot"] == "quantity_unit")
    fu = None
    if stored and rule["intent"] != "STOP":
        if ref is not None and ref_mandi is None:
            got = qstate.resolve_ref(conn, u, ref.position, now, _quoted(msgs))
            if got is None or isinstance(got, list):  # no list in 24 h / past its end, or two lists to choose from
                if got:
                    state["ask_ref"] = {"text": text, "position": ref.position}
                _plain(conn, job, to, msgs, render.ref_ask(ref.position, got, lang) if got else render.ref_lost(lang),
                       now, supersede)
                return state, []
            ref_mandi = got
        own = rule["intent"] if rule["intent"] != "OTHER" and has_intent_word(texts, crop) else None  # not D-074's promotion
        src, src_won = (rule, won) if own else parse_burst(texts, today, default_intent=stored, crop=crop)
        direction, threshold = alert_terms(texts) if own == "ALERT" else (None, None)
        fu = followup.merge(own, src["slots"], state, text, now, ref=ref, ref_mandi=ref_mandi, bori_open=bori_open,
                            direction=direction, threshold=threshold)
        if fu is not None:
            won = src_won
        elif not own and src["outcome"] == "OUT_OF_COVERAGE":  # "aur kapas?": say what is covered, no LLM needed
            rule = src
    if ref is not None and fu is None:
        _plain(conn, job, to, msgs, render.ref_lost(lang), now, supersede)
        return state, []
    if fu is not None:
        t, patches = turn.Turn(fu.parsed, None, {"used": "rule"}), fu.patches
    else:
        t = turn.run(text, rule, lang, today)
        patches = _patches(t.parsed or turn.OUT_OF_SCOPE)
    parsed = t.parsed or turn.OUT_OF_SCOPE  # None: no usable answer, logged as OTHER
    if fu is not None:  # only what this turn changed can have been misheard; the rest is the stored question
        said = {p["slot"] for p in patches} & {s for s, i in won.items() if parts[i][1]}
    elif t.parsed is rule:
        said = {s for s, i in won.items() if parts[i][1]}
    else:  # the LLM chose its spans from the joined text: no per-message winner
        said = {"intent", *BURST_SLOTS} if voice else set()
    state = qstate.apply(state, [p for p in patches if p["slot"] not in said], "text", now)
    state = qstate.apply(state, [p for p in patches if p["slot"] in said], "voice", now)
    calls = _calls(parsed)
    if said and t.parsed and _unsure(parsed, said):
        state["confirm"] = parsed
        facts, framer, allowed, shown, calls = _confirm_facts(parsed), None, set(), None, []  # no tool ran
    elif (t.parsed and parsed["outcome"] == "ANSWER" and parsed["intent"] == "ALERT"
          and (a := _alert_args(calls[0]["args"])) is not None):
        # opt-in (15.2, D-068; file 10 scenario 4): ask first, store only on [Haan]; the question waits one turn.
        # Logged as "ask_alert": nothing is set until the answer (that turn logs "subscribe").
        framer, shown, calls = None, None, [{"name": "ask_alert", "args": a}]
        if prices.price_now(conn, a["crop"], a["mandi"], as_of) is None:  # no rate ever for this pair: it could never fire
            facts, allowed = render.unknown(lang), set()
        else:
            state["alert_ask"] = {**a, "lang": lang}
            facts, allowed = render.alert_confirm(a["crop"], a["mandi"], a["direction"], a["threshold"], lang), {a["mandi"]}
    elif t.parsed and parsed["intent"] == "CROP_INFO":  # the crop agent (D-088): no framing; its parse stores no slot
        a = parsed["tool"]["args"]
        (facts, calls), framer, allowed, shown = _crop(conn, a), None, set(), None
        if a["kind"] == "ASK_CROP":  # CQ-7: the question waits one turn; "haan" searches it (_confirmed)
            state["confirm"] = {**parsed, "tool": {"name": "crop_kb", "args": {**a, "kind": "ANSWER"}}}
    else:
        facts, allowed, shown = _facts(conn, parsed, lang, as_of, crop) if t.parsed else (render.retry(lang), set(), None)
        framer = t.framer
        if fu is not None and ref is not None and parsed["outcome"] == "CLARIFY" and parsed["clarify_slot"] == "horizon":
            # "2 number wali mandi ka andaza?" without a time phrase: the question is asked, and the position is kept for one
            # turn so the answer ("agle hafte") is about that mandi, not the stored origin (D-070)
            state["ref_hold"] = {"text": text, "mandi": ref_mandi}
        if fu is not None and parsed["outcome"] == "ANSWER":
            if ref is not None:  # R-04: the reference answer names the mandi it resolved to
                facts = render.ref_echo(ref.position, ref_mandi, facts, lang)
            if fu.bori:  # scenario 3c: "100 bori × 50 kg = 5,000 kg = 125 mann"
                facts = render.bori_echo(fu.bori["count"], fu.bori["bag_kg"], fu.bori["kg"], facts, lang)
    reply, validator = render.compose(facts, framer(facts) if framer else None, allowed)
    if cut:  # a note over 120 s: the farmer is told only its start was heard
        reply = render.Reply(f"{speech.TRUNCATED_NOTE}\n{reply.text}", reply.buttons)
    if t.trace["used"] != "rule":
        log.info("turn job %s: LLM %s", job.id, t.trace)  # tool names and error only, never text
    _deliver(conn, job, to, msgs, parsed["intent"], calls, reply, validator, shown, now, supersede)
    q = parsed["slots"]["quantity"]
    if parsed["clarify_slot"] == "quantity_unit" and q and q.get("unit") == "BORI":  # asked [50 kg][100 kg][Doosra]
        qstate.open_clarification(conn, u, "quantity_unit", [q["value"]], None, now)
    elif bori_open and not qstate.answer_clarification(conn, u, patches):
        # shortcut: an ignored bori question is counted (kept once, dropped on the 2nd turn) but not re-asked in the reply
        qstate.tick(conn, u, now)
    return state, patches


def _confirmed(conn, job, to: str, msgs: list[dict], confirm: dict, yes: bool, state: dict,
               now: datetime, supersede: bool) -> tuple[dict, list[dict]]:
    """The answer to the echo-confirm: yes → the kept parse's slots confirmed and answered; no → those slots cleared and
    the farmer asked to say it again. Roman Urdu: the question came from a voice turn (RFC D11). The crop agent's "Kya ye
    piyaz ki fasal hai?" (CQ-7): yes → the kept question searched; no → onion only (CQ-6); no slot changes either way."""
    if confirm["intent"] == "CROP_INFO":
        a = confirm["tool"]["args"]
        facts, calls = _crop(conn, a if yes else {**a, "kind": "OTHER_CROP"})
        reply, validator = render.compose(facts, None)
        _deliver(conn, job, to, msgs, "CROP_INFO", calls, reply, validator, None, now, supersede)
        return state, []
    if yes:
        patches = [{**p, "confirmed": True} for p in _patches(confirm)]
        (facts, allowed, shown), intent, calls = _facts(conn, confirm, "ru", prices.clock()), confirm["intent"], _calls(confirm)
    else:
        patches = [{"slot": p["slot"], "op": "clear"} for p in _patches(confirm)]
        (facts, allowed, shown), intent, calls = (render.voice_retell("ru"), set(), None), None, []
    reply, validator = render.compose(facts, None, allowed)
    _deliver(conn, job, to, msgs, intent, calls, reply, validator, shown, now, supersede)
    return qstate.apply(state, patches, "voice", now), patches


def _alert_args(args: dict) -> dict | None:
    """The parser's ALERT args with the number as whole rupees (half up, so the question shows what is stored); None when
    there is no usable number (missing, or not above 0): that turn gets the ALERT fallback reply, no question."""
    t = args.get("threshold")
    if t is None:
        return None
    t = int(Decimal(str(t)).quantize(Decimal(1), ROUND_HALF_UP))
    return {**args, "threshold": t} if t > 0 else None


def _alert_answered(conn, job, to: str, enc: str, msgs: list[dict], ask: dict, yes: bool, now: datetime,
                    supersede: bool) -> None:
    """The answer to the alert opt-in question (15.2, D-068): yes → the subscription is stored with the confirming
    message's WAMID and time (file 06 §3) and confirmed; no → nothing stored. In the question's language."""
    lang, store = ask["lang"], None
    if yes:
        def store():  # inside _deliver, after its last newer-message check: stored only with the "Alert lag gaya" reply
            alerts.subscribe(conn, job.user_key, ask["crop"], ask["mandi"], ask["direction"], ask["threshold"], lang, enc,
                             msgs[-1]["id"], now, prices.clock())
        facts = render.alert_set(ask["crop"], ask["mandi"], ask["direction"], ask["threshold"], lang)
        calls = [{"name": "subscribe", "args": {k: ask[k] for k in ("crop", "mandi", "direction", "threshold")}}]
    else:
        facts, calls = render.alert_declined(lang), []
    reply, validator = render.compose(facts, None, {ask["mandi"]})
    _deliver(conn, job, to, msgs, "ALERT" if yes else None, calls, reply, validator, None, now, supersede, before_send=store)


def handle_alert(conn, job):
    """Send one threshold alert (15.2, D-068; RFC C14). The job was written by mandi.alerts.evaluate with its alert_event.
    The worker holds the farmer's lock, so STOP and this send never interleave; after STOP the rows are gone: nothing
    to do. Inside the 24 h window (wall clock: Meta's window is real time, never DEMO_AS_OF) the alert is a text with
    the crossing row's numbers; outside it is the approved price_alert template, if today's template budget allows.
    A retry that finds the window closed before any text was attempted, or a text Meta refused as outside the window
    (code 131047), goes the template way instead (own outbox seq, so the two never mix)."""
    if job.user_key is None:
        log.info("alert job %s: farmer gone (STOP); nothing to send", job.id)
        return
    row = conn.execute(
        "SELECT e.id, e.subscription_id, e.alert_day, e.obs_id, e.channel, s.direction, s.threshold_per_mann, s.lang, s.to_enc,"
        " u.last_inbound_at > now() - %s"
        " FROM alert_event e JOIN subscription s ON s.id = e.subscription_id JOIN wa_user u ON u.user_key = e.user_key"
        " WHERE e.id = %s AND e.user_key = %s AND s.active AND e.status = 'queued'",
        (WINDOW, job.payload.get("alert_event_id"), job.user_key)).fetchone()
    if row is None:
        log.info("alert job %s: subscription gone, replaced or alert already settled; nothing to send", job.id)
        return
    ev, sid, day, obs, channel, direction, threshold, lang, enc, in_window = row
    # the row's age is counted to noon of its alert day, not to the evaluation's as_of: it only decides the stale line,
    # and a crossing row is never stale (evaluate skips stale rates); a row dated after the alert day (S-DEMO) gets age 0
    p = prices.by_id(conn, obs, datetime.combine(day, time(12), prices.PKT))
    to = crypto.decrypt(os.environ["WA_NUMBER_ENC_KEY"], enc)
    reply = render.alert_text(p, direction, threshold, lang)
    text_tried = conn.execute("SELECT 1 FROM outbound_message WHERE job_id = %s AND seq = %s",
                              (job.id, REPLY_SEQ)).fetchone() is not None
    wamid, logged = None, reply.text
    if channel is None or (channel == "text" and not in_window and not text_tried):
        channel = "text" if in_window else None
    if channel == "text":
        conn.execute("UPDATE alert_event SET channel = 'text', channel_at = coalesce(channel_at, now()) WHERE id = %s", (ev,))
        wamid = _send(conn, job, REPLY_SEQ, to, reply.text)
        if wamid is None and _refused_outside_window(conn, job):
            log.info("alert job %s: text refused outside the 24 h window; template instead", job.id)
            channel = None
    if channel != "text":
        if channel is None and not _take_template_budget(conn, job, ev, sid, day):
            return
        tlang, values = render.alert_template(p, threshold, lang)
        wamid = _send(conn, job, ALERT_TEMPLATE_SEQ, to, reply.text, template=("price_alert", tlang, values))
        channel, logged = "template", render.template_log(tlang, values)
    conn.execute("UPDATE alert_event SET status = %s, wamid = %s WHERE id = %s", ("sent" if wamid else "not_sent", wamid, ev))
    if wamid:
        conn.execute("UPDATE subscription SET last_sent_at = now() WHERE id = %s", (sid,))
        conn.execute(
            "INSERT INTO message_log (user_key, wamid, direction, modality, text_or_transcript, intent, tool_calls_json,"
            " validator_result) VALUES (%s, %s, 'out', 'text', %s, 'ALERT', %s, %s) ON CONFLICT (wamid) DO NOTHING",
            (job.user_key, wamid, logged, Jsonb([{"name": "alert", "args": {"channel": channel, "obs_id": obs}}]),
             Jsonb({"used": "template_only", "attempts": []})))


ALERT_TEMPLATE_SEQ = 2  # the template send of an alert job (REPLY_SEQ is its text): a fallback never reuses the text's row
# Meta's re-engagement error (more than 24 h since the farmer's last message), as gateway words it: "HTTP 400 (code=131047 …"
OUTSIDE_WINDOW = "(code=131047 "


def _refused_outside_window(conn, job) -> bool:
    row = conn.execute("SELECT status, last_error FROM outbound_message WHERE job_id = %s AND seq = %s",
                       (job.id, REPLY_SEQ)).fetchone()
    return bool(row and row[0] == "failed" and OUTSIDE_WINDOW in (row[1] or ""))


def _take_template_budget(conn, job, ev: int, sid: int, day) -> bool:
    """Count this alert against today's template budget (real Karachi day, not the batch day: a back-filled or re-run day
    gets no fresh budget). Over budget → skipped_budget, the subscription re-armed for the next crossing, False."""
    with conn.transaction():  # one budget count at a time (two worker threads)
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('alert-template-budget', 15))")
        used = conn.execute(
            "SELECT count(*) FROM alert_event WHERE channel = 'template'"
            " AND (channel_at AT TIME ZONE 'Asia/Karachi')::date = (now() AT TIME ZONE 'Asia/Karachi')::date").fetchone()[0]
        if used >= alerts.config()["daily_template_budget"]:
            # the alert is dropped, not queued for later; the subscription stays armed for the next crossing
            conn.execute("UPDATE alert_event SET status = 'skipped_budget' WHERE id = %s", (ev,))
            conn.execute("UPDATE subscription SET armed = true WHERE id = %s", (sid,))
            log.warning("alert job %s: daily template budget (%s) reached; alert for %s skipped", job.id, used, day)
            return False
        conn.execute("UPDATE alert_event SET channel = 'template', channel_at = now() WHERE id = %s", (ev,))
    return True


def _forget(conn, job) -> None:
    """STOP: delete everything keyed to the farmer, keep an anonymous message count (file 06 §3, file 07 §3)."""
    u = job.user_key
    with conn.transaction():
        n = conn.execute("SELECT count(*) FROM inbound_event WHERE user_key = %s AND kind = 'message'", (u,)).fetchone()[0]
        conn.execute("INSERT INTO stop_tally (message_count) VALUES (%s)", (n,))
        conn.execute("DELETE FROM outbound_message WHERE user_key = %s", (u,))
        conn.execute("DELETE FROM job WHERE user_key = %s AND id <> %s", (u, job.id))
        conn.execute("UPDATE job SET user_key = NULL, payload = '{}' WHERE id = %s", (job.id,))  # the running job itself
        conn.execute("DELETE FROM inbound_event WHERE user_key = %s", (u,))  # payloads hold from_enc
        conn.execute("DELETE FROM wa_user WHERE user_key = %s", (u,))
        # ^ cascades to query_state, query_patch_log, answer_shown, pending_clarification, message_log, subscription,
        #   alert_event (15.2). mandi.alerts.evaluate runs outside the farmer lock: an alert job it inserted but had not
        #   committed when the first job delete ran makes the wa_user delete wait for it; this statement's fresh snapshot
        #   (READ COMMITTED) then sees and removes that job
        conn.execute("DELETE FROM job WHERE user_key = %s AND id <> %s", (u, job.id))
    log.info("turn job %s: STOP, farmer data deleted", job.id)


def handle_turn(conn, job):
    """One serialised farmer turn (the worker holds the farmer's advisory lock). conn is the worker's autocommit connection.
    Debounce, then the turn; a message arriving before the reply is sent re-runs it once with all messages (14.1, D-063)."""
    if job.user_key is None:  # no sender key to serialise or reply on; also a re-claim after STOP nulled this job
        log.warning("turn job %s: no user_key; nothing to do", job.id)
        return
    if conn.execute(DEBOUNCE_SQL, {"job": job.id, "u": job.user_key, "quiet": QUIET_S, "cap": CAP_S}).fetchone()[0]:
        log.info("turn job %s: burst still arriving; a later job answers it", job.id)
        return
    try:
        _turn(conn, job, supersede=True)
    except _Superseded:
        log.info("turn job %s: newer message before the send; re-running once with all of them", job.id)
        _turn(conn, job, supersede=False)  # state reloaded from the DB: the dropped draft saved nothing


def on_dead_turn(conn, job):
    """The worker's dead-letter hook (17.1, D-076; RFC §13, file 09 R-25): a turn that failed every attempt tells the
    farmer "Dobara poochein" once, through its own outbox row (FALLBACK_SEQ). Not when the turn already sent or maybe sent
    its reply (a 'pending' row is an ambiguous send: a fallback would be the blind resend RFC §13 forbids), not after STOP
    (no wa_user row), and not outside Meta's 24 h window. The window counts from the job's own message too: a dead turn
    never reached the end of _turn, where last_inbound_at is set. Alert and status jobs send the farmer nothing."""
    if job.kind != "turn" or job.user_key is None:
        return
    row = conn.execute(
        "SELECT e.payload->>'from_enc' FROM inbound_event e JOIN wa_user u ON u.user_key = e.user_key"
        " WHERE e.id = %s AND e.user_key = %s AND GREATEST(u.last_inbound_at, e.received_at) > now() - %s",
        (job.payload.get("event_id"), job.user_key, WINDOW)).fetchone()
    if row is None or row[0] is None:
        log.info("turn job %s: dead; no fallback (farmer gone, no number or outside the 24 h window)", job.id)
        return
    if conn.execute("SELECT 1 FROM outbound_message WHERE job_id = %s AND seq <> %s AND status IN ('sent', 'pending')",
                    (job.id, CONSENT_SEQ)).fetchone():
        log.info("turn job %s: dead; a reply was sent or maybe sent, so no fallback", job.id)
        return
    # shortcut: Roman Urdu for everyone (the FYP-I default, as for taps); use the farmer's language once it is stored
    _send(conn, job, FALLBACK_SEQ, crypto.decrypt(os.environ["WA_NUMBER_ENC_KEY"], row[0]), render.retry("ru").text)


def _turn(conn, job, supersede: bool):
    u = job.user_key
    conn.execute(
        "UPDATE inbound_event SET processed_at = now(), turn_job_id = %s"
        " WHERE user_key = %s AND kind = 'message' AND processed_at IS NULL",
        (job.id, u),
    )
    payloads = [r[0] for r in conn.execute(
        "SELECT payload FROM inbound_event WHERE turn_job_id = %s ORDER BY wa_ts NULLS LAST, id", (job.id,)
    )]
    if not payloads:
        log.info("turn job %s: messages already taken by an earlier turn", job.id)
        return
    msgs = [p["message"] for p in payloads]
    enc = next((p["from_enc"] for p in reversed(payloads) if p.get("from_enc")), None)
    to = crypto.decrypt(os.environ["WA_NUMBER_ENC_KEY"], enc) if enc else None

    if to:
        try:  # read receipt + typing is best-effort: a failure here must not stop the reply
            gateway.mark_read(msgs[-1]["id"], typing=True)
        except gateway.SendError as e:
            log.info("turn job %s: mark_read failed (%s); continuing", job.id, type(e).__name__)

    if any(_is_stop(m) for m in msgs):
        if to:
            _send(conn, job, REPLY_SEQ, to, STOP_TEXT)
        _forget(conn, job)
        return
    if not to:  # BSUID-only sender, no phone to reply to (D-013): no consent shown, so no user row either
        log.warning("turn job %s: no from_enc; cannot reply (deferred edge)", job.id)
        return

    if not conn.execute("SELECT 1 FROM wa_user WHERE user_key = %s", (u,)).fetchone():
        _send(conn, job, CONSENT_SEQ, to, CONSENT_TEXT)
        conn.execute("INSERT INTO wa_user (user_key, consent_at) VALUES (%s, now()) ON CONFLICT DO NOTHING", (u,))

    now = datetime.now(UTC)
    state = qstate.load(conn, u, now)
    confirm = state.pop("confirm", None)  # asked last turn; any answer but yes / no drops it (13.2, D-061)
    if confirm and confirm["intent"] == "CROP_INFO" and not crop_qa():  # asked before the flag went off: dropped
        confirm = None
    ask_ref = state.pop("ask_ref", None)  # R-04 "which list?" asked last turn; only a [REF:<mandi>] tap answers it (14.2)
    alert_ask = state.pop("alert_ask", None)  # the alert opt-in asked last turn; any answer but yes / no drops it (15.2)
    ref_hold = state.pop("ref_hold", None)  # "kitne din ka andaza?" asked for a list position last turn (D-070)
    voice = any(m.get("type") == "audio" for m in msgs)
    tap = _tap_id(msgs[-1])
    text, parts, failed, cut = None, [], None, False
    if voice or all(m.get("type") in ("text", "interactive") for m in msgs):
        # voice notes are transcribed here, after STOP and the consent row (message_log references wa_user), in wa_ts order
        parts, failed, cut = _turn_text(conn, u, msgs)
        text = "\n".join(p for p, _ in parts)
    if voice and any(_stop(p) for p, _ in parts):  # a spoken STOP (D-035 gap): same as a typed one
        _send(conn, job, REPLY_SEQ, to, STOP_TEXT)
        _forget(conn, job)
        return  # query_state went with the farmer: nothing to save
    patches = []
    if confirm and (yes := _yes_no(msgs, text)) is not None:
        state, patches = _confirmed(conn, job, to, msgs, confirm, yes, state, now, supersede)
    elif alert_ask and (yes := _yes_no(msgs, text, "alert")) is not None:
        _alert_answered(conn, job, to, enc, msgs, alert_ask, yes, now, supersede)
    elif voice and not text:  # no usable transcript (TOO_SHORT / SILENT / STT failed): the fixed reply, state unchanged
        _check_newer(conn, job, supersede)
        _send(conn, job, REPLY_SEQ, to, failed)
    elif tap and tap.startswith("REF:") and ask_ref:  # the cross-answer question's answer: the kept text, that mandi
        state, patches = _text_turn(conn, job, to, msgs, [(ask_ref["text"], False)], False, False, state, now, supersede,
                                    ref_mandi=tap.removeprefix("REF:"))
    elif tap in TAP_REPLIES or (tap or "").startswith("REF:"):  # taps with a fixed reply; a stale REF: tap asks again
        lang = "ru"  # shortcut: taps carry no language; FYP-I buttons are Roman Urdu first (file 10), per-user lang later
        _plain(conn, job, to, msgs, TAP_REPLIES.get(tap, render.ref_lost)(lang), now, supersede)
    elif ref_hold and text and _only_horizon(text):  # its answer: the kept position message + this time phrase, that mandi
        state, patches = _text_turn(conn, job, to, msgs, [(f"{ref_hold['text']} {text}", any(v for _, v in parts))], voice, cut,
                                    state, now, supersede, ref_mandi=ref_hold["mandi"])
    elif text and (sw := _split_switch(state, parts))[0]:  # the agent switch (D-091), per message: no tool, no slot patch
        if rest := sw[1]:  # D-094: the other texts of the burst are parsed in the new mode (the switch reply is not sent)
            state, patches = _text_turn(conn, job, to, msgs, rest, voice, cut, state, now, supersede)
        else:
            _plain(conn, job, to, msgs, sw[0], now, supersede, intent="AGENT_SWITCH")
    elif text:
        state, patches = _text_turn(conn, job, to, msgs, parts, voice, cut, state, now, supersede)
    elif tap:  # a tap we have no meaning for (an old [Haan] after the confirm was dropped): the fixed unknown reply
        _plain(conn, job, to, msgs, render.unknown("ru"), now, supersede)
    else:  # image, location, other message types: the fixed reply (no text to pick a language from); state round-trips
        crop_on = crop_qa() and state.get("agent") == "crop"  # D-094: the crop mode's own wording
        _plain(conn, job, to, msgs, render.crop_unsupported() if crop_on else render.unsupported_type("ru"), now, supersede)
    qstate.save(conn, u, state, patches, msgs[-1].get("id"), job.id)  # version + 1 and one query_patch_log row
    conn.execute(
        "UPDATE wa_user SET last_inbound_at = GREATEST(last_inbound_at,"
        " (SELECT max(wa_ts) FROM inbound_event WHERE turn_job_id = %s)) WHERE user_key = %s",
        (job.id, u),
    )


def _fail_reason(st: dict) -> str:
    errs = st.get("errors") or []
    return f"meta error code={errs[0].get('code')}" if errs else "failed"  # code only; a message can carry the number


def handle_status(conn, job):
    """Advance the outbound_message this status refers to (forward-only). The status's `id` is our outbound WAMID."""
    payload = _load_payload(conn, job.payload["event_id"])
    if payload is None:
        log.error("status job %s: inbound_event %s missing", job.id, job.payload.get("event_id"))
        return
    st = payload["status"]
    wamid, new = st["id"], st["status"]

    if new == "failed":  # terminal; set unless the row already reached 'read'
        conn.execute(
            "UPDATE outbound_message SET status = 'failed', status_at = now(), last_error = %s"
            " WHERE wamid = %s AND status <> 'read'",
            (_fail_reason(st), wamid),
        )
        return
    rank = STATUS_RANK.get(new)
    if not rank:  # unknown or 'pending' from Meta: nothing to advance to
        log.info("status for %s: ignoring status %r", wamid, new)
        return
    # move forward only: skip if the row is already at/after this state, or terminally failed (handles out-of-order/dupes)
    conn.execute(
        "UPDATE outbound_message SET status = %s, status_at = now()"
        " WHERE wamid = %s AND status <> 'failed'"
        " AND CASE status WHEN 'sent' THEN 1 WHEN 'delivered' THEN 2 WHEN 'read' THEN 3 ELSE 0 END < %s",
        (new, wamid, rank),
    )
