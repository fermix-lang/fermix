#!/usr/bin/env python3
"""Contract tests for the 3 Sealed Redlines verifier (scripts/verify-sealed-redlines.py)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFIER = ROOT / "scripts" / "verify-sealed-redlines.py"


def _run_verifier(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(VERIFIER), "--root", str(root)],
        text=True,
        capture_output=True,
        check=False,
    )


def _seed_stage1_tree(root: Path, files: dict[str, str]) -> None:
    src_dir = root / "bootstrap" / "stage1" / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    for rel_name, content in files.items():
        (src_dir / rel_name).write_text(content, encoding="utf-8")


class TestSealedRedlines(unittest.TestCase):
    def test_real_repo_passes(self) -> None:
        proc = _run_verifier(ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("OK", proc.stdout)

    def test_redline_one_macro_token_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            _seed_stage1_tree(
                tmp_root,
                {"lexer.fmx": "fn lex_ok() {}\nmacro_rules! bad {}\n"},
            )
            proc = _run_verifier(tmp_root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("bootstrap/stage1/src/lexer.fmx:2:", proc.stderr)
            self.assertIn("Redline 1", proc.stderr)

    def test_redline_two_dlopen_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            _seed_stage1_tree(
                tmp_root,
                {"plugin.fmx": "let h = dlopen(\"libx.so\");\n"},
            )
            proc = _run_verifier(tmp_root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("bootstrap/stage1/src/plugin.fmx:1:", proc.stderr)
            self.assertIn("Redline 2", proc.stderr)

    def test_redline_three_bypass_flag_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            _seed_stage1_tree(
                tmp_root,
                {"cli.fmx": "if arg == \"--bypass-hir-cfg\" {}\n"},
            )
            proc = _run_verifier(tmp_root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("bootstrap/stage1/src/cli.fmx:1:", proc.stderr)
            self.assertIn("Redline 3", proc.stderr)


if __name__ == "__main__":
    unittest.main()
