"""E4 power note: what CRPS skill vs B-C could this 60-month design detect? (task 12.3; DECISIONS.md D-058 + amendment 1)

  python -m scripts.score_e4_power [--out results] [--seeds 200]          (also part of `make results`)

Run BEFORE the single QR run (a design result, not a post-hoc one). For generator seeds 1..N (not the project seed; the
spec file is untouched) the wheat development panel is rebuilt, B-C is scored on the E4 targets (2021-2025, k = 3, 4, 5),
and a planted forecaster = B-C's three quantiles x exp(lambda * (log y - log P50_BC)) (B-C's band moved a fraction lambda
of the way to the truth) is scored against it with the S3 statistic (per-month CRPS summed over the leads, block-12
bootstrap, pass = lower bound > 0).
  - minimum detectable skill = the mean realised skill at the smallest lambda > 0 with an S3 pass rate >= 80%; the
    planted forecaster is noiseless, so this is a LOWER bound (a real model needs at least this much skill);
  - lambda = 0 is the identity (planted = B-C, skill 0 by construction): reported, not tested;
  - calibration, each lambda > 0: "true" skill = the pooled ratio over all seeds; share of seeds whose 95% CI misses it
    (nominal 5%) and whose lower bound lies above it (nominal 2.5%).
Writes results/E4_power.md.
"""
import argparse
import math
import sys
from pathlib import Path

import numpy as np

from mandi.models import devdata, f3data, f3eval, harness
from mandi.models.f3baselines import b_c
from scripts.make_synthetic import load_spec, wheat_monthly
from scripts.score_e2 import LABEL, md_table

YEARS = tuple(range(2021, 2026))  # the E4 scored years (results/E4_baselines.md); score_e4 asserts it
LAMBDAS = (0.0, 0.01, 0.02, 0.03, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5)
POWER = 0.80
NOMINAL_MISS, NOMINAL_ABOVE = 0.05, 0.025


def s3_sums(rows_by_k, ref_by_k) -> tuple[np.ndarray, np.ndarray]:
    """Per-target-month CRPS summed over the leads, for the model and the reference (same targets, same order)."""
    ks = sorted(rows_by_k)
    if sorted(ref_by_k) != ks:
        raise ValueError("model and reference cover different leads")
    order = [m for m, _, _ in rows_by_k[ks[0]]]
    for k in ks:
        if [m for m, _, _ in rows_by_k[k]] != order or [m for m, _, _ in ref_by_k[k]] != order:
            raise ValueError("target months differ across leads or between model and reference")
    return sum(f3eval.crps_rows(rows_by_k[k]) for k in ks), sum(f3eval.crps_rows(ref_by_k[k]) for k in ks)


def s3_from_sums(num, den) -> tuple[float, float, float]:
    lo, hi = harness.ratio_ci(num, den, block=f3eval.BLOCK)
    return 1 - float(num.sum() / den.sum()), 1 - hi, 1 - lo


def s3(rows_by_k, ref_by_k) -> tuple[float, float, float]:
    """D-058's S3 statistic: (skill, lower, upper) = 1 - CRPS ratio with a 95% block-12 bootstrap."""
    return s3_from_sums(*s3_sums(rows_by_k, ref_by_k))


def passes(skill: float, lo: float) -> bool:
    """The D-058 S3 rule, used by the power note and by score_e4 alike."""
    return skill > 0 and lo > 0


def planted(rows, lam: float):
    return [(m, y, tuple(v * math.exp(lam * (math.log(y) - math.log(q[1]))) for v in q)) for m, y, q in rows]


def simulate(spec, seeds, ks) -> dict:
    """{lambda: [(skill, lo, hi, num_sum, den_sum) per seed]}."""
    out = {lam: [] for lam in LAMBDAS}
    end = devdata.dev_end(spec)
    for seed in seeds:
        p = f3data.panel(wheat_monthly(spec, seed), end)
        ref = {k: f3eval.forecasts(p, b_c, k, years=YEARS) for k in ks}  # every seed has the same months: none skipped
        for lam in LAMBDAS:
            rows = {k: planted(ref[k], lam) for k in ks}
            num, den = s3_sums(rows, ref)
            out[lam].append((*s3_from_sums(num, den), float(num.sum()), float(den.sum())))
    return out


def summary(res) -> list[dict]:
    out = []
    for lam in LAMBDAS:
        r = res[lam]
        true = 1 - sum(x[3] for x in r) / sum(x[4] for x in r)
        out.append({"lam": lam, "mean": float(np.mean([x[0] for x in r])), "width": float(np.mean([x[2] - x[1] for x in r])),
                    "pass": float(np.mean([passes(x[0], x[1]) for x in r])), "true": true,
                    "miss": float(np.mean([not (x[1] <= true <= x[2]) for x in r])),
                    "above": float(np.mean([x[1] > true for x in r]))})
    return out


def report(res, n_seeds: int) -> tuple[str, float | None, bool]:
    rows = summary(res)
    live = [r for r in rows if r["lam"] > 0]
    first = next((r for r in live if r["pass"] >= POWER), None)
    mde = None if first is None else first["mean"]
    at_floor = first is live[0] if first else False
    worst_miss, worst_above = max(r["miss"] for r in live), max(r["above"] for r in live)
    under = worst_miss > 2 * NOMINAL_MISS or worst_above > 2 * NOMINAL_ABOVE
    body = [[f"{r['lam']:g}", f"{r['mean']:.3f}", f"{r['true']:.3f}", f"{r['width']:.3f}", f"{r['pass']:.1%}",
             "identity" if r["lam"] == 0 else f"{r['miss']:.1%}", "identity" if r["lam"] == 0 else f"{r['above']:.1%}"]
            for r in rows]
    mde_txt = ("not reached on the lambda grid (no lambda up to " f"{LAMBDAS[-1]} passes in {POWER:.0%} of seeds)" if mde is None
               else f"{'<= ' if at_floor else ''}**{mde:.3f}**")
    text = "\n".join([
        f"# E4 power note: F3 monthly design vs B-C: {LABEL}", "",
        "Task 12.3 (file 11; DECISIONS.md D-058 + amendment 1). Run before the QR model. `python -m scripts.score_e4_power`. "
        f"{n_seeds} generator seeds (1-{n_seeds}, not the project seed; 0 skipped, every seed has the same months), each "
        f"scored on the E4 targets {YEARS[0]}-{YEARS[-1]} (60 months) x k = 3, 4, 5. Planted forecaster: B-C's quantiles "
        "moved a fraction lambda of the way to the realised price. S3 statistic: per-month CRPS summed over the leads, "
        "skill = 1 - ratio vs B-C, 95% circular block bootstrap (block 12 months); pass = lower bound > 0.", "",
        md_table(["lambda", "mean skill", "true skill (pooled)", "mean CI width", "S3 pass rate", "CI misses truth (nominal 5%)",
                  "lower bound above truth (nominal 2.5%)"], body), "",
        f"- **Minimum detectable skill at {POWER:.0%} power: {mde_txt}.** This is a **lower bound**: the planted forecaster "
        "has no forecast noise and gains on almost every month, so its intervals are tighter than a real model's; a real "
        "model needs at least this much skill to pass S3.",
        "- lambda = 0 is the identity (planted = B-C): skill 0 and a [0, 0] interval by construction, so it tests nothing.",
        f"- **Calibration:** worst miss rate {worst_miss:.1%} (nominal 5%), worst lower-bound-above-truth rate "
        f"{worst_above:.1%} (nominal 2.5%): "
        + ("**the 5-block bootstrap undercovers; an S3 pass must carry that caveat.**" if under else
           "within about twice nominal, so the 95% intervals are usable as stated."),
        "- 60 months are only 5 bootstrap blocks of 12: a true skill below the detectable level will usually be reported as "
        "\"not predictable beyond seasonal averages\" (ps_v1 S3 valid null) even if it exists.", ""])
    return text, mde, under


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--seeds", type=int, default=200)
    a = ap.parse_args(argv)
    spec = load_spec()
    text, mde, under = report(simulate(spec, range(1, a.seeds + 1), f3eval.leads()), a.seeds)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "E4_power.md").write_bytes(text.encode("utf-8"))
    print(f"E4 power: minimum detectable skill {None if mde is None else round(mde, 3)} (lower bound); undercovers={under}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
