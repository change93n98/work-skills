# GPU Inference & Profiling Kit (`gpu-infer-kit`)

Daily domain skills ("hands & feet") for remote accelerator nodes, TecovLLM/vLLM workflows, profiling analysis, and lean test scripts. Pairs cleanly with `plugins/core-stack`.

## Included Skills

- `tecovllm-workflow` — T100 / H100 TecovLLM container build, vLLM serving, perf/accuracy runs, profiling, dump size, and Excel comparison layout
- `llm-prof` — Multi-platform (NVIDIA / DCU / T100) inference profiling, kernel classification, and cross-hardware comparison XLSX
- `vllm-phase-profiler` — Add `PHASE_GRAPH` scope annotations (prefill/decode/mixed, token counts, graph mode) in an isolated diagnostic copy
- `simple-test-scripts` — Minimal serving, performance, and submission baseline accuracy scripts directly invoking native repo entry points
- `remote-dev` — Prepare/reuse Docker dev containers over SSH, dispatch jobs, and monitor remote status/results
- `who-use-gpu` — Reverse-lookup which Docker container owns physical card N on T100 (`teco-smi`) or NVIDIA (`nvidia-smi`) nodes

## llm-prof release 2026.12.24.1

The scanner distinguishes graph candidates from a full row. Native source attribution checks mixed GEMM calls on T100 and reviewed CUDA symbols on NVIDIA. To enable those platform-specific checks select `--platform teco` or `--platform nv` on a native window or step. Use `--scan` to collect review findings. Existing name rules and the spreadsheet-only path retain their previous interpretation.

The [local release workflow](../core-stack/skills/rsi/references/releases.md) records a source snapshot per version. For this release the trial baseline starts with `37c4e820e958` and the accepted tree starts with `a66263277e86`. These identify skill content, independently of the rule file version.
