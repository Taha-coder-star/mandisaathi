"""F3 evaluation, shared by 10.4 (baselines) and 12.3 (E4 quantile regression vs B-C). File 04 §2.3; D-050.

Leave-future-out: every target month of the scored years, at each lead k in params ps_v1 f3.issue_lead_months
(3, 4, 5), is issued in month M - k from the history known then (f3data.known), so nothing after the issue is seen.
Scored years (`scored_years`, a rule fixed before any score was looked at): the run of calendar years ending in the last
development year (2025) in which EVERY baseline gives a forecast for EVERY month at EVERY lead, so all leads score the
same targets. The earlier years are warm-up history (B-C needs 24 known months, a seasonal index and 12 earlier errors).
Scores are in PKR per mann (40 kg), the farmers' unit:
  pinball at P10 / P50 / P90 (harness.pinball); CRPS approximated from the three quantiles as the mean of 2 x pinball;
  80% coverage (P10 <= y <= P90); MAE of P50.
Skill vs B-C = 1 - sum(CRPS model) / sum(CRPS B-C), with harness.ratio_ci (circular block bootstrap, block = 12 months,
95%, seed 0). Tercile and Brier scores are left to 12.3: for B-C they are the reference by construction.
"""
from pathlib import Path

import numpy as np
import yaml

from mandi.models import f3data, harness

PARAMS = Path(__file__).resolve().parents[2] / "params" / "ps_v1.yaml"
MANN = 0.4  # PKR/100 kg -> PKR per mann (40 kg)
BLOCK = 12


def leads(path: Path = PARAMS) -> list[int]:
    return list(yaml.safe_load(path.read_text(encoding="utf-8"))["f3"]["issue_lead_months"])


def targets(years) -> list[int]:
    return [y * 12 + mo for y in years for mo in range(12)]


def scored_years(p: dict[int, float], fns, ks) -> tuple[int, ...]:
    """Years Y0..last of p in which every fn forecasts every month at every lead k (see the module note)."""
    last = max(p) // 12
    first = last
    for y in range(last, min(p) // 12 - 1, -1):
        if all(fn(f3data.known(p, m - k), m) is not None for fn in fns for k in ks for m in targets((y,))):
            first = y
        else:
            break
    return tuple(range(first, last + 1))


def forecasts(p: dict[int, float], fn, k: int, years=None) -> list[tuple[int, float, tuple[float, float, float]]]:
    """(target, actual, (P10, P50, P90)) for every scored target at lead k; fn sees only the history known at M - k.
    years=None: the scored years of the two baselines (scored_years)."""
    if years is None:
        from mandi.models.f3baselines import BASELINES
        years = scored_years(p, BASELINES.values(), leads())
    out = []
    for m in targets(years):
        q = fn(f3data.known(p, m - k), m)
        if q is None:
            raise ValueError(f"{fn.__name__}: no forecast for {f3data.from_index(m)} at k={k} (history too short)")
        out.append((m, p[m], q))
    return out


def crps_rows(rows) -> np.ndarray:
    """Per-target CRPS (quantile-score approximation), PKR per mann."""
    y = np.array([a for _, a, _ in rows]) * MANN
    q = np.array([qs for _, _, qs in rows]) * MANN
    return np.mean([2 * np.maximum(t * (y - q[:, i]), (t - 1) * (y - q[:, i])) for i, t in enumerate((0.1, 0.5, 0.9))], axis=0)


def score(rows) -> dict:
    y = np.array([a for _, a, _ in rows]) * MANN
    q = np.array([qs for _, _, qs in rows]) * MANN
    return {"n": len(rows),
            "pinball_10": harness.pinball(y, q[:, 0], 0.1), "pinball_50": harness.pinball(y, q[:, 1], 0.5),
            "pinball_90": harness.pinball(y, q[:, 2], 0.9), "crps": float(np.mean(crps_rows(rows))),
            "coverage_80": float(np.mean((y >= q[:, 0]) & (y <= q[:, 2]))), "mae": float(np.mean(np.abs(y - q[:, 1])))}


def skill(rows, ref_rows) -> tuple[float, float, float]:
    """(skill, lower, upper) of rows vs ref_rows (same targets, same order): 1 - CRPS ratio, 95% block bootstrap."""
    assert [m for m, _, _ in rows] == [m for m, _, _ in ref_rows]
    num, den = crps_rows(rows), crps_rows(ref_rows)
    lo, hi = harness.ratio_ci(num, den, block=BLOCK)
    return 1 - float(num.sum() / den.sum()), 1 - hi, 1 - lo
