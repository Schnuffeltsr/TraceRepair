# -*- coding: utf-8 -*-
"""Deterministic unit tests for graph refinement, coverage states, clue ranking
and alias normalization.

No LLM API calls or Docker daemon are required.

Usage:
    python code/common/test_graph_refine.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

COMMON_DIR = Path(__file__).resolve().parent
CODE_DIR = COMMON_DIR.parent
RQ3_DIR = CODE_DIR / "rq3"
for _p in (str(COMMON_DIR), str(RQ3_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import networkx as nx
from graph_refine import build_alias, format_for_prompt, issue_coverage, rank_clues, refine_graph
from analyze_pairing import mcnemar_exact_two_sided, paired_table


class TestGraphRefine(unittest.TestCase):
    def test_refine_self_loop_isolated_cycle_and_transitive_reduction(self) -> None:
        G = nx.DiGraph()
        G.add_node("orphan")
        G.add_edge("a", "a")  # self-loop
        G.add_edge("a", "b", weight=2.0)
        G.add_edge("b", "c", weight=2.0)
        G.add_edge("c", "a", weight=0.5)  # weakest edge in cycle -> removed
        G.add_edge("a", "c", weight=1.0)  # redundant transitive edge once c->a removed

        H, stats = refine_graph(G)
        self.assertTrue(nx.is_directed_acyclic_graph(H))
        self.assertEqual(stats["self_loops_removed"], 1)
        self.assertEqual(stats["isolated_removed"], 1)
        self.assertTrue(stats["was_cyclic"])
        self.assertEqual(stats["cycles_removed"], 1)
        self.assertEqual(stats["redundant_edges_removed"], 1)
        self.assertNotIn("orphan", H.nodes())
        self.assertEqual(sorted(H.edges()), [("a", "b"), ("b", "c")])

    def test_four_state_coverage_worked_fixture(self) -> None:
        """Fixture documented in method/coverage_states.md Section 7."""
        G_c = nx.DiGraph()
        G_c.add_edges_from([
            ("read input", "validate"),
            ("validate", "store"),
            ("log", "audit"),
        ])
        E_r = [
            ("read input", "store"),
            ("validate", "store"),
            ("store", "validate"),
            ("ghost", "store"),
        ]

        cov = issue_coverage(E_r, G_c)
        statuses = [r["status"] for r in cov]
        self.assertEqual(statuses, ["PATH", "DIRECT", "UNCOVERED", "NO_NODE"])
        self.assertEqual(cov[0]["hops"], 2)
        self.assertEqual(cov[0]["path"], "read input -> validate -> store")
        self.assertEqual(cov[1]["hops"], 1)
        self.assertIsNone(cov[2]["hops"])
        self.assertIsNone(cov[3]["hops"])

        clues = rank_clues(G_c, E_r, cov, k=10)
        self.assertTrue(len(clues) > 0)
        self.assertTrue(all(c["status"] in ("UNCOVERED", "NO_NODE") for c in clues))
        # UNCOVERED clues must be ordered before NO_NODE clues
        seen_no_node = False
        for c in clues:
            if c["status"] == "NO_NODE":
                seen_no_node = True
            elif seen_no_node:
                self.fail("UNCOVERED clue appeared after NO_NODE clue")

        rendered = format_for_prompt(cov, clues)
        self.assertIn("[Computed coverage of issue relations]", rendered)
        self.assertIn("DIRECT=1, NO_NODE=1, PATH=1, UNCOVERED=1", rendered)
        self.assertIn("[Ranked inspection clues (computed, not model-chosen)]", rendered)

    def test_empty_patch_graph_yields_all_no_node(self) -> None:
        G_c = nx.DiGraph()
        E_r = [("a", "b"), ("b", "c")]
        cov = issue_coverage(E_r, G_c)
        self.assertEqual([r["status"] for r in cov], ["NO_NODE", "NO_NODE"])
        self.assertEqual(rank_clues(G_c, E_r, cov), [])

    def test_alias_map_deterministic_resolution(self) -> None:
        G_c = nx.DiGraph()
        G_c.add_edge("validate_input", "raise_value_error")
        E_r = [("validate", "error")]
        # Exact name matching yields NO_NODE
        cov_exact = issue_coverage(E_r, G_c)
        self.assertEqual(cov_exact[0]["status"], "NO_NODE")
        # Alias map bridges token containment
        alias = build_alias(["validate", "error"], list(G_c.nodes()))
        cov_alias = issue_coverage(E_r, G_c, alias)
        self.assertEqual(cov_alias[0]["status"], "DIRECT")
        self.assertTrue(cov_alias[0]["aliased"])

    def test_paired_table_invariants(self) -> None:
        insts = ["t1", "t2", "t3", "t4", "t5"]
        by = {
            ("t1", "baseline"): {"resolved": True},
            ("t1", "b"): {"resolved": True},
            ("t2", "baseline"): {"resolved": True},
            ("t2", "b"): {"resolved": False},
            ("t3", "baseline"): {"resolved": True},
            ("t3", "b"): {"resolved": False},
            ("t4", "baseline"): {"resolved": True},
            ("t4", "b"): {"resolved": False},
            ("t5", "baseline"): {"resolved": False},
            ("t5", "b"): {"resolved": False},
        }
        t = paired_table(insts, by, "baseline", "b", lambda r: r["resolved"])
        self.assertEqual(t["n"], 5)
        self.assertEqual(t["ref_total"], 4)
        self.assertEqual(t["alt_total"], 1)
        self.assertEqual((t["both"], t["ref_only"], t["alt_only"], t["neither"]), (1, 3, 0, 1))
        self.assertAlmostEqual(t["p_value"], 0.25, places=6)
        self.assertAlmostEqual(mcnemar_exact_two_sided(3, 0), 0.25, places=6)

if __name__ == "__main__":
    unittest.main(verbosity=2)
