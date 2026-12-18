# -*- coding: utf-8 -*-
"""Batch driver for TRACE-REPAIR variants and ablations with official SWE-bench grading.

Usage:
    python code/rq1/batch_experiment.py --variant b --tasks data/swebench_lite_300_tasks.txt
    python code/rq1/batch_experiment.py --variants baseline,b --tasks data/subset_20_tasks.txt
    python code/rq1/batch_experiment.py --instances psf__requests-2317 --variants baseline,b
    python code/rq1/batch_experiment.py --summary-only

Configuration via environment variables (no credentials are hardcoded):
    TRACE_API_KEY     OpenAI-compatible API key (required for generation)
    TRACE_BASE_URL    Optional OpenAI-compatible base URL
    TRACE_MODEL       Model name override (optional; otherwise pipeline defaults apply)
    TRACE_WORK_DIR    Working directory for runs/repos/datasets (default: <repo>/work)
    TRACE_EVAL_PYTHON Python executable with swebench installed (default: current Python)
    HTTP_PROXY / HTTPS_PROXY  Optional proxy settings for git / Docker / API calls

Directory layout under <TRACE_WORK_DIR>/runs/<variant>/<instance_id>/:
    instance.json        SWE-bench instance metadata
    gen/                 Pipeline outputs (final_result_*.json, logs)
    eval/patch.diff      Candidate patch submitted for grading
    eval/eval.sh         Official SWE-bench eval script
    eval/docker_run.log  Container execution log (ASCII-normalized)
    eval/report.json     Official grader verdict (written for every task under ITT)
    eval/meta.json       Runtime metadata
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

RQ1_DIR = Path(__file__).resolve().parent
CODE_DIR = RQ1_DIR.parent
COMMON_DIR = CODE_DIR / "common"
REPO_ROOT = CODE_DIR.parent
for _p in (str(RQ1_DIR), str(COMMON_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

WORK_DIR = Path(os.environ.get("TRACE_WORK_DIR", str(REPO_ROOT / "work")))
RUNS = WORK_DIR / "runs"
EVAL_PYTHON = os.environ.get("TRACE_EVAL_PYTHON", sys.executable)
DATASET = WORK_DIR / "swe_lite_test.parquet"
GRADER_SCRIPT = RQ1_DIR / "official_grade.py"

BASE_PIPELINE = RQ1_DIR / "trace_repair_b.py"
MF_PIPELINE = WORK_DIR / "trace_repair_mf.py"

# Variant definitions: script path + environment flags (single source of truth)
VARIANT_CONFIGS: dict[str, tuple[Path, dict[str, str]]] = {
    "baseline": (BASE_PIPELINE, {"TRACE_GRAPH_REFINE": "0", "TRACE_USE_ALIAS": "0"}),
    "b": (BASE_PIPELINE, {"TRACE_GRAPH_REFINE": "1", "TRACE_USE_ALIAS": "0"}),
    "b2": (BASE_PIPELINE, {"TRACE_GRAPH_REFINE": "1", "TRACE_USE_ALIAS": "1"}),
    "reextract": (BASE_PIPELINE, {"TRACE_GRAPH_REFINE": "1", "TRACE_REEXTRACT_ON_RETRY": "1"}),
    "wo_issue": (BASE_PIPELINE, {"TRACE_GRAPH_REFINE": "1", "TRACE_USE_ISSUE_GRAPH": "0"}),
    "wo_patch": (BASE_PIPELINE, {"TRACE_GRAPH_REFINE": "1", "TRACE_USE_PATCH_GRAPH": "0"}),
    "wo_mapping": (BASE_PIPELINE, {"TRACE_GRAPH_REFINE": "1", "TRACE_USE_MAPPING": "0"}),
    "mf": (MF_PIPELINE, {"TRACE_GRAPH_REFINE": "0", "TRACE_MF": "1"}),
}

PILOT = ["psf__requests-1963", "psf__requests-2148", "psf__requests-2317", "psf__requests-2674"]


def read_channel_from_env() -> dict[str, str]:
    """Read API configuration strictly from environment variables."""
    api_key = os.environ.get("TRACE_API_KEY", "").strip()
    base_url = os.environ.get("TRACE_BASE_URL", "").strip()
    model = os.environ.get("TRACE_MODEL", "").strip()
    if not api_key:
        raise RuntimeError(
            "TRACE_API_KEY environment variable is required to run generation. "
            "Export TRACE_API_KEY (and optionally TRACE_BASE_URL / TRACE_MODEL)."
        )
    ch = {"TRACE_API_KEY": api_key}
    if base_url:
        ch["TRACE_BASE_URL"] = base_url
    if model:
        ch["TRACE_MODEL"] = model
    return ch


def sh(args, env=None, cwd=None, log=None, timeout=None):
    e = dict(os.environ)
    e.update(env or {})
    work_cwd = str(cwd or WORK_DIR)
    Path(work_cwd).mkdir(parents=True, exist_ok=True)
    if log:
        with open(log, "a", encoding="utf-8", errors="replace") as fh:
            p = subprocess.run(
                args, cwd=work_cwd, env=e, stdout=fh, stderr=subprocess.STDOUT, timeout=timeout
            )
        return p.returncode, ""
    p = subprocess.run(
        args,
        cwd=work_cwd,
        env=e,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def load_task_ids(tasks_file: str) -> list[str]:
    """Read instance IDs from a task-list text file, ignoring blank lines and '#' comments."""
    path = Path(tasks_file)
    if not path.is_file():
        alt = REPO_ROOT / tasks_file
        if alt.is_file():
            path = alt
        else:
            raise FileNotFoundError(f"Task list file not found: {tasks_file}")
    ids: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            ids.append(line)
    return ids


def load_instances() -> dict:
    import pandas as pd

    if DATASET.is_file():
        df = pd.read_parquet(DATASET)
        return {
            r["instance_id"]: {
                k: (v if not hasattr(v, "tolist") else v.tolist()) for k, v in r.items()
            }
            for _, r in df.iterrows()
        }
    try:
        from datasets import load_dataset
    except Exception as exc:
        raise FileNotFoundError(
            f"Dataset parquet not found at {DATASET} and HuggingFace datasets is unavailable."
        ) from exc
    ds = load_dataset("princeton-nlp/SWE-bench_Lite", split="test")
    return {row["instance_id"]: dict(row) for row in ds}


def _rmtree_hard(p: Path) -> None:
    shutil.rmtree(p, ignore_errors=True)
    if p.exists() and sys.platform.startswith("win"):
        subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", str(p)], capture_output=True)


def ensure_repo(inst: dict, log: Path, base: Path) -> bool:
    """Maintain an isolated checkout per instance so concurrent workers do not collide."""
    short = inst["repo"].split("/")[-1]
    base.mkdir(parents=True, exist_ok=True)
    repo = base / short

    if (repo / ".git").exists():
        for lock in ("index.lock", "HEAD.lock"):
            lp = repo / ".git" / lock
            if lp.exists():
                lp.unlink(missing_ok=True)
        rc, _ = sh(
            ["git", "-c", "safe.directory=*", "reset", "--hard", inst["base_commit"]],
            cwd=repo,
            log=log,
        )
        sh(["git", "-c", "safe.directory=*", "clean", "-fdq"], cwd=repo, log=log)
        if rc == 0:
            return True
        _rmtree_hard(repo)

    if repo.exists():
        _rmtree_hard(repo)
    clone_cmd = ["git"]
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")
    if proxy:
        clone_cmd += ["-c", f"http.proxy={proxy}"]
    clone_cmd += ["clone", "--quiet", f"https://github.com/{inst['repo']}.git", str(repo)]
    rc, _ = sh(clone_cmd, log=log, timeout=1800)
    if rc != 0:
        return False
    sh(["git", "checkout", "-q", inst["base_commit"]], cwd=repo, log=log)
    return True


def write_itt_failure_report(rundir: Path, inst_id: str, variant: str, reason: str) -> dict:
    """Record an explicit unresolved verdict so ITT denominators never drop failed tasks."""
    ed = rundir / "eval"
    ed.mkdir(parents=True, exist_ok=True)
    verdict = {
        "instance_id": inst_id,
        "variant": variant,
        "patch_exists": False,
        "patch_successfully_applied": False,
        "fail_to_pass": {"success": 0, "failure": 0},
        "pass_to_pass": {"success": 0, "failure": 0},
        "failed_tests": [],
        "resolved": False,
        "reason": reason,
    }
    (ed / "report.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")
    return verdict


def gen_one(inst_id: str, variant: str, inst: dict, channel: dict[str, str], use_stub_eval: bool) -> dict:
    if variant not in VARIANT_CONFIGS:
        raise ValueError(f"Unknown variant '{variant}'. Available: {sorted(VARIANT_CONFIGS)}")
    script_path, extra_flags = VARIANT_CONFIGS[variant]
    if not script_path.is_file():
        raise FileNotFoundError(
            f"Pipeline script for variant '{variant}' not found at {script_path}. "
            "Generate the variant script before running it."
        )

    rundir = RUNS / variant / inst_id
    (rundir / "gen").mkdir(parents=True, exist_ok=True)
    (rundir / "eval").mkdir(parents=True, exist_ok=True)
    (rundir / "instance.json").write_text(
        json.dumps(inst, ensure_ascii=False, default=str), encoding="utf-8"
    )
    log = rundir / "gen" / "pipeline.log"
    t0 = time.time()

    inst_base = WORK_DIR / "repos_inst" / inst_id
    env = dict(channel)
    env.update(extra_flags)
    env.update(
        {
            "TRACE_INSTANCE": inst_id,
            "TRACE_WORK_DIR": str(WORK_DIR),
            "TRACE_OUT_DIR": str(rundir / "gen" / "out"),
            "TRACE_REPO_BASE": str(inst_base),
            "TRACE_PARQUET": str(DATASET),
            "TRACE_MAX_RETRIES": os.environ.get("TRACE_MAX_RETRIES", "1"),
            "TRACE_EVAL_STUB": "1" if use_stub_eval else "0",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
    )

    if not ensure_repo(inst, log, inst_base):
        write_itt_failure_report(rundir, inst_id, variant, "repository checkout failed")
        return {"instance": inst_id, "variant": variant, "gen_ok": False, "patch_chars": 0, "reason": "repo"}

    rc, _ = sh([sys.executable, str(script_path)], env=env, log=log, timeout=5400)
    res = next((rundir / "gen" / "out").rglob(f"final_result_{inst_id.replace('/', '_')}.json"), None)
    patch = ""
    if res and res.exists():
        patch = json.loads(res.read_text(encoding="utf-8")).get("generated_patch", "") or ""

    (rundir / "eval" / "patch.diff").write_text(patch, encoding="utf-8", newline="\n")
    meta = {
        "instance": inst_id,
        "variant": variant,
        "pipeline_exit": rc,
        "patch_chars": len(patch),
        "gen_seconds": round(time.time() - t0, 1),
        "base_url": channel.get("TRACE_BASE_URL", "default"),
        "model": channel.get("TRACE_MODEL", "pipeline-default"),
        "flags": extra_flags,
    }
    (rundir / "eval" / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[gen] {variant:10} {inst_id:26} exit={rc} patch={len(patch)}B {meta['gen_seconds']}s")
    if not patch.strip():
        write_itt_failure_report(rundir, inst_id, variant, "no valid patch generated")
    return meta


PURGE_IMAGE = False
DISK_MIN_GB = 30.0
DISK_TARGET_GB = 45.0


def purge_image_if_done(inst_id: str, img: str) -> None:
    if not PURGE_IMAGE or not img:
        return
    variants = [p.name for p in RUNS.iterdir() if p.is_dir() and (p / inst_id).is_dir()]
    if not variants:
        return
    pending = [v for v in variants if not (RUNS / v / inst_id / "eval" / "report.json").exists()]
    if pending:
        return
    try:
        r = subprocess.run(["docker", "rmi", img], capture_output=True, text=True, timeout=600)
        print(f"[purge] {inst_id:26} {'removed' if r.returncode == 0 else 'skip'} {img.split('/')[-1][:40]}")
    except Exception as e:
        print(f"[purge] failed: {e}")


def disk_free_gb(path: Path) -> float:
    try:
        target = path if path.exists() else Path.cwd()
        return shutil.disk_usage(str(target)).free / 1e9
    except Exception:
        return -1.0


def disk_guard(log_label: str = "") -> bool:
    free = disk_free_gb(WORK_DIR)
    if free < 0 or free >= DISK_TARGET_GB:
        return True
    print(f"[disk] {log_label} free {free:.1f} GB < {DISK_TARGET_GB} GB; pruning unused Docker images...")
    subprocess.run(["docker", "system", "prune", "-f"], capture_output=True, text=True, timeout=1800)
    free = disk_free_gb(WORK_DIR)
    if free < DISK_MIN_GB:
        print(f"[disk] still below {DISK_MIN_GB} GB; stopping image pulls.")
        return False
    return True


def import_smoke(ed: Path, img: str, modules: list[str], log_path: Path) -> dict:
    if not modules:
        return {"status": "skipped"}
    mods = " ".join(m for m in modules)
    inner = (
        "cd /testbed && git config --global --add safe.directory /testbed && "
        "(git apply --verbose /work/patch.diff 2>/dev/null || "
        "patch --batch --forward --fuzz=5 -p1 -i /work/patch.diff >/dev/null 2>&1) ; "
        'python -c "import ' + mods + '" 2>&1 | tail -20'
    )
    p = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{ed}:/work", "-w", "/testbed", img, "bash", "-lc", inner],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    log_path.write_text(out, encoding="utf-8", errors="replace")
    cls = "ok"
    for key, tag in (
        ("ModuleNotFoundError", "module-not-found"),
        ("ImportError", "import-error"),
        ("NameError", "name-error"),
        ("SyntaxError", "syntax-error"),
        ("IndentationError", "syntax-error"),
    ):
        if key in out:
            cls = tag
            break
    if p.returncode != 0 and cls == "ok":
        cls = "import-failed"
    return {"status": cls, "modules": modules, "returncode": p.returncode, "tail": out[-400:]}


def eval_one(inst_id: str, variant: str, inst: dict) -> dict:
    rundir = RUNS / variant / inst_id
    ed = rundir / "eval"
    helper = WORK_DIR / "_make_eval_sh.py"
    helper.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "from swebench.harness.test_spec.test_spec import make_test_spec\n"
        "inst = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))\n"
        "for k in ('FAIL_TO_PASS', 'PASS_TO_PASS'):\n"
        "    if isinstance(inst.get(k), str):\n"
        "        inst[k] = json.loads(inst[k])\n"
        "spec = make_test_spec(inst)\n"
        "Path(sys.argv[2]).write_text(spec.eval_script, encoding='utf-8', newline='\\n')\n"
        "print(spec.instance_image_key)\n",
        encoding="utf-8",
    )
    rc, out = sh([EVAL_PYTHON, str(helper), str(rundir / "instance.json"), str(ed / "eval.sh")])
    if rc != 0:
        return write_itt_failure_report(rundir, inst_id, variant, f"make_test_spec failed: {out[-200:]}")
    img = inst.get("image") or (out.strip().splitlines()[-1] if out.strip() else "")

    (ed / "run.sh").write_text(
        "#!/bin/bash\nset -uxo pipefail\nexport LANG=C.UTF-8\ncd /testbed\n"
        "git config --global --add safe.directory /testbed\n"
        "git checkout -- . 2>/dev/null || true\ngit clean -fdq 2>/dev/null || true\n"
        "echo '===== APPLY MODEL PATCH ====='\n"
        "if git apply --verbose /work/patch.diff; then echo APPLY_OK_git_apply\n"
        "elif git apply --verbose --3way /work/patch.diff; then echo APPLY_OK_3way\n"
        "elif git apply --verbose --reject /work/patch.diff; then echo APPLY_OK_reject\n"
        "elif patch --batch --forward --fuzz=5 -p1 -i /work/patch.diff; then echo APPLY_OK_fuzz5\n"
        "else echo APPLY_FAIL; fi\n"
        "echo '===== RUN OFFICIAL EVAL SCRIPT ====='\nbash /work/eval.sh\necho '===== DONE ====='\n",
        encoding="utf-8",
        newline="\n",
    )
    if not disk_guard(f"{variant}/{inst_id}"):
        return write_itt_failure_report(rundir, inst_id, variant, "disk guard: not enough free space")

    sh(["docker", "pull", "--quiet", img], log=str(ed / "pull.log"), timeout=1800)

    smoke = {"status": "skipped"}
    try:
        import multifile_min as _mf

        mods = _mf.import_smoke_targets((ed / "patch.diff").read_text(encoding="utf-8", errors="replace"))
        smoke = import_smoke(ed, img, mods, ed / "import_smoke.log")
    except Exception as _e:
        smoke = {"status": "error", "error": str(_e)[:200]}

    t0 = time.time()
    raw = ed / "docker_run.raw"
    docker_cmd = ["docker", "run", "--rm"]
    docker_net = os.environ.get("TRACE_DOCKER_NETWORK", "").strip()
    if docker_net:
        docker_cmd += ["--network", docker_net]
    httpbin_url = os.environ.get("TRACE_HTTPBIN_URL", "").strip()
    if httpbin_url:
        docker_cmd += ["-e", f"HTTPBIN_URL={httpbin_url}"]
    docker_cmd += ["-v", f"{ed}:/work", "-w", "/testbed", img, "bash", "/work/run.sh"]
    sh(docker_cmd, log=str(raw), timeout=3600)

    b = raw.read_bytes() if raw.exists() else b""
    t = b.decode("utf-16", "replace") if b[:2] in (b"\xff\xfe", b"\xfe\xff") else b.decode("utf-8", "replace")
    (ed / "docker_run.log").write_text(
        "".join(c if ord(c) < 128 else "?" for c in t).replace("\r\n", "\n"),
        encoding="ascii",
        newline="\n",
    )
    rc, out = sh([EVAL_PYTHON, str(GRADER_SCRIPT), str(rundir)])
    try:
        verdict = json.loads(out.strip().splitlines()[-1])
    except Exception:
        verdict = {
            "instance_id": inst_id,
            "patch_exists": True,
            "patch_successfully_applied": False,
            "resolved": False,
            "error": out[-200:],
        }
    verdict.update(
        {"variant": variant, "eval_seconds": round(time.time() - t0, 1), "image": img, "import_smoke": smoke}
    )
    try:
        _, dig = sh(["docker", "image", "inspect", "--format", "{{index .RepoDigests 0}}", img])
        verdict["image_digest"] = dig.strip()[:120]
        if DATASET.is_file():
            verdict["dataset_sha256_16"] = hashlib.sha256(DATASET.read_bytes()).hexdigest()[:16]
    except Exception:
        pass
    (ed / "report.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")
    purge_image_if_done(inst_id, img)
    print(
        f"[eval] {variant:10} {inst_id:26} applied={verdict.get('patch_successfully_applied')} "
        f"f2p={verdict.get('fail_to_pass')} p2p={verdict.get('pass_to_pass')} "
        f"resolved={verdict.get('resolved')}"
    )
    return verdict


def _graph_stats(idir: Path) -> dict:
    res = next((idir / "gen" / "out").rglob("final_result_*.json"), None) if (idir / "gen").exists() else None
    if not res or not res.exists():
        return {}
    try:
        d = json.loads(res.read_text(encoding="utf-8"))
    except Exception:
        return {}
    st = d.get("graph_refine_stats") or {}
    pg = st.get("patch_graph") or {}
    ig = st.get("issue_graph") or {}
    cov = st.get("coverage") or {}
    return {
        "refine": bool(d.get("graph_refine_enabled")),
        "issue_edges": f"{ig.get('edges_before')}->{ig.get('edges_after')}" if ig else "",
        "patch_edges": f"{pg.get('edges_before')}->{pg.get('edges_after')}" if pg else "",
        "cycles": pg.get("cycles_removed", ""),
        "redundant": pg.get("redundant_edges_removed", ""),
        "coverage": ",".join(f"{k}:{v}" for k, v in sorted(cov.items())) if cov else "",
    }


def summarize() -> None:
    rows = []
    if not RUNS.exists():
        print(f"No runs directory found at {RUNS}")
        return
    for vdir in sorted(RUNS.glob("*")):
        if not vdir.is_dir():
            continue
        for idir in sorted(vdir.glob("*")):
            rep = idir / "eval" / "report.json"
            meta = idir / "eval" / "meta.json"
            if not rep.exists():
                continue
            r = json.loads(rep.read_text(encoding="utf-8"))
            m = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
            g = _graph_stats(idir)
            f2p_d = r.get("fail_to_pass") or {}
            p2p_d = r.get("pass_to_pass") or {}
            rows.append(
                {
                    "instance": idir.name,
                    "variant": vdir.name,
                    "patch_chars": m.get("patch_chars", 0),
                    "applied": bool(r.get("patch_successfully_applied")),
                    "f2p": f"{f2p_d.get('success', 0)}/{sum(f2p_d.values())}" if f2p_d else "-",
                    "p2p": f"{p2p_d.get('success', 0)}/{sum(p2p_d.values())}" if p2p_d else "-",
                    "resolved": bool(r.get("resolved")),
                    "gen_seconds": m.get("gen_seconds"),
                    "model": m.get("model", ""),
                    **g,
                }
            )
    (RUNS / "summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    def agg(variant: str) -> str:
        vals = [r for r in rows if r["variant"] == variant]
        if not vals:
            return "-"
        n = len(vals)
        applied = sum(1 for r in vals if r["applied"])
        res = sum(1 for r in vals if r["resolved"])
        f2p_full = sum(
            1
            for r in vals
            if r["f2p"] != "-"
            and r["f2p"].split("/")[-1] not in ("0", "")
            and r["f2p"].split("/")[0] == r["f2p"].split("/")[-1]
        )
        return f"n={n} (ITT) | applied {applied}/{n} | F2P full {f2p_full}/{n} | resolved {res}/{n} ({res/n*100:.2f}%)"

    lines = [
        "# Batch Evaluation Summary (ITT)",
        "",
        f"Total records: {len(rows)}",
        "",
        "| Instance | Variant | Patch (B) | Applied | F2P | P2P | Resolved | Graph Refine | Cycles/Redundant | Coverage |",
        "|---|---|---:|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['instance']} | {r['variant']} | {r['patch_chars']} | {r['applied']} | "
            f"{r['f2p']} | {r['p2p']} | {r['resolved']} | {r.get('refine', '')} | "
            f"{r.get('cycles', '')}/{r.get('redundant', '')} | {r.get('coverage', '')} |"
        )
    lines += ["", "## Aggregate (ITT)", ""]
    for v in sorted({r["variant"] for r in rows}):
        lines.append(f"- **{v}**: {agg(v)}")
    (RUNS / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[-10:]))


def main() -> None:
    ap = argparse.ArgumentParser(description="Batch runner for TRACE-REPAIR experiments.")
    ap.add_argument("--instances", default="", help="Comma-separated instance_ids")
    ap.add_argument("--tasks", default="", help="Path to task-list .txt file (e.g. data/swebench_lite_300_tasks.txt)")
    ap.add_argument("--variant", default="", help="Single variant name (alias for --variants)")
    ap.add_argument("--variants", default="baseline,b", help=f"Comma-separated variants: {sorted(VARIANT_CONFIGS)}")
    ap.add_argument("--pilot", action="store_true", help="Run the 4-instance pilot list")
    ap.add_argument("--work-dir", default="", help="Working directory for runs/repos (overrides TRACE_WORK_DIR)")
    ap.add_argument("--gen-workers", type=int, default=2)
    ap.add_argument("--eval-workers", type=int, default=3)
    ap.add_argument("--summary-only", action="store_true")
    ap.add_argument("--skip-done", action="store_true", help="Skip (instance, variant) pairs with existing eval/report.json")
    ap.add_argument("--dataset", default="", help="Path to SWE-bench Lite parquet (optional)")
    ap.add_argument("--purge-image", action="store_true", help="Remove Docker image after all variants finish an instance")
    ap.add_argument(
        "--external-eval-only",
        action="store_true",
        help="Run pipeline with TRACE_EVAL_STUB=1 and perform Docker grading only in eval_one (disables inner retry loop)",
    )
    a = ap.parse_args()

    global WORK_DIR, RUNS, DATASET, PURGE_IMAGE, MF_PIPELINE
    if a.work_dir:
        WORK_DIR = Path(a.work_dir).resolve()
        RUNS = WORK_DIR / "runs"
        DATASET = WORK_DIR / "swe_lite_test.parquet"
        MF_PIPELINE = WORK_DIR / "trace_repair_mf.py"
        VARIANT_CONFIGS["mf"] = (MF_PIPELINE, {"TRACE_GRAPH_REFINE": "0", "TRACE_MF": "1"})
    PURGE_IMAGE = bool(a.purge_image)
    if a.dataset:
        DATASET = Path(a.dataset)
    RUNS.mkdir(parents=True, exist_ok=True)
    if a.summary_only:
        summarize()
        return

    insts = load_instances()
    if a.tasks:
        ids = load_task_ids(a.tasks)
    elif a.pilot:
        ids = PILOT
    else:
        ids = [s.strip() for s in a.instances.split(",") if s.strip()]

    variant_arg = a.variant.strip() or a.variants
    variants = [v.strip() for v in variant_arg.split(",") if v.strip()]
    jobs = [(i, v) for v in variants for i in ids if i in insts]
    missing = [i for i in ids if i not in insts]
    if missing:
        print(f"Warning: {len(missing)} requested task(s) not found in dataset (first 5: {missing[:5]})")

    if a.skip_done:
        before = len(jobs)
        jobs = [t for t in jobs if not (RUNS / t[1] / t[0] / "eval" / "report.json").exists()]
        print(f"Skipped {before - len(jobs)} completed pairs")
    print(f"Instances: {len(ids)} | Variants: {variants} | Pending pairs: {len(jobs)}")
    if not jobs:
        summarize()
        return

    channel = read_channel_from_env()
    print(f"API endpoint: {channel.get('TRACE_BASE_URL', 'OpenAI default')} | Model override: {channel.get('TRACE_MODEL', 'none')}")

    with cf.ThreadPoolExecutor(max_workers=a.gen_workers) as ex:
        gen_results = list(
            ex.map(lambda t: gen_one(t[0], t[1], insts[t[0]], channel, a.external_eval_only), jobs)
        )
    ok = {
        (g["instance"], g["variant"])
        for g in gen_results
        if g.get("gen_ok", True) and (g.get("patch_chars") or 0) > 0
    }
    eval_jobs = [t for t in jobs if (t[0], t[1]) in ok]
    skipped = [t for t in jobs if (t[0], t[1]) not in ok]
    for t in skipped:
        print(f"[itt-unresolved] {t[1]:10} {t[0]:26} no valid patch; recorded as unresolved in report.json")
    with cf.ThreadPoolExecutor(max_workers=a.eval_workers) as ex:
        list(ex.map(lambda t: eval_one(t[0], t[1], insts[t[0]]), eval_jobs))
    summarize()


if __name__ == "__main__":
    main()
