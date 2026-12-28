#!/usr/bin/env python3
"""Unit tests for deterministic sharding in `scripts/run_tests_parallel.py` and CI wiring."""

from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from run_tests_parallel import (
    CI_SHARD_BASE_LOAD_4,
    HEAVY_MODULE_WEIGHTS,
    discover_modules,
    module_weight,
    resolve_stage2_opt_flag,
    shard_modules,
)


class TestRunTestsParallelSharding(unittest.TestCase):
    def test_sharding_covers_all_items_disjointly(self) -> None:
        items = [f"test_mod_{i:02d}" for i in range(19)]
        for shard_count in (1, 2, 3, 4):
            shards = [shard_modules(items, idx, shard_count) for idx in range(1, shard_count + 1)]
            seen: list[str] = []
            for shard in shards:
                seen.extend(shard)
            # Zero overlap and zero drops
            self.assertEqual(len(seen), len(items))
            self.assertEqual(set(seen), set(items))
            # Determinism across repeated calls
            shards_again = [shard_modules(items, idx, shard_count) for idx in range(1, shard_count + 1)]
            self.assertEqual(shards, shards_again)

    def test_repo_test_modules_exact_partition_and_balance(self) -> None:
        all_mods = discover_modules(REPO_ROOT / "tests", "test_*.py")
        shards = [shard_modules(all_mods, idx, 4) for idx in range(1, 5)]
        seen: list[str] = []
        loads: list[float] = []
        for idx, shard in enumerate(shards):
            seen.extend(shard)
            total = CI_SHARD_BASE_LOAD_4[idx] + sum(module_weight(m) for m in shard)
            loads.append(total)
        # Exact partition of every discovered test_*.py module
        self.assertEqual(len(seen), len(all_mods))
        self.assertEqual(set(seen), set(all_mods))
        # Shards are pairwise disjoint
        for i in range(len(shards)):
            for j in range(i + 1, len(shards)):
                self.assertEqual(set(shards[i]) & set(shards[j]), set())
        # LPT keeps total estimated load (modules + CI extra gates) tightly balanced
        self.assertLessEqual(max(loads) - min(loads), 5.0, f"Imbalanced shard loads: {loads}")
        # Heavy modules present in the repo are spread across shards
        present_heavy = [m for m in ("test_stage1_c23_codegen_hygiene", "test_hir_cfg_alias_projection", "test_abi_diff") if m in all_mods]
        if len(present_heavy) >= 2:
            owner_shards = {
                m: next(i for i, s in enumerate(shards) if m in s) for m in present_heavy
            }
            self.assertEqual(len(set(owner_shards.values())), len(present_heavy), f"Heavy modules stacked: {owner_shards}")

    def test_lpt_respects_custom_weights_and_base_loads(self) -> None:
        items = ["test_a", "test_b", "test_c", "test_d"]
        weights = {"test_a": 40.0, "test_b": 30.0, "test_c": 10.0, "test_d": 10.0}
        # Shard 1 has a heavy pre-existing gate load, so it should receive fewer heavy modules.
        shards = [
            shard_modules(items, idx, 2, weights=weights, base_loads=(50.0, 0.0))
            for idx in range(1, 3)
        ]
        self.assertNotIn("test_a", shards[0])
        self.assertIn("test_a", shards[1])
        self.assertEqual(set(shards[0]) | set(shards[1]), set(items))
        self.assertEqual(set(shards[0]) & set(shards[1]), set())

        with self.assertRaises(ValueError):
            shard_modules(items, 1, 2, base_loads=(1.0,))

    def test_sharding_handles_more_shards_than_modules(self) -> None:
        items = ["test_alpha", "test_beta"]
        shards = [shard_modules(items, idx, 4) for idx in range(1, 5)]
        self.assertEqual(shards, [["test_alpha"], ["test_beta"], [], []])

    def test_stage2_opt_flag_selection_and_validation(self) -> None:
        self.assertEqual(resolve_stage2_opt_flag({}), "-O2")
        self.assertEqual(resolve_stage2_opt_flag({"CI": "false"}), "-O2")
        self.assertEqual(resolve_stage2_opt_flag({"CI": "true"}), "-O1")
        self.assertEqual(resolve_stage2_opt_flag({"CI": "1"}), "-O1")
        self.assertEqual(resolve_stage2_opt_flag({"CI": "yes"}), "-O1")
        self.assertEqual(resolve_stage2_opt_flag({"CI": "true", "FERMIX_STAGE2_OPT": "-O2"}), "-O2")
        self.assertEqual(resolve_stage2_opt_flag({"FERMIX_STAGE2_OPT": " -Os "}), "-Os")
        for flag in ("-O0", "-O1", "-O2", "-O3", "-Os", "-Oz", "-Og"):
            self.assertEqual(resolve_stage2_opt_flag({"FERMIX_STAGE2_OPT": flag}), flag)
        for bad in ("-O9", "-O2 -g", "-fPIC", "--help", "O1", "-O2;id"):
            with self.assertRaises(ValueError):
                resolve_stage2_opt_flag({"FERMIX_STAGE2_OPT": bad})

    def test_heavy_weights_table_is_positive(self) -> None:
        for mod, weight in HEAVY_MODULE_WEIGHTS.items():
            self.assertTrue(mod.startswith("test_"), f"Unexpected module name: {mod!r}")
            self.assertGreater(weight, 0.0, f"Non-positive weight for {mod!r}")

    def test_sharding_rejects_invalid_arguments(self) -> None:
        items = ["test_a", "test_b"]
        for bad_idx, bad_cnt in ((0, 2), (3, 2), (1, 0), (-1, 1)):
            with self.assertRaises(ValueError):
                shard_modules(items, bad_idx, bad_cnt)

        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "run_tests_parallel.py"), "--shard-index", "4", "--shard-count", "3"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)

    def test_ci_workflow_sharding_and_pinned_cache(self) -> None:
        ci_text = CI_WORKFLOW_PATH.read_text(encoding="utf-8")

        # Required branch-protection job names must stay intact.
        for required_name in (
            "name: CI Manifest Route",
            "name: Governance, Format & Clippy",
            "name: Lean 4.36 Triple-Check Gate",
            "name: Test Matrix (${{ matrix.os }})",
        ):
            self.assertIn(required_name, ci_text)

        # No job-level `if:` on worker jobs (test-matrix aggregator uses `if: always()` to fail closed).
        for job_id in ("governance-and-lint", "test-shards-ubuntu", "lean-triple-check", "test-matrix-core"):
            m = re.search(
                rf"(?m)^  {re.escape(job_id)}:\n(.*?)(?=^  [a-zA-Z0-9_-]+:|\Z)",
                ci_text,
                re.DOTALL,
            )
            self.assertIsNotNone(m, f"Job {job_id!r} not found in ci.yml")
            job_block = m.group(1)
            steps_idx = job_block.find("\n    steps:")
            self.assertGreater(steps_idx, 0)
            self.assertNotRegex(job_block[:steps_idx], r"(?m)^    if:")

        # Sharding wiring in ci.yml (4 parallel shards + offloaded Linux suites)
        self.assertIn("shard: [1, 2, 3, 4]", ci_text)
        self.assertIn('--shard-index "$SHARD_INDEX" --shard-count 4', ci_text)
        self.assertIn("needs: [route, governance-and-lint]", ci_text)
        self.assertIn("Run Stage-1 ABI RC & showcase gates (shard 1/4)", ci_text)
        self.assertIn(
            "Run Stage-1 adversarial stress suite & @flatten asm gate (shard 2/4)",
            ci_text,
        )
        self.assertIn("Run Stage-1 quality gate (shard 3/4)", ci_text)
        self.assertIn("Run standalone fermix-pkg tests (shard 4/4)", ci_text)
        self.assertIn("FERMIX_STAGE2_BIN", ci_text)
        self.assertIn("id: seed-cache-gov", ci_text)
        self.assertNotIn('FERMIX_STAGE2_OPT: "-O2"', ci_text)

        # Every actions/cache usage must be SHA-pinned.
        cache_uses = re.findall(r"uses:\s*(actions/cache@\S+)", ci_text)
        self.assertGreaterEqual(len(cache_uses), 4)
        for ref in cache_uses:
            self.assertRegex(ref, r"^actions/cache@[0-9a-f]{40}$", f"Unpinned actions/cache ref: {ref}")


if __name__ == "__main__":
    unittest.main()
