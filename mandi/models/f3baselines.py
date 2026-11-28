"""F3 baselines B-C (climatology) and B-LY (same month last year), task 10.4 (file 04 §2.1, file 11; D-050).

Each takes only the history h known at the issue month (f3data.known: months < issue, so the lead is
k = target - max(h) - 1) and returns (P10, P50, P90) in PKR/100 kg for one target month, or None when the history is
too short. Neither ever reads the generator's parameters (trend, dips): those are the answer key.

B-C, climatology on a nominal series. File 04 defines climatology on CPI-deflated prices; FYP-I has no CPI (T8, D-049)
and wheat rises about 10% a year, so a plain monthly average would sit far below the target. B-C removes the level with
known data only:
    centre = mean log price of the last 12 known months, carried forward by the known annual log growth (that mean
             minus the mean of the 12 months before) from the window's centre to the target month,
             plus the detrended seasonal index of the target's calendar month (f3data.season);
    range  = file 04 §1.1's baseline rule "empirical residuals": P10 / P50 / P90 = exp(centre + the 10th / 50th / 90th
             percentile of B-C's OWN earlier out-of-sample log errors at the same lead k), each earlier forecast made
             from f3data.known(h, t - k) only. At least MIN_ERRORS errors, else None.
B-LY, same month last year: P50 = the price 12 months before the target (known: k <= 5). P10/P90 = P50 times the
10th/90th percentile of the known year-on-year log ratios, centred on their median, so P50 stays exactly last year's
price. It keeps about one year of trend bias, by design (correcting it would make it B-C).
"""
import math

import numpy as np

from mandi.models import f3data

QUANTILES = (0.1, 0.5, 0.9)
MIN_ERRORS = 12  # earlier out-of-sample B-C errors at the same lead before its range is trusted


def _centre(h: dict[int, float], target: int) -> float | None:
    """log P50 of the climatology before its error correction, or None (needs 24 consecutive known months up to the
    last one, and a seasonal index)."""
    if not h:
        return None
    last = max(h)
    if any(last - i not in h for i in range(24)):
        return None
    s = f3data.season(h)
    if s is None:
        return None
    logs = [math.log(h[last - i]) for i in range(24)]
    recent, before = sum(logs[:12]) / 12, sum(logs[12:]) / 12
    level = recent + (recent - before) * (target - (last - 5.5)) / 12  # last-11 .. last has its centre at last - 5.5
    return level + s[target % 12]


def b_c(h: dict[int, float], target: int) -> tuple[float, float, float] | None:
    """Climatology for month index `target` from known history h, or None when the history is too short."""
    c = _centre(h, target)
    if c is None:
        return None
    k = target - max(h) - 1
    errors = []
    for t in h:  # earlier targets whose outcome is already known, forecast as if issued at t - k
        e = _centre(f3data.known(h, t - k), t)
        if e is not None:
            errors.append(math.log(h[t]) - e)
    if len(errors) < MIN_ERRORS:
        return None
    lo, mid, hi = np.quantile(errors, QUANTILES)
    return math.exp(c + lo), math.exp(c + mid), math.exp(c + hi)


def b_ly(h: dict[int, float], target: int) -> tuple[float, float, float] | None:
    """Same month last year for month index `target`, or None when that month or 12 year-on-year pairs are missing."""
    if target - 12 not in h:
        return None
    ratios = [math.log(h[m] / h[m - 12]) for m in h if m - 12 in h]
    if len(ratios) < 12:
        return None
    lo, med, hi = np.quantile(ratios, QUANTILES)
    p50 = h[target - 12]
    return p50 * math.exp(lo - med), p50, p50 * math.exp(hi - med)


BASELINES = {"B-C": b_c, "B-LY": b_ly}
