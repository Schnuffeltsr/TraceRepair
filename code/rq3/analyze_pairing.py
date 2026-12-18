# -*- coding: utf-8 -*-
"""Paired statistical analysis and failure attribution for TRACE-REPAIR runs.

Computes strictly consistent paired 2x2 contingency tables and exact two-sided
McNemar tests separately for BOTH primary (`resolved`) and auxiliary
(`F2P full pass`) outcomes under an intention-to-treat (ITT) denominator.

Usage:
    python code/rq3/analyze_pairing.py --runs work/runs [--reference baseline]
"""
from __future__ import annotations

import argparse
import json
import sys
from math import comb
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNS = REPO_ROOT / "work" / "runs"

ENV_SENSITIVE = (
    "timeout",
    "httpbin",
    "proxy",
    "netrc",
    "network",
    "socket",
    "ssl",
    "connect",
    "stream",
    "encoding",
    "mixed_case_scheme",
)


def classify(failed_tests: list[str]) -> str:
    if not failed_tests:
        return "none"
    low = [t.lower() for t in failed_tests]
    env = [t for t in low if any(k in t for k in ENV_SENSITIVE)]
    if len(env) == len(low):
        return "env-only"
    if env:
        return "mixed"
    return "logic"


def load_rows(runs: Path) -> list[dict]:
    rows = []
    if not runs.exists():
        return rows
    for vdir in sorted(p for p in runs.glob("*") if p.is_dir()):
        for idir in sorted(p for p in vdir.glob("*") if p.is_dir()):
            rep = idir / "eval" / "report.json"
            meta = idir / "eval" / "meta.json"
            if not rep.exists():
                continue
            r = json.loads(rep.read_text(encoding="utf-8"))
            m = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
            stats = {}
            res = next((idir / "gen" / "out").rglob("final_result_*.json"), None) if (idir / "gen").exists() else None
            if res and res.exists():
                try:
                    stats = json.loads(res.read_text(encoding="utf-8")).get("graph_refine_stats") or {}
                except Exception:
                    stats = {}
            rows.append(
                {
                    "instance": idir.name,
                    "variant": vdir.name,
                    "patch_chars": m.get("patch_chars", 0),
                    "gen_seconds": m.get("gen_seconds"),
                    "model": m.get("model", ""),
                    "applied": bool(r.get("patch_successfully_applied")),
                    "f2p_succ": (r.get("fail_to_pass") or {}).get("success", 0),
                    "f2p_fail": (r.get("fail_to_pass") or {}).get("failure", 0),
                    "p2p_succ": (r.get("pass_to_pass") or {}).get("success", 0),
                    "p2p_fail": (r.get("pass_to_pass") or {}).get("failure", 0),
                    "resolved": bool(r.get("resolved")),
                    "failed_tests": r.get("failed_tests", []),
                    "refine": bool(stats),
                    "patch_edges": (stats.get("patch_graph") or {}).get("edges_before"),
                    "patch_edges_after": (stats.get("patch_graph") or {}).get("edges_after"),
                    "cycles": (stats.get("patch_graph") or {}).get("cycles_removed"),
                    "redundant": (stats.get("patch_graph") or {}).get("redundant_edges_removed"),
                    "coverage": stats.get("coverage") or {},
                }
            )
    return rows


def mcnemar_exact_two_sided(b: int, c: int) -> float:
    n_disc = b + c
    if n_disc == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, sum(comb(n_disc, i) for i in range(0, k + 1)) / (2 ** n_disc) * 2)


def paired_table(insts: list[str], by: dict, ref: str, alt: str, predicate) -> dict:
    """Build a strictly consistent paired 2x2 table over shared instances."""
    both = ref_only = alt_only = neither = 0
    for i in insts:
        r_rec, a_rec = by.get((i, ref)), by.get((i, alt))
        if not r_rec or not a_rec:
            continue
        r_ok, a_ok = bool(predicate(r_rec)), bool(predicate(a_rec))
        if r_ok and a_ok:
            both += 1
        elif r_ok:
            ref_only += 1
        elif a_ok:
            alt_only += 1
        else:
            neither += 1
    n = both + ref_only + alt_only + neither
    ref_total = both + ref_only
    alt_total = both + alt_only
    assert ref_total == both + ref_only
    assert alt_total == both + alt_only
    assert n == both + ref_only + alt_only + neither
    or_val = (ref_only / alt_only) if alt_only > 0 else (float("inf") if ref_only > 0 else 1.0)
    return {
        "n": n,
        "ref_total": ref_total,
        "alt_total": alt_total,
        "both": both,
        "ref_only": ref_only,
        "alt_only": alt_only,
        "neither": neither,
        "odds_ratio": or_val,
        "p_value": mcnemar_exact_two_sided(ref_only, alt_only),
    }


def is_f2p_full(r: dict) -> bool:
    return r["f2p_fail"] == 0 and (r["f2p_succ"] + r["f2p_fail"]) > 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Paired McNemar analysis over graded TRACE-REPAIR runs.")
    ap.add_argument("--runs", default=str(DEFAULT_RUNS), help="Path to runs directory")
    ap.add_argument("--reference", default="baseline", help="Reference variant name (default: baseline)")
    args = ap.parse_args()

    runs = Path(args.runs).resolve()
    rows = load_rows(runs)
    by = {(r["instance"], r["variant"]): r for r in rows}
    insts = sorted({r["instance"] for r in rows})
    ref = args.reference

    lines: list[str] = [
        f"# Paired Analysis (reference: {ref})",
        "",
        f"Records: {len(rows)} | Unique instances: {len(insts)}",
        "",
    ]

    def agg(variant: str) -> dict:
        rs = [r for r in rows if r["variant"] == variant]
        n = len(rs)
        if not n:
            return {}
        return {
            "n": n,
            "applied": sum(r["applied"] for r in rs),
            "f2p_full": sum(1 for r in rs if is_f2p_full(r)),
            "resolved": sum(r["resolved"] for r in rs),
            "mean_p2p_ratio": round(sum(r["p2p_succ"] / max(1, r["p2p_succ"] + r["p2p_fail"]) for r in rs) / n, 4),
            "mean_f2p_ratio": round(sum(r["f2p_succ"] / max(1, r["f2p_succ"] + r["f2p_fail"]) for r in rs) / n, 4),
            "env_only": sum(1 for r in rs if classify(r["failed_tests"]) == "env-only"),
            "logic": sum(1 for r in rs if classify(r["failed_tests"]) == "logic"),
        }

    lines += [
        "## Variant Summary (ITT)",
        "",
        "| Variant | Tasks | Applied | F2P Full | Resolved | Pass@1 | Mean F2P | Mean P2P | Env-Only Fail | Logic Fail |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for v in sorted({r["variant"] for r in rows}):
        s = agg(v)
        if s:
            rate = s["resolved"] / s["n"] * 100.0
            lines.append(
                f"| {v} | {s['n']} | {s['applied']}/{s['n']} | {s['f2p_full']}/{s['n']} | "
                f"{s['resolved']}/{s['n']} | {rate:.2f}% | {s['mean_f2p_ratio']} | {s['mean_p2p_ratio']} | "
                f"{s['env_only']} | {s['logic']} |"
            )
    lines.append("")

    others = sorted({r["variant"] for r in rows} - {ref})
    for v in others:
        for metric_name, pred in (("resolved", lambda r: r["resolved"]), ("F2P full pass", is_f2p_full)):
            t = paired_table(insts, by, ref, v, pred)
            if t["n"] == 0:
                continue
            or_str = "inf" if t["odds_ratio"] == float("inf") else f"{t['odds_ratio']:.2f}"
            lines += [
                f"## Paired Contingency Table: `{ref}` vs `{v}` — **{metric_name}** (n={t['n']})",
                "",
                f"- Totals: `{ref}` = {t['ref_total']}/{t['n']} | `{v}` = {t['alt_total']}/{t['n']}",
                f"- 2x2 counts: both={t['both']}, `{ref}`-only (b)={t['ref_only']}, `{v}`-only (c)={t['alt_only']}, neither={t['neither']}",
                f"- Exact McNemar two-sided p = {t['p_value']:.4f} | OR (b/c) = {or_str}",
                "",
            ]

    out = runs / "pairing_analysis.md"
    runs.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:40]))
    print(f"\nReport written to {out}")


if __name__ == "__main__":
    main()
