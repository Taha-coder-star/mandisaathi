# E4 power note: F3 monthly design vs B-C: Demo data (synthetic)

Task 12.3 (file 11; DECISIONS.md D-058 + amendment 1). Run before the QR model. `python -m scripts.score_e4_power`. 200 generator seeds (1-200, not the project seed; 0 skipped, every seed has the same months), each scored on the E4 targets 2021-2025 (60 months) x k = 3, 4, 5. Planted forecaster: B-C's quantiles moved a fraction lambda of the way to the realised price. S3 statistic: per-month CRPS summed over the leads, skill = 1 - ratio vs B-C, 95% circular block bootstrap (block 12 months); pass = lower bound > 0.

| lambda | mean skill | true skill (pooled) | mean CI width | S3 pass rate | CI misses truth (nominal 5%) | lower bound above truth (nominal 2.5%) |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 0.000 | 0.000 | 0.000 | 0.0% | identity | identity |
| 0.01 | 0.011 | 0.011 | 0.005 | 100.0% | 22.5% | 10.5% |
| 0.02 | 0.021 | 0.022 | 0.009 | 100.0% | 23.0% | 11.0% |
| 0.03 | 0.032 | 0.032 | 0.013 | 100.0% | 23.5% | 11.5% |
| 0.05 | 0.052 | 0.053 | 0.022 | 100.0% | 22.5% | 10.5% |
| 0.1 | 0.103 | 0.105 | 0.044 | 100.0% | 23.5% | 11.0% |
| 0.15 | 0.152 | 0.154 | 0.065 | 100.0% | 23.5% | 10.0% |
| 0.2 | 0.199 | 0.202 | 0.084 | 100.0% | 25.5% | 11.0% |
| 0.3 | 0.286 | 0.291 | 0.120 | 100.0% | 23.5% | 9.5% |
| 0.4 | 0.365 | 0.371 | 0.150 | 100.0% | 24.5% | 9.5% |
| 0.5 | 0.435 | 0.442 | 0.172 | 100.0% | 25.5% | 8.0% |

- **Minimum detectable skill at 80% power: <= 0.011.** This is a **lower bound**: the planted forecaster has no forecast noise and gains on almost every month, so its intervals are tighter than a real model's; a real model needs at least this much skill to pass S3.
- lambda = 0 is the identity (planted = B-C): skill 0 and a [0, 0] interval by construction, so it tests nothing.
- **Calibration:** worst miss rate 25.5% (nominal 5%), worst lower-bound-above-truth rate 11.5% (nominal 2.5%): **the 5-block bootstrap undercovers; an S3 pass must carry that caveat.**
- 60 months are only 5 bootstrap blocks of 12: a true skill below the detectable level will usually be reported as "not predictable beyond seasonal averages" (ps_v1 S3 valid null) even if it exists.
