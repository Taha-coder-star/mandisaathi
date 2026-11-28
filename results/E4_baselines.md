# E4 baselines: F3 wheat outlook, B-C and B-LY (Demo data (synthetic))

Task 10.4 (file 04 §2, file 11; DECISIONS.md D-050). Regenerate: `python -m scripts.score_f3_baselines`.

## Panel (wheat, Punjab, development months)

- 120 months, 2016-01-01 to 2025-12-01; gaps: none; all prices positive: yes.
- Lowest seasonal month: 5 (harvest Apr-May expected): PASS.
- Detrended seasonal index (mean log deviation from the centred 12-month moving average): 1: +0.013, 2: +0.015, 3: +0.008, 4: -0.023, 5: -0.040, 6: -0.019, 7: -0.002, 8: +0.011, 9: +0.006, 10: +0.009, 11: +0.008, 12: +0.014.

## Scores (targets 2021-2025, 60 months per lead; PKR per mann)

| baseline | k | n | pinball P10 | pinball P50 | pinball P90 | CRPS | 80% coverage | MAE | CRPS skill vs B-C (95% CI) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B-C | 3 | 60 | 32.7 | 100.4 | 37.9 | 114.0 | 0.73 | 200.8 | reference |
| B-LY | 3 | 60 | 41.4 | 139.7 | 91.6 | 181.8 | 0.42 | 279.4 | -0.595 [-1.341, 0.080] |
| B-C | 4 | 60 | 34.0 | 115.5 | 42.8 | 128.2 | 0.72 | 230.9 | reference |
| B-LY | 4 | 60 | 41.4 | 139.7 | 91.7 | 181.9 | 0.38 | 279.4 | -0.419 [-1.126, 0.185] |
| B-C | 5 | 60 | 36.5 | 129.7 | 45.1 | 140.8 | 0.70 | 259.3 | reference |
| B-LY | 5 | 60 | 41.3 | 139.7 | 92.4 | 182.3 | 0.38 | 279.4 | -0.294 [-0.919, 0.244] |

- B-C: trailing 12-month level carried forward by the known annual growth, times the detrended seasonal index; P10/P50/P90 from its own earlier out-of-sample errors at the same lead.
- B-LY: exactly the price of the same month last year; its band is the spread of known year-on-year changes around their median. It keeps about one year of trend bias by design, so its P50 errors and low coverage are expected, not a bug.
- Both use only months known at the issue month (T7). Synthetic data: no claim about real wheat prices.
