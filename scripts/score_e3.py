"""E3: F1 v0 (LightGBM quantile + split-conformal) on the development folds (task 11.1; file 04 §1.2, file 11; D-053).

  python -m scripts.score_e3 [--out results]          (also part of `make results`)

Same data, folds and bootstrap as E2 (mandi.models.f1eval, params/ps_v1.yaml). One pooled model per outer fold (all crops,
mandis, horizons; embargo 7 days = the longest h), scored on the same test rows as E2 per variant x crop (and ALL) x h.
SYN-NULL also gets a LEAK-CHECK model that is fed the realised target as a feature: it must beat naive there, or the null
is not a valid null (power check, D-053). Writes results/E3.csv and E3.md; exit 1 if a pass rule fails (then: leakage
and bug hunt before any number is used, never a tuning target).
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import yaml

from mandi.features import fs_s
from mandi.gazetteer import read
from mandi.models import devdata, f1_lgbm, f1eval, harness
from scripts.make_synthetic import generate, load_spec
from scripts.score_e2 import LABEL, VARIANTS, fmt, md_table

FIELDS = ["variant", "crop", "h", "model", *f1eval.METRICS]
MODEL, LEAK = "E3-LGBM", "LEAK-CHECK"
CRITERIA = f1eval.PARAMS


def cfg_model() -> dict:
    return yaml.safe_load(CRITERIA.read_text(encoding="utf-8"))["f1_model"]


def score_variant(rows, end, events, cfg, target_coverage, with_leak=False) -> list[dict]:
    """E3 rows for one source. Models share one set of folds; the leak model sees log(y / last) as an extra feature."""
    X, y, dates = f1eval.panel(rows, events, cfg["horizons"])
    col = {c: i for i, c in enumerate(fs_s.xy_columns(same_weekday=True))}
    Xa = f1_lgbm.with_dates(X, dates)
    f = cfg["folds"]
    folds = harness.rolling_origin_folds(dates, f["first_test"], end, n_folds=f["n_folds"], test_len=f["test_months"],
                                         step=f["step_months"], embargo=max(cfg["horizons"]))
    models = {MODEL: (Xa, f1_lgbm.LGBMQuantile(target_coverage))}
    if with_leak:
        Xl = np.column_stack([Xa, np.log(y / X[:, col["last"]])])
        models[LEAK] = (Xl, f1_lgbm.LGBMQuantile(target_coverage, f1_lgbm.FEATURES + [f1_lgbm.DATE_COL + 1]))
    test = np.concatenate([t for _, t in folds])
    b, out = cfg["bootstrap"], []
    crops = {c: i for i, c in enumerate(read()["crops"]) if (X[:, col["crop"]] == i).any()}
    for name, (Xm, model) in models.items():
        q = np.concatenate(harness.predict_folds(model, Xm, y, folds))
        Xt, yt, dt = X[test], y[test], dates[test]
        for crop in [*crops, f1eval.ALL]:
            for h in cfg["horizons"]:
                m = Xt[:, col["h"]] == h
                if crop != f1eval.ALL:
                    m &= Xt[:, col["crop"]] == crops[crop]
                yc, qc, last = yt[m], q[m], Xt[m, col["last"]]
                _, day = np.unique(dt[m], return_inverse=True)
                lo, hi = harness.ratio_ci(np.bincount(day, np.abs(yc - qc[:, 1])), np.bincount(day, np.abs(yc - last)),
                                          b["block_days"], b["n_boot"], b["seed"])
                s = harness.score(yc, qc, last) | {"mase_lo": lo, "mase_hi": hi}
                out.append({"crop": crop, "h": h, "model": name, **{k: s[k] for k in f1eval.METRICS}})
    return out


def score(spec, cfg, mcfg, variants=VARIANTS, crops=devdata.DAILY_CROPS) -> list[dict]:
    end, events = devdata.dev_end(spec), fs_s.spec_events(spec)
    table = []
    for v in variants:
        rows = devdata.price_rows(generate(spec, v), end, crops)
        table += [{"variant": v, **r} for r in score_variant(rows, end, events, cfg, mcfg["conformal"]["target_coverage"],
                                                              with_leak=v == "SYN-NULL")]
    return table


def verdicts(table, lo=0.75, hi=0.85) -> list[tuple[str, bool, str]]:
    """The fyp1_pipeline_check rules (ps_v1) plus the power check. L1-L6 are pytest."""
    def cells(v, model=MODEL, **kw):
        return [r for r in table if r["variant"] == v and r["model"] == model and all(r[k] == w for k, w in kw.items())]
    syn_all = {r["h"]: r for r in cells("SYN", crop=f1eval.ALL)}
    head = [syn_all[h] for h in (1, 2, 3) if h in syn_all]
    null = cells("SYN-NULL")
    sn = sum(r["n"] for r in syn_all.values())
    cov = sum(r["coverage"] * r["n"] for r in syn_all.values()) / sn if sn else float("nan")
    leak = [r for r in cells("SYN-NULL", LEAK, crop=f1eval.ALL) if r["h"] in (1, 2, 3)]
    return [
        ("R1 beats naive on SYN: ALL-crops MASE and upper bound < 1 at h = 1-3", bool(head) and all(r["mase_hi"] < 1 for r in head),
         ", ".join(f"h{r['h']} {r['mase']:.3f} [{r['mase_lo']:.3f}, {r['mase_hi']:.3f}]" for r in head)),
        ("R2 does not beat naive on SYN-NULL: no crop x h with upper bound < 1", not [r for r in null if r["mase_hi"] < 1],
         f"{sum(r['mase_hi'] < 1 for r in null)} of {len(null)} cells below 1; min upper bound {min(r['mase_hi'] for r in null):.3f}"),
        (f"R3 80% ranges on SYN: pooled coverage in {lo:.0%}-{hi:.0%}", lo <= cov <= hi,
         f"pooled {cov:.3f}; per h {min(r['coverage'] for r in syn_all.values()):.3f}"
         f"-{max(r['coverage'] for r in syn_all.values()):.3f}"),
        ("R4 power check: a model fed the realised target beats naive on SYN-NULL at h = 1-3",
         bool(leak) and all(r["mase_hi"] < 1 for r in leak), ", ".join(f"h{r['h']} {r['mase']:.3f}" for r in leak)),
    ]


def to_csv(table: list[dict]) -> str:
    return "\n".join([",".join(FIELDS)] + [",".join(fmt(r[f]) for f in FIELDS) for r in table]) + "\n"


def readme(table, cfg, spec, verd) -> str:
    hs = cfg["horizons"]
    out = [f"# E3: F1 v0 (LightGBM quantile + split-conformal) on development folds: {LABEL}", "",
           f"Task 11.1 (file 11). **{LABEL}.** Pre-freeze development-fold numbers; no claim about real-market accuracy. "
           "`make results` (= `python -m scripts.score_e3`). Same folds, test rows and bootstrap as E2 (`results/E2.csv`); "
           "MASE = MAE of q50 / MAE of B-N on the same rows. Model, features and range method: `mandi/models/f1_lgbm.py`, D-053.", "",
           "## Pass rules (ps_v1 `fyp1_pipeline_check` + power check)", "",
           md_table(["rule", "result", "numbers"], [[n, "PASS" if ok else "**FAIL**", d] for n, ok, d in verd]), ""]
    for v in VARIANTS:
        body = []
        for crop in [*devdata.DAILY_CROPS, f1eval.ALL]:
            cells = {r["h"]: r for r in table if r["variant"] == v and r["model"] == MODEL and r["crop"] == crop}
            body.append([crop] + [f"{cells[h]['mase']:.3f} [{cells[h]['mase_lo']:.3f}, {cells[h]['mase_hi']:.3f}]" for h in hs])
        out += [f"## {v}: MASE [95% CI] by crop x h (B-N = 1)", "", md_table(["crop", *[f"h={h}" for h in hs]], body), ""]
        a = {r["h"]: r for r in table if r["variant"] == v and r["model"] == MODEL and r["crop"] == f1eval.ALL}
        out += ["ALL crops: coverage of the 80% range / pinball q10, q50, q90 / direction accuracy (moves > 5%):", "",
                md_table(["h", "coverage", "pinball q10", "q50", "q90", "direction"],
                         [[h, f"{a[h]['coverage']:.3f}", f"{a[h]['pinball_10']:.2f}", f"{a[h]['pinball_50']:.2f}",
                           f"{a[h]['pinball_90']:.2f}", f"{a[h]['direction']:.3f}"] for h in hs]), ""]
    out += [f"Spec seed {spec['meta']['seed']}. SYN-NULL rows also hold the LEAK-CHECK model (power check) in `E3.csv`; "
            "SYN-NULL results support only the statement \"short-term prices behaved like a random walk in the test year\" "
            "(D-014).", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("results"))
    a = ap.parse_args(argv)
    spec, cfg, mcfg = load_spec(), f1eval.load_config(), cfg_model()
    table = score(spec, cfg, mcfg)
    verd = verdicts(table)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "E3.csv").write_bytes(to_csv(table).encode("utf-8"))
    (a.out / "E3.md").write_bytes(readme(table, cfg, spec, verd).encode("utf-8"))
    for n, ok, d in verd:
        print(f"{'PASS' if ok else 'FAIL'}  {n}  [{d}]")
    return 0 if all(ok for _, ok, _ in verd) else 1


if __name__ == "__main__":
    sys.exit(main())
