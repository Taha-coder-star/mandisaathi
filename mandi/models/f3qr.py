"""F3 quantile regression v0 on B-C's errors (task 12.3, E4; file 04 §2.2; DECISIONS.md D-058, rules pre-registered).

A forecaster with the f3baselines signature fn(h, target) -> (P10, P50, P90) | None, where h is the history KNOWN at the
issue month (f3eval.forecasts passes f3data.known(p, target - k)), so everything below sees months < issue only.

  c(t, I)  = f3baselines._centre(known(h, I), t)     B-C's centre for month t as issued in month I (nominal, no CPI)
  z        = log p[t] - c(t, t - k)                   a training row's target, at ITS OWN issue date t - k
  miss(j)  = log p[j] - c(j, j)                       a past month's error, "lead 0": centre from the months before j
  x1       = miss(I - 1)                              latest known miss
  x2       = log p[I - 1] - log p[I - 4]             3-month trend
Linear quantile regression of z on (1, x1, x2) at tau = 0.1 / 0.5 / 0.9 (scipy linprog, HiGHS), refit for every forecast
on targets t < I. Fewer than MIN_ROWS own-lead rows -> pool the rows of k = 3, 4, 5 with a numeric lead column; still
fewer -> B-C. P_tau = exp(c(target, I) + z_tau), sorted.
"""
import math

import numpy as np
from scipy.optimize import linprog

from mandi.models import f3baselines, f3data

TAUS = (0.1, 0.5, 0.9)
MIN_ROWS = 36
LEADS = (3, 4, 5)  # ps_v1 f3.issue_lead_months; pooling uses all three
OWN, POOLED, FALLBACK = "own", "pooled", "fallback"


def qr_fit(X, z, tau: float) -> np.ndarray:
    """Coefficients b minimising sum of pinball losses of z - X b (LP: X b + u - v = z, u, v >= 0)."""
    X, z = np.asarray(X, float), np.asarray(z, float)
    n, p = X.shape
    c = np.concatenate([np.zeros(p), np.full(n, tau), np.full(n, 1 - tau)])
    A = np.hstack([X, np.eye(n), -np.eye(n)])
    bounds = [(None, None)] * p + [(0, None)] * (2 * n)
    res = linprog(c, A_eq=A, b_eq=z, bounds=bounds, method="highs")
    if not res.success:
        raise RuntimeError(f"quantile regression LP failed: {res.message}")
    return res.x[:p]


class _History:
    """Memoised centres for one known history h (all lookups are of months < its issue, so caching per h is exact)."""

    def __init__(self, h: dict[int, float]):
        self.h = h
        self._c: dict[tuple[int, int], float | None] = {}

    def centre(self, t: int, issue: int) -> float | None:
        key = (t, issue)
        if key not in self._c:
            self._c[key] = f3baselines._centre(f3data.known(self.h, issue), t)
        return self._c[key]

    def miss(self, j: int) -> float | None:
        c = self.centre(j, j)
        return None if c is None or j not in self.h else math.log(self.h[j]) - c

    def inputs(self, issue: int) -> tuple[float, float] | None:
        x1 = self.miss(issue - 1)
        if x1 is None or issue - 1 not in self.h or issue - 4 not in self.h:
            return None
        return x1, math.log(self.h[issue - 1]) - math.log(self.h[issue - 4])

    def rows(self, k: int, need_inputs: bool = True) -> list[tuple[tuple[float, ...], float]]:
        """Training rows (inputs, z) for lead k: every known target t whose own centre at t - k exists."""
        out = []
        for t in sorted(self.h):
            c = self.centre(t, t - k)
            if c is None:
                continue
            x = self.inputs(t - k) if need_inputs else ()
            if x is None:
                continue
            out.append((x, math.log(self.h[t]) - c))
        return out


def forecast_info(h: dict[int, float], target: int) -> dict | None:
    """{'q': (P10, P50, P90), 'path': own|pooled|fallback, 'z_q': (z10, z50, z90), 'z_train': [...], 'centre': c} or None."""
    if not h:
        return None
    issue = max(h) + 1
    k = target - issue
    H = _History(h)
    c, x = H.centre(target, issue), H.inputs(issue)
    if c is not None and x is not None:
        own = H.rows(k)
        if len(own) >= MIN_ROWS:
            X = np.array([[1.0, *xi] for xi, _ in own])
            z = np.array([zi for _, zi in own])
            xq, path = np.array([1.0, *x]), OWN
        else:
            pooled = [((*xi, float(j)), zi) for j in LEADS for xi, zi in H.rows(j)]
            X = np.array([[1.0, *xi] for xi, _ in pooled]) if pooled else np.empty((0, 4))
            z = np.array([zi for _, zi in pooled])
            xq, path = np.array([1.0, *x, float(k)]), POOLED
        if len(z) >= MIN_ROWS:
            zq = sorted(float(xq @ qr_fit(X, z, tau)) for tau in TAUS)
            return {"q": tuple(math.exp(c + v) for v in zq), "path": path, "z_q": tuple(zq), "z_train": z.tolist(), "centre": c}
    q = f3baselines.b_c(h, target)
    if q is None:
        return None
    errors = [zi for _, zi in H.rows(k, need_inputs=False)]
    return {"q": q, "path": FALLBACK, "z_q": tuple(math.log(v) - c for v in q), "z_train": errors, "centre": c}


def qr(h: dict[int, float], target: int) -> tuple[float, float, float] | None:
    """The forecaster f3eval.forecasts calls (same signature as f3baselines.b_c)."""
    info = forecast_info(h, target)
    return None if info is None else info["q"]


def tercile_probs(z_q, z_train) -> tuple[float, float, float]:
    """(P below, P near, P above) of the terciles of z_train, from the three predicted quantiles of z (D-058): a
    piecewise-linear CDF through (z10, .1), (z50, .5), (z90, .9), extended with the end slopes, clipped to [0, 1]."""
    b1, b2 = np.quantile(z_train, [1 / 3, 2 / 3])
    xs, ps = np.asarray(z_q, float), np.array(TAUS)

    def cdf(v: float) -> float:
        if v <= xs[0]:
            slope = (ps[1] - ps[0]) / max(xs[1] - xs[0], 1e-12)
            return float(np.clip(ps[0] + slope * (v - xs[0]), 0, 1))
        if v >= xs[2]:
            slope = (ps[2] - ps[1]) / max(xs[2] - xs[1], 1e-12)
            return float(np.clip(ps[2] + slope * (v - xs[2]), 0, 1))
        return float(np.interp(v, xs, ps))

    lo, hi = cdf(b1), cdf(b2)
    return lo, max(hi - lo, 0.0), 1 - hi
