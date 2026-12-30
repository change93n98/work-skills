# Check paired measurements

Run `python -I -B scripts/paired.py pairs.json` from this skill. Build one pair per matched workload. Values are ordered baseline then candidate. Give every distinct protocol its own group. Compare each metric in its original unit.

```json
{
  "schema": "paired-observations/1", "primary": "latency", "guard": "throughput",
  "metrics": {
    "latency": {"unit":"ms", "direction":"lower"},
    "throughput": {"unit":"items/s", "direction":"higher"}
  },
  "rows": [
    {"group":"warm","case":"small","metrics":{"latency":[20,17],"throughput":[50,48]}}
  ]
}
```

The example improves latency but reduces throughput. Counts describe numerical direction within a group. `divergent` reports opposite outcomes after applying the declared directions. `guard_worse` includes every guard regression, even with unchanged latency. Establish correctness, repeated measurements, noise thresholds and isolation separately. Send an observed trade-off to Learn as a scoped method or an unresolved observation.
