"""F1 v0: LightGBM quantile model + split-conformal ranges (task 11.1, E3; file 04 §1.2; DECISIONS.md D-053).

Plugs into harness.predict_folds like any baseline: fit(X, y) / predict(X) -> (n, 3) q10/q50/q90 in PKR/100 kg.
X is the panel() matrix (f1eval.panel, 19 columns) with the issue day appended as a last column (days since epoch) by
`with_dates`; the model needs it to cut the calibration fold by time and nothing else reads it.

Target: z = log(y / M(t-1)). One LightGBM per quantile, pooled over crops, mandis and horizons. Features = FS-S minus
the level `last` (the model predicts a change, not a price) and minus the two B-SN-only columns. Fixed hyperparameters,
no tuning (0 of the 30-trial budget; a null cannot be tuned away, ps_v1 f1_model.max_tuning_trials).

Range = conformalised quantile regression: the latest CAL_DAYS of the training window are held out, the nonconformity
s = max(q10 - z, z - q90) is taken per crop x h (target coverage from ps_v1 f1_model.conformal), and the range is
widened (or narrowed) by that quantile of s. The median is not touched.
"""
import json
import math

import lightgbm as lgb
import numpy as np

from mandi.features import fs_s

QUANTILES = (0.1, 0.5, 0.9)
COLS = {c: i for i, c in enumerate(fs_s.xy_columns(same_weekday=True))}
DATE_COL = len(COLS)               # appended by with_dates
FEATURES = [i for c, i in COLS.items() if c not in ("last", "same_weekday", "same_weekday_lag")]
CATEGORICAL = [FEATURES.index(COLS[c]) for c in ("crop", "mandi")]
CAL_DAYS = 91                      # latest calibration fold = last 3 months of the training window
GAP_DAYS = 7                       # training rows end this long before the calibration fold (max h)
MIN_CELL = 30                      # fewer calibration rows in a crop x h cell: use the pooled quantile
ROUNDS = 300
PARAMS = dict(learning_rate=0.05, num_leaves=15, min_data_in_leaf=200, bagging_fraction=0.8, bagging_freq=1,
              feature_fraction=0.8, seed=0, num_threads=4, deterministic=True, force_row_wise=True, verbose=-1)


def with_dates(X, dates):
    """panel() X with the issue day (float days since epoch) appended as column DATE_COL."""
    return np.column_stack([np.asarray(X, float), np.asarray(dates, dtype="datetime64[D]").astype(float)])


class LGBMQuantile:
    def __init__(self, target_coverage: float = 0.80, features=None):
        self.cover, self.features = target_coverage, FEATURES if features is None else features

    def _z(self, X):
        return np.column_stack([m.predict(X[:, self.features]) for m in self.models])

    def fit(self, X, y):
        X, y = np.asarray(X, float), np.asarray(y, float)
        z, d = np.log(y / X[:, COLS["last"]]), X[:, DATE_COL]
        cal = d >= d.max() - CAL_DAYS
        tr = d < d.max() - CAL_DAYS - GAP_DAYS
        cat = [self.features.index(COLS[c]) for c in ("crop", "mandi")]
        self.models = [lgb.train({"objective": "quantile", "alpha": a, **PARAMS},
                                 lgb.Dataset(X[tr][:, self.features], z[tr], categorical_feature=cat), ROUNDS)
                       for a in QUANTILES]
        q = self._z(X[cal])
        s = np.maximum(q[:, 0] - z[cal], z[cal] - q[:, 2])
        cell = list(zip(X[cal, COLS["crop"]], X[cal, COLS["h"]], strict=True))
        self.pooled = self._level(s)
        self.shift = {}
        for k in set(cell):
            sk = s[[c == k for c in cell]]
            self.shift[k] = self._level(sk) if len(sk) >= MIN_CELL else self.pooled
        return self

    def _level(self, s) -> float:
        n = len(s)  # split-conformal rank ceil((n+1) * coverage), capped at n
        return float(np.sort(s)[min(n, math.ceil((n + 1) * self.cover)) - 1])

    def predict(self, X):
        X = np.asarray(X, float)
        q = self._z(X)
        shift = np.array([self.shift.get(k, self.pooled) for k in zip(X[:, COLS["crop"]], X[:, COLS["h"]], strict=True)])
        z = np.column_stack([q[:, 0] - shift, q[:, 1], q[:, 2] + shift])
        return X[:, [COLS["last"]]] * np.exp(z)

    # Frozen artefact (task 12.1, D-056): the batch loads a fitted model and only predicts (RFC §5 "production uses frozen
    # models until ps_v2"). One JSON text: the three boosters, the conformal shifts and the settings that shaped them.
    def dumps(self) -> str:
        shift = sorted([int(c), int(h), s] for (c, h), s in self.shift.items())
        return json.dumps({"format": "f1_lgbm/1", "quantiles": list(QUANTILES), "features": self.features,
                           "target_coverage": self.cover, "pooled": self.pooled, "shift": shift,
                           "boosters": [m.model_to_string() for m in self.models]}, indent=1, sort_keys=True) + "\n"

    @classmethod
    def loads(cls, text: str) -> "LGBMQuantile":
        d = json.loads(text)
        if d.get("format") != "f1_lgbm/1" or d["quantiles"] != list(QUANTILES):
            raise ValueError("not an f1_lgbm/1 model file")
        m = cls(d["target_coverage"], d["features"])
        m.models = [lgb.Booster(model_str=s) for s in d["boosters"]]
        m.pooled = d["pooled"]
        m.shift = {(float(c), float(h)): s for c, h, s in d["shift"]}
        return m
