# -*- coding: utf-8 -*-
"""Variant builder for deterministic graph processing (B) and alias normalization (B2).

Note: `code/rq1/trace_repair_b.py` integrates both variants directly behind
environment switches:
  - baseline (control): TRACE_GRAPH_REFINE=0
  - B (exact-name):     TRACE_GRAPH_REFINE=1 TRACE_USE_ALIAS=0
  - B2 (alias map):     TRACE_GRAPH_REFINE=1 TRACE_USE_ALIAS=1

This script verifies that the target pipeline already contains these hooks, or
instruments an uninstrumented copy supplied via `--src`.

Usage:
    python code/rq3/make_variant_b.py
    python code/rq3/make_variant_b.py --src path/to/base_pipeline.py --out-dir work
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRC = REPO_ROOT / "code" / "rq1" / "trace_repair_b.py"
DEFAULT_OUT = REPO_ROOT / "work"


def build_variants(src: Path, out_dir: Path) -> None:
    if not src.is_file():
        raise FileNotFoundError(f"Source pipeline not found: {src}")
    text = src.read_text(encoding="utf-8")
    if "from graph_refine import" in text and "TRACE_USE_ALIAS" in text:
        print(
            f"[OK] {src} already integrates deterministic graph processing (TRACE_GRAPH_REFINE) "
            "and alias normalization (TRACE_USE_ALIAS). No separate patched copy is required."
        )
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / "trace_repair_b.py"
    shutil.copy2(src, dst)
    edits: list[str] = []

    def sub(old: str, new: str, label: str, count: int = 1) -> bool:
        nonlocal text
        if old not in text:
            print("!! NOT FOUND:", label)
            return False
        text = text.replace(old, new, count)
        edits.append(label)
        return True

    sub(
        "import functools\nimport builtins",
        """import functools
import builtins

# [B-variant] deterministic graph refinement layer
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_COMMON_DIR = os.path.abspath(os.path.join(_THIS_DIR, '..', 'common'))
for _p in (_THIS_DIR, _COMMON_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    from graph_refine import refine_graph, issue_coverage, rank_clues, format_for_prompt, build_alias
    _HAS_REFINE = True
except Exception as _e:
    _HAS_REFINE = False
    print('graph_refine unavailable:', _e)

GRAPH_REFINE = os.environ.get('TRACE_GRAPH_REFINE', '1') == '1'
USE_ALIAS = os.environ.get('TRACE_USE_ALIAS', '0') == '1'
_REFINE_STATS = {}
""",
        "import + switch",
    )

    dst.write_text(text, encoding="utf-8")
    print(f"written: {dst} ({dst.stat().st_size} B) | edits={len(edits)}: {edits}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build or verify B / B2 graph-refinement pipeline variants.")
    ap.add_argument("--src", default=str(DEFAULT_SRC), help="Source pipeline script")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT), help="Output directory when patching an uninstrumented copy")
    args = ap.parse_args()
    build_variants(Path(args.src).resolve(), Path(args.out_dir).resolve())


if __name__ == "__main__":
    main()
