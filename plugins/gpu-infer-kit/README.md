# AI Infrastructure & Profiling Kit (`gpu-infer-kit`)

Use the narrowest skill that matches the available evidence. For a symptom spanning multiple layers, begin with `ai-infra`. These skills can use `kb-search` for versioned references and `learn` for reviewed follow-up. The local diagnostics run with Python 3.10+ and the standard library.

## Start with the symptom

The diagnostic and operator entry points use the same [controlled comparison](../../scripts/shared/run_comparison.py). Keep the runtime tree together. For completed or interrupted jobs, check [process, exit and artifact evidence](tools/job-status.md) before reporting success.

| Question | Skill and evidence | Offline helper |
|---|---|---|
| Where does a request fail? Why did quantization change outputs? | [ai-infra](skills/ai-infra/SKILL.md) suggests local search terms with `plan_lookup.py` and compares the first failing boundary with a working control. | [Request path](skills/ai-infra/references/request.md) and [accuracy](skills/ai-infra/references/accuracy.md) |
| Can I compare latency across builds? How much KV storage does a batch use? | Keep workload and measurement scope fixed. Use local dimensions per rank. | [compare_runs.py](skills/ai-infra/references/comparison.md) and [kv_budget.py](skills/ai-infra/references/performance.md) |
| Does this custom operator preserve semantics and actually run? | [kernel-dev](skills/kernel-dev/SKILL.md) checks an independent reference, dispatch, boundaries and integration. | [check_tensor.py](skills/kernel-dev/references/correctness.md) |
| Why did a job stall, diverge or fail to resume? | [train-debug](skills/train-debug/SKILL.md) checks one run and process group at a time, or compares consecutive optimizer updates. | [rank_window.py](skills/train-debug/references/distributed.md) and [numerical checks](skills/train-debug/references/numerics.md) |

Run `python -B scripts/test_ai_infra.py` at the repository root. The tests use synthetic inputs. A passing local test does not establish accelerator performance, target model accuracy, or training convergence.

## Serving, profiling and operations

- `tecovllm-workflow` — T100 / H100 TecovLLM container build, vLLM serving, perf/accuracy runs, profiling, dump size, and Excel comparison layout
- `llm-prof` — Multi-platform (NVIDIA / DCU / T100) inference profiling, kernel classification, and cross-hardware comparison XLSX
- `vllm-phase-profiler` — Add `PHASE_GRAPH` scope annotations (prefill/decode/mixed, token counts, graph mode) in an isolated diagnostic copy
- `simple-test-scripts` — Minimal serving, performance, and submission baseline accuracy scripts directly invoking native repo entry points
- `remote-dev` — Prepare/reuse Docker dev containers over SSH, dispatch jobs, and monitor remote status/results
- `who-use-gpu` — Reverse-lookup which Docker container owns physical card N on T100 (`teco-smi`) or NVIDIA (`nvidia-smi`) nodes

## llm-prof release 2026.12.24.1

The scanner distinguishes graph candidates from a full row. Native source attribution checks mixed GEMM calls on T100 and reviewed CUDA symbols on NVIDIA. To enable those platform-specific checks select `--platform teco` or `--platform nv` on a native window or step. Use `--scan` to collect review findings. Existing name rules and the spreadsheet-only path retain their previous interpretation.

The [local release workflow](../core-stack/skills/rsi/references/releases.md) records a source snapshot per version. For this release the trial baseline starts with `37c4e820e958` and the accepted tree starts with `a66263277e86`. These identify skill content, independently of the rule file version.
