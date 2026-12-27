"""Unit tests for strongly-typed newtype IR handles in Stage-1 F-Core."""

from __future__ import annotations

import os
import subprocess
import unittest

from tests._stage1_harness import REPO_ROOT, RUNTIME_C, RUNTIME_DIR, Stage1TestCase

FCORE_V2_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "fcore_v2.fmx"
CHECKER_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "checker.fmx"
EMIT_C23_FMX = REPO_ROOT / "bootstrap" / "stage1" / "src" / "emit_c23.fmx"


class TypedIrHandlesTests(Stage1TestCase):
    work_prefix = "fmx_ir_typed_handles_"
    need_stage1 = True
    detect_c_std = True

    def test_handle_newtypes_declared_in_ir_modules(self) -> None:
        fcore_src = FCORE_V2_FMX.read_text(encoding="utf-8")
        for handle in (
            "TypeId",
            "LayoutId",
            "FnId",
            "GlobalId",
            "ExprId",
            "LoadId",
            "StoreId",
            "DeclId",
            "SymId",
        ):
            self.assertIn(f"pub struct {handle} {{", fcore_src)

        checker_src = CHECKER_FMX.read_text(encoding="utf-8")
        self.assertIn("fc2_fn_ret_type(v2, fid)", checker_src)
        self.assertIn("fc2_decl_sym(v2, did)", checker_src)

        emit_src = EMIT_C23_FMX.read_text(encoding="utf-8")
        self.assertIn("fc2_find_fn_id(v2, stream, src, sym_id_new(name_pos))", emit_src)
        self.assertIn("tid: TypeId", emit_src)

        self.assertIn("fn fc2_expr_is_ident_tok(m: FcoreV2Module, eid: ExprId,", fcore_src)
        self.assertIn("fn fc2_expr_var_plus_const(m: FcoreV2Module, eid: ExprId,", fcore_src)
        self.assertNotIn("fn fc2_expr_is_ident_tok(m: FcoreV2Module, eid: i64,", fcore_src)
        self.assertNotIn("fn fc2_expr_var_plus_const(m: FcoreV2Module, eid: i64,", fcore_src)
        self.assertNotIn("eid: i64,", fcore_src)

    def test_typed_handles_compile_and_run_via_c23(self) -> None:
        src_path = self.write_file(
            "typed_handles_ok.fmx",
            """module typed_handles_ok;

pub struct TypeId {
    pub idx: i64,
}

pub struct FnId {
    pub idx: i64,
}

pub struct ExprId {
    pub idx: i64,
}

fn type_id_new(v: i64) -> TypeId { return TypeId.{ idx: v }; }
fn type_id_none() -> TypeId { return TypeId.{ idx: -1 }; }
fn type_id_is_valid(id: TypeId) -> bool { return id.idx >= 0; }

fn fn_id_new(v: i64) -> FnId { return FnId.{ idx: v }; }
fn fn_id_none() -> FnId { return FnId.{ idx: -1 }; }
fn fn_id_is_valid(id: FnId) -> bool { return id.idx >= 0; }

fn expr_id_new(v: i64) -> ExprId { return ExprId.{ idx: v }; }

fn combine(t: TypeId, f: FnId, e: ExprId) -> i64 {
    if !type_id_is_valid(t) || !fn_id_is_valid(f) {
        return -1;
    }
    return t.idx * 100 + f.idx * 10 + e.idx;
}

fn main() -> i32 {
    let bad_t: TypeId = type_id_none();
    let bad_f: FnId = fn_id_none();
    if type_id_is_valid(bad_t) || fn_id_is_valid(bad_f) {
        return 2;
    }
    let res: i64 = combine(type_id_new(3), fn_id_new(4), expr_id_new(5));
    return if res == 345 { 0 } else { 1 };
}
""",
        )
        c_path = self.work / "typed_handles_ok.c"
        bin_path = self.work / "typed_handles_ok"

        emit = subprocess.run(
            [str(self.fermix1), str(src_path), str(c_path)],
            check=False,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(emit.returncode, 0, msg=emit.stderr or emit.stdout)
        c_text = c_path.read_text(encoding="utf-8")
        self.assertIn("typedef struct TypeId", c_text)
        self.assertIn("typedef struct FnId", c_text)
        self.assertIn("typedef struct ExprId", c_text)

        cc_proc = subprocess.run(
            [
                self.cc,
                self.c_std,
                "-O2",
                f"-I{RUNTIME_DIR}",
                str(c_path),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ],
            check=False,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(cc_proc.returncode, 0, msg=cc_proc.stderr or cc_proc.stdout)

        run_proc = subprocess.run([str(bin_path)], check=False, capture_output=True, text=True)
        self.assertEqual(run_proc.returncode, 0, msg=run_proc.stderr or run_proc.stdout)

    def test_mismatched_handle_category_rejected_at_compile_time(self) -> None:
        src_path = self.write_file(
            "typed_handles_mismatch.fmx",
            """module typed_handles_mismatch;

pub struct TypeId {
    pub idx: i64,
}

pub struct FnId {
    pub idx: i64,
}

fn fn_id_new(v: i64) -> FnId { return FnId.{ idx: v }; }
fn accept_type(t: TypeId) -> i64 { return t.idx; }

fn main() -> i32 {
    let f: FnId = fn_id_new(7);
    let v: i64 = accept_type(f);
    return if v == 7 { 0 } else { 1 };
}
""",
        )
        bin_path = self.work / "typed_handles_mismatch"
        build = subprocess.run(
            [str(self.fermix1), "build", str(src_path), "-o", str(bin_path)],
            check=False,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(build.returncode, 0, msg="Expected compile-time type error for FnId -> TypeId")
        diag = (build.stderr or "") + (build.stdout or "")
        self.assertIn("TypeId", diag)
        self.assertIn("FnId", diag)


if __name__ == "__main__":
    unittest.main()
