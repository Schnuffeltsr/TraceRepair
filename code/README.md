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
| `multifile_min.py` | Diff utility helpers (including `import_smoke_targets` used by `batch_experiment.py`, plus diff merging and scope-checking helpers). |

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

## `rq2/` — Human Evaluation

RQ2 was assessed by manual annotation; no automation script produced the reported percentages.
`code/rq2/README.md` describes the annotation unit and denominators. The per-task annotation table
is not part of this package.

## `rq3/` — Variant Builders & Paired Analysis

| File | Role |
|---|---|
| `make_variant_b.py` | Verifies or instruments the deterministic graph-refinement hooks (`TRACE_GRAPH_REFINE` / `TRACE_USE_ALIAS`). |
| `make_variant_mf.py` | Generates `work/trace_repair_mf.py` from `code/rq1/trace_repair_b.py` without modifying the source file, enforcing allowlist scope trimming and ITT accounting. |
| `analyze_pairing.py` | Computes consistent paired 2×2 contingency tables and exact two-sided McNemar tests separately for `resolved` (primary metric) and `F2P full pass` (auxiliary metric), plus failure attribution. |

```bash
python code/rq3/make_variant_b.py
python code/rq3/make_variant_mf.py
python code/rq3/analyze_pairing.py --runs work/runs --reference baseline
```
