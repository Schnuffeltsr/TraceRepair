# -*- coding: utf-8 -*-
"""Official SWE-bench log grader invoked by batch_experiment.py.

Usage:
    python code/rq1/official_grade.py <rundir>

Reads:
    <rundir>/instance.json
    <rundir>/eval/patch.diff
    <rundir>/eval/docker_run.log

Prints a single-line JSON verdict to stdout using the official SWE-bench
`make_test_spec` and `get_eval_report` grading path (FAIL_TO_PASS + PASS_TO_PASS).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def grade_run(rundir: Path) -> dict:
    inst_path = rundir / "instance.json"
    patch_path = rundir / "eval" / "patch.diff"
    log_path = rundir / "eval" / "docker_run.log"

    inst = json.loads(inst_path.read_text(encoding="utf-8"))
    for k in ("FAIL_TO_PASS", "PASS_TO_PASS"):
        if isinstance(inst.get(k), str):
            inst[k] = json.loads(inst[k])

    instance_id = inst["instance_id"]
    patch_text = patch_path.read_text(encoding="utf-8", errors="replace") if patch_path.exists() else ""
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""

    if not patch_text.strip():
        return {
            "instance_id": instance_id,
            "patch_exists": False,
            "patch_successfully_applied": False,
            "fail_to_pass": {"success": 0, "failure": len(inst.get("FAIL_TO_PASS") or [])},
            "pass_to_pass": {"success": 0, "failure": len(inst.get("PASS_TO_PASS") or [])},
            "failed_tests": [],
            "resolved": False,
        }

    from swebench.harness.grading import get_eval_report
    from swebench.harness.test_spec.test_spec import make_test_spec

    spec = make_test_spec(inst)
    prediction = {
        "instance_id": instance_id,
        "model_patch": patch_text,
        "model_name_or_path": "trace-repair",
    }
    report_map = get_eval_report(
        test_spec=spec,
        prediction=prediction,
        test_log_path=str(log_path),
        include_tests_status=True,
    )
    entry = report_map.get(instance_id, {})
    tests_status = entry.get("tests_status") or {}
    f2p = tests_status.get("FAIL_TO_PASS") or {}
    p2p = tests_status.get("PASS_TO_PASS") or {}

    f2p_succ = len(f2p.get("success") or [])
    f2p_fail = len(f2p.get("failure") or [])
    p2p_succ = len(p2p.get("success") or [])
    p2p_fail = len(p2p.get("failure") or [])
    failed_tests = list(f2p.get("failure") or []) + list(p2p.get("failure") or [])

    applied = bool(entry.get("patch_successfully_applied"))
    if not applied and any(tag in log_text for tag in ("APPLY_OK_git_apply", "APPLY_OK_3way", "APPLY_OK_reject", "APPLY_OK_fuzz5")):
        applied = True

    return {
        "instance_id": instance_id,
        "patch_exists": True,
        "patch_successfully_applied": applied,
        "fail_to_pass": {"success": f2p_succ, "failure": f2p_fail},
        "pass_to_pass": {"success": p2p_succ, "failure": p2p_fail},
        "failed_tests": failed_tests,
        "resolved": bool(entry.get("resolved", False)),
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python official_grade.py <rundir>", file=sys.stderr)
        sys.exit(2)
    verdict = grade_run(Path(sys.argv[1]).resolve())
    print(json.dumps(verdict, ensure_ascii=False))


if __name__ == "__main__":
    main()
