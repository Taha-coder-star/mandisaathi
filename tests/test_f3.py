"""Task 10.4: F3 wheat panel, baselines B-C / B-LY, and the T7 timing tests (file 04 §1.3: "F3 features as known at the
end of month M-k-1", tests L4/L5 on the monthly panel). DECISIONS.md D-050.

T7 is proven the way D-029 proved L3/L5 for F1: truncating the data at the issue month changes nothing, poisoning every
value from the issue month on changes nothing, and a deliberately leaky `known` (one that also returns the issue month)
IS caught by the same poisoning check (leak control)."""
import math
from datetime import date

import pytest

from mandi.models import devdata, f3baselines, f3data, f3eval
from mandi.models.f3baselines import BASELINES
from scripts import score_f3_baselines as sf3
from scripts.make_synthetic import load_spec, wheat_monthly

SPEC = load_spec()
P = f3data.panel(wheat_monthly(SPEC), devdata.dev_end(SPEC))
LEADS = f3eval.leads()
SAMPLE = [f3data.month_index(date(y, mo, 1)) for y, mo in ((2021, 1), (2022, 5), (2023, 9), (2025, 12))]


# --- panel ---------------------------------------------------------------------------------------------------------

def test_panel_is_the_120_development_months_and_stops_before_the_holdout_year():
    assert list(P) == list(range(f3data.month_index(date(2016, 1, 1)), f3data.month_index(date(2025, 12, 1)) + 1))
    holdout_start = SPEC["period"]["holdout"]["start"]  # 2025-12-19: the holdout keeps months that START inside it
    assert f3data.from_index(max(P)) < holdout_start < f3data.from_index(max(P) + 1)


def test_panel_check_passes_with_the_harvest_trough():
    chk = f3data.check(P)
    assert sf3.ok(chk) and chk["trough_month"] in sf3.HARVEST, chk


def test_known_is_strictly_before_the_issue_month():
    issue = SAMPLE[1]
    assert max(f3data.known(P, issue)) == issue - 1 and issue not in f3data.known(P, issue)


# --- T7: as known at the end of month M-k-1 ---------------------------------------------------------------------------

def _poisoned(p, issue):
    return {m: (v * 5 if m >= issue else v) for m, v in p.items()}


@pytest.mark.parametrize("name", list(BASELINES))
@pytest.mark.parametrize("k", LEADS)
def test_t7_truncation_and_poisoning_change_nothing(name, k):
    fn = BASELINES[name]
    for m in SAMPLE:
        issue = m - k
        full = fn(f3data.known(P, issue), m)
        truncated = fn({x: v for x, v in P.items() if x < issue}, m)
        poisoned = fn(f3data.known(_poisoned(P, issue), issue), m)
        assert full is not None and full == truncated == poisoned, (name, k, f3data.from_index(m))


def test_t7_leak_control_a_leaky_known_is_caught(monkeypatch):
    """Same poisoning check with a `known` that also returns the issue month: the forecasts must change."""
    monkeypatch.setattr(f3data, "known", lambda p, issue: {m: v for m, v in p.items() if m <= issue})
    changed = 0
    for fn in BASELINES.values():
        for m in SAMPLE:
            issue = m - LEADS[0]
            changed += fn(f3data.known(P, issue), m) != fn(f3data.known(_poisoned(P, issue), issue), m)
    assert changed > 0  # the check has power: a one-month leak shows up


def _pipeline_quantiles(p, fn, k, m):
    """The quantiles the real scorer (f3eval.forecasts) produces for target m at lead k."""
    return {t: q for t, _, q in f3eval.forecasts(p, fn, k, years=(f3data.from_index(m).year,))}[m]


@pytest.mark.parametrize("name", list(BASELINES))
@pytest.mark.parametrize("k", LEADS)
def test_t7_pipeline_poisoning_from_the_issue_month_changes_no_forecast(name, k):
    """G2 evidence for T7: the production scoring path, run on a panel whose every month >= M-k (the target too) is
    poisoned x5, gives the same P10/P50/P90 for M as on the clean panel."""
    fn = BASELINES[name]
    for m in SAMPLE:
        assert _pipeline_quantiles(_poisoned(P, m - k), fn, k, m) == _pipeline_quantiles(P, fn, k, m), (name, k, m)


def test_t7_pipeline_leak_control_a_leaky_known_is_caught(monkeypatch):
    """Same pipeline check with a `known` that also returns the issue month M-k: some forecast must change."""
    monkeypatch.setattr(f3data, "known", lambda p, issue: {m: v for m, v in p.items() if m <= issue})
    k = LEADS[0]
    changed = sum(_pipeline_quantiles(_poisoned(P, m - k), fn, k, m) != _pipeline_quantiles(P, fn, k, m)
                  for fn in BASELINES.values() for m in SAMPLE)
    assert changed > 0


def test_t7_scoring_pipeline_uses_known():
    """f3eval.forecasts must route through f3data.known (so the T7 rule cannot be bypassed by the scorer)."""
    k, m = LEADS[0], SAMPLE[0]
    rows = dict((t, q) for t, _, q in f3eval.forecasts(P, f3baselines.b_c, k, years=(f3data.from_index(m).year,)))
    assert rows[m] == f3baselines.b_c({x: v for x, v in P.items() if x < m - k}, m)


# --- baselines ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", list(BASELINES))
def test_quantiles_are_ordered_and_positive(name):
    for k in LEADS:
        for _, _, (lo, mid, hi) in f3eval.forecasts(P, BASELINES[name], k):
            assert 0 < lo <= mid <= hi


def test_b_ly_p50_is_exactly_last_years_price():
    m = SAMPLE[2]
    assert f3baselines.b_ly(f3data.known(P, m - 3), m)[1] == P[m - 12]


def test_b_c_recovers_a_clean_trend_and_season():
    """A noise-free series (8%/yr growth x a fixed seasonal shape) must be forecast almost exactly: the level is
    carried forward by the growth and the season is not double-counted as trend."""
    shape = [0.02, 0.01, 0.0, -0.03, -0.06, -0.02, 0.0, 0.01, 0.02, 0.02, 0.02, 0.01]
    mean = sum(shape) / 12
    base = f3data.month_index(date(2016, 1, 1))
    clean = {base + i: 3000 * math.exp(math.log(1.08) * i / 12 + shape[i % 12] - mean) for i in range(120)}
    for m in (base + 80, base + 95, base + 119):
        for k in LEADS:
            p50 = f3baselines.b_c(f3data.known(clean, m - k), m)[1]
            assert abs(p50 / clean[m] - 1) < 0.005, (f3data.from_index(m), k, p50, clean[m])


def test_scored_years_come_from_the_availability_rule_and_end_in_2025():
    years = f3eval.scored_years(P, BASELINES.values(), LEADS)
    assert years[-1] == 2025 and years == tuple(range(years[0], 2026))
    first = years[0]
    assert any(BASELINES["B-C"](f3data.known(P, f3data.month_index(date(first - 1, mo, 1)) - LEADS[-1]),
                                f3data.month_index(date(first - 1, mo, 1))) is None for mo in range(1, 13))


# --- results ---------------------------------------------------------------------------------------------------------

def test_results_are_byte_identical_on_rerun(tmp_path):
    for d in ("a", "b"):
        sf3.write(*sf3.run(), tmp_path / d)
    for f in ("E4_baselines.csv", "E4_baselines.md"):
        a, b = (tmp_path / "a" / f).read_bytes(), (tmp_path / "b" / f).read_bytes()
        assert a == b and b"\r" not in a
