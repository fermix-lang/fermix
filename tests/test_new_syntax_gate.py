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
        self.assertEqual(len(gate.HIGH_WATER_MARKS), 28)
        for rel_path, limits in gate.HIGH_WATER_MARKS.items():
            self.assertIn(rel_path, measured)
            for helper, limit in limits.items():
                self.assertLessEqual(measured[rel_path][helper], limit)

    def test_downstream_files_locked_and_frontend_excluded(self) -> None:
        discovered = set(gate.discover_gated_files(ROOT))
        locked_downstream = (
            "bootstrap/stage1/src/abi_ir.fmx",
            "bootstrap/stage1/src/flatten_audit.fmx",
            "bootstrap/stage1/src/ir_closures.fmx",
            "bootstrap/stage1/src/ir_const.fmx",
            "bootstrap/stage1/src/ir_facts.fmx",
            "bootstrap/stage1/src/ir_intervals.fmx",
            "bootstrap/stage1/src/lowering.fmx",
        )
        for rel_path in locked_downstream:
            self.assertIn(rel_path, gate.HIGH_WATER_MARKS)
            self.assertIn(rel_path, discovered)

        excluded_frontend = (
            "bootstrap/stage1/src/fcore_v2.fmx",
            "bootstrap/stage1/src/hir_cfg.fmx",
            "bootstrap/stage1/src/prescan.fmx",
            "bootstrap/stage1/src/prescan_bounds.fmx",
            "bootstrap/stage1/src/prescan_generics.fmx",
            "bootstrap/stage1/src/prescan_types.fmx",
            "bootstrap/stage1/src/lexer.fmx",
            "bootstrap/stage1/src/cli.fmx",
        )
        for rel_path in excluded_frontend:
            self.assertNotIn(rel_path, gate.HIGH_WATER_MARKS)
            self.assertNotIn(rel_path, discovered)

    def test_ignores_comments_and_string_literals(self) -> None:
        sample = """
        // tok_is_kw(toks, src, p, "fn") skip_balanced(toks, p, 1, 2) pb_skip_balanced(toks, p)
        // tok_kind(toks, p)
        // fn desugar_commented_src(src: i64) -> i64 { return src; }
        fn demo() {
            let msg: str = "tok_is_kw(a, b) skip_balanced(c, d) tok_kind(e, f) fn desugar_str_src(s: i64)";
            if tok_is_kw(toks, src, p, "let") && tok_kind(toks, p) == TOK_IDENT {
                p = skip_balanced(toks, p, TOK_LPAREN, TOK_RPAREN);
                p = pb_skip_balanced(toks, p, TOK_LPAREN, TOK_RPAREN);
            }
        }
        fn desugar_real_src(src: i64) -> i64 { return src; }
        """
        counts = gate.count_token_scan_calls(sample)
        self.assertEqual(
            counts,
            {"tok_is_kw": 1, "skip_balanced": 2, "tok_kind": 1, "desugar_passes": 1},
        )

    def test_allows_decreasing_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "checker.fmx").write_text("fn ok() { tok_is_kw(a); }\n", encoding="utf-8")
            (src_dir / "emit_c23.fmx").write_text("fn ok() { skip_balanced(a); }\n", encoding="utf-8")
            (src_dir / "loader.fmx").write_text(
                "fn desugar_alpha_src(s: i64) { tok_is_kw(a); pb_skip_balanced(b); tok_kind(c); }\n",
                encoding="utf-8",
            )
            limits = {
                "bootstrap/stage1/src/checker.fmx": {
                    "tok_is_kw": 2,
                    "skip_balanced": 1,
                    "tok_kind": 1,
                    "desugar_passes": 0,
                },
                "bootstrap/stage1/src/emit_c23.fmx": {
                    "tok_is_kw": 1,
                    "skip_balanced": 2,
                    "tok_kind": 1,
                    "desugar_passes": 0,
                },
                "bootstrap/stage1/src/loader.fmx": {
                    "tok_is_kw": 2,
                    "skip_balanced": 2,
                    "tok_kind": 2,
                    "desugar_passes": 2,
                },
            }
            errors, measured = gate.check_new_syntax_gate(root=root, limits=limits)
            self.assertEqual(errors, [])
            self.assertEqual(measured["bootstrap/stage1/src/checker.fmx"]["tok_is_kw"], 1)
            self.assertEqual(measured["bootstrap/stage1/src/emit_c23.fmx"]["skip_balanced"], 1)
            self.assertEqual(
                measured["bootstrap/stage1/src/loader.fmx"],
                {"tok_is_kw": 1, "skip_balanced": 1, "tok_kind": 1, "desugar_passes": 1},
            )

    def test_rejects_unlisted_new_file_with_token_scans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "emit_c23_sneaky.fmx").write_text(
                "fn sneak() { tok_is_kw(a); tok_kind(b); skip_balanced(c); }\n",
                encoding="utf-8",
            )
            errors, _ = gate.check_new_syntax_gate(root=root, limits={})
            self.assertEqual(len(errors), 3)
            for metric in ("tok_is_kw", "tok_kind", "skip_balanced"):
                self.assertTrue(
                    any(
                        "emit_c23_sneaky.fmx" in e and metric in e and "FcoreV2" in e
                        for e in errors
                    ),
                    f"missing expected error for {metric}: {errors}",
                )

    def test_allows_unlisted_new_ir_file_with_zero_scans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "emit_c23_ir_new.fmx").write_text(
                "// tok_is_kw(ignored) tok_kind(ignored)\nfn emit_ir(m: i64) -> i64 { return m; }\n",
                encoding="utf-8",
            )
            errors, measured = gate.check_new_syntax_gate(root=root, limits={})
            self.assertEqual(errors, [])
            self.assertEqual(
                measured["bootstrap/stage1/src/emit_c23_ir_new.fmx"],
                {"tok_is_kw": 0, "skip_balanced": 0, "tok_kind": 0, "desugar_passes": 0},
            )

    def test_rejects_increasing_tok_kind_and_desugar_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "checker.fmx").write_text(
                "fn bad() { tok_is_kw(a); tok_is_kw(b); tok_kind(c); }\n",
                encoding="utf-8",
            )
            (src_dir / "emit_c23.fmx").write_text(
                "fn desugar_foo_src(s: i64) { skip_balanced(a); skip_balanced(b); }\n",
                encoding="utf-8",
            )
            (src_dir / "loader.fmx").write_text(
                "fn desugar_one_src(s: i64) { tok_is_kw(a); tok_is_kw(b); }\n"
                "fn desugar_two_src(s: i64) { pb_skip_balanced(a); }\n",
                encoding="utf-8",
            )
            limits = {
                "bootstrap/stage1/src/checker.fmx": {
                    "tok_is_kw": 1,
                    "skip_balanced": 0,
                    "tok_kind": 0,
                    "desugar_passes": 0,
                },
                "bootstrap/stage1/src/emit_c23.fmx": {
                    "tok_is_kw": 0,
                    "skip_balanced": 1,
                    "tok_kind": 0,
                    "desugar_passes": 0,
                },
                "bootstrap/stage1/src/loader.fmx": {
                    "tok_is_kw": 1,
                    "skip_balanced": 0,
                    "tok_kind": 0,
                    "desugar_passes": 1,
                },
            }
            errors, _ = gate.check_new_syntax_gate(root=root, limits=limits)
            self.assertEqual(len(errors), 7)
            self.assertTrue(any("checker.fmx" in e and "tok_is_kw" in e for e in errors))
            self.assertTrue(any("checker.fmx" in e and "tok_kind" in e for e in errors))
            self.assertTrue(any("emit_c23.fmx" in e and "skip_balanced" in e for e in errors))
            self.assertTrue(any("emit_c23.fmx" in e and "desugar_passes" in e for e in errors))
            self.assertTrue(any("loader.fmx" in e and "tok_is_kw" in e for e in errors))
            self.assertTrue(any("loader.fmx" in e and "skip_balanced" in e for e in errors))
            self.assertTrue(any("loader.fmx" in e and "desugar_passes" in e for e in errors))

    def test_watermark_ratchet_rules(self) -> None:
        base = {
            "bootstrap/stage1/src/checker.fmx": {
                "tok_is_kw": 44,
                "skip_balanced": 38,
                "tok_kind": 114,
                "desugar_passes": 0,
            },
            "bootstrap/stage1/src/emit_clean.fmx": {
                "tok_is_kw": 0,
                "skip_balanced": 0,
                "tok_kind": 0,
                "desugar_passes": 0,
            },
        }
        # Lowering limits and removing an all-zero file passes.
        lowered = {
            "bootstrap/stage1/src/checker.fmx": {
                "tok_is_kw": 40,
                "skip_balanced": 38,
                "tok_kind": 100,
                "desugar_passes": 0,
            },
            "bootstrap/stage1/src/emit_new_zero.fmx": {
                "tok_is_kw": 0,
                "skip_balanced": 0,
                "tok_kind": 0,
                "desugar_passes": 0,
            },
        }
        self.assertEqual(gate.check_watermark_ratchet(base, lowered), [])

        # Raising a limit fails.
        raised = {
            "bootstrap/stage1/src/checker.fmx": {
                "tok_is_kw": 45,
                "skip_balanced": 38,
                "tok_kind": 114,
                "desugar_passes": 0,
            },
            "bootstrap/stage1/src/emit_clean.fmx": dict(base["bootstrap/stage1/src/emit_clean.fmx"]),
        }
        ratchet_errs = gate.check_watermark_ratchet(base, raised)
        self.assertEqual(len(ratchet_errs), 1)
        self.assertIn("tok_is_kw", ratchet_errs[0])
        self.assertEqual(gate.check_watermark_ratchet(base, raised, allow_gate_edit=True), [])

        # Adding a new file with non-zero limit fails.
        new_nonzero = {
            **base,
            "bootstrap/stage1/src/emit_bypass.fmx": {
                "tok_is_kw": 1,
                "skip_balanced": 0,
                "tok_kind": 0,
                "desugar_passes": 0,
            },
        }
        new_errs = gate.check_watermark_ratchet(base, new_nonzero)
        self.assertEqual(len(new_errs), 1)
        self.assertIn("emit_bypass.fmx", new_errs[0])

        # Dropping a previously tracked metric fails.
        dropped_metric = {
            "bootstrap/stage1/src/checker.fmx": {
                "tok_is_kw": 44,
                "skip_balanced": 38,
                "desugar_passes": 0,
            },
            "bootstrap/stage1/src/emit_clean.fmx": dict(base["bootstrap/stage1/src/emit_clean.fmx"]),
        }
        drop_errs = gate.check_watermark_ratchet(base, dropped_metric)
        self.assertEqual(len(drop_errs), 1)
        self.assertIn("tok_kind", drop_errs[0])

        # Onboarding a pre-existing file at or below its base count passes.
        onboarded = {
            **base,
            "bootstrap/stage1/src/lowering.fmx": {
                "tok_is_kw": 7,
                "skip_balanced": 4,
                "tok_kind": 15,
                "desugar_passes": 0,
            },
        }
        base_counts = {
            "bootstrap/stage1/src/lowering.fmx": {
                "tok_is_kw": 7,
                "skip_balanced": 4,
                "tok_kind": 15,
                "desugar_passes": 0,
            },
        }
        self.assertEqual(
            gate.check_watermark_ratchet(base, onboarded, base_file_counts=base_counts),
            [],
        )
        # Onboarding a pre-existing file above its base count fails.
        onboarded_too_high = {
            **base,
            "bootstrap/stage1/src/lowering.fmx": {
                "tok_is_kw": 8,
                "skip_balanced": 4,
                "tok_kind": 15,
                "desugar_passes": 0,
            },
        }
        onboard_errs = gate.check_watermark_ratchet(
            base, onboarded_too_high, base_file_counts=base_counts
        )
        self.assertEqual(len(onboard_errs), 1)
        self.assertIn("lowering.fmx", onboard_errs[0])
        self.assertIn("tok_is_kw", onboard_errs[0])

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
