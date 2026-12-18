# TRACE-REPAIR Artifact

Artifact package for the paper:

> **Traceability in the Generation Loop: Relational Modeling and Feedback Revision for Repository-Level Code Generation**

This package contains the prompt templates, the deterministic coverage/iteration rules, the task
lists, the summary result tables and figure (main comparison and component ablation), and the core
reference implementation used for the pipeline. It is an inspection package rather than a full
experiment archive: per-task run directories, intermediate graphs, predictions and evaluation
verdicts are not included.

---

## 1. Repository Structure

```text
TraceRepair/
├── README.md
├── requirements.txt
├── prompts/                       # 7 prompt templates (one per LLM stage)
├── method/                        # deterministic coverage, iteration/termination, LLM call sites
├── data/                          # task lists: 300 / 60 / 20
├── results/                       # summary result tables (main & ablation) and figure
│   ├── main_results.csv
│   ├── ablation.csv
│   └── figures/fig_pass1.{png,pdf}
└── code/
    ├── README.md
    ├── common/                    # deterministic graph/coverage modules and unit tests
    ├── rq1/                       # main pipeline, batch driver, official grader
    ├── rq2/                       # human-evaluation protocol (README)
    └── rq3/                       # variant builders and paired analysis
```

## 2. Contents

| Path | Purpose |
|---|---|
| `prompts/` | The seven prompt templates used by the pipeline, with call site, inputs, outputs and prohibitions of each. |
| `method/` | Deterministic coverage states (`DIRECT` / `PATH` / `UNCOVERED` / `NO_NODE`), witness paths and clue ranking; iteration, round budget and termination rules; per-stage LLM call sites. |
| `data/` | Task lists: the 300-task SWE-bench Lite pool, a 60-task stratified sample, and the 20-task official-harness re-check. |
| `results/` | Main Pass@1 comparison on the 300 SWE-bench Lite tasks (`main_results.csv`, RQ1), component-ablation results (`ablation.csv`, RQ3), and the Pass@1 comparison figure (`figures/fig_pass1.{png,pdf}`). |
| `code/` | Core implementation: deterministic graph processing (`common/`), main pipeline with batch driver and official grader (`rq1/`), human-evaluation protocol (`rq2/`), and variant builders / paired analysis (`rq3/`). |

### Result files

`results/main_results.csv` reports the main comparison (`paper 4.3.1 table` source column):

| Configuration | Pass@1 |
|---|---|
| TRACE-REPAIR (GPT-5.5), 300 tasks | 62.33 (187/300 resolved) |
| TRACE-REPAIR (GPT-5.4), 300 tasks | 52.00 |
| Text-Only Self-Refine | 55.00 |
| Direct Repair | 52.33 |
| SOEN | 31.67 |
| GitHub Baseline | 30.00 |
| SCoT | 13.00 |

The CSV also carries the 60-task stratified sample (30/60 resolved) and the 20-task
official-harness re-check (20/20 patches applied, 11/20 full `FAIL_TO_PASS`, 9/20 resolved).

`results/ablation.csv` reports the component ablation on the 300-task setting (paper §4.5, RQ3):
Complete 62.33, Without Issue Graph 60.00, Without Patch Graph 59.67,
Without cross-graph mapping 56.00.

## 3. Data

| File | Content |
|---|---|
| `swebench_lite_300_tasks.txt` | 300 instance IDs of the SWE-bench Lite pool used for the main evaluation. |
| `subset_60_stratified.txt` | 60-task stratified sample (20 easy / 20 medium / 20 hard). |
| `subset_20_tasks.txt` | 20-task sample re-evaluated with the official SWE-bench images and parser. |

The header comments in the task-list files record their provenance.

## 4. Code

`code/` contains the core implementation. Model access is read from environment variables
(`TRACE_API_KEY`, `TRACE_BASE_URL`, `TRACE_MODEL`, ...); no credential is stored in the repository.
See `code/README.md` for module descriptions, environment flags and entry points:

```bash
pip install -r requirements.txt
python code/common/test_graph_refine.py
python code/rq1/batch_experiment.py --variant b --tasks data/swebench_lite_300_tasks.txt
```

## 5. Scope

The artifact is intended for inspecting the prompts, the deterministic rules, the code, and the
reported main and ablation result summaries. Exact model outputs may vary across time because the
pipeline relies on hosted LLM APIs. Per-task annotation records and exploratory extension tables
are not part of this package.

## 6. Citation

```bibtex
@article{tracerepair2026,
  title  = {Traceability in the Generation Loop: Relational Modeling and Feedback Revision for
            Repository-Level Code Generation},
  author = {Anonymous},
  year   = {2026},
  note   = {Submitted for review}
}
```
