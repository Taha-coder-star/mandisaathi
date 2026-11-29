"""Task 11.1 (E3): F1 v0 model contract, conformal coverage, determinism, and the pass-rule logic (D-053)."""
import numpy as np

from mandi.models import f1_lgbm
from mandi.models.f1_lgbm import COLS, DATE_COL
from scripts import score_e3


def fake_panel(n_days=500, seed=0, sigma=0.03):
    """Random-walk-like rows in the panel() layout + date column; y = last * exp(noise), no signal anywhere."""
    rng = np.random.default_rng(seed)
    rows = []
    for day in range(n_days):
        for crop in (0, 1):
            for h in (1, 2, 3):
                x = np.zeros(DATE_COL + 1)
                x[:DATE_COL] = rng.normal(size=DATE_COL)
                x[COLS["last"]], x[COLS["crop"]], x[COLS["mandi"]], x[COLS["h"]] = 100.0, crop, 0, h
                x[DATE_COL] = 19000 + day
                rows.append(x)
    X = np.array(rows)
    return X, X[:, COLS["last"]] * np.exp(rng.normal(0, sigma * np.sqrt(X[:, COLS["h"]]), len(X)))


def test_conformal_range_reaches_nominal_coverage_out_of_sample():
    X, y = fake_panel()
    cut = X[:, DATE_COL] < 19000 + 400
    m = f1_lgbm.LGBMQuantile(0.8).fit(X[cut], y[cut])
    q = np.sort(m.predict(X[~cut]), axis=1)
    cov = np.mean((y[~cut] >= q[:, 0]) & (y[~cut] <= q[:, 2]))
    assert 0.72 <= cov <= 0.88
    assert (q > 0).all() and q.shape == (int((~cut).sum()), 3)


def test_fit_is_deterministic_and_the_level_is_not_a_feature():
    X, y = fake_panel(n_days=250)
    a, b = (f1_lgbm.LGBMQuantile().fit(X, y).predict(X) for _ in range(2))
    assert np.array_equal(a, b)
    assert COLS["last"] not in f1_lgbm.FEATURES and DATE_COL not in f1_lgbm.FEATURES


def row(v, model, crop, h, mase_hi, cov=0.8, mase=0.9, n=100):
    return {"variant": v, "model": model, "crop": crop, "h": h, "mase": mase, "mase_lo": 0.8, "mase_hi": mase_hi,
            "coverage": cov, "n": n}


def table(syn_hi=0.95, null_hi=1.05, leak_hi=0.1, cov=0.8):
    t = [row("SYN", score_e3.MODEL, "ALL", h, syn_hi, cov) for h in range(1, 8)]
    t += [row("SYN-NULL", score_e3.MODEL, c, h, null_hi) for c in ("ONION", "ALL") for h in range(1, 8)]
    t += [row("SYN-NULL", score_e3.LEAK, "ALL", h, leak_hi) for h in range(1, 8)]
    return t


def test_pass_rules_each_fail_on_their_own_condition():
    assert all(ok for _, ok, _ in score_e3.verdicts(table()))
    assert [ok for _, ok, _ in score_e3.verdicts(table(syn_hi=1.01))] == [False, True, True, True]
    assert [ok for _, ok, _ in score_e3.verdicts(table(null_hi=0.99))] == [True, False, True, True]
    assert [ok for _, ok, _ in score_e3.verdicts(table(cov=0.7))] == [True, True, False, True]
    assert [ok for _, ok, _ in score_e3.verdicts(table(leak_hi=1.02))] == [True, True, True, False]
