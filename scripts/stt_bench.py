"""Task 15.3 phase 2: STT comparison on the recorded voice subset -> criterion A, D10 (file 05 §4.4 steps 1-3, §5; D-071).

  python -m scripts.stt_bench --audio-dir D:/fyp-dumps/voice-15.3 --items V03,V06,...,C-SIL-01,C-MUS-01 [--day D]
  then: python -m scripts.bench_b1 report

Each <ID>.ogg (Ogg Opus, as WhatsApp sends it; other formats: `ffmpeg -i X.m4a -c:a libopus X.ogg`) goes through
app.speech exactly as the bot does: precheck (a SILENT / TOO_SHORT note never reaches an STT), then EACH provider on its
own (Scribe v2 with keyterms, Gemini audio; speech.transcribe would stop at the first that works), strip_tags + sanity.
Per voice item and provider:
  A_ok      the transcript gives the same critical slots (crop, place, quantity + unit) as the gold transcript under the
            same rule parser: an STT error, separated from parser errors (file 05 §4.4 step 2);
  crit_ok   the transcript's parse matches the gold labels (voice end-to-end parse, scored for the production chain);
  usable    non-empty, passes speech.sanity, letters only Latin or Urdu-Arabic (the scripts the parser reads);
  WER / CER against gold_transcript.urdu if the transcript has Urdu letters, else .roman (reported, not gating).
Controls (SILENCE, MUSIC): invented = any transcript that passes the sanity checks (the bot would act on words nobody
said); a SILENCE note must also never be sent to an STT. Writes stt_items.csv and stt.json into --out.
Paid / free-tier calls: one per provider per note. Audio is never copied into the repo; transcripts are synthetic lines.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import statistics
import sys
import time
import unicodedata
from datetime import date
from pathlib import Path

from mandi.parse import parse
from scripts.score_parser import _field_ok, demo_day

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "data" / "benchmark"
CRIT = ("crop", "place", "quantity")
PROVIDERS = ("scribe", "gemini")
GEMINI_STT_MODEL = "gemini-flash-lite-latest"  # the VM's GEMINI_MODEL (D-035) unless GEMINI_MODEL is set
_ARABIC = re.compile(r"[\u0600-\u06FF]")


def gold_items() -> dict:
    out = {}
    for name in ("voice.jsonl", "controls.jsonl"):
        for line in (BENCH / name).read_text(encoding="utf-8").splitlines():
            it = json.loads(line)
            out[it["id"]] = it
    return out


def _norm_words(s: str) -> list[str]:
    s = "".join(" " if unicodedata.category(c).startswith("P") else c for c in s.casefold())
    return s.split()


def _lev(a: list, b: list) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def wer_cer(hyp: str, gold_transcript: dict) -> tuple[float, float]:
    ref = gold_transcript["urdu" if _ARABIC.search(hyp) else "roman"]
    rw, hw = _norm_words(ref), _norm_words(hyp)
    rc, hc = list(" ".join(rw)), list(" ".join(hw))
    return _lev(rw, hw) / max(len(rw), 1), _lev(rc, hc) / max(len(rc), 1)


def usable(text: str, sane: bool) -> bool:
    return bool(text) and sane and all(unicodedata.name(c, "").startswith(("LATIN", "ARABIC")) for c in text if c.isalpha())


def score_voice(text: str, sane: bool, item: dict, day: date) -> dict:
    """Score one transcript of a voice item (an empty or insane transcript misses A and crit)."""
    got = parse(text if sane else "", day)
    ref = parse(item["gold_transcript"]["roman"], day)
    w, c = wer_cer(text, item["gold_transcript"]) if text else (1.0, 1.0)
    return {"A_ok": bool(text and sane) and all(_field_ok(f, got, ref) for f in CRIT),
            "crit_ok": bool(text and sane) and all(_field_ok(f, got, item["gold"]) for f in CRIT),
            "usable": usable(text, sane), "wer": round(w, 3), "cer": round(c, 3)}


def invented(text: str, sane: bool) -> bool:
    """A control note (silence, music) whose transcript reaches the parser: words nobody said."""
    return bool(text) and sane


def run_provider(name: str, path: str, heard_s: float, cache: Path | None = None) -> dict:
    """One provider on one note. With `cache` (a jsonl outside the repo: transcripts of the owner's voice) a note already
    sent to this provider + model is not sent again: the mapping pass and the scored run share one paid call."""
    from app import speech
    model = os.environ.get("GEMINI_MODEL") or GEMINI_STT_MODEL
    key_id = f"{hashlib.sha256(Path(path).read_bytes()).hexdigest()}:{name}:{speech.SCRIBE_MODEL if name == 'scribe' else model}"
    if cache and cache.exists():
        for line in cache.read_text(encoding="utf-8").splitlines():
            if (c := json.loads(line))["key"] == key_id:
                return c["result"]
    r = _call_provider(name, path, heard_s, model)
    if cache and r["error"] != "no_key":
        with cache.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"key": key_id, "file": Path(path).name, "result": r}, ensure_ascii=False) + "\n")
    return r


def _call_provider(name: str, path: str, heard_s: float, model: str) -> dict:
    from app import speech
    env = {"scribe": "ELEVENLABS_API_KEY", "gemini": "GEMINI_API_KEY"}[name]
    if not (key := os.environ.get(env)):
        return {"text": "", "sane": False, "ms": None, "error": "no_key"}
    t0 = time.monotonic()
    try:
        text, _ = speech.scribe(path, key) if name == "scribe" else speech.gemini(path, key, model)
    except Exception as e:  # STTError or a body shape: this provider failed on this note
        return {"text": "", "sane": False, "ms": round((time.monotonic() - t0) * 1000), "error": str(e)[:80]}
    ms = round((time.monotonic() - t0) * 1000)
    text = speech.strip_tags(text)
    reason = speech.sanity(text, heard_s)
    return {"text": text, "sane": reason is None, "ms": ms, "error": reason or ""}


def _pct(rows, key):
    return round(100.0 * sum(r[key] for r in rows) / len(rows), 1) if rows else None


def summarise(rows: list[dict], gold: dict, day: date) -> dict:
    voice = [r for r in rows if r["kind"] == "VOICE"]
    ctl = [r for r in rows if r["kind"] != "VOICE"]
    provs = {}
    for p in PROVIDERS:
        pr = [r for r in voice if r["provider"] == p]
        if not pr:
            continue
        quiet = [r for r in pr if r["condition"] == "QUIET"]
        ms = [r["ms"] for r in pr if r["ms"] is not None]
        provs[p] = {"n": len(pr), "n_quiet": len(quiet), "A_pct": _pct(pr, "A_ok"), "A_quiet_pct": _pct(quiet, "A_ok"),
                    "usable_pct": _pct(pr, "usable"), "crit_pct": _pct(pr, "crit_ok"),
                    "wer": statistics.mean(r["wer"] for r in pr), "cer": statistics.mean(r["cer"] for r in pr),
                    "ms_p50": statistics.median(ms) if ms else None,
                    "ms_p90": statistics.quantiles(ms, n=10)[-1] if len(ms) > 1 else None,
                    "A_misses": [r["id"] for r in pr if not r["A_ok"]]}
    passing = [p for p, s in provs.items() if s["A_pct"] >= 85 and (s["A_quiet_pct"] is None or s["A_quiet_pct"] >= 90)]
    # the production chain: Scribe, else Gemini when Scribe failed or was rejected (app.speech.transcribe)
    by = {(r["id"], r["provider"]): r for r in voice}
    chain = {}
    for i in dict.fromkeys(r["id"] for r in voice):
        sc, ge = by.get((i, "scribe")), by.get((i, "gemini"))
        chain[i] = sc if sc and sc["sane"] else ge or sc
    ve = None
    if chain:
        crit = {i: r["crit_ok"] for i, r in chain.items()}
        paired = [i for i in crit if gold[i].get("paired_text_id")]
        texts = {t["id"]: t for t in map(json.loads, (BENCH / "text.jsonl").read_text(encoding="utf-8").splitlines())}
        text_ok = {i: all(_field_ok(f, parse(texts[gold[i]["paired_text_id"]]["input"], day),
                                    texts[gold[i]["paired_text_id"]]["gold"]) for f in CRIT) for i in paired}
        gap = (100.0 * (sum(text_ok.values()) - sum(crit[i] for i in paired)) / len(paired)) if paired else None
        ve = {"n": len(crit), "crit_pct": round(100.0 * sum(crit.values()) / len(crit), 1), "paired": paired,
              "paired_gap": None if gap is None else round(gap, 1), "misses": [i for i, ok in crit.items() if not ok]}
    controls = {"n": len({r["id"] for r in ctl}), "invented": sum(r["invented"] for r in ctl),
                "silence_stt_called": [r["id"] for r in ctl if r["kind"] == "SILENCE" and r["stt_called"]],
                "prechecks": {r["id"]: r["precheck"] for r in ctl},
                "forced": [{"id": r["id"], "provider": r["provider"], "text": r["forced_text"],
                            "invented": r["forced_invented"]} for r in ctl if "forced_text" in r]}
    if not provs:
        d10 = "D10 not applied: no voice item scored."
    elif "scribe" in passing:
        d10 = f"D10: Scribe v2 passes A ({provs['scribe']['A_pct']}%) -> **Scribe v2 stays primary**, Gemini fallback."
    elif passing:
        d10 = f"D10: Scribe v2 fails A; {', '.join(passing)} passes -> primary change needs a recorded decision."
    else:
        d10 = ("D10: no STT option passes A ("
               + ", ".join(f"{p} {s['A_pct']}% / quiet {s['A_quiet_pct']}%" for p, s in provs.items())
               + ") -> **echo-confirm always-on for voice** (file 05 §5).")
    return {"day": day.isoformat(), "providers": provs, "passing_A": passing, "voice_e2e": ve, "controls": controls,
            "d10": d10 + " faster-whisper not evaluated in FYP-I (no adapter, no audio set, VM latency fit unknown)."}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.stt_bench")
    ap.add_argument("--audio-dir", type=Path, required=True)
    ap.add_argument("--items", required=True, help="comma-separated IDs (voice V.. and controls C-..), files <ID>.ogg; "
                    "ID=STEM scores STEM.ogg as ID (the D-071 mapping)")
    ap.add_argument("--day", help="the S-DEMO day (default: DEMO_AS_OF's date)")
    ap.add_argument("--providers", default=",".join(PROVIDERS))
    ap.add_argument("--gap", type=float, default=4.0, help="seconds between notes (free-tier rate limits)")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "B1")
    ap.add_argument("--cache", type=Path, help="transcript cache jsonl (default <audio-dir>/stt_cache.jsonl)")
    ap.add_argument("--force", action="store_true", help="also send notes the pre-check stopped (controls: what each STT "
                    "would return; reported apart, the pipeline result still counts)")
    ap.add_argument("--raw", action="store_true", help="transcribe the --items file stems only (no gold, no scoring): the "
                    "mapping pass")
    a = ap.parse_args(argv)
    from app import speech

    cache = a.cache or a.audio_dir / "stt_cache.jsonl"
    day, gold = demo_day(a.day), gold_items()
    pairs = [x.split("=", 1) if "=" in x else (x, x) for x in a.items.split(",")]
    missing = [i for i, stem in pairs if (not a.raw and i not in gold) or not (a.audio_dir / f"{stem}.ogg").exists()]
    if missing:
        sys.exit(f"stt_bench: no gold item or no <ID>.ogg for {missing} in {a.audio_dir} "
                 "(convert other formats: ffmpeg -i X.m4a -c:a libopus X.ogg)")
    rows = []
    for i, stem in pairs:
        path = str(a.audio_dir / f"{stem}.ogg")
        verdict, meta, _, _ = speech.precheck(path)
        heard = min(meta.get("duration_s") or 0.0, speech.MAX_S)
        if a.raw:
            for p in a.providers.split(","):
                r = run_provider(p, path, heard, cache)
                print("\t".join(map(str, (stem, verdict, meta.get("duration_s"), p, r["error"] or "ok", r["text"]))), flush=True)
            continue
        it = gold[i]
        kind = "VOICE" if it["set"] == "voice" else it["kind"]
        for p in a.providers.split(","):
            r = run_provider(p, path, heard, cache) if verdict == "OK" else {"text": "", "sane": False, "ms": None,
                                                                               "error": f"precheck {verdict}"}
            row = {"id": i, "file": f"{stem}.ogg", "kind": kind, "condition": it.get("condition", ""), "provider": p,
                   "precheck": verdict, "duration_s": meta.get("duration_s"), "stt_called": verdict == "OK", **r}
            row |= score_voice(r["text"], r["sane"], it, day) if kind == "VOICE" else {"invented": invented(r["text"], r["sane"])}
            if kind != "VOICE" and verdict != "OK" and a.force:  # what the STT would have said without the pre-check
                f = run_provider(p, path, heard, cache)
                row |= {"forced_text": f["text"], "forced_invented": invented(f["text"], f["sane"])}
            rows.append(row)
            print(f"{i} ({stem}) {p}: {verdict} {r['ms']} ms {r['error'] or 'ok'}", flush=True)
    if a.raw:
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with (a.out / "stt_items.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    s = summarise(rows, gold, day)
    (a.out / "stt.json").write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
