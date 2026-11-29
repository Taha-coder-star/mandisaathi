"""E5: F2 where-to-sell backtest, PROP vs NEAREST vs YESTERDAY-BEST + sensitivity (task 12.2; file 04 §3.3; D-057).

  python -m scripts.score_e5 [--out results]          (also part of `make results`)

Rules were written in DECISIONS.md D-057 before the first run. SYN development folds only; out-of-fold F1 forecasts
from the E3 model refit per fold; Q = 50 mann; 4 cached origins x 3 crops x every trading day of the 6 test folds.
Writes results/E5.csv and E5.md. Exit code 0 whatever the result (a null is a finding, not an error).
"""
import argparse
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import yaml

from mandi.decide import e5, f2
from mandi.features import fs_s
from mandi.models import devdata, f1_lgbm, f1eval, harness
from mandi.price import is_trading_day
from scripts.make_synthetic import generate, load_spec
from scripts.score_e2 import LABEL, fmt, md_table

COMPARISONS = (("PROP", "NEAREST"), ("YESTERDAY_BEST", "NEAREST"), ("PROP", "YESTERDAY_BEST"))
FIELDS = ["scenario", "crop", "comparison", "n_units", "mean_gain", "ci_lo", "ci_hi", "share_prop_not_nearest",
          "gain_when_prop_differs", "n_no_candidate", "n_no_realised"]
H = (1, 2)  # 1 + delay; delay is 0 or 1 day


def scenarios(params: dict) -> list[tuple[str, dict]]:
    """Base + one factor at a time (ps_v1 f2.sensitivity)."""
    s, base = params["sensitivity"], {"commission": params["commission"], "transport_scale": 1.0, "spoilage_scale": 1.0}
    out = [("base", base)]
    for v in s["transport_scale"]:
        if v != 1.0:
            out.append((f"transport x{v:g}", base | {"transport_scale": v}))
    for v in s["commission"]:
        if v != params["commission"]:
            out.append((f"commission {v:.0%}", base | {"commission": v}))
    for v in s["spoilage_scale"]:
        if v != 1.0:
            out.append((f"spoilage x{v:g}", base | {"spoilage_scale": v}))
    return out


def forecasts(rows, end, events, cfg):
    """Out-of-fold F1 quantiles for every series with a known LAST on every test issue day, h = 1, 2.
    Returns (fc dict (crop, mandi, day, h) -> (p10, p50, p90), last dict (crop, mandi, day) -> price, test days)."""
    X, y, dates = f1eval.panel(rows, events, cfg["horizons"])
    Xa = f1_lgbm.with_dates(X, dates)
    f = cfg["folds"]
    folds = harness.rolling_origin_folds(dates, f["first_test"], end, n_folds=f["n_folds"], test_len=f["test_months"],
                                         step=f["step_months"], embargo=max(cfg["horizons"]))
    keys, days, F = fs_s.feature_table(rows, events, last_day=end)
    li = fs_s.FEATURES.index("last")
    cover = yaml.safe_load(f1eval.PARAMS.read_text(encoding="utf-8"))["f1_model"]["conformal"]["target_coverage"]
    fc, last, test_days = {}, {}, []
    for train, test in folds:
        lo, hi = dates[test].min(), dates[test].max()
        model = f1_lgbm.LGBMQuantile(cover).fit(Xa[train], y[train])
        ti = np.flatnonzero((days >= lo) & (days <= hi))
        meta, Xp = [], []
        for s, (crop, mandi) in enumerate(keys):
            for i in ti:
                v = F[s, i]
                if np.isnan(v[li]):
                    continue
                d = days[i].astype(object)
                last[(crop, mandi, d)] = float(v[li])
                for h in H:
                    meta.append((crop, mandi, d, h))
                    Xp.append([*v, np.nan, np.nan, h])
        q = np.sort(model.predict(f1_lgbm.with_dates(np.array(Xp), [m[2] for m in meta])), axis=1)
        fc.update({m: tuple(map(float, r)) for m, r in zip(meta, q, strict=True)})
        test_days += [d for d in days[ti].astype(object) if is_trading_day(d)]
    return fc, last, sorted(set(test_days))


def score(recs: list[dict], bcfg: dict) -> list[dict]:
    """recs: e5.units records with 'crop' added. One row per crop (and ALL) x comparison."""
    out = []
    for crop in [*devdata.DAILY_CROPS, f1eval.ALL]:
        rs = [r for r in recs if crop == f1eval.ALL or r["crop"] == crop]
        ok = [r for r in rs if "gain" in r]
        diff = [r for r in ok if r["choice"]["PROP"] != r["choice"]["NEAREST"]]
        common = {"n_no_candidate": sum(r.get("skip") == "no_candidate" for r in rs),
                  "n_no_realised": sum(r.get("skip") == "no_realised" for r in rs),
                  "share_prop_not_nearest": len(diff) / len(ok) if ok else float("nan"),
                  "gain_when_prop_differs": float(np.mean([r["gain"]["PROP"] - r["gain"]["NEAREST"] for r in diff]))
                  if diff else float("nan")}
        for a, b in COMPARISONS:
            num, den = defaultdict(float), defaultdict(int)
            for r in ok:
                num[r["day"]] += r["gain"][a] - r["gain"][b]
                den[r["day"]] += 1
            ds = sorted(den)
            n, tot = sum(den.values()), sum(num.values())
            lo, hi = (harness.ratio_ci([num[d] for d in ds], [den[d] for d in ds], bcfg["block_days"], bcfg["n_boot"],
                                       bcfg["seed"]) if ds else (float("nan"), float("nan")))
            out.append({"crop": crop, "comparison": f"{a}-{b}", "n_units": n, "mean_gain": tot / n if n else float("nan"),
                        "ci_lo": lo, "ci_hi": hi, **common})
    return out


def run(spec=None) -> list[dict]:
    spec = spec or load_spec()
    cfg = f1eval.load_config()
    params = yaml.safe_load(f1eval.PARAMS.read_text(encoding="utf-8"))["f2"]
    end, events = devdata.dev_end(spec), fs_s.spec_events(spec)
    rows = devdata.price_rows(generate(spec, "SYN"), end)
    fc, last, days = forecasts(rows, end, events, cfg)
    cov, realised, kms = e5.Coverage(rows), e5.realised_mid(rows), e5.road_km()
    elig = {d: cov.eligible(d) for d in days}
    table = []
    for name, kw in scenarios(params):
        recs = []
        for origin, km in kms.items():
            for crop in devdata.DAILY_CROPS:
                for r in e5.units(crop, origin, days, km, lambda m, t, h, c=crop: fc.get((c, m, t, h)),
                                  lambda m, t, c=crop: last.get((c, m, t)), elig.__getitem__, realised, **kw):
                    recs.append(r | {"crop": crop, "origin": origin})
        table += [{"scenario": name, **r} for r in score(recs, cfg["bootstrap"])]
    return table


def to_csv(table) -> str:
    return "\n".join([",".join(FIELDS)] + [",".join(fmt(r[f]) for f in FIELDS) for r in table]) + "\n"


def readme(table) -> str:
    def cell(r):
        return f"{r['mean_gain']:+.1f} [{r['ci_lo']:+.1f}, {r['ci_hi']:+.1f}]"
    base = [r for r in table if r["scenario"] == "base"]
    head = next(r for r in base if r["crop"] == f1eval.ALL and r["comparison"] == "PROP-NEAREST")
    passed = head["mean_gain"] > 0 and head["ci_lo"] > 0
    out = [f"# E5: F2 where-to-sell backtest: {LABEL}", "",
           f"Task 12.2 (file 04 §3.3, file 11; rules pre-registered in DECISIONS.md D-057). **{LABEL}**: development folds "
           "only, no claim about real markets (S2 is FYP-II). `python -m scripts.score_e5` (in `make results`). "
           f"Q = 50 mann; origins {', '.join(e5.SEED_ORIGINS)}; every trading day of the 6 E3 test folds; out-of-fold F1 "
           "forecasts; realised net at the arrival-day price, **PKR per 100 kg** (x 0.4 = per mann).", "",
           "## Rule (S2 shape, SYN pipeline check)", "",
           f"PROP − NEAREST mean > 0 with the 95% CI lower bound > 0 (base, ALL crops): **{'PASS' if passed else 'FAIL'}** "
           f"({cell(head)}, n = {head['n_units']})." + ("" if passed else
           " Reported in the ps_v1 S2 valid-null words: \"after costs, the nearest mandi was as good as our advice\"."), "",
           "## Base scenario: mean realised gain, PKR/100 kg [95% block-bootstrap CI]", "",
           md_table(["crop", "PROP − NEAREST", "YESTERDAY-BEST − NEAREST", "PROP − YESTERDAY-BEST", "units",
                     "PROP ≠ NEAREST", "gain when PROP ≠ NEAREST"],
                    [[c] + [cell(next(r for r in base if r["crop"] == c and r["comparison"] == k))
                            for k in ("PROP-NEAREST", "YESTERDAY_BEST-NEAREST", "PROP-YESTERDAY_BEST")]
                     + [(rr := next(r for r in base if r["crop"] == c))["n_units"], f"{rr['share_prop_not_nearest']:.1%}",
                        f"{rr['gain_when_prop_differs']:+.1f}"] for c in [*devdata.DAILY_CROPS, f1eval.ALL]]), "",
           "## Sensitivity (one factor at a time; ALL crops)", "",
           md_table(["scenario", "PROP − NEAREST", "YESTERDAY-BEST − NEAREST", "PROP ≠ NEAREST"],
                    [[s] + [cell(next(r for r in table if r["scenario"] == s and r["crop"] == f1eval.ALL and r["comparison"] == k))
                            for k in ("PROP-NEAREST", "YESTERDAY_BEST-NEAREST")]
                     + [f"{next(r for r in table if r['scenario'] == s and r['crop'] == f1eval.ALL)['share_prop_not_nearest']:.1%}"]
                     for s in dict.fromkeys(r["scenario"] for r in table)]), "",
           f"Units skipped (base, ALL): {head['n_no_candidate']} with no candidate, {head['n_no_realised']} with a chosen "
           "mandi that had no OK quote on its arrival day (dropped for all three strategies, paired). "
           f"Costs: ps_v1 `f2` (commission {f2.COMMISSION:.0%}, fees Rs {f2.FEES_PKR_PER_100KG}/100 kg, vehicles by load; "
           "all ASSUMPTION / NEEDS_REVIEW until R7).", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("results"))
    a = ap.parse_args(argv)
    table = run()
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "E5.csv").write_bytes(to_csv(table).encode("utf-8"))
    (a.out / "E5.md").write_bytes(readme(table).encode("utf-8"))
    head = next(r for r in table if r["scenario"] == "base" and r["crop"] == f1eval.ALL and r["comparison"] == "PROP-NEAREST")
    print(f"E5 base ALL PROP-NEAREST {head['mean_gain']:+.2f} [{head['ci_lo']:+.2f}, {head['ci_hi']:+.2f}] PKR/100kg, "
          f"n = {head['n_units']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
