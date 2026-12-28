"""Behavioral contract tests for FcoreV2Module declaration/header tables.

Exercises inline generic bounds (`[T: Add + Eq]`), generic `fn`/`struct`/`impl`
declarations, `impl` operator overloads, and built-in/named `using(...)`
clauses through Stage-1 `check`, `emit`, `emit-fcore-v2` and native C23
compile/run, and pins the read-only lookup helper boundaries in `fcore_v2.fmx`.
"""

from __future__ import annotations

import re
import subprocess
import unittest

try:
    from tests._stage1_harness import REPO_ROOT, Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT, Stage1TestCase

FCORE_V2_PATH = REPO_ROOT / "bootstrap" / "stage1" / "src" / "fcore_v2.fmx"


class FcoreV2DeclTablesTests(Stage1TestCase):
    work_prefix = "fmx_fcore_v2_decl_tables_"
    detect_c_std = True

    def _run_clean(self, args: list[str], label: str) -> subprocess.CompletedProcess[str]:
        res = self.run_fmx(*args, check=False)
        combined = f"{res.stdout}\n{res.stderr}"
        self.assertEqual(res.returncode, 0, f"[{label}] failed:\n{combined}")
        self.assertNotIn("warning", combined.lower(), f"[{label}] emitted warnings:\n{combined}")
        return res

    def _emit_fcore_v2(self, name: str, fmx_path) -> str:
        fc2_path = self.work / f"{name}.fc2"
        self._run_clean(["emit-fcore-v2", str(fmx_path), str(fc2_path)], f"{name} emit-fcore-v2")
        text = fc2_path.read_text(encoding="utf-8")
        self.assertIn("; verifier: ok", text)
        return text

    def test_inline_generic_bounds_operator_overload_and_using_contract(self) -> None:
        src = """module fcore_v2_decl_tables_contract;

interface Add {
    fn plus(self: Self, delta: i64) -> i64;
}

interface Eq {
    fn same_as(self: Self, target: i64) -> bool;
}

struct Scalar {
    value: i64,
}

impl Add for Scalar {
    fn plus(self: Scalar, delta: i64) -> i64 {
        return self.value + delta;
    }
}

impl Eq for Scalar {
    fn same_as(self: Scalar, target: i64) -> bool {
        return self.value == target;
    }
}

struct Vec2 {
    x: i64,
    y: i64,
}

impl Vec2 {
    fn add(self: Vec2, rhs: Vec2) -> Vec2 {
        return Vec2.{ x: self.x + rhs.x, y: self.y + rhs.y };
    }
}

struct Holder[T: Add + Eq] {
    value: T,
}

impl[T: Add + Eq] Add for Holder[T] {
    fn plus(self: Holder[T], delta: i64) -> i64 {
        return self.value.plus(delta);
    }
}

impl[T: Add + Eq] Eq for Holder[T] {
    fn same_as(self: Holder[T], target: i64) -> bool {
        return self.value.same_as(target);
    }
}

fn add_generic[T: Add + Eq](x: T, delta: i64) -> i64 {
    return x.plus(delta);
}

fn eq_generic[T: Add + Eq](x: T, target: i64) -> bool {
    return x.same_as(target);
}

struct Ctx {
    count: i64,
}

fn bump(d: i64) -> i64 using (inout c: Ctx) {
    c.count = c.count + d;
    return c.count;
}

fn alloc_probe() -> i64 using (Alloc) {
    return 1;
}

fn log_and_return(v: i64) -> i64 using (IO) {
    @print("decl_tables_ok");
    return v;
}

fn main() -> i32 using (IO, Alloc) {
    let s1: Scalar = Scalar.{ value: 20 };
    if add_generic(s1, 22) != 42 || !eq_generic(s1, 20) { return 1; }
    let h1: Holder[Scalar] = Holder.[Scalar].{ value: s1 };
    let hv: Scalar = h1.value;
    if hv.plus(22) != 42 || !hv.same_as(20) { return 2; }
    let v1: Vec2 = Vec2.{ x: 19, y: 20 };
    let v2: Vec2 = Vec2.{ x: 23, y: 22 };
    let v3: Vec2 = v1 + v2;
    if v3.x != 42 || v3.y != 42 { return 3; }
    var ctx: Ctx = Ctx.{ count: 41 };
    var bumped: i64 = 0;
    with (c = inout ctx) {
        bumped = bump(1);
    }
    if bumped != 42 || ctx.count != 42 { return 4; }
    let alloc_v: i64 = alloc_probe();
    let out_v: i64 = log_and_return(alloc_v + bumped);
    if out_v != 43 { return 5; }
    return 0;
}
"""
        fmx = self.write_file("decl_tables_contract.fmx", src)
        self._run_clean(["check", str(fmx)], "decl_tables_contract check")
        c_path = self.work / "decl_tables_contract.c"
        self._run_clean(["emit", str(fmx), str(c_path)], "decl_tables_contract emit")

        fc2 = self._emit_fcore_v2("decl_tables_contract", fmx)
        self.assertIn("effects=IO|Alloc", fc2)
        self.assertIn("effects=Alloc", fc2)
        self.assertIn("effects=IO", fc2)

        run_res = self.compile_and_run_c(
            "decl_tables_contract",
            c_path,
            link_runtime=True,
            sanitize="address,undefined",
            expected_rc=0,
        )
        self.assertIn("decl_tables_ok", run_res.stdout)

    def test_generic_struct_impl_bounds_and_io_alloc_using_contract(self) -> None:
        src = """module fcore_v2_decl_tables_extra;

interface Add {
    fn plus(self: Self, delta: i64) -> i64;
}

interface Eq {
    fn same_as(self: Self, target: i64) -> bool;
}

struct Scalar {
    value: i64,
}

impl Add for Scalar {
    fn plus(self: Scalar, delta: i64) -> i64 {
        return self.value + delta;
    }
}

impl Eq for Scalar {
    fn same_as(self: Scalar, target: i64) -> bool {
        return self.value == target;
    }
}

struct Box[T: Add + Eq] {
    inner: T,
}

impl[T: Add + Eq] Add for Box[T] {
    fn plus(self: Box[T], delta: i64) -> i64 {
        return self.inner.plus(delta);
    }
}

fn add[T: Add + Eq](x: T, d: i64) -> i64 {
    return x.plus(d);
}

struct Ctx {
    count: i64,
}

fn bump(d: i64) -> i64 using (inout c: Ctx) {
    c.count = c.count + d;
    return c.count;
}

fn io_alloc_probe(v: i64) -> i64 using (IO, Alloc) {
    @print("decl_tables_extra_ok");
    return v;
}

fn main() -> i32 using (IO, Alloc) {
    let s: Scalar = Scalar.{ value: 40 };
    if add(s, 2) != 42 { return 1; }
    let b: Box[Scalar] = Box.[Scalar].{ inner: s };
    let bv: Scalar = b.inner;
    if add(bv, 1) != 41 { return 2; }
    var ctx: Ctx = Ctx.{ count: 0 };
    var out: i64 = 0;
    with (c = inout ctx) {
        out = bump(42);
    }
    if out != 42 || ctx.count != 42 { return 3; }
    if io_alloc_probe(out) != 42 { return 4; }
    return 0;
}
"""
        fmx = self.write_file("decl_tables_extra.fmx", src)
        self._run_clean(["check", str(fmx)], "decl_tables_extra check")
        c_path = self.work / "decl_tables_extra.c"
        self._run_clean(["emit", str(fmx), str(c_path)], "decl_tables_extra emit")

        fc2 = self._emit_fcore_v2("decl_tables_extra", fmx)
        self.assertIn("effects=IO|Alloc", fc2)

        run_res = self.compile_and_run_c(
            "decl_tables_extra",
            c_path,
            link_runtime=True,
            sanitize="address,undefined",
            expected_rc=0,
        )
        self.assertIn("decl_tables_extra_ok", run_res.stdout)

    def test_readonly_table_lookup_helper_bounds_and_slots(self) -> None:
        source = FCORE_V2_PATH.read_text(encoding="utf-8")

        def body_of(fn_name: str) -> str:
            m = re.search(
                rf"fn {re.escape(fn_name)}\([^)]*\)\s*->\s*i64\s+using\s*\(FFI\)\s*\{{",
                source,
            )
            self.assertIsNotNone(m, f"missing helper {fn_name}")
            assert m is not None
            depth = 0
            i = m.end() - 1
            while i < len(source):
                if source[i] == "{":
                    depth += 1
                elif source[i] == "}":
                    depth -= 1
                    if depth == 0:
                        return source[m.start() : i + 1]
                i += 1
            raise AssertionError(f"unterminated helper body for {fn_name}")

        using_body = body_of("fc2_find_using_clause_by_fn")
        self.assertIn("if fn_idx < 0 { return -1; }", using_body)
        self.assertIn("fc2_using_fn_idx(m, i) == fn_idx", using_body)

        op_body = body_of("fc2_find_op_overload_by_impl")
        self.assertIn("if impl_decl_idx < 0 { return -1; }", op_body)
        self.assertIn("fc2_op_overload_impl(m, i) == impl_decl_idx", op_body)
        self.assertIn("fc2_op_overload_op(m, i) == op_tok", op_body)

        gen_decl_body = body_of("fc2_decl_gen_param_count")
        self.assertIn("if decl_idx < 0 { return 0; }", gen_decl_body)
        self.assertIn("fc2_gen_param_decl(m, i) == decl_idx", gen_decl_body)

        gen_bound_body = body_of("fc2_gen_param_where_bound_count")
        self.assertIn("if gen_param_id < 0 { return 0; }", gen_bound_body)
        self.assertIn("fc2_where_bound_param(m, i) == gen_param_id", gen_bound_body)


if __name__ == "__main__":
    unittest.main()
