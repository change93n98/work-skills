# DCU BLAS Benchmark Kit (`dcu-blas-kit`)

Hygon DCU (ROCm) GEMM unit-benchmark comparison skills, shipped **disabled by default** (`"disabled": true` in `plugin.json`) so they consume zero context when not working on DCU BLAS tuning.

## Included Skills

- `blas-compare` — Containerized `rocblas-bench` baseline vs `ROCBLAS_TENSILE_LIBPATH` comparison table
- `blaslt-compare` — Batch `hipblaslt-bench` baseline vs optimized library comparison (`results.csv` + kernel names)

## Toggle On Demand (Antigravity)

```bash
agy plugin enable dcu-blas-kit    # turn on for DCU GEMM benchmarking
agy plugin disable dcu-blas-kit   # turn back off when done
```
