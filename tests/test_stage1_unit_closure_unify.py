"""Contract and Stage-1 tests for unified `unit` type and closure syntax rules."""

from __future__ import annotations

import os
import re
import shutil
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"
NON_FFI_VOID_RE = re.compile(r"->\s*void\b")


def _has_c_compiler() -> bool:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand and shutil.which(cand):
            return True
    return False


class UnitAndClosureContractTests(unittest.TestCase):
    """Static source-contract checks (run everywhere, no C compiler required)."""

    def test_ir_const_defines_shared_unit_type_helper_and_skips_empty_tuple(self) -> None:
        text = (SRC_DIR / "ir_const.fmx").read_text(encoding="utf-8")
        self.assertIn("fn core_is_unit_type_tok(", text)
        self.assertIn('fc2_tok_eq_cstr(toks, src, pos, "unit")', text)
        self.assertIn(
            "if tok_kind(toks, pos) == TOK_LPAREN && tok_kind(toks, pos + 1) == TOK_RPAREN {",
            text,
        )
        self.assertIn('return fc2_tok_eq_cstr(toks, src, pos, "void");', text)
        self.assertIn("if k == TOK_LPAREN {", text)
        self.assertIn("return core_skip_balanced(toks, p, TOK_LPAREN, TOK_RPAREN);", text)

    def test_abi_and_emitters_use_shared_unit_type_helper(self) -> None:
        abi_text = (SRC_DIR / "abi_ir.fmx").read_text(encoding="utf-8")
        self.assertIn("import ir_const;", abi_text)
        self.assertIn(
            'if fc2_tok_eq_cstr(toks, src, pos, "unit") || fc2_tok_eq_cstr(toks, src, pos, "void") { return ABI_PRIM_VOID; }',
            abi_text,
        )
        self.assertIn("core_is_unit_type_tok(toks, src, ret_ok_pos)", abi_text)

        expr_types_text = (SRC_DIR / "emit_expr_types.fmx").read_text(encoding="utf-8")
        self.assertIn("core_is_unit_type_tok(stream, src, ret_pos)", expr_types_text)
        self.assertIn("core_is_unit_type_tok(stream, src, ok_pos)", expr_types_text)

        c23_types_text = (SRC_DIR / "emit_c23_types.fmx").read_text(encoding="utf-8")
        self.assertIn("core_is_unit_type_tok(stream, src, ok_p)", c23_types_text)

        c23_stmt_text = (SRC_DIR / "emit_c23_stmt.fmx").read_text(encoding="utf-8")
        self.assertIn("core_is_unit_type_tok(stream, src, fc_res_ok(fc))", c23_stmt_text)
        self.assertIn("core_is_unit_type_tok(stream, src, ok_tp)", c23_stmt_text)
        self.assertIn('else if fc2_tok_eq_cstr(stream, src, p, "unit") {', c23_stmt_text)

        emit_c23_text = (SRC_DIR / "emit_c23.fmx").read_text(encoding="utf-8")
        self.assertIn("!core_is_unit_type_tok(stream, src, ret_pos)", emit_c23_text)

    def test_checker_syntax_rejects_non_ffi_void_and_preserves_ffi_void(self) -> None:
        text = (SRC_DIR / "checker_syntax.fmx").read_text(encoding="utf-8")
        self.assertIn("fn check_non_ffi_void_type(", text)
        self.assertIn("errs += check_non_ffi_void_type(toks, src, diag_out);", text)
        self.assertIn('if fc2_tok_eq_cstr(toks, src, p, "extern") {', text)
        self.assertIn("is_extern_c_fn_ptr_type(toks, src, p)", text)
        self.assertIn("skip_extern_decl(toks, p + 1)", text)
        self.assertIn("is_raw_void_ptr", text)
        self.assertIn('"E1005"', text)

    def test_spec_and_docs_document_canonical_unit_closures_and_ll2_dot_rule(self) -> None:
        spec = (REPO_ROOT / "SPEC.md").read_text(encoding="utf-8")
        self.assertIn("Canonical Unit Type (`unit` vs. `()` vs. `void`)", spec)
        self.assertIn("LL(2) Dot-Disambiguation", spec)
        self.assertIn("OwnedClosureType", spec)
        self.assertIn("OwnedClosureExpr", spec)
        self.assertIn('@volatile_write.[T](ptr, val) -> unit', spec)
        self.assertIn('`-> unit ! ErrorType`', spec)
        self.assertIn('"=>" Expr | Block', spec)

        cheat = (REPO_ROOT / "docs" / "AGENT_CHEATSHEET.md").read_text(encoding="utf-8")
        self.assertIn("fn f() -> void", cheat)
        self.assertIn("fn f() -> unit", cheat)
        self.assertIn("sink [caps] fn(...)", cheat)

        rfc = (
            REPO_ROOT / "docs" / "specs" / "INTERFACE_ESCAPING_CLOSURES_ASYNC_RFC.md"
        ).read_text(encoding="utf-8")
        self.assertIn('OwnedClosureExpr = "sink" [ CaptureList ] "fn"', rfc)
        self.assertIn('"=>" Expr | Block', rfc)

    def test_std_and_fmx_examples_have_no_non_ffi_arrow_void(self) -> None:
        for rel_dir in ("std", "examples"):
            for path in sorted((REPO_ROOT / rel_dir).rglob("*.fmx")):
                text = path.read_text(encoding="utf-8")
                for lineno, line in enumerate(text.splitlines(), start=1):
                    if "extern \"C\"" in line or line.lstrip().startswith("//"):
                        continue
                    self.assertIsNone(
                        NON_FFI_VOID_RE.search(line),
                        f"{path.relative_to(REPO_ROOT)}:{lineno}: unexpected `-> void` in Fermix source",
                    )


class Stage1UnitAndClosureUnifyTests(Stage1TestCase):
    """End-to-end Stage-1 checks (executed when a host C23 compiler is available)."""

    work_prefix = "fmx_stage1_unit_closure_"

    @classmethod
    def setUpClass(cls) -> None:
        if not _has_c_compiler():
            raise unittest.SkipTest("No host C compiler found on PATH")
        super().setUpClass()

    def test_canonical_unit_in_functions_closures_and_fallible_returns(self) -> None:
        src = """module test_unit_canon;

extern "C" fn ext_void_fn(p: *void, q: *var void) -> void;

export "C" fn add_unit_canon(inout dst: i64, delta: i64) -> unit {
    dst = dst + delta;
}

fn check_nonzero(x: i64) -> unit ! i32 {
    if x == 0 {
        fail 7;
    }
    return unit;
}

fn forward_check(x: i64) -> unit ! i32 {
    return check_nonzero(x)?;
}

fn check_legacy_empty_tuple(x: i64) -> () ! i32 {
    if x < 0 {
        fail 9;
    }
    return ();
}

fn run_unit_checks(x: i64) -> i32 ! i32 {
    forward_check(x)?;
    check_legacy_empty_tuple(x)?;
    return 1;
}

fn apply_thunk(f: fn() -> unit) -> unit {
    f();
}

fn apply_i64(x: i64, f: fn(i64) -> i64) -> i64 {
    return f(x);
}

fn make_escaping_arrow(k: i64) -> sink fn(i64) -> i64 using (Alloc) {
    return sink [k] fn(x: i64) -> i64 => x + k;
}

fn make_escaping_unit() -> sink fn() -> unit {
    return sink fn() -> unit {
        return;
    };
}

fn main() -> i32 using (Alloc) {
    var total: i64 = 0;
    add_unit_canon(inout total, 10);
    let ok_u: i32 = run_unit_checks(total) catch 0;
    apply_thunk(fn() -> unit { return; });
    apply_thunk(fn() -> () { return; });
    let r1: i64 = apply_i64(5, fn(x: i64) -> i64 => x * 2);
    let esc_add: sink fn(i64) -> i64 = make_escaping_arrow(4);
    let esc_unit: sink fn() -> unit = make_escaping_unit();
    esc_unit();
    if total == 10 && ok_u == 1 && r1 == 10 && esc_add(6) == 10 {
        return 0;
    }
    return 1;
}
"""
        c_text, _ = self.check_emit_compile_run(
            "unit_canon_e2e",
            src,
            link_runtime=False,
            sanitize="address,undefined",
        )
        self.assertIn("void add_unit_canon(", c_text)
        self.assertIn("uint8_t _unit;", c_text)
        self.assertNotIn("void ok;", c_text)

    def test_empty_tuple_arrow_closure_emits_void_return(self) -> None:
        src = """module test_empty_tuple_cl;

fn side_noop(x: i64) -> unit {
    let _unused: i64 = x;
    return;
}

fn run_cb(x: i64, f: fn(i64) -> ()) -> unit {
    f(x);
}

fn main() -> i32 {
    run_cb(1, fn(v: i64) -> () => side_noop(v));
    return 0;
}
"""
        self.check_emit_compile_run(
            "empty_tuple_arrow_cl",
            src,
            link_runtime=False,
            sanitize="address,undefined",
        )

    def test_non_ffi_void_return_rejected(self) -> None:
        src = """module neg_void_ret;

fn bad() -> void {
    return;
}
"""
        res = self.check_fmx("neg_void_ret", src)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("E1005", res.stdout + res.stderr)

    def test_export_c_void_return_rejected(self) -> None:
        src = """module neg_export_void;

export "C" fn bad_export() -> void {
    return;
}
"""
        res = self.check_fmx("neg_export_void", src)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("E1005", res.stdout + res.stderr)

    def test_non_ffi_void_param_and_closure_return_rejected(self) -> None:
        src_param = """module neg_void_param;

fn bad_param(x: void) -> unit {
    let _y = x;
}
"""
        res_param = self.check_fmx("neg_void_param", src_param)
        self.assertNotEqual(res_param.returncode, 0)
        self.assertIn("E1005", res_param.stdout + res_param.stderr)

        src_cl = """module neg_void_cl;

fn bad_cl() -> unit {
    let _f = fn(x: i64) -> void => x;
}
"""
        res_cl = self.check_fmx("neg_void_cl", src_cl)
        self.assertNotEqual(res_cl.returncode, 0)
        self.assertIn("E1005", res_cl.stdout + res_cl.stderr)

    def test_malformed_and_pipe_closures_rejected(self) -> None:
        src_pipe = """module neg_pipe_cl;

fn bad() -> i64 {
    let f = |x| x + 1;
    return f(1);
}
"""
        res_pipe = self.check_fmx("neg_pipe_cl", src_pipe)
        self.assertNotEqual(res_pipe.returncode, 0)
        self.assertIn("E1007", res_pipe.stdout + res_pipe.stderr)

        src_malformed = """module neg_malformed_cl;

fn bad() -> unit {
    let _f = fn(x: i64) -> i64;
}
"""
        res_malformed = self.check_fmx("neg_malformed_cl", src_malformed)
        self.assertNotEqual(res_malformed.returncode, 0)
        self.assertIn("E1007", res_malformed.stdout + res_malformed.stderr)


if __name__ == "__main__":
    unittest.main()
