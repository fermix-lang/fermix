#!/usr/bin/env python3
"""Issue #549 Phase 2 (P1 Expressiveness) regression tests for local `let`/`var`
type inference in Stage-1:

1. Method-call receiver inference without hanging (`let x = p.sum();` for both
   free-function UFCS methods and `impl` block methods).
2. Enum struct-variant literal inference and valid C23 emission
   (`let m = Msg.Move.{ x: 10, y: 20 };`).
3. Monomorphized generic struct inference (`inf_tp <= -100`) emitted with the
   concrete mangled C type instead of `auto` and preserved in `locals` for
   subsequent field inference (`let b = Box.[i64].{ val: 42 }; let v = b.val;`).
4. Explicit Stage-1 diagnostics for uninferrable type-omitted `let`/`var`
   initializers (`let x = [];` -> E3010, `let x = no_such_var;` -> E3011).
5. Postfix field/index chains after direct calls (`let x = make_point(1, 2).x;`)
   and exact type preservation for `x = if ...` / `x = match ...` instead of
   silent `int64_t` truncation.
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class LocalLetTypeInferenceTests(Stage1TestCase):
    work_prefix = "fermix_local_let_type_inference_"

    def _run_c23(self, stem: str, source: str, expected_rc: int = 0) -> str:
        c_text, _ = self.check_emit_compile_run(
            stem,
            source,
            link_runtime=False,
            extra_cflags=["-O2"],
            expected_rc=expected_rc,
        )
        return c_text

    def _expect_check_error(self, stem: str, source: str, expected_code: str) -> str:
        res = self.check_fmx(stem, source)
        combined = f"{res.stdout}\n{res.stderr}"
        self.assertNotEqual(
            res.returncode,
            0,
            f"Expected check failure ({expected_code}) for {stem}, but succeeded:\n{combined}",
        )
        self.assertIn(
            expected_code,
            combined,
            f"Expected diagnostic `{expected_code}` for {stem}, got:\n{combined}",
        )
        return combined

    def test_method_call_free_fn_and_impl(self) -> None:
        src_free = """\
module let_infer_method_free;
struct Point { x: i64, y: i64 }
fn Point_sum(p: Point) -> i64 { return p.x + p.y; }
fn main() -> i32 {
    let p = Point.{ x: 3, y: 4 };
    let x = p.sum();
    if x == 7 { return 0; }
    return 1;
}
"""
        c_free = self._run_c23("method_free", src_free)
        self.assertIn("int64_t x = Point_sum(p);", c_free)

        src_impl = """\
module let_infer_method_impl;
struct Point { x: i64, y: i64 }
impl Point {
    fn sum(self: Point) -> i64 { return self.x + self.y; }
}
fn main() -> i32 {
    let p = Point.{ x: 10, y: 32 };
    let x = p.sum();
    if x == 42 { return 0; }
    return 1;
}
"""
        c_impl = self._run_c23("method_impl", src_impl)
        self.assertIn("int64_t x = Point_sum(p);", c_impl)

    def test_enum_struct_variant_literal(self) -> None:
        src = """\
module let_infer_enum_struct_variant;
enum Msg {
    Move { x: i64, y: i64 },
    Quit,
}
fn main() -> i32 {
    let m = Msg.Move.{ x: 10, y: 20 };
    match m {
        Msg.Move { x, y } => {
            if x + y == 30 { return 0; }
            return 1;
        }
        Msg.Quit => { return 2; }
    }
}
"""
        c_text = self._run_c23("enum_struct_variant", src)
        self.assertIn("Msg m = (Msg){ .tag = Msg_Tag_Move, .payload.Move = { .x = 10, .y = 20 } };", c_text)

    def test_monomorphized_generic_struct_and_local_field(self) -> None:
        src_lit = """\
module let_infer_mono_struct_lit;
struct Box[T] { val: T }
fn main() -> i32 {
    let b = Box.[i64].{ val: 42 };
    let v = b.val;
    if v == 42 { return 0; }
    return 1;
}
"""
        c_lit = self._run_c23("mono_struct_lit", src_lit)
        self.assertIn("Box__i64 b = (Box__i64){ .val = 42 };", c_lit)
        self.assertIn("int64_t v = b.val;", c_lit)

        src_call = """\
module let_infer_mono_struct_call;
struct Pair[A, B] { first: A, second: B }
fn make_pair[A, B](a: A, b: B) -> Pair[A, B] {
    return Pair.[A, B].{ first: a, second: b };
}
fn main() -> i32 {
    let p = make_pair.[i64, i32](10, 20);
    if p.first == 10 && p.second == 20 { return 0; }
    return 1;
}
"""
        c_call = self._run_c23("mono_struct_call", src_call)
        self.assertIn("Pair__i64__i32 p = make_pair__i64__i32(10, 20);", c_call)

    def test_direct_call_postfix_chain(self) -> None:
        src = """\
module let_infer_direct_call_postfix;
struct Point { x: i64, y: i64 }
fn make_point(x: i64, y: i64) -> Point {
    return Point.{ x: x, y: y };
}
fn main() -> i32 {
    let x = make_point(11, 22).x;
    let y = make_point(11, 22).y;
    if x + y == 33 { return 0; }
    return 1;
}
"""
        c_text = self._run_c23("direct_call_postfix", src)
        self.assertIn("int64_t x = make_point(11, 22).x;", c_text)
        self.assertIn("int64_t y = make_point(11, 22).y;", c_text)

    def test_assign_if_and_match_inferred_double(self) -> None:
        src = """\
module let_infer_assign_if_match;
fn main() -> i32 {
    var x = 0.0;
    x = if true { 3.5 } else { 1.5 };
    var y = 0.0;
    y = match 1 {
        1 => 2.5,
        _ => 0.5,
    };
    if x + y == 6.0 { return 0; }
    return 1;
}
"""
        c_text = self._run_c23("assign_if_match", src)
        self.assertIn("double x = 0.0;", c_text)
        self.assertIn("double y = 0.0;", c_text)
        self.assertNotIn("int64_t __fmx_expr_", c_text)

    def test_primitive_struct_match_let_inference(self) -> None:
        src = """\
module let_infer_basics;
struct Vec2 { x: f64, y: f64 }
enum Kind { A, B }
fn main() -> i32 {
    let n = 42;
    let f = 1.5;
    let b = true;
    let v = Vec2.{ x: f, y: 2.5 };
    let k = Kind.A;
    let code = match k {
        Kind.A => 10,
        Kind.B => 20,
    };
    if n == 42 && b && v.x + v.y == 4.0 && code == 10 { return 0; }
    return 1;
}
"""
        c_text = self._run_c23("basics", src)
        self.assertIn("int64_t n = 42;", c_text)
        self.assertIn("double f = 1.5;", c_text)
        self.assertIn("bool b = true;", c_text)
        self.assertIn("Vec2 v = (Vec2){ .x = f, .y = 2.5 };", c_text)
        self.assertIn("Kind k = Kind_A;", c_text)
        self.assertIn("int64_t code =", c_text)

    def test_reject_empty_array_literal_let(self) -> None:
        src = """\
module let_infer_neg_empty_array;
fn main() -> i32 {
    let x = [];
    return 0;
}
"""
        self._expect_check_error("neg_empty_array", src, "E3010")

    def test_reject_unknown_identifier_let(self) -> None:
        src = """\
module let_infer_neg_unknown_ident;
fn main() -> i32 {
    let x = no_such_var;
    return 0;
}
"""
        self._expect_check_error("neg_unknown_ident", src, "E3011")


if __name__ == "__main__":
    unittest.main()
