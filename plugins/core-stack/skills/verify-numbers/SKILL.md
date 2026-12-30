---
name: verify-numbers
description: >-
  Vet and control any benchmark, speedup, regression, accuracy, or A/B
  comparison before trusting or reporting numbers. Use when invoking
  /verify-numbers, planning a controlled experiment, or auditing measured
  results. Do not use for non-quantitative code tasks.
---

# Verify Numbers

Never trust or report a measured speedup, regression, or parity claim until you rule out confounders and explain what actually limits the number.

## 1. Lock the Variable Matrix (Before Running)

Record and confirm parity on every variable that can skew the comparison:

| Variable | Baseline | Variant | Notes / Risk if Unmatched |
|---|---|---|---|
| Target identity (repo/commit/branch) | | | |
| Hardware / device / host / isolation | | | Contention from other jobs invalidates latency/throughput |
| Runtime, driver, compiler, library versions | | | |
| Workload & input shape / dataset / seed | | | |
| Key flags (batch, max length, precision, threads) | | | |
| Cache / warmup / prefix-cache / cold vs warm | | | Warm cache or cache hit can fake a speedup |

If any column differs unintentionally, fix the parity gap before measuring—or explicitly treat the run as diagnostic only.

## 2. Check Harness Sensitivity & Correctness

1. Confirm the measurement actually executes the intended code path (not a fallback, cached shortcut, mock, or silent error).
2. Confirm correctness/output parity alongside speed—fast wrong answers do not count.
3. Prefer multiple repeated runs (record run count, median/mean, and spread/range) over a single noisy sample.
4. For paired summaries with a guard metric, run [the group check](references/paired.md). Keep cache regimes and workload keys separate. Investigate rows where the primary metric improves while the guard worsens.

## 3. Explain the Number

Before reporting, answer three checks:

1. **What limits the number?** Identify the dominant bottleneck (compute, memory bandwidth, host overhead, I/O, synchronization, or scheduling) from profile/trace/metrics—not guesswork.
2. **Are anomalies explained?** If one bucket regressed while others improved (e.g., cache hit, chunking boundary, warmup spike), isolate and rerun with that confounder controlled.
3. **Is it end-to-end relevant?** Distinguish microbenchmark gains from end-to-end impact; never extrapolate one into the other without measuring.

## 4. Verdict Format

Report one explicit verdict: **`FASTER`**, **`SLOWER`**, **`NO MEASURABLE DIFFERENCE`**, or **`INCONCLUSIVE`**, accompanied by:
- Locked variable matrix (highlighting any intentional difference)
- Run count, baseline vs variant numbers, delta, and spread
- Dominant limiter and any remaining unverified caveats
