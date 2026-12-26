"""End-to-end checks for bare leading-dot error variants in fallible contexts."""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import REPO_ROOT, Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT, Stage1TestCase
    from _stage1_harness import run_cmd as _run


class FallibleDotErrorVariantTests(Stage1TestCase):
    work_prefix = "fmx_dot_err_var_"

    def _compile_and_run(self, name: str, src: str) -> tuple[str, int]:
        fmx = self.work / f"{name}.fmx"
        c_file = self.work / f"{name}.c"
        bin_file = self.work / (f"{name}.exe" if os.name == "nt" else name)
        fmx.write_text(src, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        self.assertEqual(em.returncode, 0, f"emit failed:\n{em.stdout}\n{em.stderr}")

        c_text = c_file.read_text(encoding="utf-8")
        link_flags = ["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread", "-lm"]
        cc_res = _run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-DFMX_SINGLE_THREADED",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(REPO_ROOT / "runtime"),
                str(c_file),
                str(REPO_ROOT / "runtime" / "fermix_std.c"),
                *link_flags,
                "-o",
                str(bin_file),
            ]
        )
        self.assertEqual(
            cc_res.returncode,
            0,
            f"C23 compile failed:\n{cc_res.stdout}\n{cc_res.stderr}\n--- C ---\n{c_text}",
        )

        run_res = _run([str(bin_file)])
        return c_text, run_res.returncode

    def _assert_rejected_e1006(self, name: str, src: str, expected_substr: str) -> None:
        fmx = self.work / f"{name}.fmx"
        c_file = self.work / f"{name}.c"
        fmx.write_text(src, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        chk_out = chk.stdout + chk.stderr
        self.assertNotEqual(chk.returncode, 0, f"{name} unexpectedly passed check:\n{chk_out}")
        self.assertIn("E1006", chk_out, f"{name} missing E1006:\n{chk_out}")
        self.assertIn(expected_substr, chk_out, f"{name} missing '{expected_substr}':\n{chk_out}")

        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        em_out = em.stdout + em.stderr
        self.assertNotEqual(em.returncode, 0, f"{name} unexpectedly emitted C23:\n{em_out}")

    def test_block_body_fallible_fn_unit_payload_and_struct_variants(self) -> None:
        src = """module test_dot_err_fn;

enum MyErr {
    BadInput,
    Zero,
    TooBig(i64),
    Details { code: i64, tag: i64 },
}

enum MyOk {
    Good,
    Val(i64),
}

fn check_val(x: i64) -> i64 ! MyErr {
    if x < 0 {
        fail .BadInput;
    }
    if x == 0 {
        fail .Zero;
    }
    if x > 100 {
        fail .TooBig(x);
    }
    if x == 42 {
        fail .Details.{ code: 42, tag: 7 };
    }
    return x + 1;
}

fn check_distinct_enums(x: i64) -> MyOk ! MyErr {
    if x < 0 {
        fail .BadInput;
    }
    if x == 0 {
        return .Good;
    }
    return .Val(x);
}

fn fail_via_ctrl(x: i64) -> i64 ! MyErr {
    if x <= 0 {
        if x < 0 { fail .BadInput; } else { fail .Zero; }
    }
    if x == 1 || x == 2 {
        match x {
            1 => { fail .Zero; },
            _ => { fail .TooBig(99); },
        }
    }
    return x;
}

fn err_score(e: MyErr) -> i64 {
    return match e {
        .BadInput => 11,
        .Zero => 22,
        .TooBig(n) => n,
        .Details { code, tag } => code + tag,
    };
}

fn main() -> i64 {
    let r1: i64 = check_val(5) catch 99;
    if r1 != 6 { return 1; }
    let r2: i64 = check_val(-1) catch e => err_score(e);
    if r2 != 11 { return 2; }
    let r3: i64 = check_val(0) catch e => err_score(e);
    if r3 != 22 { return 3; }
    let r4: i64 = check_val(150) catch e => err_score(e);
    if r4 != 150 { return 4; }
    let r5: i64 = check_val(42) catch e => err_score(e);
    if r5 != 49 { return 5; }

    let ok1: MyOk = check_distinct_enums(0) catch MyOk.Val(-1);
    let s1: i64 = match ok1 { .Good => 10, .Val(v) => v };
    if s1 != 10 { return 6; }

    let ok2: MyOk = check_distinct_enums(9) catch MyOk.Good;
    let s2: i64 = match ok2 { .Good => 10, .Val(v) => v };
    if s2 != 9 { return 7; }

    let ok3: MyOk = check_distinct_enums(-3) catch MyOk.Val(77);
    let s3: i64 = match ok3 { .Good => 10, .Val(v) => v };
    if s3 != 77 { return 8; }

    let r9: i64 = fail_via_ctrl(-2) catch e => err_score(e);
    if r9 != 11 { return 9; }
    let r10: i64 = fail_via_ctrl(0) catch e => err_score(e);
    if r10 != 22 { return 10; }
    let r11: i64 = fail_via_ctrl(1) catch e => err_score(e);
    if r11 != 22 { return 11; }
    let r12: i64 = fail_via_ctrl(2) catch e => err_score(e);
    if r12 != 99 { return 12; }
    let r13: i64 = fail_via_ctrl(8) catch 0;
    if r13 != 8 { return 13; }

    return 0;
}
"""
        _, rc = self._compile_and_run("dot_err_fn", src)
        self.assertEqual(rc, 0)

    def test_block_body_fallible_closures(self) -> None:
        src = """module test_dot_err_block_cl;

enum MyErr {
    BadInput,
    Zero,
    TooBig(i64),
}

fn score(e: MyErr) -> i64 {
    return match e {
        .BadInput => 11,
        .Zero => 22,
        .TooBig(n) => n,
    };
}

fn with_cap(bias: i64, x: i64) -> i64 ! MyErr {
    let cl = fn(v: i64) -> i64 ! MyErr {
        if v < 0 {
            fail .BadInput;
        }
        if v > 50 {
            fail .TooBig(v + bias);
        }
        return v + bias;
    };
    return cl(x)?;
}

fn main() -> i64 {
    let c1 = fn(x: i64) -> i64 ! MyErr {
        if x < 0 {
            fail .BadInput;
        }
        if x == 0 {
            fail .Zero;
        }
        return x * 2;
    };
    let r1: i64 = c1(6) catch 99;
    if r1 != 12 { return 1; }
    let r2: i64 = c1(-1) catch e => score(e);
    if r2 != 11 { return 2; }
    let r3: i64 = c1(0) catch e => score(e);
    if r3 != 22 { return 3; }

    let c2: fn(i64) -> i64 ! MyErr = fn(x: i64) -> i64 ! MyErr {
        if x > 10 {
            fail .TooBig(x);
        }
        return x;
    };
    let r4: i64 = c2(5) catch 99;
    if r4 != 5 { return 4; }
    let r5: i64 = c2(17) catch e => score(e);
    if r5 != 17 { return 5; }

    let r6: i64 = with_cap(10, 4) catch 99;
    if r6 != 14 { return 6; }
    let r7: i64 = with_cap(10, -5) catch e => score(e);
    if r7 != 11 { return 7; }
    let r8: i64 = with_cap(10, 60) catch e => score(e);
    if r8 != 70 { return 8; }

    return 0;
}
"""
        _, rc = self._compile_and_run("dot_err_block_cl", src)
        self.assertEqual(rc, 0)

    def test_expr_body_fallible_closures(self) -> None:
        src = """module test_dot_err_expr_cl;

enum MyErr {
    BadInput,
    Zero,
    TooBig(i64),
}

enum MyOk {
    Good,
}

fn score(e: MyErr) -> i64 {
    return match e {
        .BadInput => 11,
        .Zero => 22,
        .TooBig(n) => n,
    };
}

fn invoke(c: fn(i64) -> i64 ! MyErr, x: i64) -> i64 {
    let r: i64 = c(x) catch e => score(e);
    return r;
}

fn run_cap(bias: i64, x: i64) -> i64 {
    let cl = fn(v: i64) -> i64 ! MyErr => if v < 0 { .BadInput } else { v + bias };
    let r: i64 = cl(x) catch e => score(e);
    return r;
}

fn run_unit(c: fn(i64) -> () ! MyErr, x: i64) -> i64 ! MyErr {
    c(x)?;
    return 7;
}

fn check_ok_err_cl(c: fn(i64) -> MyOk ! MyErr, x: i64) -> i64 {
    let r: MyOk = c(x) catch e => match e {
        MyErr.BadInput => { return 11; },
        _ => { return 99; },
    };
    return match r {
        .Good => 10,
    };
}

fn main() -> i64 {
    let dir_unit = fn(_x: i64) -> i64 ! MyErr => .BadInput;
    let r1: i64 = dir_unit(0) catch e => score(e);
    if r1 != 11 { return 1; }

    let dir_payload = fn(x: i64) -> i64 ! MyErr => .TooBig(x + 3);
    let r2: i64 = dir_payload(20) catch e => score(e);
    if r2 != 23 { return 2; }

    let fail_expr = fn(_x: i64) -> i64 ! MyErr => fail .Zero;
    let r3: i64 = fail_expr(0) catch e => score(e);
    if r3 != 22 { return 3; }

    let if_cl = fn(x: i64) -> i64 ! MyErr => if x < 0 {
        .BadInput
    } else if x == 0 {
        .Zero
    } else {
        x + 1
    };
    let r4: i64 = if_cl(-5) catch e => score(e);
    if r4 != 11 { return 4; }
    let r5: i64 = if_cl(0) catch e => score(e);
    if r5 != 22 { return 5; }
    let r6: i64 = if_cl(9) catch 99;
    if r6 != 10 { return 6; }

    let m_cl = fn(x: i64) -> i64 ! MyErr => match x {
        0 => .Zero,
        1 => .TooBig(x + 40),
        _ => x * 3,
    };
    let r7: i64 = m_cl(0) catch e => score(e);
    if r7 != 22 { return 7; }
    let r8: i64 = m_cl(1) catch e => score(e);
    if r8 != 41 { return 8; }
    let r9: i64 = m_cl(5) catch 99;
    if r9 != 15 { return 9; }

    let mf_cl = fn(x: i64) -> i64 ! MyErr => match x {
        0 => fail .Zero,
        _ => x + 2,
    };
    let r10: i64 = mf_cl(0) catch e => score(e);
    if r10 != 22 { return 10; }
    let r11: i64 = mf_cl(4) catch 99;
    if r11 != 6 { return 11; }

    if run_cap(5, -1) != 11 { return 12; }
    if run_cap(5, 8) != 13 { return 13; }

    if invoke(fn(_x: i64) -> i64 ! MyErr => .BadInput, 0) != 11 { return 14; }
    if invoke(fn(x: i64) -> i64 ! MyErr => if x == 0 { .Zero } else { x }, 0) != 22 { return 15; }
    if invoke(fn(x: i64) -> i64 ! MyErr => if x == 0 { .Zero } else { x }, 6) != 6 { return 16; }

    let ok_cl = fn(_x: i64) -> MyOk ! MyErr => .Good;
    let err_cl = fn(_x: i64) -> MyOk ! MyErr => .BadInput;
    if check_ok_err_cl(ok_cl, 0) != 10 { return 17; }
    if check_ok_err_cl(err_cl, 0) != 11 { return 18; }

    let unit_cl: fn(i64) -> () ! MyErr = fn(x: i64) -> () ! MyErr => if x < 0 { .BadInput } else { () };
    let r19: i64 = run_unit(unit_cl, -1) catch 9;
    if r19 != 9 { return 19; }
    let r20: i64 = run_unit(unit_cl, 1) catch 9;
    if r20 != 7 { return 20; }

    return 0;
}
"""
        c_text, rc = self._compile_and_run("dot_err_expr_cl", src)
        self.assertEqual(rc, 0)
        self.assertIn(".is_ok = 0, .u = { .err =", c_text)
        self.assertIn(".is_ok = 1, .u = { .ok =", c_text)

    def test_unknown_variants_and_uninferable_contexts_rejected_e1006(self) -> None:
        cases = [
            (
                "fn_bad_variant",
                """module n1;
enum MyErr { BadInput, Zero }
fn f(x: i64) -> i64 ! MyErr {
    if x < 0 { fail .NoSuchVariant; }
    return x;
}
fn main() -> i64 { return f(1) catch 0; }
""",
                "has no variant `NoSuchVariant`",
            ),
            (
                "fn_bad_payload_variant",
                """module n2;
enum MyErr { BadInput, TooBig(i64) }
fn f(x: i64) -> i64 ! MyErr {
    fail .NoSuchPayload(x);
}
fn main() -> i64 { return f(1) catch 0; }
""",
                "has no variant `NoSuchPayload`",
            ),
            (
                "block_cl_bad_variant",
                """module n3;
enum MyErr { BadInput, Zero }
fn main() -> i64 {
    let c = fn(_x: i64) -> i64 ! MyErr { fail .NoSuchVariant; };
    return c(0) catch 0;
}
""",
                "has no variant `NoSuchVariant`",
            ),
            (
                "expr_cl_bad_variant",
                """module n4;
enum MyErr { BadInput, Zero }
fn main() -> i64 {
    let c = fn(_x: i64) -> i64 ! MyErr => .NoSuchVariant;
    return c(0) catch 0;
}
""",
                "has no variant `NoSuchVariant`",
            ),
            (
                "expr_cl_if_bad_variant",
                """module n5;
enum MyErr { BadInput, Zero }
fn main() -> i64 {
    let c = fn(x: i64) -> i64 ! MyErr => if x < 0 { .NoSuchVariant } else { x };
    return c(0) catch 0;
}
""",
                "has no variant `NoSuchVariant`",
            ),
            (
                "expr_cl_match_bad_variant",
                """module n6;
enum MyErr { BadInput, Zero }
fn main() -> i64 {
    let c = fn(x: i64) -> i64 ! MyErr => match x { 0 => .NoSuchVariant, _ => x };
    return c(0) catch 0;
}
""",
                "has no variant `NoSuchVariant`",
            ),
            (
                "return_dot_err_in_fallible_fn",
                """module n7;
enum MyErr { BadInput, Zero }
fn f(x: i64) -> i64 ! MyErr {
    if x < 0 { return .BadInput; }
    return x;
}
fn main() -> i64 { return f(1) catch 0; }
""",
                "cannot infer enum type for dot-enum selector",
            ),
            (
                "bare_dot_outside_enum_ctx",
                """module n8;
enum MyErr { BadInput, Zero }
fn main() -> i64 {
    let v = .BadInput;
    return 0;
}
""",
                "cannot infer enum type for dot-enum selector",
            ),
            (
                "ambiguous_shared_variant",
                """module n9;
enum MyOk { Shared }
enum MyErr { Shared }
fn main() -> i64 {
    let c = fn(_x: i64) -> MyOk ! MyErr => .Shared;
    return 0;
}
""",
                "cannot infer enum type for dot-enum selector",
            ),
        ]
        for name, src, expected in cases:
            with self.subTest(case=name):
                self._assert_rejected_e1006(name, src, expected)


if __name__ == "__main__":
    unittest.main()
