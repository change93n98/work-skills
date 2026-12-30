---
name: verify-numbers
description: Audit benchmark validity, metric comparisons, performance claims, regressions and A/B measurements. Use for quantitative checks.
---

# Verify numbers

Lock both sides before running. Record revision, device and host load, runtime, precision, workload and seed, flags, threads, timing scope, warmup and cache regime. Isolate one intended change. Mark unmatched runs diagnostic.

Check the intended path actually ran. Verify valid outputs and guard metrics alongside speed. Use a known failing control to test sensitivity. Repeat independently and report count, median and spread. For [paired results](references/paired.md), separate groups and flag opposing directions.

Explain changes from trace, counters or measured stages. Recheck confounders and anomalies. Keep microbenchmarks separate from end-to-end results. Give one verdict with the limiting evidence and remaining uncertainty.

- FASTER or SLOWER requires comparable data and an effect beyond noise.
- NO MEASURABLE DIFFERENCE requires a valid comparison within noise.
- INCONCLUSIVE applies to missing evidence, failed guards or confounding.
