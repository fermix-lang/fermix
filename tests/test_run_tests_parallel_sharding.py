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

from run_tests_parallel import shard_modules


class TestRunTestsParallelSharding(unittest.TestCase):
    def test_sharding_covers_all_items_disjointly(self) -> None:
        items = [f"test_mod_{i:02d}" for i in range(19)]
        for shard_count in (1, 2, 3, 4):
            shards = [shard_modules(items, idx, shard_count) for idx in range(1, shard_count + 1)]
            seen: list[str] = []
            for s_idx, shard in enumerate(shards, start=1):
                expected = [m for i, m in enumerate(items) if i % shard_count == s_idx - 1]
                self.assertEqual(shard, expected)
                seen.extend(shard)
            # Zero overlap and zero drops
            self.assertEqual(len(seen), len(items))
            self.assertEqual(set(seen), set(items))

    def test_sharding_handles_more_shards_than_modules(self) -> None:
        items = ["test_alpha", "test_beta"]
        shards = [shard_modules(items, idx, 4) for idx in range(1, 5)]
        self.assertEqual(shards, [["test_alpha"], ["test_beta"], [], []])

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

        # No job-level `if:` on required jobs or test-shards-ubuntu.
        for job_id in ("governance-and-lint", "test-shards-ubuntu", "lean-triple-check", "test-matrix"):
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

        # Every actions/cache usage must be SHA-pinned.
        cache_uses = re.findall(r"uses:\s*(actions/cache@\S+)", ci_text)
        self.assertGreaterEqual(len(cache_uses), 4)
        for ref in cache_uses:
            self.assertRegex(ref, r"^actions/cache@[0-9a-f]{40}$", f"Unpinned actions/cache ref: {ref}")


if __name__ == "__main__":
    unittest.main()
