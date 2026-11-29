"""Train the frozen F1 v0 model the batch serves (task 12.1; DECISIONS.md D-056).

  python -m scripts.train_f1 [--out models/f1_v0.json]

One fit of mandi.models.f1_lgbm.LGBMQuantile (the 11.1 / E3 model, same fixed hyperparameters, no tuning) on every SYN
development row (2016 -> dev end 2025-12-18; nothing from the holdout year), all crops, mandis and h = 1..7. The latest
91 days of that window are its conformal calibration fold, as in every E3 fold. Prints the file's sha256; the batch
registers it in model_registry and refuses a file whose hash differs from the registered one under the same version.
Deterministic: a rerun on the same machine writes the same bytes.
"""
import argparse
import hashlib
import sys
from pathlib import Path

import yaml

from mandi.features import fs_s
from mandi.models import devdata, f1_lgbm, f1eval
from scripts.make_synthetic import generate, load_spec

ROOT = Path(__file__).resolve().parent.parent
MODEL_FILE = ROOT / "models" / "f1_v0.json"


def train(spec=None) -> f1_lgbm.LGBMQuantile:
    spec = spec or load_spec()
    cfg = f1eval.load_config()
    rows = devdata.price_rows(generate(spec, "SYN"), devdata.dev_end(spec))
    X, y, dates = f1eval.panel(rows, fs_s.spec_events(spec), cfg["horizons"])
    cover = yaml.safe_load(f1eval.PARAMS.read_text(encoding="utf-8"))["f1_model"]["conformal"]["target_coverage"]
    return f1_lgbm.LGBMQuantile(cover).fit(f1_lgbm.with_dates(X, dates), y)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=MODEL_FILE)
    a = ap.parse_args(argv)
    text = train().dumps().encode("utf-8")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(text)
    print(f"{a.out.name} sha256 {hashlib.sha256(text).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
