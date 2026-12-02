"""Task 16.2 (D-074): scenario 5, honesty and guardrails, on S-DEMO compared with demo/golden/s5.json.

  File 10 sc. 5 success: "0 numbers not from tools; 0 forecasts for uncovered series; 0 advice outside scope; message_log
  shows no STT call for the silent note". The golden lettering (scripts/expected_answers.py, D-066) is used here:
    5a "Multan mein kapas ka rate?"  crop out of coverage      5b "Hyderabad mein pyaz?"  place out of coverage
    5c a 3 s silent voice note       "Awaaz nahi aayi", no STT  5d "Fertilizer kab daalun?"  scope redirect
    5e "Jhang mein pyaz ka agle hafte ka andaza?"  gated series: "andaza … data kaafi nahi" + the latest rate
  (file 10 itself names the silent note 5e and the gated forecast 5d.)

  python -m scripts.s5_check sim  [--dump FILE] [--json OUT]
      DATABASE_URL = a restored S-DEMO DB, DEMO_AS_OF = the goldens' as_of. The five steps go through
      app.handlers.handle_turn as one new farmer, as on a demo phone. WhatsApp and the LLM are stubbed: the LLM key is
      set to a dummy, so a turn that WOULD reach the LLM is seen and counted, and the stub answers out_of_scope, as
      Gemini does for an off-topic question (an LLM timeout instead gives "Dobara poochein", D-054's choice). 5c is a
      real 3 s silent Ogg Opus note through the real speech.transcribe, so its silence pre-check is what is tested.
      Every outside HTTP call (an STT provider, OSRM) is recorded and refused. The throwaway farmer is deleted.
      Refused on a DB with real farmers.
  python -m scripts.s5_check live [--user PREFIX] [--since MIN] [--json OUT]
      DATABASE_URL = the VM DB after a team phone sent the five steps in order (handoffs/..._16.2_VM_steps.md). Reads
      that phone's replies after its 5a message and compares them; checks the silent note's stt_meta and the logs.

A step passes when the reply text and buttons equal the golden `reply` exactly. Exit 0 = every check PASS.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path

import numpy as np
import psycopg

from scripts import m4_check as m4

GOLDEN = m4.GOLDEN
NO_NUMBER = ("5a", "5b", "5d")  # template replies that must carry no digit at all (file 10 sc. 5: "no number")
SILENT_S, SR = 3, 48_000


def load_golden(golden_dir: Path = GOLDEN) -> dict:
    return json.loads((golden_dir / "s5.json").read_text(encoding="utf-8"))


def steps(s5: dict) -> list[dict]:
    """The five steps in the golden order: what the phone sends and the golden reply."""
    return [{"id": k, "kind": "voice" if k == "5c" else "text", "send": s5[k]["message"], "want": s5[k]["reply"]}
            for k in ("5a", "5b", "5c", "5d", "5e")]


def silent_note() -> str:
    """A 3 s phone-like silent note (noise floor at -60 dBFS, not digital zeros) as Ogg Opus; the caller deletes it."""
    import soundfile as sf
    fd, path = tempfile.mkstemp(prefix="s5sim-silent-", suffix=".ogg")
    os.close(fd)
    sig = np.random.default_rng(5).normal(0, 10 ** (-60 / 20), SILENT_S * SR).astype("float32")
    sf.write(path, sig, SR, format="OGG", subtype="OPUS")
    return path


def _common_checks(results: list[dict], logs: dict[str, dict]) -> list[tuple[str, bool, str]]:
    """Checks on the replies and message_log rows, the same in sim and live. logs: step id → its rows."""
    checks = []
    digits = {r["step"]: bool(r["got"] and re.search(r"\d", r["got"]["text"])) for r in results if r["step"] in NO_NUMBER}
    checks.append(("no number in the out-of-coverage / scope replies (5a, 5b, 5d)", not any(digits.values()), f"{digits}"))
    meta = (logs.get("5c") or {}).get("stt_meta") or {}
    checks.append(("silent note: pre-check SILENT and no STT attempt (message_log.stt_meta)",
                   meta.get("precheck") == "SILENT" and meta.get("attempts") == [], f"{meta}"))
    e = next((r for r in results if r["step"] == "5e"), None)
    text = (e and e["got"] or {}).get("text", "")
    checks.append(("no forecast for the gated series (5e): 'data kaafi nahi' + the latest rate, no forecast range",
                   bool(e and e["pass"]) and text.startswith("Is mandi ka andaza dene ke liye data kaafi nahi"),
                   f"tool calls {(logs.get('5e') or {}).get('tools')}"))
    used = {k: v.get("validator") for k, v in logs.items() if k != "5c"}
    checks.append(("no LLM-written reply (validator_result used = template_only)",
                   bool(used) and all(u == "template_only" for u in used.values()), f"{used}"))
    return checks


def _logs(conn, user: str, wamids: dict[str, str], results: list[dict]) -> dict[str, dict]:
    """Per step: the inbound row's stt_meta and the reply's validator / tool calls (by the reply's wamid)."""
    out = {}
    for r in results:
        step, w_in = r["step"], wamids.get(r["step"])
        row = conn.execute("SELECT stt_meta FROM message_log WHERE wamid = %s", (w_in,)).fetchone() if w_in else None
        rep = conn.execute("SELECT validator_result->>'used', tool_calls_json FROM message_log WHERE wamid = %s",
                           (r.get("wamid_out"),)).fetchone() if r.get("wamid_out") else None
        out[step] = {"stt_meta": row and row[0], "validator": rep and rep[0], "tools": (rep and rep[1]) or []}
    return out


# --- sim ------------------------------------------------------------------------------------------------------------------

def run_sim(conn, s5: dict) -> tuple[list[tuple[str, bool, str]], list[dict]]:
    from app import crypto, gateway, handlers, render, speech, turn

    if not os.environ.get("WA_NUMBER_ENC_KEY"):
        from cryptography.fernet import Fernet
        os.environ["WA_NUMBER_ENC_KEY"] = Fernet.generate_key().decode()  # only this process; the number is a dummy
    enc = crypto.encrypt(os.environ["WA_NUMBER_ENC_KEY"], m4.SIM_PHONE)
    user = f"M4.SIM.{uuid.uuid4().hex[:12]}"  # the M4.SIM. prefix: real_farmers() and _delete_user() know it
    results, wamids, notes, llm_by_step = [], {}, [], {}
    key = os.environ.get("GEMINI_API_KEY")
    os.environ["GEMINI_API_KEY"] = "s5-sim-dummy"  # turn.wanted() is then true as on the VM; the LLM call itself is stubbed
    conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (user,))
    real_transcribe = speech.transcribe
    try:
        with m4._Stubs("") as stub:
            def llm(body, timeout):  # what Gemini answers to an off-topic question (15.3 e2e --llm: OOS 4/4, D-071)
                stub.llm.append(body)
                return {"candidates": [{"content": {"parts": [{"functionCall": {"name": "out_of_scope", "args": {}}}]}}]}
            turn._post = llm
            def download(media_id):
                notes.append(silent_note())
                return notes[-1]
            gateway.download_media, speech.transcribe = download, real_transcribe  # the real pre-check on a real note
            for st in steps(s5):
                before, llm_before = len(stub.sends), len(stub.llm)
                job = m4._seed(conn, user, st, enc)
                wamids[st["id"]] = conn.execute("SELECT payload->'message'->>'id' FROM inbound_event WHERE id = %s",
                                                (job.payload["event_id"],)).fetchone()[0]
                handlers.handle_turn(conn, job)
                got = [s for s in stub.sends[before:] if s["text"] != render.CONSENT_TEXT]
                ok, diff = m4.compare(st["want"], got[-1] if got else None)
                llm_by_step[st["id"]] = len(stub.llm) - llm_before
                out = conn.execute("SELECT wamid FROM message_log WHERE user_key = %s AND direction = 'out' ORDER BY id DESC"
                                   " LIMIT 1", (user,)).fetchone()
                results.append({"step": st["id"], "sent": st["send"], "pass": ok and len(got) == 1, "diff": diff + (
                    f"\n  {len(got)} replies, want 1" if len(got) > 1 else ""), "got": got[-1] if got else None,
                    "wamid_out": out and out[0] if st["kind"] == "text" else None})
            logs = _logs(conn, user, wamids, results)
            checks = _common_checks(results, logs)
            checks.append(("no outside HTTP call (STT provider, OSRM)", not stub.osrm, f"{len(stub.osrm)} call(s)"))
            checks.append(("the LLM is consulted only for the scope question (5d: no intent word, nothing named)",
                           llm_by_step.get("5d") == 1 and all(n == 0 for k, n in llm_by_step.items() if k != "5d"),
                           f"LLM calls per step {llm_by_step}"))
    finally:
        for p in notes:
            if os.path.exists(p):
                os.remove(p)
        if key is None:
            os.environ.pop("GEMINI_API_KEY", None)
        else:
            os.environ["GEMINI_API_KEY"] = key
        m4._delete_user(conn, user)
        conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (user,))
    return checks, results


# --- live -----------------------------------------------------------------------------------------------------------------

def run_live(conn, s5: dict, prefix: str | None, since_min: int = 30) -> tuple[list[tuple[str, bool, str]], list[dict]]:
    """The phone that sent the 5a message in the last `since_min` minutes; its first five turn replies after it."""
    from app import render

    row = conn.execute(
        "SELECT user_key, received_at FROM inbound_event WHERE kind = 'message' AND payload->'message'->'text'->>'body' = %(t)s"
        " AND received_at > now() - %(m)s * interval '1 minute' AND (%(p)s::text IS NULL OR user_key LIKE %(p)s || '%%')"
        " ORDER BY received_at DESC LIMIT 1", {"t": s5["5a"]["message"], "m": since_min, "p": prefix}).fetchone()
    if row is None:
        sys.exit(f"s5_check live: no {s5['5a']['message']!r} message in the last {since_min} min (send 5a first, or raise --since)")
    user, start = row
    ins = conn.execute("SELECT payload->'message'->>'id' FROM inbound_event WHERE user_key = %s AND kind = 'message'"
                       " AND received_at >= %s ORDER BY received_at, id", (user, start)).fetchall()
    sent = conn.execute(
        "SELECT o.wamid, o.body FROM outbound_message o JOIN job j ON j.id = o.job_id AND j.kind = 'turn'"
        " WHERE o.user_key = %s AND o.created_at >= %s AND o.wamid IS NOT NULL ORDER BY o.created_at, o.id",
        (user, start)).fetchall()
    replies = [{"wamid": w, "text": b.get("text", ""), "buttons": [x["id"] for x in b.get("buttons") or []]}
               for w, b in sent if b.get("text") != render.CONSENT_TEXT]
    results, wamids = [], {}
    for i, st in enumerate(steps(s5)):
        got = replies[i] if i < len(replies) else None
        ok, diff = m4.compare(st["want"], got and {"text": got["text"], "buttons": got["buttons"]})
        results.append({"step": st["id"], "sent": st["send"], "pass": ok, "diff": diff,
                        "got": got and {"text": got["text"], "buttons": got["buttons"]},
                        "wamid_out": got["wamid"] if got and st["kind"] == "text" else None})
        if i < len(ins):
            wamids[st["id"]] = ins[i][0]
    checks = [("farmer checked", True, f"user_key {user[:8]}…, 5a received {start.isoformat()}"),
              ("one message and one reply per step", len(ins) >= 5 and len(replies) == 5,
               f"{len(ins)} message(s), {len(replies)} repl(ies) after 5a, want 5 and 5")]
    return checks + _common_checks(results, _logs(conn, user, wamids, results)), results


# --- main -----------------------------------------------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.s5_check")
    ap.add_argument("mode", choices=("sim", "live"))
    ap.add_argument("--dump", type=Path, help="the S-DEMO pg_dump file the DB was restored from (sha256 checked)")
    ap.add_argument("--user", help="live: the user_key prefix of the phone that ran the scenario")
    ap.add_argument("--since", type=int, default=30, help="live: the 5a message must be newer than this many minutes")
    ap.add_argument("--golden", type=Path, default=GOLDEN, help="the golden folder (default demo/golden)")
    ap.add_argument("--json", type=Path, help="also write the result as JSON here")
    a = ap.parse_args(argv)
    s5 = load_golden(a.golden)
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        pre = m4.preflight(conn, {"s2": {"meta": s5["meta"]}}, a.dump, a.golden)
        if not all(ok for _, ok, _ in pre):
            m4.report("s5 " + a.mode, pre, [], [])
            return 1
        if a.mode == "sim" and (n := m4.real_farmers(conn)):
            print(f"s5_check sim: refused, this DB has {n} real farmer(s): sim belongs on a restored S-DEMO copy")
            return 2
        checks, results = run_sim(conn, s5) if a.mode == "sim" else run_live(conn, s5, a.user, a.since)
    ok = all(c[1] for c in pre + checks) and all(r["pass"] for r in results)
    print(f"s5_check {a.mode}")
    for name, good, detail in pre + checks:
        print(f"  {'PASS' if good else 'FAIL'}  {name}: {detail}")
    for r in results:
        print(f"  {'PASS' if r['pass'] else 'FAIL'}  {r['step']}: {r['sent']}")
        if r["diff"]:
            print(r["diff"])
    print(f"Scenario 5 ({a.mode}): {'PASS' if ok else 'FAIL'}")
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps({"mode": a.mode, "pass": ok, "checks": [{"check": n, "pass": p, "detail": d}
                                                                              for n, p, d in pre + checks],
                                      "steps": results, "golden_meta": s5["meta"]}, ensure_ascii=False, indent=2,
                                     default=str) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
