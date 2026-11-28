"""10.4: F3 baselines B-C and B-LY on the wheat monthly panel (file 04 §2, file 11; DECISIONS.md D-050).

  python -m scripts.score_f3_baselines [--out results]       (also a `make results` recipe)

Generates the wheat monthly series in memory from spec.yaml + seed, keeps the development months (f3data.panel; the
sealed holdout year is never generated into the panel), checks the panel, scores each baseline at each lead with
f3eval, and writes results/E4_baselines.csv + results/E4_baselines.md. Byte-identical on rerun (fixed order, %.6g, LF).
Exit code 1 if the panel check fails (gaps, a non-positive price, or the trough outside the Apr-May harvest).
"""
import argparse
import sys
from pathlib import Path

from mandi.models import devdata, f3data, f3eval
from mandi.models.f3baselines import BASELINES
from scripts.make_synthetic import load_spec, wheat_monthly

LABEL = "Demo data (synthetic)"
FIELDS = ["baseline", "k", "n", "pinball_10", "pinball_50", "pinball_90", "crps", "coverage_80", "mae",
          "skill_vs_bc", "skill_lo", "skill_hi"]
HARVEST = (4, 5)


def fmt(v) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, int):
        return str(v)
    return "" if v is None else f"{v:.6g}"


def run():
    spec = load_spec()
    p = f3data.panel(wheat_monthly(spec), devdata.dev_end(spec))
    chk = f3data.check(p)
    years = f3eval.scored_years(p, BASELINES.values(), f3eval.leads())
    chk["years"] = years
    table = []
    for k in f3eval.leads():
        rows = {name: f3eval.forecasts(p, fn, k, years) for name, fn in BASELINES.items()}
        for name, r in rows.items():
            s = f3eval.score(r)
            sk = (None, None, None) if name == "B-C" else f3eval.skill(r, rows["B-C"])
            table.append({"baseline": name, "k": k, **s, "skill_vs_bc": sk[0], "skill_lo": sk[1], "skill_hi": sk[2]})
    return chk, table


def ok(chk) -> bool:
    return chk["n_months"] == 120 and not chk["gaps"] and chk["all_positive"] and chk["trough_month"] in HARVEST


def write(chk, table, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lines = [",".join(FIELDS)] + [",".join(fmt(r[f]) for f in FIELDS) for r in table]
    (out / "E4_baselines.csv").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    md = [f"# E4 baselines: F3 wheat outlook, B-C and B-LY ({LABEL})", "",
          "Task 10.4 (file 04 §2, file 11; DECISIONS.md D-050). Regenerate: `python -m scripts.score_f3_baselines`.", "",
          "## Panel (wheat, Punjab, development months)", "",
          f"- {chk['n_months']} months, {chk['first']} to {chk['last']}; gaps: {', '.join(chk['gaps']) or 'none'}; "
          f"all prices positive: {'yes' if chk['all_positive'] else 'NO'}.",
          f"- Lowest seasonal month: {chk['trough_month']} (harvest Apr-May expected): "
          f"{'PASS' if chk['trough_month'] in HARVEST else 'FAIL'}.",
          "- Detrended seasonal index (mean log deviation from the centred 12-month moving average): "
          + ", ".join(f"{m}: {chk['seasonal_index'][m]:+.3f}" for m in sorted(chk["seasonal_index"])) + ".", "",
          f"## Scores (targets {chk['years'][0]}-{chk['years'][-1]}, {12 * len(chk['years'])} months per lead; "
          "PKR per mann)", "",
          "| baseline | k | n | pinball P10 | pinball P50 | pinball P90 | CRPS | 80% coverage | MAE | CRPS skill vs B-C (95% CI) |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in table:
        sk = "reference" if r["skill_vs_bc"] is None else f"{r['skill_vs_bc']:.3f} [{r['skill_lo']:.3f}, {r['skill_hi']:.3f}]"
        md.append(f"| {r['baseline']} | {r['k']} | {r['n']} | {r['pinball_10']:.1f} | {r['pinball_50']:.1f} | "
                  f"{r['pinball_90']:.1f} | {r['crps']:.1f} | {r['coverage_80']:.2f} | {r['mae']:.1f} | {sk} |")
    md += ["", "- B-C: trailing 12-month level carried forward by the known annual growth, times the detrended seasonal "
           "index; P10/P50/P90 from its own earlier out-of-sample errors at the same lead.",
           "- B-LY: exactly the price of the same month last year; its band is the spread of known year-on-year changes "
           "around their median. It keeps about one year of trend bias by design, so its P50 errors and low coverage "
           "are expected, not a bug.",
           "- Both use only months known at the issue month (T7). Synthetic data: no claim about real wheat prices."]
    (out / "E4_baselines.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("results"))
    a = ap.parse_args(argv)
    chk, table = run()
    write(chk, table, a.out)
    print(f"panel {chk['n_months']} months, trough month {chk['trough_month']}: {'PASS' if ok(chk) else 'FAIL'}")
    return 0 if ok(chk) else 1


if __name__ == "__main__":
    sys.exit(main())
