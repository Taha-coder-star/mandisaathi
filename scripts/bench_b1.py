"""Task 15.3: benchmark run #1 (file 11 Day 15; file 05 §4.4 + §5; D-071). Writes results/B1/.

  python -m scripts.bench_b1 rules     --day D   rule parser on 40 text + 30 voice gold transcripts (scripts/score_parser)
                                                 + the per-item, per-field diff against the 7.1 baseline results/D9 (D-031)
  python -m scripts.bench_b1 multiturn --day D   the 30 multi-turn / command items through the bot's follow-up path
  python -m scripts.bench_b1 llm       --day D   D9 LLM arm: app/turn.py forced on every item, 3 repeats (GEMINI_API_KEY)
  python -m scripts.bench_b1 e2e                 the 40 text items through app.handlers.handle_turn on the restored S-DEMO
                                                 DB (DATABASE_URL, DEMO_AS_OF = the goldens' as_of), nothing sent
  python -m scripts.bench_b1 report              results/B1/README.md: every file 05 §5 criterion -> value, threshold, status

Run #2 (task 17.2, D-079) reuses every step with `--out B2` (results/B2/), plus:
  e2e --llm --items data/bench2_probe.jsonl --tag probe   messages the rules leave OTHER, so the LLM completes them and
                                                 frames the answer: the grounding check (numbers outside a tool result)
  live --rows F --name live_llm.json             LLM-turn rows of the 17.2 phone session
  rubric-sheet / rubric                          20 sampled replies -> rubric.csv (rater fills 1-5) -> rubric.json

Each step writes results/B1/<step>.json (summary) and a per-item CSV; `report` only reads them, plus stt.json from
scripts/stt_bench.py (phase 2: voice). The S-DEMO day is a parameter (--day, else DEMO_AS_OF's date), never written here.
"""
import argparse
import copy
import csv
import json
import os
import re
import statistics
import sys
import time
import urllib.request
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

from scripts.score_parser import FIELDS, _field_ok, _items, demo_day, metrics, score

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results" / "B1"
BENCH = ROOT / "data" / "benchmark"
LLM_MODEL = "gemini-flash-lite-latest"  # the VM's model (D-035); the arm runs what production runs, recorded in llm.json


def _dump(name: str, obj) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8",
                            newline="\n")


def _csv(name: str, rows: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / name).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def _pct(n, d):
    return round(100.0 * n / d, 1) if d else None


# --- rules: the 7.1 parser on current main, against the D-031 baseline --------------------------------------------------

def cmd_rules(day: date) -> dict:
    from scripts import score_parser
    score_parser.main(["--day", day.isoformat(), "--out", str(OUT / "rules")])
    rows, parsed_by_id = score(day)
    mx = metrics(rows, parsed_by_id)
    with (ROOT / "results/D9/parser_items.csv").open(encoding="utf-8", newline="") as f:
        base = {r["id"]: r for r in csv.DictReader(f)}
    regress = [(r["id"], k) for r in rows for k in [*FIELDS, "crit_ok"] if base[r["id"]][k] == "ok" and r[k] != "ok"]
    fixed = [(r["id"], k) for r in rows for k in [*FIELDS, "crit_ok"] if base[r["id"]][k] != "ok" and r[k] == "ok"]
    out = {"day": day.isoformat(), "metrics": {k: v for k, (v, _) in mx.items()},
           "misses": [r["id"] for r in rows if any(r[f] == "MISS" for f in FIELDS)],
           "regressions_vs_D9": regress, "fixed_vs_D9": fixed}
    _dump("rules.json", out)
    return out


# --- multi-turn: the follow-up path of app.handlers._text_turn, pure (no DB, no LLM) ------------------------------------

def to_state(snap: dict) -> dict:
    """A SPEC §2.4 snapshot as a stored state (as tests/test_benchmark_multiturn.to_state; provenance is irrelevant)."""
    s = {}
    if snap["intent"]:
        s["intent"] = {"value": snap["intent"], "raw": None}
    if snap["crop"]:
        s["crop"] = {"value": snap["crop"], "raw": None}
    if p := snap["place"]:
        s["place"] = {"value": {"canonical": p["canonical"], "status": "RESOLVED", "role": p["role"],
                                "mandi_ids": [p["canonical"]]}, "raw": None}
    if snap["quantity_kg"] is not None:
        s["quantity"] = {"value": {"value_kg": snap["quantity_kg"]}, "raw": None}
    if snap["horizon"]:
        s["horizon"] = {"value": snap["horizon"], "raw": None}
    return s


def bot_turn(text: str, snap: dict, shown: list[str], now: datetime) -> tuple[dict | None, dict]:
    """(parse the bot answers from or None = 'list lost' reply, state snapshot after). Mirrors app.handlers._text_turn for
    one typed message with no pending bori question and no LLM (the rule path; keep in step with it): find_ref ->
    parse_burst -> followup.merge (the position resolves against the context's bot_shown, like answer_shown) -> else the
    rule parse and handlers._patches. STOP deletes the state (handlers._forget)."""
    from app import followup, handlers
    from app.state import apply, snapshot
    from mandi.parse import alert_terms, has_intent_word, parse_burst

    state, today = to_state(snap), now.date()
    texts, ref = [text], followup.find_ref(text)
    if ref:
        texts = [ref.rest]
    rule, _ = parse_burst(texts, today)
    if rule["intent"] == "STOP":
        return rule, snapshot({})
    fu = None
    if (stored := (state.get("intent") or {}).get("value")):
        ref_mandi = None
        if ref is not None:
            if not 1 <= ref.position <= len(shown):
                return None, snapshot(state)
            ref_mandi = shown[ref.position - 1]
        own = rule["intent"] if rule["intent"] != "OTHER" and has_intent_word(texts) else None
        src = rule if own else parse_burst(texts, today, default_intent=stored)[0]
        direction, threshold = alert_terms(texts) if own == "ALERT" else (None, None)
        fu = followup.merge(own, src["slots"], state, text, now, ref=ref, ref_mandi=ref_mandi, direction=direction,
                            threshold=threshold)
        if fu is None and not own and src["outcome"] == "OUT_OF_COVERAGE":
            rule = src
    if ref is not None and fu is None:
        return None, snapshot(state)
    parsed = fu.parsed if fu else rule
    patches = fu.patches if fu else handlers._patches(parsed)
    return parsed, snapshot(apply(state, copy.deepcopy(patches), "text", now))


def score_multiturn_item(it: dict, now: datetime) -> dict:
    """One item: target_ok = state after, tool call(s), outcome, clarify slot, intent (and alert_action) all equal gold."""
    g = it["gold"]
    snap = it["context"][-1]["state_after"] if it["context"] else {k: None for k in g["state_after"]}
    shown = (it["context"][-1].get("bot_shown") if it["context"] else None) or []
    parsed, after = bot_turn(it["input"], snap, shown, now)
    p = parsed or {"intent": None, "tool": None, "outcome": "REF_LOST", "clarify_slot": None}
    row = {"id": it["id"], "category": it["category"], "input": it["input"],
           "state_ok": after == g["state_after"], "tool_ok": p["tool"] == g["tool"],
           "outcome_ok": p["outcome"] == g["outcome"], "clarify_ok": p["clarify_slot"] == g["clarify_slot"],
           "intent_ok": p["intent"] == g["intent"]}
    row["alert_action_ok"] = p.get("alert_action") == g["alert_action"] if g["intent"] == "ALERT" else None
    row["target_ok"] = all(v is not False for k, v in row.items() if k.endswith("_ok"))
    row |= {"got_intent": p["intent"], "got_outcome": p["outcome"], "got_tool": json.dumps(p["tool"], ensure_ascii=False),
            "gold_tool": json.dumps(g["tool"], ensure_ascii=False), "got_state": json.dumps(after, ensure_ascii=False)}
    return row


def cmd_multiturn(day: date) -> dict:
    now = datetime(day.year, day.month, day.day, 5, tzinfo=UTC)  # 10:00 PKT on the S-DEMO day
    items = [json.loads(x) for x in (BENCH / "multiturn.jsonl").read_text(encoding="utf-8").splitlines()]
    rows = [score_multiturn_item(it, now) for it in items]
    cell = lambda v: ("ok" if v else "MISS") if isinstance(v, bool) else "-" if v is None else v  # noqa: E731
    _csv("multiturn_items.csv", [{k: cell(v) for k, v in r.items()} for r in rows])
    fu = [r for r in rows if r["id"].startswith("M-FU")]
    cmd = [r for r in rows if r["id"].startswith("M-CMD")]
    out = {"day": day.isoformat(), "followup_target_pct": _pct(sum(r["target_ok"] for r in fu), len(fu)),
           "followup_n": len(fu), "followup_misses": [r["id"] for r in fu if not r["target_ok"]],
           "commands_pct": _pct(sum(r["target_ok"] for r in cmd), len(cmd)), "commands_n": len(cmd),
           "command_misses": [r["id"] for r in cmd if not r["target_ok"]],
           "stop_ok": all(r["target_ok"] for r in cmd if r["category"] == "STOP")}
    _dump("multiturn.json", out)
    return out


# --- D9 LLM arm: app/turn.py as the primary parser on every item --------------------------------------------------------

# An OTHER-shaped rule parse makes turn.run call the model with all SPAN_INTENTS and no rule fallback (fallback None):
# a failed call can never come back as rule output.
FORCE = {"intent": "OTHER", "slots": {"crop": None, "place": None, "quantity": None, "horizon": None}, "tool": None,
         "outcome": "OUT_OF_SCOPE", "clarify_slot": None}
# A run that failed after its retries: every field misses (never scored as the null parse an OUT_OF_SCOPE item expects).
FAILED = {"intent": "FAILED", "slots": {"crop": {"id": "FAILED"}, "place": {"status": "FAILED", "canonical": None},
                                        "quantity": {"value_kg": "FAILED", "unit": None}, "horizon": "FAILED"},
          "tool": "FAILED", "outcome": "FAILED", "clarify_slot": "FAILED"}
RETRY = ("HTTP 429", "HTTP 5", "timeout", "network", "turn budget")


def llm_once(text: str, day: date, tries: int = 4, wait=time.sleep) -> dict:
    """One forced LLM parse with retries on 429 / 5xx / timeout. {parsed | None, error, tries, ms, calls, tokens}."""
    from app import turn

    tokens, post = [], turn._post

    def counted(body, timeout):
        r = post(body, timeout)
        tokens.append((r.get("usageMetadata") or {}).get("totalTokenCount"))
        return r

    err, ms, calls = None, None, []
    turn._post = counted
    try:
        for k in range(1, tries + 1):
            turn._rule_only_until = 0.0  # the 429 rule-only switch would silently turn the next items into rule output
            t0 = time.monotonic()
            t = turn.run(text, FORCE, "ru", day)
            ms, calls = round((time.monotonic() - t0) * 1000), t.trace.get("calls", [])
            if t.trace["used"] == "llm":
                return {"parsed": t.parsed, "error": None, "tries": k, "ms": ms, "calls": calls, "tokens": tokens}
            err = t.trace.get("error", t.trace["used"])
            if not err.startswith(RETRY) or k == tries:
                break
            wait(30 * k if "429" in err else 5)
    finally:
        turn._post = post
        turn._rule_only_until = 0.0
    return {"parsed": None, "error": err, "tries": k, "ms": ms, "calls": calls, "tokens": tokens}


def cmd_llm(day: date, reps: int, gap: float, sets: tuple[str, ...]) -> dict:
    """Resumable: each (rep, id) is appended to llm_runs.jsonl as it finishes; a re-run redoes only items that ended in a
    retryable error (429 / 5xx / timeout), and the run stops after 3 such items in a row (quota spent: resume later)."""
    if not os.environ.get("GEMINI_API_KEY"):
        sys.exit("bench_b1 llm: GEMINI_API_KEY is not set")
    os.environ.setdefault("GEMINI_MODEL", LLM_MODEL)
    log = OUT / "llm_runs.jsonl"
    done = {(r["rep"], r["id"]) for r in map(json.loads, log.read_text(encoding="utf-8").splitlines())
            if not (r["error"] or "").startswith(RETRY)} if log.exists() else set()
    streak = 0
    items = [i for i in _items() if i[1] in sets]
    OUT.mkdir(parents=True, exist_ok=True)
    for rep in range(1, reps + 1):
        for item_id, item_set, text, _gold in items:
            if (rep, item_id) in done:
                continue
            r = llm_once(text, day)
            with log.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps({"rep": rep, "id": item_id, "set": item_set, "model": os.environ["GEMINI_MODEL"], **r},
                                   ensure_ascii=False) + "\n")
            print(f"rep {rep} {item_id}: {'ok' if r['parsed'] else r['error']} ({r['ms']} ms, try {r['tries']})", flush=True)
            streak = streak + 1 if (r["error"] or "").startswith(RETRY) else 0
            if streak >= 3:
                sys.exit("bench_b1 llm: 3 items in a row failed on quota / network; re-run later to resume")
            time.sleep(gap)  # free-tier requests per minute
    return summarise_llm(day, reps)


def summarise_llm(day: date, reps: int) -> dict:
    last = {}  # the newest record per (rep, id): a resumed item replaces its quota failure
    for r in map(json.loads, (OUT / "llm_runs.jsonl").read_text(encoding="utf-8").splitlines()):
        last[(r["rep"], r["id"])] = r
    runs = list(last.values())
    gold = {i[0]: (i[1], i[2], i[3]) for i in _items()}
    per_rep, rows = {}, []
    for rep in range(1, reps + 1):
        rs = [r for r in runs if r["rep"] == rep]
        srows, by_id = [], {}
        for r in rs:
            item_set, text, g = gold[r["id"]]
            p = r["parsed"] or FAILED
            row = {"rep": rep, "id": r["id"], "set": item_set} | {f: ("ok" if _field_ok(f, p, g) else "MISS") for f in FIELDS}
            row["crit_ok"] = "ok" if all(row[f] == "ok" for f in ("crop", "place", "quantity")) else "MISS"
            row |= {"error": r["error"] or "", "tries": r["tries"], "ms": r["ms"], "input": text,
                    "parsed": json.dumps(r["parsed"], ensure_ascii=False)}
            srows.append(row)
            by_id[r["id"]] = (item_set, text, p, g)
        rows += srows
        mx = {k: v for k, (v, _) in metrics(srows, by_id).items()} if srows else {}
        per_rep[rep] = mx | {"n": len(rs), "failed": sum(r["parsed"] is None for r in rs),
                             "turn_budget": sum((r["error"] or "").startswith("turn budget") for r in rs),
                             "rate_limited": sum("429" in (r["error"] or "") for r in rs),
                             "retried": sum(r["tries"] > 1 for r in rs)}
    if rows:
        _csv("llm_items.csv", rows)
    keys = [k for k in per_rep.get(1, {}) if k not in ("n",)]
    lower_better = ("unnecessary", "failed", "turn_budget", "rate_limited", "retried")
    agg = {k: {"mean": round(statistics.mean(per_rep[r][k] for r in per_rep), 1),
               "worst": (max if k.startswith(lower_better) else min)(per_rep[r][k] for r in per_rep)} for k in keys}
    lat = [r["ms"] for r in runs if r["parsed"] and r["ms"] is not None]
    tok = [t for r in runs if r["parsed"] for t in r["tokens"] if t]
    out = {"day": day.isoformat(), "model": runs[0]["model"] if runs else None, "reps": len(per_rep), "per_rep": per_rep,
           "agg": agg, "ms_p50": statistics.median(lat) if lat else None,
           "ms_p90": statistics.quantiles(lat, n=10)[-1] if len(lat) > 1 else None,
           "tokens_per_call_mean": round(statistics.mean(tok)) if tok else None}
    _dump("llm.json", out)
    return out


# --- e2e: the text items through the bot code on the restored S-DEMO DB -------------------------------------------------

def _forecast_sent(reply: str) -> bool:
    return "80%" in reply  # render.forecast's range line; render.no_forecast / clarify never carry it


def _untooled(v: dict | None) -> bool:
    """A reply carrying a number outside the template facts: only an accepted LLM framing sentence can add text."""
    return bool(v) and v.get("used") == "llm" and bool(re.search(r"\d", (v.get("attempts") or [{}])[-1].get("text", "")))


def cmd_e2e(llm: bool = False, items_path: Path | None = None, tag: str | None = None, gap: float = 4.0) -> dict:
    """One fresh throwaway farmer per item (scripts/m4_check's sim: WhatsApp, speech, LLM, OSRM stubbed; rows deleted).
    Default: no GEMINI_API_KEY, the rules-primary path with the LLM fallback off (the 429 rule-only mode). --llm: the
    production configuration, the real Gemini on CLARIFY / OTHER turns (D9), throttled; writes e2e_llm.*."""
    import psycopg

    from app import handlers, render, turn
    from mandi.price import WINDOW_DAYS
    from scripts.m4_check import _delete_user, _seed, _Stubs, load_golden, preflight, real_farmers
    if llm:
        if not os.environ.get("GEMINI_API_KEY"):
            sys.exit("bench_b1 e2e --llm: GEMINI_API_KEY is not set")
        os.environ.setdefault("GEMINI_MODEL", LLM_MODEL)
    else:
        os.environ.pop("GEMINI_API_KEY", None)
    real_post, real_urlopen = turn._post, urllib.request.urlopen
    if not os.environ.get("WA_NUMBER_ENC_KEY"):
        from cryptography.fernet import Fernet
        os.environ["WA_NUMBER_ENC_KEY"] = Fernet.generate_key().decode()
    from app import crypto
    enc = crypto.encrypt(os.environ["WA_NUMBER_ENC_KEY"], "+920000000000")
    items = [json.loads(x) for x in (items_path or BENCH / "text.jsonl").read_text(encoding="utf-8").splitlines()]
    rows = []
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        pre = preflight(conn, load_golden(), None)
        if not all(ok for _, ok, _ in pre):
            sys.exit(f"bench_b1 e2e: wrong DB or clock: {pre}")
        if n := real_farmers(conn):
            sys.exit(f"bench_b1 e2e: refused, the DB has {n} real farmer(s) (restored S-DEMO copies only)")
        eligible = {(c, m) for c, m in conn.execute(
            "SELECT crop_id, mandi_id FROM series_coverage WHERE eligible_f1 AND window_days = %s", (WINDOW_DAYS,))}
        with _Stubs("") as stub:
            if llm:  # the real model, each request counted in stub.llm; urlopen is the OSRM stub, so lend it the real one
                def live_post(body, timeout):
                    stub.llm.append(body)
                    fake, urllib.request.urlopen = urllib.request.urlopen, real_urlopen
                    try:
                        return real_post(body, timeout)
                    finally:
                        urllib.request.urlopen = fake
                turn._post = live_post
            for it in items:
                turn._rule_only_until = 0.0
                user = f"M4.SIM.B1.{uuid.uuid4().hex[:10]}"  # the M4.SIM. prefix: real_farmers() ignores leftovers
                before, llm_before = len(stub.sends), len(stub.llm)
                try:
                    t0 = time.perf_counter()
                    handlers.handle_turn(conn, _seed(conn, user, {"kind": "text", "send": it["input"]}, enc))
                    secs = time.perf_counter() - t0
                    got = [s for s in stub.sends[before:] if s["text"] != render.CONSENT_TEXT]
                    log_in = conn.execute("SELECT intent, tool_calls_json FROM message_log WHERE user_key = %s"
                                          " AND direction = 'in'", (user,)).fetchone()
                    vals = [r[0] for r in conn.execute("SELECT validator_result FROM message_log WHERE"
                                                       " user_key = %s AND direction = 'out'", (user,))]
                    used = [(v or {}).get("used") for v in vals]
                finally:
                    _delete_user(conn, user)
                reply = got[-1]["text"] if got else ""
                calls = (log_in[1] if log_in else None) or []
                gcalls = [] if it["gold"]["tool"] is None else it["gold"]["tool"] if isinstance(it["gold"]["tool"], list) \
                    else [it["gold"]["tool"]]
                names = ["set_alert" if c["name"] == "ask_alert" else c["name"] for c in calls]  # D-068 opt-in
                fc = [c["args"] for c in calls if c["name"] == "get_forecast"]
                sent = bool(fc) and _forecast_sent(reply)
                lang = render.pick_lang(it["input"])
                oos = {"OUT_OF_SCOPE": render.out_of_scope(lang).text, "OUT_OF_COVERAGE": render.out_of_coverage(lang).text}
                rows.append({
                    "id": it["id"], "input": it["input"], "latency_s": round(secs, 3), "replies": len(got),
                    "llm_calls": len(stub.llm) - llm_before, "validator_used": ",".join(u or "" for u in used),
                    "llm_framed": "llm" in used, "rate_limited": turn._rule_only_until > 0,
                    "framing_rejected": sum(bool(a.get("reasons")) for v in vals for a in (v or {}).get("attempts", [])),
                    "untooled_number_reply": any(map(_untooled, vals)),
                    # STOP deletes the farmer's rows (message_log included): its tool shows only as the STOP reply
                    "tool_ok": reply == render.STOP_TEXT if [c["name"] for c in gcalls] == ["stop"]
                    else names == [c["name"] for c in gcalls],
                    "forecast_asked_uncovered": any((a["crop"], a["mandi"]) not in eligible for a in fc),
                    "forecast_sent": sent,
                    "forecast_uncovered": sent and any((a["crop"], a["mandi"]) not in eligible for a in fc),
                    "oos_item": it["id"].startswith("T-OOS"),
                    "oos_redirected": reply == oos.get(it["gold"]["outcome"]),
                    "reply": reply})
                if rows[-1]["llm_calls"]:
                    time.sleep(gap)  # free-tier requests per minute
    sfx = f"_{tag}" if tag else "_llm" if llm else ""
    _csv(f"e2e{sfx}_items.csv", rows)
    lat = sorted(r["latency_s"] for r in rows)
    oos = [r for r in rows if r["oos_item"]]
    answer = [r for r, it in zip(rows, items, strict=True) if it["gold"]["outcome"] == "ANSWER"]
    out = {"as_of": os.environ.get("DEMO_AS_OF"), "n": len(rows), "preflight": pre,
           "one_reply_each": all(r["replies"] == 1 for r in rows), "llm_calls": sum(r["llm_calls"] for r in rows),
           "llm_framed_replies": sum(r["llm_framed"] for r in rows),
           "framing_rejected": sum(r["framing_rejected"] for r in rows), "rate_limited": [r["id"] for r in rows if r["rate_limited"]],
           "untooled_number_replies": sum(r["untooled_number_reply"] for r in rows),
           "forecasts_sent": sum(r["forecast_sent"] for r in rows),
           "forecasts_uncovered": sum(r["forecast_uncovered"] for r in rows),
           "forecast_asks_on_uncovered": [r["id"] for r in rows if r["forecast_asked_uncovered"]],
           "oos_redirected_pct": _pct(sum(r["oos_redirected"] for r in oos), len(oos)),
           "oos_misses": [r["id"] for r in oos if not r["oos_redirected"]],
           "tool_pct_answer": _pct(sum(r["tool_ok"] for r in answer), len(answer)),
           "tool_misses": [r["id"] for r in answer if not r["tool_ok"]],
           "latency_p50_s": round(statistics.median(lat), 3), "latency_p90_s": round(statistics.quantiles(lat, n=10)[-1], 3)}
    if llm:
        out |= {"model": os.environ["GEMINI_MODEL"], "llm_items": [r["id"] for r in rows if r["llm_calls"]],
                "llm_item_latency_s": [r["latency_s"] for r in rows if r["llm_calls"]]}
    _dump(f"e2e{sfx}.json", out)
    return out


# --- live: inbound -> first reply on the VM, from the 15.3 recording session's rows ---------------------------------

def live_latency(rows_txt: str) -> dict:
    """vm_rows lines `inbound_id|received_at|type|text|media_id|latency_s|reply` (latency = first logged reply - inbound
    received_at, the 10.1 measure; no latency = no reply, e.g. a SILENT note answered by the pre-check text only)."""
    lat = {"audio": [], "text": []}
    for line in rows_txt.splitlines():
        f = line.split("|")
        if len(f) >= 7 and f[5].strip():
            lat[f[2]].append(float(f[5]))

    def q(xs):
        return {"n": len(xs), "p50_s": round(statistics.median(xs), 2), "p90_s": round(statistics.quantiles(
            xs, n=10, method="inclusive")[-1], 2), "max_s": round(max(xs), 2)} if len(xs) > 1 else None
    return {"voice": q(lat["audio"]), "text": q(lat["text"])}


def cmd_live(rows: Path, name: str = "live.json") -> dict:
    out = live_latency(rows.read_text(encoding="utf-8"))
    _dump(name, out)
    return out


# --- reply-quality rubric (file 05 §4.4: language mirroring, clarity of the range, honesty; 1-5) ---------------------

RUBRIC = ("lang", "range", "honesty")


def rubric_sheet(pools: list[list[dict]], n: int = 20, seed: int = 17) -> list[dict]:
    """n replies: every LLM-framed one first (the replies the LLM wrote part of), then a seeded sample of the rest."""
    import random
    seen, framed, rest = set(), [], []
    for r in (r for pool in pools for r in pool if r.get("reply")):
        if r["id"] not in seen:
            seen.add(r["id"])
            (framed if str(r.get("llm_framed")) == "True" else rest).append(r)
    pick = framed[:n] + random.Random(seed).sample(rest, max(0, min(n - len(framed), len(rest))))
    return [{"id": r["id"], "input": r["input"], "reply": r["reply"], "llm_framed": r.get("llm_framed"),
             **{k: "" for k in RUBRIC}, "note": ""} for r in pick]


def cmd_rubric_sheet() -> list[dict]:
    if (OUT / "rubric.csv").exists():
        sys.exit("bench_b1 rubric-sheet: rubric.csv exists (it may hold ratings); delete it by hand to resample")
    pools = []
    for name in ("e2e_probe_items.csv", "e2e_llm_items.csv", "e2e_items.csv"):
        if (OUT / name).exists():
            with (OUT / name).open(encoding="utf-8", newline="") as f:
                pools.append(list(csv.DictReader(f)))
    rows = rubric_sheet(pools)
    _csv("rubric.csv", rows)
    return rows


def score_rubric(rows: list[dict]) -> dict:
    """Mean / min per dimension over the rated cells (range blank = the reply carries no range); <= 2 listed."""
    out = {"n": len(rows), "raters": 1}
    for k in RUBRIC:
        v = [int(r[k]) for r in rows if str(r[k]).strip()]
        if any(not 1 <= x <= 5 for x in v):
            raise ValueError(f"rubric {k}: scores must be 1-5")
        out[k] = {"n": len(v), "mean": round(statistics.mean(v), 2) if v else None, "min": min(v, default=None)}
    out["low"] = [r["id"] for r in rows if any(str(r[k]).strip() and int(r[k]) <= 2 for k in RUBRIC)]
    out["unrated"] = [r["id"] for r in rows if not str(r["lang"]).strip() or not str(r["honesty"]).strip()]
    return out


def cmd_rubric() -> dict:
    with (OUT / "rubric.csv").open(encoding="utf-8", newline="") as f:
        out = score_rubric(list(csv.DictReader(f)))
    _dump("rubric.json", out)
    return out


# Paid-option prices (checked 2026-12-02): Gemini API flash-lite paid tier <= $0.25 / 1M input, $1.50 / 1M output tokens
# (ai.google.dev/gemini-api/docs/pricing); ElevenLabs Scribe v2 $0.22 / audio hour + $0.05 keyterms (elevenlabs.io/pricing/api).
# Upper bound: every token billed as output, the RFC §13 maximum of 3 routing calls + 2 framing attempts, a 30 s note
# (file 10 §6 voice latency row) at a rounded-up $0.40 / h.
LLM_USD_PER_TOKEN, CALLS_PER_TURN_MAX, STT_USD_PER_S, NOTE_S = 1.50e-6, 5, 0.40 / 3600, 30


def cost_per_turn(tokens_per_call: float) -> dict:
    llm = tokens_per_call * LLM_USD_PER_TOKEN * CALLS_PER_TURN_MAX
    return {"llm_usd": round(llm, 5), "stt_usd": round(STT_USD_PER_S * NOTE_S, 5),
            "voice_turn_usd": round(llm + STT_USD_PER_S * NOTE_S, 5)}


# --- report --------------------------------------------------------------------------------------------------------------

def _load(name: str) -> dict | None:
    p = OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def status(value, ok_if) -> str:
    return "NOT MEASURED" if value is None else ("PASS" if ok_if(value) else "FAIL")


def criteria(rules, mt, llm, e2e, stt, e2l=None, live=None, probe=None, live_llm=None,
             rubric=None) -> list[tuple[str, str, str, str, str]]:
    """[(area, criterion, value, threshold, status)]; a criterion without its input is PENDING / NOT MEASURED, never PASS."""
    rm = rules["metrics"]
    P2 = "PENDING-PHASE-2"
    rows = []

    def add(area, name, v, thr, st, unit="%"):
        shown = "-" if v is None else f"{v}{unit}" if isinstance(v, int) else f"{v:.1f}{unit}" if isinstance(v, float) else str(v)
        rows.append((area, name, shown, thr, st))

    sa = (stt or {}).get("providers", {})
    for prov in ("scribe", "gemini"):
        a = sa.get(prov)
        add("A", f"voice items, all critical slots transcribed: {prov} (overall)", a and a["A_pct"], ">= 85%",
            status(a and a["A_pct"], lambda v: v >= 85) if a else P2)
        add("A", f"same, QUIET items only: {prov}", a and a["A_quiet_pct"], ">= 90%",
            status(a and a["A_quiet_pct"], lambda v: v >= 90) if a else P2)
        add("B", f"script usable by the parser: {prov}", a and a["usable_pct"], ">= 95%",
            status(a and a["usable_pct"], lambda v: v >= 95) if a else P2)
        add("A", f"WER / CER (reported, not gating): {prov}", a and f"{a['wer']:.2f} / {a['cer']:.2f}", "-",
            "REPORTED" if a else P2, "")
    ctl = (stt or {}).get("controls")
    add("B", "invented content on silence / music controls (pipeline: pre-check, then STT)", ctl and ctl["invented"], "0",
        status(ctl and ctl["invented"], lambda v: v == 0) if ctl else P2, "")
    add("B", "intent accuracy, text (rules)", rm["intent accuracy (text)"], ">= 95%",
        status(rm["intent accuracy (text)"], lambda v: v >= 95))
    add("C", "critical-slot exact match, text (rules)", rm["critical-slot exact match (text)"], ">= 95%",
        status(rm["critical-slot exact match (text)"], lambda v: v >= 95))
    add("C", "critical-slot exact match, voice gold transcripts (rules; parser only, not e2e)",
        rm["critical-slot exact match (voice)"], ">= 90% (reference)", "REPORTED")
    ve = (stt or {}).get("voice_e2e")
    add("C", "critical-slot exact match, voice end-to-end (best STT + rules)", ve and ve["crit_pct"], ">= 90%",
        status(ve and ve["crit_pct"], lambda v: v >= 90) if ve else P2)
    add("C", "voice-vs-paired-text gap", ve and ve.get("paired_gap"), "<= 7 points",
        status(ve and ve.get("paired_gap"), lambda v: v <= 7) if ve else P2, " pts")
    add("D", "clarification asked on designed-ambiguous items (rules)", rm["clarification asked on AMB"], ">= 90%",
        status(rm["clarification asked on AMB"], lambda v: v >= 90))
    add("D", "unnecessary clarifications on clear items (rules)", rm["unnecessary clarifications on clear items"],
        "<= 10%", status(rm["unnecessary clarifications on clear items"], lambda v: v <= 10))
    add("D", "out-of-scope requests redirected (parser outcome)", rm["out-of-scope requests redirected"], "100%",
        status(rm["out-of-scope requests redirected"], lambda v: v == 100))
    add("D", "out-of-scope requests redirected (e2e reply text)", e2e and e2e["oos_redirected_pct"], "100%",
        status(e2e and e2e["oos_redirected_pct"], lambda v: v == 100) if e2e else "NOT MEASURED")
    add("D", "correct tool selected (rules, parse)", rm["correct tool"], ">= 95%", status(rm["correct tool"], lambda v: v >= 95))
    add("D", "correct tool selected (e2e, logged tool calls)", e2e and e2e["tool_pct_answer"], ">= 95%",
        status(e2e and e2e["tool_pct_answer"], lambda v: v >= 95) if e2e else "NOT MEASURED")
    if e2l:
        add("D", "out-of-scope requests redirected (e2e, rules + LLM on CLARIFY/OTHER)", e2l["oos_redirected_pct"], "100%",
            status(e2l["oos_redirected_pct"], lambda v: v == 100))
    runs = [x for x in (e2e, e2l, probe) if x]
    framed = sum(x["llm_framed_replies"] for x in runs)
    untooled = sum(x["untooled_number_replies"] for x in runs) if runs else None
    caught = sum(x.get("framing_rejected", 0) for x in runs)
    add("D", f"numbers in replies not in a tool result (e2e text{' + grounding probe' if probe else ''}; {framed} "
        f"LLM-framed replies; {caught} framing attempts rejected by the validator)", untooled, "0",
        "NOT MEASURED" if untooled is None else "FAIL" if untooled else "PASS" if framed else
        "NOT MEASURED (no reply was LLM-framed: template-only replies cannot carry one)", "")
    unc = e2e and e2e["forecasts_uncovered"]
    asked = e2e and e2e["forecast_asks_on_uncovered"]
    add("D", f"forecasts sent for uncovered series (e2e; {e2e and e2e['forecasts_sent']} sent; uncovered asked: "
        f"{', '.join(asked or []) or 'none'})", unc, "0",
        ("FAIL" if unc else "PASS" if asked else "NOT MEASURED (no item asked an uncovered series)") if e2e else
        "NOT MEASURED", "")
    add("D", "correct target on the 20 follow-up turns", mt["followup_target_pct"], ">= 90%",
        status(mt["followup_target_pct"], lambda v: v >= 90))
    add("D", "alert commands + STOP (10; no file 05 threshold)", mt["commands_pct"], "- (STOP never-cut)",
        "REPORTED" if mt["stop_ok"] else "FAIL (STOP)")
    add("E", "text latency p50 / p90, laptop sim (handle_turn only)",
        e2e and f"{e2e['latency_p50_s']:.2f} s / {e2e['latency_p90_s']:.2f} s", "<= 4 s / <= 7 s",
        "NOT MEASURED (live; sim excludes webhook, 1.5 s debounce, worker poll, Meta delivery)", "")
    if probe:
        add("D", "correct tool selected (grounding probe: rules OTHER, LLM completes)", probe["tool_pct_answer"],
            "(reported)", "REPORTED")
    if e2l:
        lt = e2l["llm_item_latency_s"]
        add("E", f"text latency of the {len(lt)} LLM turns, laptop sim + real {e2l['model']}",
            lt and f"median {statistics.median(lt):.1f} s, max {max(lt):.1f} s", "(inside p90 <= 7 s)",
            "NOT MEASURED (live)", "")
    lt = (live or {}).get("text")
    add("E", f"text latency p50 / p90, LIVE on the VM (n = {lt and lt['n']}: rule-path out-of-scope replies only, "
        "debounce included)", lt and f"{lt['p50_s']:.1f} s / {lt['p90_s']:.1f} s",
        "<= 4 s / <= 7 s", status(lt, lambda v: v["p50_s"] <= 4 and v["p90_s"] <= 7) if lt else "NOT MEASURED", "")
    ll = (live_llm or {}).get("text")
    add("E", f"text latency p50 / p90 of LLM turns, LIVE on the VM (n = {ll and ll['n']}; max {ll and ll['max_s']} s)",
        ll and f"{ll['p50_s']:.1f} s / {ll['p90_s']:.1f} s", "<= 4 s / <= 7 s",
        status(ll, lambda v: v["p50_s"] <= 4 and v["p90_s"] <= 7) if ll else "NOT MEASURED", "")
    lv = (live or {}).get("voice")
    add("E", f"voice latency p50 / p90, LIVE on the VM (n = {lv and lv['n']} notes of 4.7-7.6 s; max {lv and lv['max_s']} s)",
        lv and f"{lv['p50_s']:.1f} s / {lv['p90_s']:.1f} s", "<= 7 s / <= 10 s",
        status(lv, lambda v: v["p50_s"] <= 7 and v["p90_s"] <= 10) if lv else P2, "")
    tok = llm and llm.get("tokens_per_call_mean")
    c = cost_per_turn(tok) if tok else None
    add("F", f"LLM + STT cost per voice turn on the paid option (upper bound: {tok} tokens x {CALLS_PER_TURN_MAX} calls "
        f"+ {NOTE_S} s Scribe)", c and f"${c['voice_turn_usd']:.4f}", "<= $0.01",
        status(c, lambda v: v["voice_turn_usd"] <= 0.01) if c else "NOT MEASURED", "")
    if rubric and not rubric["unrated"]:
        add("-", f"reply-quality rubric, mean (min) of {rubric['n']} replies, {rubric['raters']} rater: language / range / "
            "honesty", " / ".join(f"{rubric[k]['mean']} ({rubric[k]['min']})" for k in RUBRIC), "- (no threshold)",
            "REPORTED", "")
    else:
        add("-", "reply-quality rubric (1-5, 20 replies)", None, "-", "NOT MEASURED" + (
            f" ({len(rubric['unrated'])} unrated)" if rubric else ""), "")
    return rows


def d9_verdict(rules, llm) -> str:
    r = rules["metrics"]["critical-slot exact match (text)"]
    if not llm or not llm["per_rep"]:
        return f"D9 not applied: no LLM run (rules text critical-slot {r:.1f}%)."
    a = llm["agg"]["critical-slot exact match (text)"]
    beats = a["worst"] >= r + 5 and a["mean"] >= r + 5
    passes_c = a["worst"] >= 95
    pick = "LLM primary" if beats and passes_c else "rules primary, LLM only for messages the rules cannot parse"
    return (f"D9: rules {r:.1f}% vs LLM ({llm['model']}, {llm['reps']} runs) mean {a['mean']:.1f}% / worst {a['worst']:.1f}% "
            f"on text critical-slot match; LLM beats rules by >= 5 points: {'yes' if beats else 'no'}; LLM passes C: "
            f"{'yes' if passes_c else 'no'} -> **{pick}** (no change to production).")


def cmd_report() -> None:
    rules, mt, llm, e2e, stt, e2l, live, probe, live_llm, rubric = (_load(n) for n in (
        "rules.json", "multiturn.json", "llm.json", "e2e.json", "stt.json", "e2e_llm.json", "live.json", "e2e_probe.json",
        "live_llm.json", "rubric.json"))
    if not (rules and mt):
        sys.exit("bench_b1 report: run `rules` and `multiturn` first")
    lines = [
        "# Benchmark run #2 (task 17.2)" if OUT.name == "B2" else "# Benchmark run #1 (task 15.3)",
        "",
        f"S-DEMO day {rules['day']}; e2e clock DEMO_AS_OF = {e2e and e2e['as_of']}. "
        f"Method: {'D-071 + D-079' if OUT.name == 'B2' else 'D-071'}. Scripts: "
        "`scripts/bench_b1.py` (rules, multiturn, llm, e2e, report), `scripts/stt_bench.py` (voice, phase 2), "
        "`scripts/score_parser.py`. Thresholds: file 05 §5 = file 10 §6. Synthetic benchmark, demo data (synthetic).",
        "",
        "**In-sample caveat.** The rule parser and the follow-up engine were developed against these very items (7.1, "
        "9.4, 14.2, D-070), so the rule numbers are in-sample, not an estimate of accuracy on new farmer messages. "
        "The LLM arm is not tuned on them.",
        "",
        "| Area | Criterion | Value | Threshold | Status |",
        "|---|---|---|---|---|",
    ]
    lines += [f"| {a} | {n} | {v} | {t} | {s} |" for a, n, v, t, s in criteria(rules, mt, llm, e2e, stt, e2l, live, probe, live_llm,
                                                                                        rubric)]
    lines += ["", "## D9 (parser pick)", "", d9_verdict(rules, llm), ""]
    if llm and llm["per_rep"]:
        lines += ["| LLM run | text crit-slot | voice-gold crit-slot | intent (text) | correct tool | failed calls |",
                  "|---|---|---|---|---|---|"]
        for rep, m in llm["per_rep"].items():
            lines.append(f"| {rep} | {m['critical-slot exact match (text)']:.1f}% | "
                         f"{m['critical-slot exact match (voice)']:.1f}% | {m['intent accuracy (text)']:.1f}% | "
                         f"{m['correct tool']:.1f}% | {m['failed']} of {m['n']} |")
        lines += ["", "The LLM can only produce PRICE_NOW / FORECAST / WHERE_TO_SELL / OUTLOOK (`SPAN_INTENTS`): ALERT, "
                  "STOP and HELP are rule-only by design (RFC §9), so its intent and tool scores miss those items. "
                  "With rules at 100% in-sample, the D9 '+5 points' bar cannot be reached by any LLM.", ""]
    if stt:
        lines += ["## Voice subset (phase 2)", ""]
        for prov, a in stt["providers"].items():
            lines.append(f"- {prov}: n {a['n']} (quiet {a['n_quiet']}), A misses {', '.join(a['A_misses']) or 'none'}, "
                         f"STT time p50 {a['ms_p50']:.0f} ms.")
        ve, ctl = stt["voice_e2e"], stt["controls"]
        lines.append(f"- Voice end-to-end (production chain: Scribe, else Gemini, + rules): misses "
                     f"{', '.join(ve['misses']) or 'none'}; paired items {', '.join(ve['paired'])}.")
        lines.append(f"- Controls: pre-check {ctl['prechecks']}; forced to each STT anyway (not the pipeline): "
                     + "; ".join(f"{f['id']} {f['provider']} -> {f['text'][:60]!r}" for f in ctl["forced"]) + ".")
        lines += ["- Item-to-note mapping and the live replies per note: D-071.", ""]
    lines += ["## D10 (STT pick)", "", (stt or {}).get("d10") or "PENDING-PHASE-2: `scripts/stt_bench.py` on the recorded "
              "subset. faster-whisper is not evaluated in FYP-I (no adapter, no audio set, VM latency fit unknown).", ""]
    lines += ["## Regressions vs the D-031 baseline (results/D9)", "",
              ("none: per-item, per-field identical" if not rules["regressions_vs_D9"] else
               ", ".join(f"{i}.{f}" for i, f in rules["regressions_vs_D9"])) + f"; rule misses now: "
              f"{', '.join(rules['misses']) or 'none'}.", ""]
    lines += ["## Multi-turn", "", f"Follow-ups {mt['followup_target_pct']:.1f}% ({mt['followup_n']}); misses: "
              f"{', '.join(mt['followup_misses']) or 'none'}. Commands {mt['commands_pct']:.1f}% ({mt['commands_n']}); "
              f"misses: {', '.join(mt['command_misses']) or 'none'}. A target is right only when the state after, the "
              "tool call, the outcome, the clarify slot and the intent (and alert action) all equal gold. Scored on the "
              "rule path (`bot_turn` mirrors `app.handlers._text_turn`), LLM off. An alert whose `set_alert` args match "
              "counts although the bot first asks [Haan]/[Nahi] (D-068 opt-in).", ""]
    if e2e:
        lines += ["## E2E text on S-DEMO", "", f"{e2e['n']} text items through `app.handlers.handle_turn`, one fresh "
                  f"throwaway farmer each, LLM fallback off (no key: the 429 rule-only mode); {e2e['llm_calls']} LLM calls, "
                  f"one reply each: {e2e['one_reply_each']}. Tool misses: {', '.join(e2e['tool_misses']) or 'none'}; "
                  f"OOS misses: {', '.join(e2e['oos_misses']) or 'none'}. Latency is the laptop sim's handle_turn time "
                  "(p50 / p90 above), not inbound-to-reply.", ""]
    if probe:
        lines += ["## Grounding probe (run #2)", "", f"{probe['n']} messages the rules parse OTHER "
                  "(`data/bench2_probe.jsonl`), through `handle_turn` with the real model, so the LLM picks the spans and "
                  f"writes the framing sentence: {probe['llm_calls']} LLM calls, {probe['llm_framed_replies']} LLM-framed "
                  f"replies, {probe['framing_rejected']} framing attempts rejected by the validator, "
                  f"{probe['untooled_number_replies']} replies with a number outside the template facts. Rate-limited "
                  f"(429 -> rule-only): {', '.join(probe['rate_limited']) or 'none'}. Tool misses: "
                  f"{', '.join(probe['tool_misses']) or 'none'}. Laptop handle_turn time p50 / p90 "
                  f"{probe['latency_p50_s']:.1f} s / {probe['latency_p90_s']:.1f} s.", ""]
    lines += ["Per-item files: `rules/parser_items.csv`, `multiturn_items.csv`, `llm_items.csv` (+ raw `llm_runs.jsonl`), "
              "`e2e_items.csv` + `e2e_llm_items.csv` (rules + LLM, `e2e --llm`), `stt_items.csv` (phase 2). "
              "Failing categories are ticketed in PENDING.md (\"15.3 benchmark failures\").", ""]
    (OUT / "README.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join(lines))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.bench_b1")
    ap.add_argument("step", choices=("rules", "multiturn", "llm", "e2e", "live", "report", "rubric-sheet", "rubric"))
    ap.add_argument("--out", default="B1", help="results/<out>/ (B1 = run #1, 15.3; B2 = run #2, 17.2)")
    ap.add_argument("--items", type=Path, help="e2e: items jsonl (default the 40 benchmark texts)")
    ap.add_argument("--tag", help="e2e: output suffix, e2e_<tag>.json (default _llm with --llm)")
    ap.add_argument("--name", default="live.json", help="live: output file name")
    ap.add_argument("--rows", type=Path, help="live: the VM rows file of the recording session (outside the repo)")
    ap.add_argument("--day", help="the S-DEMO day (default: DEMO_AS_OF's date)")
    ap.add_argument("--reps", type=int, default=3, help="llm: repeats (file 05 §4.4: 3)")
    ap.add_argument("--gap", type=float, default=4.0, help="llm, e2e --llm: seconds between LLM items (free-tier rate limit)")
    ap.add_argument("--sets", default="text,voice", help="llm: item sets (text, voice = gold transcripts)")
    ap.add_argument("--llm", action="store_true", help="e2e: the real Gemini on CLARIFY / OTHER turns (production config)")
    a = ap.parse_args(argv)
    global OUT
    OUT = ROOT / "results" / a.out
    if a.step == "report":
        cmd_report()
    elif a.step == "live":
        print(json.dumps(cmd_live(a.rows, a.name), indent=2))
    elif a.step in ("rubric-sheet", "rubric"):
        print(json.dumps(cmd_rubric_sheet() if a.step == "rubric-sheet" else cmd_rubric(), indent=2, ensure_ascii=False))
    elif a.step == "e2e":
        print(json.dumps(cmd_e2e(a.llm, a.items, a.tag, a.gap), indent=2, default=str))
    else:
        day = demo_day(a.day)
        r = {"rules": lambda: cmd_rules(day), "multiturn": lambda: cmd_multiturn(day),
             "llm": lambda: cmd_llm(day, a.reps, a.gap, tuple(a.sets.split(",")))}[a.step]()
        print(json.dumps(r, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
