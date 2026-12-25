"""Unit tests for scripts/verify-new-syntax-gate.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = ROOT / "scripts" / "verify-new-syntax-gate.py"


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("verify_new_syntax_gate", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load_gate_module()


class TestNewSyntaxGate(unittest.TestCase):
    def test_repo_passes_exact_high_water_marks(self) -> None:
        errors, measured = gate.check_new_syntax_gate(ROOT)
        self.assertEqual(errors, [])
        for rel_path, limits in gate.HIGH_WATER_MARKS.items():
            self.assertIn(rel_path, measured)
            for helper, limit in limits.items():
                self.assertLessEqual(measured[rel_path][helper], limit)

    def test_ignores_comments_and_string_literals(self) -> None:
        sample = """
        // tok_is_kw(toks, src, p, "fn") skip_balanced(toks, p, 1, 2) pb_skip_balanced(toks, p)
        // fn desugar_commented_src(src: i64) -> i64 { return src; }
        fn demo() {
            let msg: str = "tok_is_kw(a, b) and skip_balanced(c, d) fn desugar_str_src(s: i64)";
            if tok_is_kw(toks, src, p, "let") {
                p = skip_balanced(toks, p, TOK_LPAREN, TOK_RPAREN);
                p = pb_skip_balanced(toks, p, TOK_LPAREN, TOK_RPAREN);
            }
        }
        fn desugar_real_src(src: i64) -> i64 { return src; }
        """
        counts = gate.count_token_scan_calls(sample)
        self.assertEqual(counts, {"tok_is_kw": 1, "skip_balanced": 2, "desugar_passes": 1})

    def test_allows_decreasing_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "checker.fmx").write_text("fn ok() { tok_is_kw(a); }\n", encoding="utf-8")
            (src_dir / "emit_c23.fmx").write_text("fn ok() { skip_balanced(a); }\n", encoding="utf-8")
            (src_dir / "loader.fmx").write_text(
                "fn desugar_alpha_src(s: i64) { tok_is_kw(a); pb_skip_balanced(b); }\n",
                encoding="utf-8",
            )
            limits = {
                "bootstrap/stage1/src/checker.fmx": {"tok_is_kw": 2, "skip_balanced": 1},
                "bootstrap/stage1/src/emit_c23.fmx": {"tok_is_kw": 1, "skip_balanced": 2},
                "bootstrap/stage1/src/loader.fmx": {
                    "tok_is_kw": 2,
                    "skip_balanced": 2,
                    "desugar_passes": 2,
                },
            }
            errors, measured = gate.check_new_syntax_gate(root=root, limits=limits)
            self.assertEqual(errors, [])
            self.assertEqual(measured["bootstrap/stage1/src/checker.fmx"]["tok_is_kw"], 1)
            self.assertEqual(measured["bootstrap/stage1/src/emit_c23.fmx"]["skip_balanced"], 1)
            self.assertEqual(
                measured["bootstrap/stage1/src/loader.fmx"],
                {"tok_is_kw": 1, "skip_balanced": 1, "desugar_passes": 1},
            )

    def test_rejects_increasing_tok_is_kw_or_skip_balanced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "checker.fmx").write_text(
                "fn bad() { tok_is_kw(a); tok_is_kw(b); }\n", encoding="utf-8"
            )
            (src_dir / "emit_c23.fmx").write_text(
                "fn bad() { skip_balanced(a); skip_balanced(b); }\n", encoding="utf-8"
            )
            (src_dir / "loader.fmx").write_text(
                "fn desugar_one_src(s: i64) { tok_is_kw(a); tok_is_kw(b); }\n"
                "fn desugar_two_src(s: i64) { pb_skip_balanced(a); }\n",
                encoding="utf-8",
            )
            limits = {
                "bootstrap/stage1/src/checker.fmx": {"tok_is_kw": 1, "skip_balanced": 0},
                "bootstrap/stage1/src/emit_c23.fmx": {"tok_is_kw": 0, "skip_balanced": 1},
                "bootstrap/stage1/src/loader.fmx": {
                    "tok_is_kw": 1,
                    "skip_balanced": 0,
                    "desugar_passes": 1,
                },
            }
            errors, _ = gate.check_new_syntax_gate(root=root, limits=limits)
            self.assertEqual(len(errors), 5)
            self.assertTrue(any("checker.fmx" in e and "tok_is_kw" in e for e in errors))
            self.assertTrue(any("emit_c23.fmx" in e and "skip_balanced" in e for e in errors))
            self.assertTrue(any("loader.fmx" in e and "tok_is_kw" in e for e in errors))
            self.assertTrue(any("loader.fmx" in e and "skip_balanced" in e for e in errors))
            self.assertTrue(any("loader.fmx" in e and "desugar_passes" in e for e in errors))

    def test_missing_file_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            errors, _ = gate.check_new_syntax_gate(root=Path(tmp))
            self.assertEqual(len(errors), len(gate.HIGH_WATER_MARKS))
            self.assertTrue(all("missing gated Stage-1 source file" in e for e in errors))

    def test_cli_json_output(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["passed"])
        self.assertEqual(data["limits"], gate.HIGH_WATER_MARKS)


if __name__ == "__main__":
    unittest.main()
