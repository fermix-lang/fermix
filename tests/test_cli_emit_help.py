"""Tests for `fermix emit --help` output clarity."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from tests._stage1_harness import REPO_ROOT, Stage1TestCase, run_cmd

CLI_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "cli.fmx"
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"


class TestCliEmitHelpText(unittest.TestCase):
    """Static checks for `emit --help` text in `bootstrap/stage1/src/cli.fmx`."""

    def test_emit_help_distinguishes_out_c_and_out_prefix(self) -> None:
        src = CLI_FMX.read_text(encoding="utf-8")
        self.assertIn("Usage: fermix emit [options] <in.fmx> <out.c>", src)
        self.assertIn("fermix emit --lib [options] <in.fmx> <out_prefix>", src)
        self.assertIn("<out_prefix>.h and <out_prefix>.c", src)
        self.assertIn("without appending .c", src)


class TestCliEmitHelpRuntime(Stage1TestCase):
    """Runtime check for `fermix emit --help` against the Stage-1 binary."""

    work_prefix = "fmx_emit_help_"
    need_stage1 = True

    def test_emit_help_output_mentions_out_c_and_out_prefix(self) -> None:
        if not (os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")):
            if SEED_C.is_file() and "<out_prefix>" not in SEED_C.read_text(
                encoding="utf-8", errors="ignore"
            ):
                self.skipTest(
                    "Pre-refresh bootstrap/seed/fermix1.c does not yet include updated emit help; "
                    "pass FERMIX_STAGE1_BIN pointing to a Stage-1 build from src/"
                )
        proc = run_cmd([str(self.stage1), "emit", "--help"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("Usage: fermix emit [options] <in.fmx> <out.c>", out)
        self.assertIn("fermix emit --lib [options] <in.fmx> <out_prefix>", out)
        self.assertIn("<out_prefix>.h and <out_prefix>.c", out)
        self.assertIn("without appending .c", out)


if __name__ == "__main__":
    unittest.main()
