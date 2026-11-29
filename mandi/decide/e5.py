"""E5: F2 where-to-sell backtest (task 12.2; file 04 §3.3; DECISIONS.md D-057, rules written before the first run). Pure.

For each origin x crop x decision day t: the candidates the live engine would have had (150 km, coverage-eligible as of t,
a forecast for the arrival day, a trading arrival day), the three strategies' choices (PROP = f2.where_to_sell's top row,
NEAREST, YESTERDAY-BEST), and their realised net per 100 kg at the realised arrival-day price. scripts/score_e5.py scores
the units; this module only builds them.
"""
import csv
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from mandi import price
from mandi.decide import f2
from mandi.decide.distance import CACHE_CSV, SEED_ORIGINS
from mandi.features import fs_s

STRATEGIES = ("PROP", "NEAREST", "YESTERDAY_BEST")


def road_km(path: Path = CACHE_CSV, origins=SEED_ORIGINS) -> dict[str, dict[str, float]]:
    """origin -> mandi -> road km from the cached OSRM snapshot (no network, D-055)."""
    out: dict[str, dict[str, float]] = defaultdict(dict)
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(line for line in f if not line.startswith("#")):
            if r["origin_key"] in origins:
                out[r["origin_key"]][r["mandi_id"]] = float(r["road_km"])
    return dict(out)


class Coverage:
    """price.refresh_coverage's gate as a pure function of price_obs-shaped rows (tests/test_e5.py checks it against
    the SQL): eligible on issue day t = OK rows known before t 00:00 PKT cover >= MIN_PCT of the trading days in
    [t - WINDOW_DAYS, t), and the newest such quote is at most RECENT_WITHIN trading days old."""

    def __init__(self, rows):
        by = defaultdict(list)
        for r in rows:
            if r.get("outlier_flag", "OK") == "OK":
                by[(r["crop_id"], r["mandi_id"])].append((r["market_date"].toordinal(), fs_s.known_from(r["reported_at"]).toordinal()))
        self.series = {k: (np.array([m for m, _ in v]), np.array([kf for _, kf in v])) for k, v in by.items()}
        self._trading: dict[int, bool] = {}

    def _is_trading(self, o: int) -> bool:
        if o not in self._trading:
            self._trading[o] = price.is_trading_day(date.fromordinal(o))
        return self._trading[o]

    def eligible(self, t: date) -> set[tuple[str, str]]:
        o = t.toordinal()
        lo = o - price.WINDOW_DAYS
        n_days = sum(self._is_trading(d) for d in range(lo, o))
        out = set()
        for key, (md, kf) in self.series.items():
            known = kf <= o
            if not known.any():
                continue
            days = len(np.unique(md[known & (md >= lo) & (md < o)]))
            last = int(md[known].max())
            age = sum(self._is_trading(d) for d in range(last + 1, o + 1))
            if days / n_days >= price.MIN_PCT and age <= price.RECENT_WITHIN:
                out.add(key)
        return out


def realised_mid(rows) -> dict[tuple[str, str, date], float]:
    """(crop, mandi, market_date) -> (min + max) / 2 of the OK quote (file 04 §1.2's M)."""
    out = {}
    for r in rows:
        if r.get("outlier_flag", "OK") == "OK" and r["min_pkr100kg"] is not None and r["max_pkr100kg"] is not None:
            out[(r["crop_id"], r["mandi_id"], r["market_date"])] = (r["min_pkr100kg"] + r["max_pkr100kg"]) / 2
    return out


def decide(crop: str, origin: str, mann: float, kms: dict[str, float], forecasts: dict[tuple[str, int], tuple],
           last: dict[str, float], **kw) -> dict[str, str] | None:
    """Choices of the three strategies among the given candidates (kms: candidate -> km, all already eligible, in radius
    and with a forecast). YESTERDAY-BEST: highest newest known price (tie: nearer, then id)."""
    res = f2.where_to_sell(crop, origin, mann, kms, forecasts, **kw)
    if res is None:
        return None
    return {"PROP": res["rows"][0]["mandi_id"], "NEAREST": res["nearest_id"],
            "YESTERDAY_BEST": min(kms, key=lambda m: (-last[m], kms[m], m))}


def units(crop: str, origin: str, days, kms: dict[str, float], fc, last, eligible, realised, mann: float = 50, **kw):
    """One record per decision day: {'day', 'choice': {strategy: mandi}, 'gain': {strategy: PKR/100 kg}} or a skip reason.

    fc(mandi, day, h) -> (p10, p50, p90) or None; last(mandi, day) -> newest known mid or None; eligible(day) -> set of
    (crop, mandi); realised[(crop, mandi, date)] -> mid."""
    q = mann * f2.MANN_KG / 100
    out = []
    for t in days:
        ok = eligible(t)
        cands, fcs, lasts = {}, {}, {}
        for m, km in kms.items():
            d = f2.delay_days(km)
            if km > f2.RADIUS_KM or (crop, m) not in ok or not price.is_trading_day(t + timedelta(d)):
                continue
            f, p = fc(m, t, 1 + d), last(m, t)
            if f is None or p is None:
                continue
            cands[m], fcs[(m, d)], lasts[m] = km, f, p
        choice = decide(crop, origin, mann, cands, fcs, lasts, **kw) if cands else None
        if choice is None:
            out.append({"day": t, "skip": "no_candidate"})
            continue
        gain = {}
        for s, m in choice.items():
            arrive = t + timedelta(f2.delay_days(cands[m]))
            y = realised.get((crop, m, arrive))
            if y is None:
                break
            gain[s] = f2.net(crop, y, cands[m], mann, **kw) / q
        if len(gain) < len(STRATEGIES):
            out.append({"day": t, "skip": "no_realised", "choice": choice})
            continue
        out.append({"day": t, "choice": choice, "gain": gain})
    return out
