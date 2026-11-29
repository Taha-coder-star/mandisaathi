"""F3 monthly panel (task 10.4; file 04 §2, file 11; DECISIONS.md D-050). Pure, no DB.

FYP-I F3 = one series: WHEAT, region PUNJAB, one average price per month (the frozen crop list, D-048). The generator
writes it as `scripts.make_synthetic.wheat_monthly`; this module turns those rows into the development-period panel.

Development period: every month whose first day is on or before devdata.dev_end (2025-12-18 for spec v1), i.e.
2016-01 .. 2025-12 = 120 months. The sealed holdout year holds the months that START inside it (2026-01 .. 2026-12),
so the two never overlap.

Known-at rule (T7, file 04 §1.3): the value of month m is usable from 00:00 PKT on the 1st of month m+1. An outlook
issued in month I may therefore use months < I only; for a target M at lead k (I = M - k) that is "as known at the end
of month M-k-1". `known()` is the ONE place that applies it; the baselines and the T7 tests go through it.
"""
from datetime import date

CROP, REGION = "WHEAT", "PUNJAB"


def month_index(d: date) -> int:
    """Months since year 0, so month arithmetic is plain integer arithmetic."""
    return d.year * 12 + d.month - 1


def from_index(i: int) -> date:
    return date(i // 12, i % 12 + 1, 1)


def panel(wheat_rows, end: date) -> dict[int, float]:
    """wheat_monthly rows -> {month index: avg PKR/100 kg}, development months only (month start <= end)."""
    out = {}
    for r in wheat_rows:
        m = date.fromisoformat(r["month"])
        if r["crop_id"] == CROP and r["region"] == REGION and m <= end:
            out[month_index(m)] = float(r["avg_pkr100kg"])
    return dict(sorted(out.items()))


def known(p: dict[int, float], issue: int) -> dict[int, float]:
    """The part of the panel known when an outlook is issued in month index `issue`: months < issue (T7)."""
    return {m: v for m, v in p.items() if m < issue}


MIN_PER_MONTH = 2  # observations per calendar month before a seasonal index is trusted


def season(p: dict[int, float]) -> dict[int, float] | None:
    """Detrended seasonal index {calendar month 0-11: mean log deviation}, summing to zero, from the months in p only.

    Each month's deviation is taken from a centred 2x12 moving average of log prices (months m-6 .. m+6 all present),
    so a steady trend is NOT read as season (a plain 'minus the calendar year's mean' turns a 10%/yr trend into a
    Jan-low / Dec-high ramp). None when some calendar month has fewer than MIN_PER_MONTH deviations."""
    import math
    logs = {m: math.log(v) for m, v in p.items()}
    dev = {mo: [] for mo in range(12)}
    for m in logs:
        if all(m + d in logs for d in range(-6, 7)):
            cma = (0.5 * logs[m - 6] + sum(logs[m + d] for d in range(-5, 6)) + 0.5 * logs[m + 6]) / 12
            dev[m % 12].append(logs[m] - cma)
    if any(len(d) < MIN_PER_MONTH for d in dev.values()):
        return None
    raw = {mo: sum(d) / len(d) for mo, d in dev.items()}
    mean = sum(raw.values()) / 12
    return {mo: v - mean for mo, v in raw.items()}


def check(p: dict[int, float]) -> dict:
    """Panel sanity for the D-043 leftover (E1 did not check wheat): month count, gaps, positive prices, and the
    calendar month with the lowest detrended seasonal index (the harvest trough; spec: Apr-May)."""
    months = list(p)
    gaps = [from_index(a + 1).isoformat() for a, b in zip(months, months[1:], strict=False) if b != a + 1]
    s = {mo + 1: v for mo, v in (season(p) or {}).items()}
    return {"n_months": len(months), "first": from_index(months[0]).isoformat(), "last": from_index(months[-1]).isoformat(),
            "gaps": gaps, "all_positive": all(v > 0 for v in p.values()),
            "trough_month": min(s, key=s.get) if s else None, "seasonal_index": s}
