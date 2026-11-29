"""E4: F3 quantile regression v0 vs climatology B-C on the wheat outlook (task 12.3; file 04 §2.3; DECISIONS.md D-058).

  python -m scripts.score_e4 [--out results]          (also part of `make results`)

Rules pre-registered in D-058 (run once, numbers accepted as they come). Same panel, targets (2021-2025) and leads
(k = 3, 4, 5) as results/E4_baselines. S3 statistic: per-month CRPS summed over the leads, skill vs B-C with a 95%
block-12 bootstrap; pass = lower bound > 0. Writes results/E4.csv and E4.md. Exit 0 whatever the result.
"""
import argparse
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import scipy

from mandi.models import devdata, f3data, f3eval, f3qr
from mandi.models.f3baselines import BASELINES, b_c
from scripts.make_synthetic import load_spec, wheat_monthly
from scripts.score_e2 import LABEL, fmt, md_table
from scripts.score_e4_power import YEARS, passes, s3

FIELDS = ["model", "k", "n", "pinball_10", "pinball_50", "pinball_90", "crps", "coverage_80", "mae", "skill", "skill_lo",
          "skill_hi", "own", "pooled", "fallback", "tercile_hit", "brier_skill", "crps_bc"]
CATS = ("below", "near", "above")


def terciles(rows, infos) -> tuple[float, float]:
    """(hit rate, Brier skill vs 1/3 each) of the tercile forecasts (descriptive, D-058)."""
    hits, bs = [], []
    for (_, y, _), info in zip(rows, infos, strict=True):
        pr = f3qr.tercile_probs(info["z_q"], info["z_train"])
        b1, b2 = np.quantile(info["z_train"], [1 / 3, 2 / 3])
        z = math.log(y) - info["centre"]
        obs = 0 if z <= b1 else 2 if z > b2 else 1
        hits.append(int(np.argmax(pr)) == obs)
        bs.append(np.mean([(pr[i] - (i == obs)) ** 2 for i in range(3)]))
    ref = np.mean([(1 / 3 - 1) ** 2, (1 / 3) ** 2, (1 / 3) ** 2])  # every outcome scores the same under 1/3 each
    return float(np.mean(hits)), 1 - float(np.mean(bs)) / float(ref)


def run(spec=None) -> tuple[list[dict], dict]:
    spec = spec or load_spec()
    p = f3data.panel(wheat_monthly(spec), devdata.dev_end(spec))
    ks = f3eval.leads()
    if f3eval.scored_years(p, BASELINES.values(), ks) != YEARS:
        raise AssertionError("E4 must score the same targets as E4_baselines (D-058 amendment 1g)")
    qr_rows, bc_rows, infos = {}, {}, {}
    for k in ks:
        bc_rows[k] = f3eval.forecasts(p, b_c, k, years=YEARS)
        infos[k] = [f3qr.forecast_info(f3data.known(p, m - k), m) for m in f3eval.targets(YEARS)]
        qr_rows[k] = f3eval.forecasts(p, f3qr.qr, k, years=YEARS)
        if [q for _, _, q in qr_rows[k]] != [i["q"] for i in infos[k]]:
            raise AssertionError("forecast_info and the f3eval scoring path disagree")  # same fit, two routes
    table = []
    for k in ks:
        paths = Counter(i["path"] for i in infos[k])
        hit, bss = terciles(qr_rows[k], infos[k])
        sk = f3eval.skill(qr_rows[k], bc_rows[k])
        for name, rows in (("QR", qr_rows[k]), ("B-C", bc_rows[k])):
            s = f3eval.score(rows)
            table.append({"model": name, "k": k, **s, "crps_bc": float("nan"),
                          **({"skill": sk[0], "skill_lo": sk[1], "skill_hi": sk[2], "own": paths[f3qr.OWN],
                              "pooled": paths[f3qr.POOLED], "fallback": paths[f3qr.FALLBACK], "tercile_hit": hit,
                              "brier_skill": bss} if name == "QR" else
                             {"skill": float("nan"), "skill_lo": float("nan"), "skill_hi": float("nan"), "own": 0,
                              "pooled": 0, "fallback": 0, "tercile_hit": float("nan"), "brier_skill": float("nan")})})
    pooled = s3(qr_rows, bc_rows)
    allp = Counter(i["path"] for k in ks for i in infos[k])
    table.append({"model": "QR", "k": "ALL", "n": sum(len(qr_rows[k]) for k in ks),
                  **{f: float("nan") for f in ("pinball_10", "pinball_50", "pinball_90", "coverage_80", "mae",
                                               "tercile_hit", "brier_skill")},
                  "crps": float(np.mean(np.concatenate([f3eval.crps_rows(qr_rows[k]) for k in ks]))),
                  "crps_bc": float(np.mean(np.concatenate([f3eval.crps_rows(bc_rows[k]) for k in ks]))),
                  "skill": pooled[0], "skill_lo": pooled[1], "skill_hi": pooled[2], "own": allp[f3qr.OWN],
                  "pooled": allp[f3qr.POOLED], "fallback": allp[f3qr.FALLBACK]})
    return table, {"pooled": pooled}


def to_csv(table) -> str:
    return "\n".join([",".join(FIELDS)] + [",".join(fmt(r[f]) for f in FIELDS) for r in table]) + "\n"


POWER_MD = Path(__file__).resolve().parent.parent / "results" / "E4_power.md"


def calibration_note(path: Path = POWER_MD) -> str:
    """The power note's calibration line (D-058 amendment 1b: an S3 pass must carry it when the bootstrap undercovers).
    Always reads the repo's results/E4_power.md, also with --out elsewhere: `make results` runs score_e4_power first."""
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("- **Calibration:**"):
                return line[2:]
    return "**Calibration:** run `python -m scripts.score_e4_power` first (results/E4_power.md)."


def readme(table, pooled, calibration: str | None = None) -> str:
    sk, lo, hi = pooled
    passed = passes(sk, lo)
    qr = [r for r in table if r["model"] == "QR" and r["k"] != "ALL"]
    allr = next(r for r in table if r["k"] == "ALL")
    verdict = ("PASS" if passed else "FAIL")
    words = ("" if passed else " Reported in the ps_v1 S3 valid-null words: \"harvest-month prices were not predictable "
             "beyond seasonal averages 3-5 months ahead\". The bot would ship climatology (\"is mahine ka aam rate\")"
             + (" and the outlook adds nothing (point skill <= 0)." if sk <= 0 else "."))
    return "\n".join([
        f"# E4: F3 quantile regression v0 vs climatology B-C (wheat, Punjab): {LABEL}", "",
        f"Task 12.3 (file 04 §2.3, file 11; rules pre-registered in DECISIONS.md D-058). **{LABEL}**: development months "
        "only, no claim about real wheat prices; F3 stays offline in FYP-I (file 10 §3). `python -m scripts.score_e4` "
        f"(in `make results`). Targets {YEARS[0]}-{YEARS[-1]} (60 months) x k = 3, 4, 5; PKR per mann. Model: linear QR of "
        "B-C's out-of-sample log error on (latest known miss, 3-month trend), refit for every forecast on targets before "
        "its issue month (`mandi/models/f3qr.py`). Power: `results/E4_power.md`.", "",
        "## S3 (pooled over the leads)", "",
        f"CRPS skill vs B-C = **{sk:+.3f} [{lo:+.3f}, {hi:+.3f}]** (95% block-12 bootstrap): **{verdict}**.{words}", "",
        f"Caveat from the power note (D-058 amendment 1b): {calibration or calibration_note()}", "",
        f"Mean CRPS over all {allr['n']} forecasts: QR {allr['crps']:.1f}, B-C {allr['crps_bc']:.1f} PKR per mann. "
        f"Fit paths: {allr['own']} own-lead, {allr['pooled']} pooled, {allr['fallback']} fallback to B-C (scored as B-C).", "",
        "## By lead", "",
        md_table(["k", "model", "CRPS", "pinball P10", "P50", "P90", "80% coverage", "MAE", "skill vs B-C [95% CI]"],
                 [[r["k"], r["model"], f"{r['crps']:.1f}", f"{r['pinball_10']:.1f}", f"{r['pinball_50']:.1f}",
                   f"{r['pinball_90']:.1f}", f"{r['coverage_80']:.2f}", f"{r['mae']:.1f}",
                   f"{r['skill']:+.3f} [{r['skill_lo']:+.3f}, {r['skill_hi']:+.3f}]" if r["model"] == "QR" else "reference"]
                  for r in table if r["k"] != "ALL"]), "",
        "## Terciles (descriptive, D-058)", "",
        md_table(["k", "hit rate", "Brier skill vs 1/3 each"],
                 [[r["k"], f"{r['tercile_hit']:.2f}", f"{r['brier_skill']:+.3f}"] for r in qr]), "",
        "Tercile boundaries are the 1/3 and 2/3 points of the training z of that forecast (for a pooled fit, the pooled "
        "rows of all three leads). Per-lead skill is descriptive; only the pooled S3 statistic is the pre-registered rule. "
        f"Solver: scipy {scipy.__version__} linprog (HiGHS).", ""])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("results"))
    a = ap.parse_args(argv)
    table, extra = run()
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "E4.csv").write_bytes(to_csv(table).encode("utf-8"))
    (a.out / "E4.md").write_bytes(readme(table, extra["pooled"]).encode("utf-8"))
    sk, lo, hi = extra["pooled"]
    print(f"E4 S3 pooled skill vs B-C {sk:+.3f} [{lo:+.3f}, {hi:+.3f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
