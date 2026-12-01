"""Task 15.4 (gate M4, file 11 §9): scenarios 2 and 3 on S-DEMO compared with the golden files (demo/golden, D-067).

  M4: "S-DEMO frozen with golden files; scenarios 2 and 3 pass with exact golden match; voice reply <= 10 s".
  Scenario 2 = the voice note "Mere paas pachaas mann pyaz hai, Okara mein. Kahan bechoon?"; scenario 3 = the text
  follow-ups 3a "Aur tamatar?", 3b "2 number wali mandi ka agle hafte ka andaza?", 3c "Nahi, 100 bori hain" + the
  [50 kg] tap (file 10 §5). A step passes when the bot's reply text AND its buttons equal the golden file's `reply`
  exactly: the text holds every fact (mandi set and order, ranges, net totals, the echo), so an exact match means
  "facts equal golden" and also "no number that is not in the golden (engine) answer". The goldens come from direct
  engine calls (scripts/expected_answers.py), never from the bot, so this is an independent check.

  python -m scripts.m4_check sim  [--dump FILE] [--json OUT]
      DATABASE_URL = a restored S-DEMO DB (scripts/demo_reset.sh), DEMO_AS_OF = the goldens' as_of. Runs the five
      steps through app.handlers.handle_turn as a new farmer (consent first, as a fresh phone), with WhatsApp, the
      speech service (scenario 2's transcript = the scripted line), the LLM and OSRM stubbed: nothing leaves the
      machine. The throwaway farmer's rows are deleted afterwards. Refused on a DB with real farmers (never the VM DB):
      its jobs are written 'done' and the farmer's worker lock is held, so no worker could claim and send them.
  python -m scripts.m4_check live [--user PREFIX] [--json OUT]
      DATABASE_URL = the VM DB after a team phone ran the scenario for real (see handoffs/..._15.4_M4_live_check.md).
      Reads that phone's real replies (outbound_message) after its newest voice note and compares them; also checks
      the voice transcript's critical slots (crop, origin, quantity), the 10 s voice latency (webhook received ->
      reply logged, the 10.1 measure; delivery to the phone is not included) and that no reply was LLM-written (validator_result).

Both modes first check the inputs: the golden files match their recorded freeze hash, the DB's newest forecast run is
the goldens' run, DEMO_AS_OF is the goldens' as_of; with --dump, the dump's sha256 is the goldens' dump_sha256.
Exit 0 = every check PASS. The S-DEMO day is never written here: it comes from the golden files' meta (CLAUDE.md).
"""
import argparse
import difflib
import hashlib
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "demo" / "golden"
VOICE_LIMIT_S = 10.0  # file 11 §9 M4: "voice reply <= 10 s"
SIM_PHONE = "+920000000000"  # never sent anywhere: the gateway is stubbed in sim mode


def load_golden(golden_dir: Path = GOLDEN) -> dict:
    return {n: json.loads((golden_dir / f"{n}.json").read_text(encoding="utf-8")) for n in ("s2", "s3a", "s3b", "s3c")}


def steps(g: dict) -> list[dict]:
    """The five M4 steps in order: what the farmer sends and the golden reply ({text, buttons})."""
    s3c_ask, s3c_tap = g["s3c"]["steps"]
    return [
        {"id": "s2", "kind": "voice", "send": g["s2"]["message"], "want": g["s2"]["reply"]},
        {"id": "s3a", "kind": "text", "send": g["s3a"]["message"], "want": g["s3a"]["reply"]},
        {"id": "s3b", "kind": "text", "send": g["s3b"]["message"], "want": g["s3b"]["reply"]},
        {"id": "s3c.ask", "kind": "text", "send": g["s3c"]["message"], "want": s3c_ask["reply"]},
        {"id": "s3c.tap", "kind": "tap", "send": s3c_tap["tap"], "want": s3c_tap["reply"]},
    ]


def compare(want: dict, got: dict | None) -> tuple[bool, str]:
    """(exact match, a readable diff). got / want = {"text": str, "buttons": [ids]}."""
    if got is None:
        return False, "  no reply found for this step"
    if got["text"] == want["text"] and got["buttons"] == want["buttons"]:
        return True, ""
    lines = []
    if got["text"] != want["text"]:
        lines += ["  " + d for d in difflib.unified_diff(want["text"].splitlines(), got["text"].splitlines(),
                                                         "golden", "bot", lineterm="", n=0)]
    if got["buttons"] != want["buttons"]:
        lines.append(f"  buttons: golden {want['buttons']} / bot {got['buttons']}")
    return False, "\n".join(lines)


# --- input checks -------------------------------------------------------------------------------------------------------

def preflight(conn, g: dict, dump: Path | None, golden_dir: Path = GOLDEN) -> list[tuple[str, bool, str]]:
    """[(check, ok, detail)]: frozen goldens, the right DB, the right clock, (the right dump). Only the "golden" freeze
    group is hashed, so the VM (repo mounted, no benchmark data needed) can run it too."""
    from mandi.price import clock
    from scripts import freeze_hash

    meta = g["s2"]["meta"]
    out = []
    if golden_dir.resolve() != GOLDEN.resolve():
        out.append(("golden folder is demo/golden (M4 evidence)", False, f"{golden_dir} given: a trial run, not evidence"))
    now_sha = freeze_hash.group_hash(ROOT, freeze_hash.GROUPS["golden"])[0]
    rec = freeze_hash.recorded().get("golden")
    out.append(("golden files = recorded freeze hash", now_sha == rec, f"{now_sha[:12]}…, recorded {rec and rec[:12]}…"))
    run = conn.execute("SELECT max(run_id) FROM forecast").fetchone()[0]
    out.append(("DB newest forecast run = goldens' run", run == meta["run_id"], f"DB {run}, golden {meta['run_id']}"))
    if not os.environ.get("DEMO_AS_OF", "").strip():
        out.append(("DEMO_AS_OF = goldens' as_of", False, "DEMO_AS_OF is not set"))
    else:
        now = clock()
        want = datetime.fromisoformat(meta["as_of"])
        out.append(("DEMO_AS_OF = goldens' as_of", now == want, f"clock {now.isoformat()}, golden {meta['as_of']}"))
    if dump is not None:
        sha = hashlib.sha256(dump.read_bytes()).hexdigest()
        out.append(("dump sha256 = goldens' dump_sha256", sha == meta["dump_sha256"], f"{sha[:12]}…, golden "
                                                                                      f"{meta['dump_sha256'][:12]}…"))
    return out


# --- sim: the steps through the bot code on the S-DEMO DB, nothing sent ----------------------------------------------

class _Stubs:
    """Swap WhatsApp, speech, the LLM and OSRM for recorders; put everything back on exit."""

    def __init__(self, transcript: str):
        from app import gateway, speech, turn
        from mandi.decide import distance
        self.sends, self.llm, self.osrm, self.stt = [], [], [], []
        n = iter(range(1, 10_000))

        def send(to, body):
            self.sends.append({"text": body, "buttons": []})
            return f"wamid.M4SIM.{uuid.uuid4().hex[:12]}"

        def send_buttons(to, body, buttons, footer=None):
            self.sends.append({"text": body, "buttons": [b["id"] for b in buttons]})
            return f"wamid.M4SIM.{uuid.uuid4().hex[:12]}"

        def download(media_id):
            import tempfile
            fd, path = tempfile.mkstemp(prefix=f"m4sim-{next(n)}-", suffix=".ogg")
            os.close(fd)
            return path

        def transcribe(path):
            self.stt.append(path)
            return transcript, {"precheck": "OK", "attempts": [], "used": "m4_sim_scripted_line"}

        def llm(body, timeout):
            self.llm.append(body)
            raise turn.LLMError("m4_check: no LLM in the sim run")

        def osrm(*a, **k):
            self.osrm.append(a)
            raise OSError("m4_check: no OSRM in the sim run (the distance cache must cover it)")

        self._patches = [(gateway, "mark_read", lambda mid, typing=True: {}), (gateway, "send_text", send),
                         (gateway, "send_buttons", send_buttons), (gateway, "download_media", download),
                         (speech, "transcribe", transcribe), (turn, "_post", llm),
                         (distance.urllib.request, "urlopen", osrm)]
        self._saved = []

    def __enter__(self):
        for obj, name, new in self._patches:
            self._saved.append((obj, name, getattr(obj, name)))
            setattr(obj, name, new)
        return self

    def __exit__(self, *exc):
        for obj, name, old in reversed(self._saved):
            setattr(obj, name, old)


def _seed(conn, user: str, step: dict, enc: str):
    """One inbound message + its turn job, as the webhook would write them (received 10 s ago: past the debounce)."""
    from app.worker import Job
    wamid = f"wamid.M4SIMIN.{uuid.uuid4().hex[:12]}"
    msg = {"id": wamid, "from": "M4SIM"}
    if step["kind"] == "voice":
        msg |= {"type": "audio", "audio": {"id": f"MEDIA.{wamid}", "mime_type": "audio/ogg; codecs=opus", "voice": True}}
    elif step["kind"] == "tap":
        msg |= {"type": "interactive", "interactive": {"type": "button_reply",
                                                       "button_reply": {"id": step["send"], "title": step["send"]}}}
    else:
        msg |= {"type": "text", "text": {"body": step["send"]}}
    payload = {"metadata": {"display_phone_number": "m4sim"}, "message": msg, "from_enc": enc}
    eid = conn.execute("INSERT INTO inbound_event (dedup_key, kind, user_key, payload, received_at)"
                       " VALUES (%s, 'message', %s, %s, now() - interval '10 seconds') RETURNING id",
                       (wamid, user, Jsonb(payload))).fetchone()[0]
    # status 'done': sim calls handle_turn itself, so no worker (e.g. the VM's, if pointed there by mistake) may claim it
    jid = conn.execute("INSERT INTO job (kind, user_key, payload, status) VALUES ('turn', %s, %s, 'done') RETURNING id",
                       (user, Jsonb({"event_id": eid}))).fetchone()[0]
    return Job(jid, "turn", user, {"event_id": eid}, 1)


def _delete_user(conn, user: str) -> None:
    with conn.transaction():
        for t in ("outbound_message", "job", "inbound_event"):
            conn.execute(f"DELETE FROM {t} WHERE user_key = %s", (user,))
        conn.execute("DELETE FROM wa_user WHERE user_key = %s", (user,))  # cascades to state, logs, answer_shown


def real_farmers(conn) -> int:
    return conn.execute("SELECT count(*) FROM wa_user WHERE user_key NOT LIKE 'M4.SIM.%'").fetchone()[0]


def run_sim(conn, g: dict) -> tuple[list[tuple[str, bool, str]], list[dict]]:
    """Run the five steps as a new farmer. Returns (checks, per-step results)."""
    from app import crypto, handlers, render

    if not os.environ.get("WA_NUMBER_ENC_KEY"):
        from cryptography.fernet import Fernet
        os.environ["WA_NUMBER_ENC_KEY"] = Fernet.generate_key().decode()  # only this process; the number is a dummy
    enc = crypto.encrypt(os.environ["WA_NUMBER_ENC_KEY"], SIM_PHONE)
    user = f"M4.SIM.{uuid.uuid4().hex[:12]}"
    results, checks = [], []
    # the worker's per-farmer lock (app.worker claims with a try-lock): no worker touches this farmer while sim runs
    conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (user,))
    with _Stubs(g["s2"]["message"]) as stub:
        try:
            for st in steps(g):
                before = len(stub.sends)
                handlers.handle_turn(conn, _seed(conn, user, st, enc))
                got = [s for s in stub.sends[before:] if s["text"] != render.CONSENT_TEXT]
                ok, diff = compare(st["want"], got[-1] if got else None)
                if not got:
                    diff += f" ({len(stub.sends)} message(s) sent so far in the run)"
                results.append({"step": st["id"], "sent": st["send"], "pass": ok, "diff": diff,
                                "got": got[-1] if got else None, "extra_replies": max(len(got) - 1, 0)})
                if len(got) > 1:
                    results[-1] |= {"pass": False, "diff": (diff + "\n" if diff else "") + f"  {len(got)} replies, want 1"}
            consents = [s for s in stub.sends if s["text"] == render.CONSENT_TEXT]
            checks.append(("consent text once, before the first answer (fresh phone, D-065)",
                           len(consents) == 1 and stub.sends[0]["text"] == render.CONSENT_TEXT, f"{len(consents)} sent"))
            checks.append(("scenario 2 went through the speech step", len(stub.stt) == 1, f"{len(stub.stt)} STT call(s)"))
            checks.append(("no LLM call (rule-parsed, template-rendered)", not stub.llm, f"{len(stub.llm)} call(s)"))
            checks.append(("no outside HTTP call (OSRM or any other urlopen)", not stub.osrm, f"{len(stub.osrm)} call(s)"))
            used = [r[0] for r in conn.execute("SELECT validator_result->>'used' FROM message_log WHERE user_key = %s"
                                               " AND direction = 'out' ORDER BY id", (user,))]
            checks.append(("no LLM-written reply (validator_result used = template_only)",
                           len(used) == len(results) and all(u == "template_only" for u in used), f"{used}"))
        finally:
            for p in stub.stt:
                if os.path.exists(p):
                    os.remove(p)
            _delete_user(conn, user)
            conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (user,))
    return checks, results


# --- live: the real replies a team phone got on the VM ----------------------------------------------------------------

def _user(conn, prefix: str | None, since_min: int) -> str:
    """The farmer whose newest voice note is the scenario 2 one: by user_key prefix, else the newest voice sender. Only a
    note from the last `since_min` minutes counts, so an older (maybe passing) run is never re-read by mistake."""
    row = conn.execute(
        "SELECT user_key FROM inbound_event WHERE kind = 'message' AND payload->'message'->>'type' = 'audio'"
        " AND received_at > now() - %(m)s * interval '1 minute'"
        " AND (%(p)s::text IS NULL OR user_key LIKE %(p)s || '%%') ORDER BY received_at DESC LIMIT 1",
        {"p": prefix, "m": since_min}).fetchone()
    if row is None:
        sys.exit(f"m4_check live: no voice note from {'a user ' + prefix + '…' if prefix else 'anyone'} in the last"
                 f" {since_min} min (send the scenario 2 voice note first, or raise --since)")
    return row[0]


def run_live(conn, g: dict, prefix: str | None, since_min: int = 30) -> tuple[list[tuple[str, bool, str]], list[dict]]:
    from app import render

    user = _user(conn, prefix, since_min)
    voice = conn.execute(
        "SELECT payload->'message'->>'id', received_at FROM inbound_event WHERE user_key = %s AND kind = 'message'"
        " AND payload->'message'->>'type' = 'audio' ORDER BY received_at DESC LIMIT 1", (user,)).fetchone()
    voice_wamid, received = voice
    sent = conn.execute(
        "SELECT o.wamid, o.body, m.created_at, m.validator_result FROM outbound_message o"
        " JOIN job j ON j.id = o.job_id AND j.kind = 'turn'"  # turn replies only: an alert (15.2) or other send is skipped
        " LEFT JOIN message_log m ON m.wamid = o.wamid AND m.direction = 'out'"
        " WHERE o.user_key = %s AND o.created_at >= %s AND o.wamid IS NOT NULL ORDER BY o.created_at, o.id",
        (user, received)).fetchall()
    replies = [{"wamid": w, "text": b.get("text", ""), "buttons": [x["id"] for x in b.get("buttons") or []],
                "logged_at": t, "validator": v} for w, b, t, v in sent if b.get("text") != render.CONSENT_TEXT]
    results = []
    for i, st in enumerate(steps(g)):
        got = replies[i] if i < len(replies) else None
        ok, diff = compare(st["want"], got and {"text": got["text"], "buttons": got["buttons"]})
        results.append({"step": st["id"], "sent": st["send"], "pass": ok, "diff": diff,
                        "got": got and {"text": got["text"], "buttons": got["buttons"]}})
    checks = [("farmer checked", True, f"user_key {user[:8]}…, voice note received {received.isoformat()}")]
    if len(replies) != len(results):
        checks.append(("exactly one reply per step", False, f"{len(replies)} replies after the voice note, want {len(results)}"))
    first = replies[0] if replies else None
    secs = first and first["logged_at"] and (first["logged_at"] - received).total_seconds()
    checks.append((f"voice reply <= {VOICE_LIMIT_S:.0f} s (webhook received -> reply logged)",
                   secs is not None and secs <= VOICE_LIMIT_S, "no logged reply" if secs is None else f"{secs:.1f} s"))
    row = conn.execute("SELECT text_or_transcript, intent, tool_calls_json FROM message_log WHERE wamid = %s",
                       (voice_wamid,)).fetchone()
    want = g["s2"]["f2"]
    args = ((row and row[2]) or [{}])[0].get("args", {})
    slots = (args.get("crop"), args.get("origin"), args.get("quantity_kg"))
    checks.append(("transcript critical slots (crop, place, quantity) = scenario 2",
                   row is not None and row[1] == g["s2"]["intent"] and slots == (want["crop_id"], want["origin_id"],
                                                                                    want["quantity_kg"]),
                   f"transcript {row and row[0]!r}; intent {row and row[1]}; {slots}"))
    used = [(r["validator"] or {}).get("used") for r in replies[:len(results)]]
    checks.append(("no LLM-written reply (validator_result used = template_only)",
                   bool(used) and all(u == "template_only" for u in used), f"{used}"))
    return checks, results


# --- report --------------------------------------------------------------------------------------------------------------

def report(mode: str, pre: list, checks: list, results: list) -> bool:
    ok = all(c[1] for c in pre + checks) and all(r["pass"] for r in results)
    print(f"m4_check {mode}")
    for name, good, detail in pre + checks:
        print(f"  {'PASS' if good else 'FAIL'}  {name}: {detail}")
    for r in results:
        print(f"  {'PASS' if r['pass'] else 'FAIL'}  {r['step']}: {r['sent']}")
        if r["diff"]:
            print(r["diff"])
    print(f"M4 ({mode}): {'PASS' if ok else 'FAIL'}")
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.m4_check")
    ap.add_argument("mode", choices=("sim", "live"))
    ap.add_argument("--dump", type=Path, help="the S-DEMO pg_dump file the DB was restored from (sha256 checked)")
    ap.add_argument("--user", help="live: the user_key prefix of the phone that ran the scenario (default: newest voice)")
    ap.add_argument("--golden", type=Path, default=GOLDEN, help="the golden folder (default demo/golden)")
    ap.add_argument("--since", type=int, default=30, help="live: the voice note must be newer than this many minutes")
    ap.add_argument("--json", type=Path, help="also write the result as JSON here")
    a = ap.parse_args(argv)
    g = load_golden(a.golden)
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        pre = preflight(conn, g, a.dump, a.golden)
        if not all(ok or name.startswith("golden folder") for name, ok, _ in pre):  # a trial folder still runs (never PASS)
            report(a.mode, pre, [], [])
            return 1
        if a.mode == "sim" and (n := real_farmers(conn)):
            print(f"m4_check sim: refused, this DB has {n} real farmer(s): sim belongs on a restored S-DEMO copy "
                  "(demo_reset.sh clears farmers), never the live VM DB")
            return 2
        checks, results = run_sim(conn, g) if a.mode == "sim" else run_live(conn, g, a.user, a.since)
    ok = report(a.mode, pre, checks, results)
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps({"mode": a.mode, "pass": ok, "checks": [{"check": n, "pass": p, "detail": d}
                                                                              for n, p, d in pre + checks],
                                      "steps": results, "golden_meta": g["s2"]["meta"]},
                                     ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
