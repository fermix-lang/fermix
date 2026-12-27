"""End-to-end Stage-1 contract tests for UFCS `.inout.` slice sugar and `if`-expr struct-literal disambiguation."""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase, run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, run_cmd as _run


class Stage1MethodSugarAndStructLiteralTests(Stage1TestCase):
    work_prefix = "fermix_method_sugar_"

    def _run_e2e(self, case_name: str, source: str, expected_rc: int = 0) -> str:
        c_text, _ = self.check_emit_compile_run(case_name, source, expected_rc=expected_rc)
        return c_text

    def test_if_expr_uppercase_const_comparison_not_struct_lit(self) -> None:
        """Issue #190 bug 1: `if v == C { a } else { b }` must not parse `C { a }` as struct literal."""
        source = """\
module repro_if5;

const C: u32 = 0u32;
const LIMIT: u32 = 10u32;

struct Pair {
    x: i64,
    y: i64
}

fn select_eq(v: u32, a: i64, b: i64) -> i64 {
    let x = if v == C { a } else { b };
    return x;
}

fn select_chain(v: u32, a: i64, b: i64, c: i64) -> i64 {
    let res = if v == C { a } else if v < LIMIT { b } else { c };
    return res;
}

fn make_pair(v: u32, a: i64, b: i64) -> Pair {
    let p = if v == C { Pair.{ x: a, y: b } } else { Pair.{ x: b, y: a } };
    return p;
}

fn main() -> i32 {
    let r1 = select_eq(0u32, 10, 20);
    let r2 = select_eq(1u32, 10, 20);
    let r3 = select_chain(0u32, 1, 2, 3);
    let r4 = select_chain(5u32, 1, 2, 3);
    let r5 = select_chain(99u32, 1, 2, 3);
    let p0 = make_pair(0u32, 7, 9);
    let p1 = make_pair(2u32, 7, 9);
    if r1 != 10 { return 1; }
    if r2 != 20 { return 2; }
    if r3 != 1 { return 3; }
    if r4 != 2 { return 4; }
    if r5 != 3 { return 5; }
    if p0.x != 7 || p0.y != 9 { return 6; }
    if p1.x != 9 || p1.y != 7 { return 7; }
    return 0;
}
"""
        emitted = self._run_e2e("issue_190_if_expr_const", source, expected_rc=0)
        self.assertNotIn("(C){", emitted)
        self.assertNotIn("(LIMIT){", emitted)

    def test_dotless_struct_literal_still_rejected_e1005(self) -> None:
        """Dotless struct literal on a real struct type must still fail check with E1005."""
        source = """\
module repro_dotless_struct;

struct Boxed {
    a: i64
}

fn main() -> i32 {
    let a: i64 = 1;
    let b = Boxed { a };
    return b.a as i32;
}
"""
        src_path = self.work / "issue_190_dotless_e1005.fmx"
        src_path.write_text(source, encoding="utf-8")
        chk = _run([str(self.stage1), "check", str(src_path)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E1005", chk.stdout + chk.stderr)

    def test_struct_fixed_array_field_const_length_build_and_run(self) -> None:
        source = """\
module struct_const_array_len;

const CAP: usize = 16;
const NESTED: usize = CAP - 4;

struct Ring {
    buf: [i32; CAP],
    tail: [i32; NESTED]
}

fn main() -> i32 {
    var r: Ring = Ring.{ buf: [0; CAP], tail: [0; NESTED] };
    r.buf[3] = 7;
    r.tail[2] = 5;
    if r.buf[3] != 7 { return 1; }
    if r.tail[2] != 5 { return 2; }
    return 0;
}
"""
        fmx = self.write_file("struct_const_array_len.fmx", source)
        chk = self.run_fmx("check", str(fmx))
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")
        c_path = self.work / "struct_const_array_len.c"
        build = self.run_fmx("build", "--emit-c", str(fmx), "-o", str(c_path))
        self.assertEqual(build.returncode, 0, f"build --emit-c failed:\n{build.stdout}\n{build.stderr}")
        self.compile_and_run_c("struct_const_array_len", c_path, link_runtime=True, expected_rc=0)

    def test_inout_method_sugar_fixed_array_to_inout_slice(self) -> None:
        """Issue #190 bug 2: exact repro — `.inout.` method sugar passing fixed array to `inout [T]`."""
        source = """\
module repro_slice;

struct Ctx { n: i64 }

impl Ctx {
    fn touch(inout self: Ctx, inout buf: [u32], v: u32) -> i64 {
        if buf.len > 0 { buf[0] = v; }
        return self.n + (buf.len as i64);
    }
}

fn main() -> i32 {
    var c = Ctx.{ n: 1 };
    var buf: [u32; 4] = [1u32, 2u32, 3u32, 4u32];
    let r = c.inout.touch(inout buf, 7u32);
    return (r + (buf[0] as i64)) as i32;
}
"""
        # Expected: r = 1 + 4 = 5; buf[0] = 7; total = 12
        emitted = self._run_e2e("issue_190_inout_fixed_array_slice", source, expected_rc=12)
        self.assertIn("Ctx_touch(&c, buf, (size_t)4, 7)", emitted)

    def test_method_sugar_slice_variants_inout_readonly_and_subslice(self) -> None:
        """Issue #190 bug 2 matrix: existing `[T]` slice, read-only `[T]`, subslice, and plain `.method`."""
        source = """\
module repro_slice_matrix;

struct Acc {
    bias: i64
}

impl Acc {
    fn bump(inout self: Acc, inout dst: [u32], src: [u32], delta: u32) -> i64 {
        if dst.len > 0 && src.len > 0 {
            dst[0] = src[0] + delta;
        }
        self.bias = self.bias + (dst.len as i64) + (src.len as i64);
        return self.bias;
    }

    fn sum(self: Acc, xs: [u32]) -> i64 {
        var total: i64 = self.bias;
        var i: usize = 0;
        while i < xs.len {
            total = total + (xs[i] as i64);
            i = i + 1;
        }
        return total;
    }
}

fn forward_slices(inout a: Acc, inout dst: [u32], src: [u32]) -> i64 {
    return a.inout.bump(inout dst, src, 5u32);
}

fn main() -> i32 {
    var a = Acc.{ bias: 2 };
    var dst: [u32; 3] = [10u32, 20u32, 30u32];
    let src: [u32; 2] = [3u32, 4u32];

    // 1. Fixed arrays passed to inout [u32] and read-only [u32] via .inout. sugar
    let b1 = a.inout.bump(inout dst, src, 1u32);
    // dst[0] = 3 + 1 = 4, a.bias = 2 + 3 + 2 = 7
    if b1 != 7 || dst[0] != 4u32 { return 1; }

    // 2. Existing [u32] slice parameters forwarded via .inout. sugar
    let b2 = forward_slices(inout a, inout dst, src);
    // dst[0] = 3 + 5 = 8, a.bias = 7 + 3 + 2 = 12
    if b2 != 12 || dst[0] != 8u32 { return 2; }

    // 3. Subslice passed via .inout. sugar
    let b3 = a.inout.bump(inout dst[1..3], src[1..2], 2u32);
    // dst[1] = src[1] + 2 = 6, a.bias = 12 + 2 + 1 = 15
    if b3 != 15 || dst[1] != 6u32 { return 3; }

    // 4. Plain (non-.inout.) method sugar with read-only slice argument
    let s1 = a.sum(dst);
    // 15 + (8 + 6 + 30) = 59
    if s1 != 59 { return 4; }

    return 0;
}
"""
        self._run_e2e("issue_190_slice_matrix", source, expected_rc=0)


if __name__ == "__main__":
    unittest.main()
