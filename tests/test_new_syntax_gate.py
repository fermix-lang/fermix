"""Unit tests for scripts/verify-new-syntax-gate.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        self.assertEqual(len(gate.HIGH_WATER_MARKS), 32)
        for rel_path, limits in gate.HIGH_WATER_MARKS.items():
            self.assertIn(rel_path, measured)
            for helper, limit in limits.items():
                self.assertLessEqual(measured[rel_path][helper], limit)

    def test_tracks_grandfathered_tv_find_top_tok_wrappers(self) -> None:
        tracked = ("tv_find_top_tok", "tv_find_top_tok_or_neg1")
        for name in tracked:
            self.assertIn(name, gate.LEGACY_TOKEN_SCAN_WRAPPER_NAMES)
        emit_tv = (ROOT / "bootstrap/stage1/src/emit_tv.fmx").read_text(encoding="utf-8")
        counts = gate.count_legacy_wrapper_calls(emit_tv)
        limits = gate.LEGACY_WRAPPER_CALL_LIMITS["bootstrap/stage1/src/emit_tv.fmx"]
        for name in tracked:
            self.assertGreaterEqual(limits[name], 0)
            self.assertEqual(counts[name], limits[name])
        self.assertEqual(
            gate.check_anti_laundering_for_file("bootstrap/stage1/src/emit_tv.fmx", emit_tv), []
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "emit_c23.fmx").write_text(
                "fn scan(t: i64, p: i64, e: i64) -> i64 using (FFI) {\n"
                "    return tv_find_top_tok(t, p, e, TOK_LPAREN);\n"
                "}\n",
                encoding="utf-8",
            )
            errors, _ = gate.check_new_syntax_gate(
                root=root,
                limits={
                    "bootstrap/stage1/src/emit_c23.fmx": {
                        "tok_is_kw": 1,
                        "skip_balanced": 1,
                        "tok_kind": 1,
                        "desugar_passes": 0,
                    }
                },
            )
            self.assertTrue(
                any(
                    "emit_c23.fmx" in e
                    and "legacy wrapper `tv_find_top_tok`" in e
                    and "exceeds frozen limit 0" in e
                    for e in errors
                ),
                errors,
            )

        base_source = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertEqual(gate.check_anti_laundering_ratchet(base_source), [])
        with mock.patch.object(gate, "LEGACY_TOKEN_SCAN_WRAPPER_NAMES", ("core_skip_balanced",)):
            dropped_errs = gate.check_anti_laundering_ratchet(base_source)
        self.assertTrue(
            any(
                "dropped tracked legacy wrapper name(s)" in e and "tv_find_top_tok" in e
                for e in dropped_errs
            ),
            dropped_errs,
        )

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
            "bootstrap/stage1/src/prescan.fmx",
            "bootstrap/stage1/src/prescan_bounds.fmx",
            "bootstrap/stage1/src/prescan_generics.fmx",
            "bootstrap/stage1/src/prescan_types.fmx",
        )
        for rel_path in locked_downstream:
            self.assertIn(rel_path, gate.HIGH_WATER_MARKS)
            self.assertIn(rel_path, discovered)

        excluded_frontend = (
            "bootstrap/stage1/src/fcore_v2.fmx",
            "bootstrap/stage1/src/hir_cfg.fmx",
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

    def test_anti_laundering_blocks_wrapper_aliases_and_raw_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            # Reproduces #749-style ct_tk / ct_kw / ct_skip_bal laundering + obfuscated params
            (src_dir / "flatten_audit.fmx").write_text(
                """
                fn ct_tk(toks: i64, pos: i64) -> i64 using (FFI) {
                    return fmx_ast_tag(toks, pos);
                }
                fn obf_tk(a: i64, b: i64) -> i64 using (FFI) {
                    return fmx_ast_tag(a, b);
                }
                fn ct_kw(toks: i64, src: i64, pos: i64, kw: str) -> bool using (FFI) {
                    if ct_tk(toks, pos) != TOK_IDENT { return false; }
                    let s: i64 = fmx_ast_a(toks, pos);
                    let e: i64 = fmx_ast_b(toks, pos);
                    return fmx_str_slice_eq_cstr(src, s, e - s, kw) != 0;
                }
                fn ct_skip_bal(toks: i64, pos: i64, open_tok: i64, close_tok: i64) -> i64 using (FFI) {
                    var p: i64 = pos;
                    var depth: i64 = 0;
                    while ct_tk(toks, p) != TOK_EOF {
                        let k: i64 = ct_tk(toks, p);
                        if k == open_tok { depth += 1; }
                        else if k == close_tok { depth -= 1; if depth == 0 { return p + 1; } }
                        p += 1;
                    }
                    return p;
                }
                fn direct_alias(t: i64, p: i64) -> i64 using (FFI) {
                    return tok_kind(t, p);
                }
                fn caller(a: i64, b: i64) -> bool using (FFI) {
                    let x: i64 = core_skip_balanced(a, b, TOK_LPAREN, TOK_RPAREN);
                    return obf_tk(a, x) == TOK_IDENT;
                }
                """,
                encoding="utf-8",
            )
            limits = {
                "bootstrap/stage1/src/flatten_audit.fmx": {
                    "tok_is_kw": 10,
                    "skip_balanced": 10,
                    "tok_kind": 10,
                    "desugar_passes": 0,
                },
            }
            errors, _ = gate.check_new_syntax_gate(root=root, limits=limits)
            self.assertTrue(any("`ct_tk`" in e for e in errors), errors)
            self.assertTrue(any("`obf_tk`" in e for e in errors), errors)
            self.assertTrue(any("`ct_kw`" in e for e in errors), errors)
            self.assertTrue(any("`ct_skip_bal`" in e for e in errors), errors)
            self.assertTrue(any("`direct_alias`" in e for e in errors), errors)
            self.assertTrue(any("`core_skip_balanced`" in e for e in errors), errors)
            self.assertTrue(any("raw token-stream `fmx_ast_tag`" in e for e in errors), errors)

    def test_anti_laundering_blocks_two_hop_slice_eq_and_hardcoded_kw_clones(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            # Reproduces #774-style 2-hop laundering: thin `fmx_str_slice_eq_cstr` wrapper
            # + 2-hop `tok_is_kw` clone + hardcoded keyword-set clone without `: str` param.
            (src_dir / "ir_closures.fmx").write_text(
                """
                fn core_kw_slice_eq(src: i64, start: i64, length: i64, kw: str) -> bool using (FFI) {
                    return fmx_str_slice_eq_cstr(src, start, length, kw) != 0;
                }
                fn core_is_kw_at(toks: i64, src: i64, pos: i64, kw: str) -> bool using (FFI) {
                    if tok_kind(toks, pos) != TOK_IDENT { return false; }
                    let s: i64 = fmx_ast_a(toks, pos);
                    let e: i64 = fmx_ast_b(toks, pos);
                    return core_kw_slice_eq(src, s, e - s, kw);
                }
                fn core_is_param_mode_kw(toks: i64, src: i64, pos: i64) -> bool using (FFI) {
                    if tok_kind(toks, pos) != TOK_IDENT { return false; }
                    let s: i64 = fmx_ast_a(toks, pos);
                    let e: i64 = fmx_ast_b(toks, pos);
                    return core_kw_slice_eq(src, s, e - s, "inout")
                        || core_kw_slice_eq(src, s, e - s, "move");
                }
                """,
                encoding="utf-8",
            )
            limits = {
                "bootstrap/stage1/src/ir_closures.fmx": {
                    "tok_is_kw": 0,
                    "skip_balanced": 0,
                    "tok_kind": 10,
                    "desugar_passes": 0,
                },
            }
            errors, _ = gate.check_new_syntax_gate(root=root, limits=limits)
            self.assertTrue(any("`core_kw_slice_eq`" in e for e in errors), errors)
            self.assertTrue(any("`core_is_kw_at`" in e for e in errors), errors)
            self.assertTrue(any("`core_is_param_mode_kw`" in e for e in errors), errors)
            self.assertTrue(any("`fmx_str_slice_eq_cstr`" in e and "frozen limit 0" in e for e in errors), errors)

    def test_anti_laundering_allows_legitimate_ir_ast_tag_getter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "emit_c23_ir_clean.fmx").write_text(
                """
                fn ir_node_tag(ir: i64, idx: i64) -> i64 using (FFI) {
                    return fmx_ast_tag(ir, idx);
                }
                fn emit_ir(ir: i64, idx: i64) -> i64 using (FFI) {
                    if ir_node_tag(ir, idx) == IR_STMT_RET {
                        return 1;
                    }
                    return 0;
                }
                """,
                encoding="utf-8",
            )
            errors, _ = gate.check_new_syntax_gate(root=root, limits={})
            self.assertEqual(errors, [])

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

    def test_anti_skinning_blocks_shadow_token_tables_and_ascii_keywords(self) -> None:
        # 1. Shadow token table builder (even under an innocuous name)
        shadow_builder = (
            "fn build_helper(toks: i64, base: i64, end: i64) -> i64 using (FFI) {\n"
            "    let ir: i64 = fmx_ast_new();\n"
            "    var p: i64 = base;\n"
            "    while p < end {\n"
            "        let k: i64 = tok_kind(toks, p);\n"
            "        fmx_ast_push(ir, k, 0, p, 0);\n"
            "        p += 1;\n"
            "    }\n"
            "    return ir;\n"
            "}\n"
        )
        errs = gate.detect_shadow_token_tables(shadow_builder, "bootstrap/stage1/src/ir_const.fmx")
        self.assertTrue(any("shadow token table" in e and "FcoreV2Mod" in e for e in errs), errs)

        # 2. Named *_ir_build / *_ir_kind / *_ir_kw / *_ir_mend wrappers
        named_wrappers = (
            "fn core_facts_ir_build(toks: i64) -> i64 { return 0; }\n"
            "fn core_facts_kind(ir: i64, base: i64, pos: i64) -> i64 {\n"
            "    if pos < base { return -1; }\n"
            "    return fmx_ast_tag(ir, pos - base);\n"
            "}\n"
            "fn demo_ir_kw(ir: i64, base: i64, pos: i64) -> i64 {\n"
            "    return fmx_ast_a(ir, pos - base);\n"
            "}\n"
            "fn demo_ir_mend(ir: i64, base: i64, pos: i64) -> i64 {\n"
            "    return fmx_ast_b(ir, pos - base);\n"
            "}\n"
        )
        errs = gate.detect_shadow_token_tables(named_wrappers, "bootstrap/stage1/src/ir_facts.fmx")
        self.assertEqual(len(errs), 4, errs)

        # 3. 3-stack / 6-delimiter mirror arena builder
        delim_mirror = (
            "fn mirror_delims(n: i64) -> i64 using (FFI) {\n"
            "    let ps: i64 = fmx_ast_new();\n"
            "    let bs: i64 = fmx_ast_new();\n"
            "    let cs: i64 = fmx_ast_new();\n"
            "    fmx_ast_push(ps, TOK_LPAREN, 0, 0, 0);\n"
            "    fmx_ast_push(ps, TOK_RPAREN, 0, 0, 0);\n"
            "    fmx_ast_push(bs, TOK_LBRACKET, 0, 0, 0);\n"
            "    fmx_ast_push(bs, TOK_RBRACKET, 0, 0, 0);\n"
            "    fmx_ast_push(cs, TOK_LBRACE, TOK_RBRACE, 0, 0);\n"
            "    return cs;\n"
            "}\n"
        )
        errs = gate.detect_shadow_token_tables(delim_mirror, "bootstrap/stage1/src/ir_intervals.fmx")
        self.assertTrue(any("shadow delimiter table" in e for e in errs), errs)

        # 4. Handwritten ASCII byte keyword matchers (decimal, 2-byte, hex, != chain)
        ascii_unit = (
            "fn match_kw(src: i64, s: i64) -> i64 using (FFI) {\n"
            "    let c0: i64 = fmx_str_byte_at(src, s + 0);\n"
            "    let c1: i64 = fmx_str_byte_at(src, s + 1);\n"
            "    let c2: i64 = fmx_str_byte_at(src, s + 2);\n"
            "    let c3: i64 = fmx_str_byte_at(src, s + 3);\n"
            "    if c0 == 117 && c1 == 110 && c2 == 105 && c3 == 116 { return 1; }\n"
            "    return 0;\n"
            "}\n"
        )
        errs = gate.detect_ascii_byte_keywords(ascii_unit, "bootstrap/stage1/src/ir_const.fmx")
        self.assertTrue(any("ASCII byte keyword match" in e for e in errs), errs)

        ascii_u8 = (
            "fn match_u8(src: i64, s: i64) -> i64 using (FFI) {\n"
            "    let c0: i64 = fmx_str_byte_at(src, s + 0);\n"
            "    let c1: i64 = fmx_str_byte_at(src, s + 1);\n"
            "    if c0 == 117 && c1 == 56 { return 1; }\n"
            "    return 0;\n"
            "}\n"
        )
        errs = gate.detect_ascii_byte_keywords(ascii_u8, "bootstrap/stage1/src/ir_intervals.fmx")
        self.assertTrue(any("2-byte" in e for e in errs), errs)

        ascii_hex = (
            "fn match_hex_fn(src: i64, s: i64) -> i64 using (FFI) {\n"
            "    let c0: i64 = fmx_str_byte_at(src, s + 0);\n"
            "    let c1: i64 = fmx_str_byte_at(src, s + 1);\n"
            "    if c0 == 0x66 && c1 == 0x6e { return 1; }\n"
            "    return 0;\n"
            "}\n"
        )
        errs = gate.detect_ascii_byte_keywords(ascii_hex, "bootstrap/stage1/src/ir_const.fmx")
        self.assertTrue(any("ASCII byte keyword match" in e for e in errs), errs)

        ascii_ne = (
            "fn match_ne(src: i64, s: i64) -> bool using (FFI) {\n"
            "    if fmx_str_byte_at(src, s) != 117 { return false; }\n"
            "    if fmx_str_byte_at(src, s + 1) != 110 { return false; }\n"
            "    if fmx_str_byte_at(src, s + 2) != 105 { return false; }\n"
            "    return true;\n"
            "}\n"
        )
        errs = gate.detect_ascii_byte_keywords(ascii_ne, "bootstrap/stage1/src/ir_const.fmx")
        self.assertTrue(any("ASCII byte keyword match" in e for e in errs), errs)

        # 5. Positive cases: 0x/0b prefix, lexer/fcore_v2 exemptions, genuine FcoreV2 consumer
        hex_prefix = (
            "fn parse_num(src: i64, s: i64) -> i64 using (FFI) {\n"
            "    let c0: i64 = fmx_str_byte_at(src, s);\n"
            "    let c1: i64 = fmx_str_byte_at(src, s + 1);\n"
            "    if c0 == 48 && c1 == 120 { return 16; }\n"
            "    return 10;\n"
            "}\n"
        )
        self.assertEqual(
            gate.detect_ascii_byte_keywords(hex_prefix, "bootstrap/stage1/src/emit_lean.fmx"),
            [],
        )
        self.assertEqual(
            gate.detect_ascii_byte_keywords(ascii_unit, "bootstrap/stage1/src/lexer.fmx"),
            [],
        )
        self.assertEqual(
            gate.detect_shadow_token_tables(shadow_builder, "bootstrap/stage1/src/fcore_v2.fmx"),
            [],
        )
        self.assertEqual(gate.check_anti_skinning_all_stage1(ROOT), [])

    def test_relocation_guard_blocks_growth_in_prescan_and_ir_builders(self) -> None:
        guarded = set(gate.discover_relocation_guard_files(ROOT))
        for expected in (
            "bootstrap/stage1/src/prescan.fmx",
            "bootstrap/stage1/src/prescan_bounds.fmx",
            "bootstrap/stage1/src/prescan_generics.fmx",
            "bootstrap/stage1/src/prescan_types.fmx",
            "bootstrap/stage1/src/fcore_v2.fmx",
            "bootstrap/stage1/src/fcore_v2_stmt.fmx",
            "bootstrap/stage1/src/hir_cfg.fmx",
        ):
            self.assertIn(expected, guarded)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "prescan.fmx").write_text(
                "fn a() { tok_kind(t, p); tok_is_kw(t, s, p, \"fn\"); }\n",
                encoding="utf-8",
            )
            (src_dir / "prescan_new_helper.fmx").write_text(
                "fn b() { skip_balanced(t, p, 1, 2); }\n",
                encoding="utf-8",
            )
            (src_dir / "fcore_v2.fmx").write_text(
                "fn c() { tok_kind(t, p); }\n",
                encoding="utf-8",
            )
            base_counts = {
                "bootstrap/stage1/src/prescan.fmx": {
                    "tok_is_kw": 1,
                    "skip_balanced": 0,
                    "tok_kind": 0,
                    "desugar_passes": 0,
                },
                "bootstrap/stage1/src/fcore_v2.fmx": {
                    "tok_is_kw": 0,
                    "skip_balanced": 0,
                    "tok_kind": 1,
                    "desugar_passes": 0,
                },
            }
            with mock.patch.object(gate, "load_file_counts_from_git", return_value=base_counts):
                errs = gate.check_relocation_guard_ratchet("origin/main", root=root)
                self.assertEqual(len(errs), 2, errs)
                self.assertTrue(
                    any("prescan.fmx" in e and "tok_kind" in e for e in errs), errs
                )
                self.assertTrue(
                    any("prescan_new_helper.fmx" in e and "skip_balanced" in e for e in errs),
                    errs,
                )
                # Explicit override (`allow-gate-edit`) bypasses the guard.
                self.assertEqual(
                    gate.check_relocation_guard_ratchet(
                        "origin/main", root=root, allow_gate_edit=True
                    ),
                    [],
                )

            # Equal or decreasing counts pass cleanly.
            (src_dir / "prescan.fmx").write_text(
                "fn a() { tok_is_kw(t, s, p, \"fn\"); }\n", encoding="utf-8"
            )
            (src_dir / "prescan_new_helper.fmx").unlink()
            with mock.patch.object(gate, "load_file_counts_from_git", return_value=base_counts):
                self.assertEqual(
                    gate.check_relocation_guard_ratchet("origin/main", root=root), []
                )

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


    def test_anti_laundering_ratchet_blocks_raising_raw_slice_eq_limits(self) -> None:
        base_source = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertEqual(gate.check_anti_laundering_ratchet(base_source), [])
        raised = dict(gate.RAW_SLICE_EQ_LIMITS)
        sample_file = "bootstrap/stage1/src/emit_expr_calls.fmx"
        raised[sample_file] = raised[sample_file] + 1
        with mock.patch.object(gate, "RAW_SLICE_EQ_LIMITS", raised):
            errs = gate.check_anti_laundering_ratchet(base_source)
        self.assertTrue(
            any("RAW_SLICE_EQ_LIMITS" in e and sample_file in e for e in errs),
            errs,
        )

    def test_fc2_cursor_call_limits_and_ratchet(self) -> None:
        self.assertEqual(gate.check_fc2_cursor_limits(ROOT), [])
        self.assertEqual(gate.check_fc2_reparse_limits(ROOT), [])
        for rel_path in gate.FC2_CURSOR_CALL_LIMITS:
            self.assertFalse(Path(rel_path).name.startswith("prescan"), rel_path)
        self.assertEqual(len(gate.PRESCAN_CURSOR_CALL_LIMITS), 4)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "emit_c23_ir.fmx").write_text(
                "fn f(t: i64, p: i64) -> bool { return fc2_is_dot_at(t, p) && fc2_is_semi_at(t, p); }\n",
                encoding="utf-8",
            )
            errs = gate.check_fc2_cursor_limits(
                root=root,
                cursor_limits={"bootstrap/stage1/src/emit_c23_ir.fmx": 1},
            )
            self.assertTrue(
                any("emit_c23_ir.fmx" in e and "exceeds frozen limit 1" in e for e in errs),
                errs,
            )
            (src_dir / "emit_c23_ir.fmx").write_text(
                "fn g(t: i64, s: i64) { var m = fc2_module_new(); fc2_parse_expr_bin(m, t, s); }\n",
                encoding="utf-8",
            )
            reparse_errs = gate.check_fc2_reparse_limits(
                root=root,
                reparse_limits={"bootstrap/stage1/src/emit_c23_ir.fmx": (0, 0)},
            )
            self.assertTrue(any("fc2_module_new" in e for e in reparse_errs), reparse_errs)
            self.assertTrue(any("fc2_parse_expr_*" in e for e in reparse_errs), reparse_errs)

        base_source = SCRIPT_PATH.read_text(encoding="utf-8")
        raised = dict(gate.FC2_CURSOR_CALL_LIMITS)
        raised["bootstrap/stage1/src/hir_cfg.fmx"] += 1
        with mock.patch.object(gate, "FC2_CURSOR_CALL_LIMITS", raised):
            ratchet_errs = gate.check_anti_laundering_ratchet(base_source)
        self.assertTrue(
            any("FC2_CURSOR_CALL_LIMITS" in e and "hir_cfg.fmx" in e for e in ratchet_errs),
            ratchet_errs,
        )

        raised_reparse = dict(gate.FC2_REPARSE_LIMITS)
        n_old, p_old = raised_reparse["bootstrap/stage1/src/hir_cfg.fmx"]
        raised_reparse["bootstrap/stage1/src/hir_cfg.fmx"] = (n_old + 1, p_old)
        with mock.patch.object(gate, "FC2_REPARSE_LIMITS", raised_reparse):
            rp_ratchet_errs = gate.check_anti_laundering_ratchet(base_source)
        self.assertTrue(
            any("FC2_REPARSE_LIMITS[module_new]" in e and "hir_cfg.fmx" in e for e in rp_ratchet_errs),
            rp_ratchet_errs,
        )


if __name__ == "__main__":
    unittest.main()
