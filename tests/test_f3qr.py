"""Task 12.3: F3 quantile regression v0 (DECISIONS.md D-058). Required tests (1) T7 with the QR path (not the fallback)
asserted, (2) intercept-only QR = B-C and (3) a byte-identical rerun of both scripts (on non-project seed 7) live here."""
import math

import numpy as np
import pytest

from mandi.models import f3baselines, f3data, f3eval, f3qr
from tests.test_f3 import LEADS, SAMPLE, P, _pipeline_quantiles, _poisoned


def test_qr_fit_intercept_only_is_a_sample_quantile():
    z = np.arange(1.0, 101.0)
    for tau in f3qr.TAUS:
        (b,) = f3qr.qr_fit(np.ones((100, 1)), z, tau)
        assert np.quantile(z, tau, method="inverted_cdf") <= b <= np.quantile(z, tau, method="higher") + 1e-9


def test_qr_fit_recovers_a_planted_line():
    rng = np.random.default_rng(0)
    x = rng.normal(size=400)
    z = 0.3 + 2.0 * x + rng.normal(scale=0.1, size=400)
    b = f3qr.qr_fit(np.column_stack([np.ones(400), x]), z, 0.5)
    assert b == pytest.approx([0.3, 2.0], abs=0.03)


@pytest.mark.parametrize("k", LEADS)
def test_t7_pipeline_poisoning_changes_no_qr_forecast_and_the_qr_path_ran(k):
    """D-058 required test (1): G2-style T7 evidence on the QR forecaster. Every month >= M-k (target too) poisoned x5
    -> same quantiles through the real scorer, and the forecast came from the QR fit (own or pooled), not B-C."""
    for m in SAMPLE:
        info = f3qr.forecast_info(f3data.known(P, m - k), m)
        assert info["path"] in (f3qr.OWN, f3qr.POOLED), (k, f3data.from_index(m), info["path"])
        assert _pipeline_quantiles(_poisoned(P, m - k), f3qr.qr, k, m) == _pipeline_quantiles(P, f3qr.qr, k, m)


def test_t7_leak_control_a_leaky_known_changes_qr_forecasts(monkeypatch):
    monkeypatch.setattr(f3data, "known", lambda p, issue: {m: v for m, v in p.items() if m <= issue})
    k = LEADS[0]
    changed = sum(_pipeline_quantiles(_poisoned(P, m - k), f3qr.qr, k, m) != _pipeline_quantiles(P, f3qr.qr, k, m)
                  for m in SAMPLE)
    assert changed > 0


@pytest.mark.parametrize("k", LEADS)
def test_intercept_only_qr_reproduces_b_c(k):
    """D-058 required test (2): with no inputs, the QR's training targets ARE B-C's own out-of-sample error set (same
    values, exactly), and each intercept-only quantile lies between the two order statistics that bracket B-C's
    interpolated percentile (np.quantile interpolates; the LP picks one of them). Proves the target and as-of wiring."""
    for m in SAMPLE:
        h = f3data.known(P, m - k)
        H = f3qr._History(h)
        z = np.array(sorted(zi for _, zi in H.rows(k, need_inputs=False)))
        errors = sorted(math.log(h[t]) - e for t in h if (e := f3baselines._centre(f3data.known(h, t - k), t)) is not None)
        assert z.tolist() == errors, (k, f3data.from_index(m))
        c = H.centre(m, m - k)
        bc = [math.log(v) - c for v in f3baselines.b_c(h, m)]
        for tau, b in zip(f3qr.TAUS, bc, strict=True):
            (q,) = f3qr.qr_fit(np.ones((len(z), 1)), z, tau)
            lo, hi = np.quantile(z, tau, method="lower"), np.quantile(z, tau, method="higher")
            assert lo - 1e-9 <= q <= hi + 1e-9 and lo - 1e-9 <= b <= hi + 1e-9, (k, f3data.from_index(m), tau)


def test_forecasts_are_ordered_and_positive_on_the_sample():
    for k in LEADS:
        for m in SAMPLE:
            lo, mid, hi = f3qr.qr(f3data.known(P, m - k), m)
            assert 0 < lo <= mid <= hi


def test_tercile_probabilities_are_a_distribution():
    zq = (-0.1, 0.0, 0.1)
    train = list(np.linspace(-0.3, 0.3, 61))
    pr = f3qr.tercile_probs(zq, train)
    assert sum(pr) == pytest.approx(1) and all(0 <= v <= 1 for v in pr)
    assert pr[1] > pr[0] and pr[1] > pr[2]  # a tight forecast at the middle favours "near"
    high = f3qr.tercile_probs((0.25, 0.35, 0.45), train)
    assert high[2] > 0.8


def test_scorer_routes_through_f3eval_forecasts():
    k, m = LEADS[0], SAMPLE[0]
    rows = dict((t, q) for t, _, q in f3eval.forecasts(P, f3qr.qr, k, years=(f3data.from_index(m).year,)))
    assert rows[m] == f3qr.qr({x: v for x, v in P.items() if x < m - k}, m)


# --- review follow-ups (D-058 amendment 1) ---------------------------------------------------------------------------

def test_production_training_targets_are_b_c_errors_and_the_lp_quantile_is_one_order_statistic_away():
    """For own-lead forecasts, the z the model is trained on is a subset of B-C's own error set (rows without inputs
    dropped), and intercept-only LP quantile vs B-C's interpolated one differ by at most the neighbouring gap."""
    checked = 0
    for k in LEADS:
        for m in SAMPLE:
            h = f3data.known(P, m - k)
            info = f3qr.forecast_info(h, m)
            errors = sorted(math.log(h[t]) - e for t in h if (e := f3baselines._centre(f3data.known(h, t - k), t)) is not None)
            z = np.array(errors)
            c = f3qr._History(h).centre(m, m - k)
            for tau, b in zip(f3qr.TAUS, [math.log(v) - c for v in f3baselines.b_c(h, m)], strict=True):
                (q,) = f3qr.qr_fit(np.ones((len(z), 1)), z, tau)
                gap = np.quantile(z, tau, method="higher") - np.quantile(z, tau, method="lower")
                assert abs(q - b) <= gap + 1e-9
            if info["path"] == f3qr.OWN:
                assert set(info["z_train"]) <= set(errors)
                checked += 1
    assert checked >= 4  # 2023-09 and 2025-12 are own-lead fits at every k


def test_fallback_returns_b_c_exactly(monkeypatch):
    monkeypatch.setattr(f3qr, "MIN_ROWS", 10**6)
    m, k = SAMPLE[2], LEADS[0]
    h = f3data.known(P, m - k)
    info = f3qr.forecast_info(h, m)
    assert info["path"] == f3qr.FALLBACK and info["q"] == f3baselines.b_c(h, m)


def test_pooled_fit_has_one_numeric_lead_column(monkeypatch):
    seen = []
    real = f3qr.qr_fit
    monkeypatch.setattr(f3qr, "qr_fit", lambda X, z, tau: (seen.append(np.asarray(X)), real(X, z, tau))[1])
    m, k = SAMPLE[0], LEADS[0]  # 2021-01: 17 own-lead rows -> pooled
    assert f3qr.forecast_info(f3data.known(P, m - k), m)["path"] == f3qr.POOLED
    X = seen[0]
    assert X.shape[1] == 4 and set(X[:, -1]) == set(map(float, LEADS)) and len(X) >= f3qr.MIN_ROWS


def test_s3_of_identical_forecasts_is_zero_and_misaligned_targets_are_refused():
    from scripts.score_e4_power import s3
    rows = {k: f3eval.forecasts(P, f3baselines.b_c, k, years=(2024, 2025)) for k in LEADS}
    assert s3(rows, rows) == (0.0, 0.0, 0.0)
    bad = dict(rows) | {LEADS[0]: rows[LEADS[0]][1:] + rows[LEADS[0]][:1]}
    with pytest.raises(ValueError):
        s3(bad, rows)


def test_tercile_probabilities_with_tied_quantiles_still_sum_to_one():
    train = list(np.linspace(-0.3, 0.3, 61))
    for zq in ((0.0, 0.0, 0.0), (-0.5, -0.5, 0.5), (1.0, 1.0, 1.0)):
        pr = f3qr.tercile_probs(zq, train)
        assert sum(pr) == pytest.approx(1) and all(0 <= v <= 1 for v in pr), zq
    assert f3qr.tercile_probs((1.0, 1.0, 1.0), train)[2] == pytest.approx(1)  # all mass far above the top tercile
    assert f3qr.tercile_probs((-1.0, -1.0, -1.0), train)[0] == pytest.approx(1)


def test_results_are_byte_identical_on_rerun_with_a_non_project_seed(tmp_path):
    """D-058 required test (3), on generator seed 7 (never the project seed, so no project outcome is scored here)."""
    import copy

    from scripts import score_e4, score_e4_power
    from scripts.make_synthetic import load_spec
    spec = copy.deepcopy(load_spec())
    spec["meta"]["seed"] = 7
    (t1, e1), (t2, e2) = score_e4.run(spec), score_e4.run(spec)
    assert score_e4.to_csv(t1) == score_e4.to_csv(t2) and score_e4.readme(t1, e1["pooled"]) == score_e4.readme(t2, e2["pooled"])
    for d in ("a", "b"):
        score_e4_power.main(["--seeds", "2", "--out", str(tmp_path / d)])
    assert (tmp_path / "a" / "E4_power.md").read_bytes() == (tmp_path / "b" / "E4_power.md").read_bytes()
