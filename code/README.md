# Code

This directory contains the core TRACE-REPAIR implementation: deterministic graph processing in
`common/` and the main pipeline, batch driver and official grader in `rq1/`.

## Environment Setup

Python 3.12+ is recommended. Install dependencies from the repository root:

```bash
pip install -r requirements.txt
```

Model access is configured exclusively through environment variables; no credential or hardcoded
third-party endpoint appears in the code:

```text
TRACE_API_KEY       API key (required for LLM generation)
TRACE_BASE_URL      Optional OpenAI-compatible base URL
TRACE_MODEL         Optional model override applied to all calls
TRACE_PATCH_MODEL   Optional model override for patch/localization calls
TRACE_GRAPH_MODEL   Optional model override for graph/trace/error calls
TRACE_TEMPERATURE   Optional decoding temperature (float)
TRACE_SEED          Optional decoding seed (int)
TRACE_WORK_DIR      Working directory for runs, repos, and parquet cache (default: <repo>/work)
```

Docker is required for full SWE-bench evaluation. Set `TRACE_EVAL_STUB=1` only for offline
dry-runs without Docker (writes the prediction JSON without triggering synthetic retries).

## `common/`

| File | Role |
|---|---|
| `graph_refine.py` | Deterministic graph processing and four-state coverage (`DIRECT` / `PATH` / `UNCOVERED` / `NO_NODE`), shortest witness path, clue ranking, alias normalization, and graph normalization (self-loops, cycles, transitive reduction). No LLM calls. |
| `test_graph_refine.py` | Deterministic unit tests verifying `graph_refine.py` and the worked fixture in `method/coverage_states.md`. Requires no LLM or Docker. |
| `repograph.py` | Repository-structure graph: file-level import relations and symbol index built via AST. Deterministic and cacheable. |
| `testloc.py` | Diagnostic oracle-bound module: recovers candidate files from `FAIL_TO_PASS` test IDs; it reads held-out test identifiers and must not be used as a benchmark solver. |
| `multifile_min.py` | Minimal multi-file helper functions (candidate selection, multi-file diff prompt assembly, diff merging, scope checking). |

## `rq1/` — Main Pipeline & Batch Evaluation

| File | Role |
|---|---|
| `trace_repair_b.py` | Main TRACE-REPAIR pipeline. Supports extract-once (`TRACE_REEXTRACT_ON_RETRY=0`, default) and re-extract (`TRACE_REEXTRACT_ON_RETRY=1`) modes, deterministic coverage (`TRACE_GRAPH_REFINE=1`, default), alias matching (`TRACE_USE_ALIAS=1`), and component-ablation flags (`TRACE_USE_ISSUE_GRAPH`, `TRACE_USE_PATCH_GRAPH`, `TRACE_USE_MAPPING`). Enforces single-file scope validation, no-new-node refinement filtering, valid-endpoint mapping filtering, and strict ITT denominators. |
| `batch_experiment.py` | Batch driver supporting `--variant` / `--variants`, `--tasks <file>`, and `--instances <ids>`. Runs isolated per-instance git checkouts, grades patches inside official SWE-bench Docker images, and writes ITT failure verdicts when generation produces no patch. |
| `official_grade.py` | Official SWE-bench grading helper invoked by `batch_experiment.py` using `swebench.harness.grading.get_eval_report`. |

### Entry points

```bash
# Run deterministic unit tests (no API key or Docker needed)
python code/common/test_graph_refine.py

# Run TRACE-REPAIR over a task list
python code/rq1/batch_experiment.py --variant b --tasks data/swebench_lite_300_tasks.txt

# Run paired variants / component ablations
python code/rq1/batch_experiment.py --variants baseline,b,wo_issue,wo_patch,wo_mapping --tasks data/subset_20_tasks.txt
```
