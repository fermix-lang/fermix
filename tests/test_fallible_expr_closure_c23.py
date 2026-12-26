"""End-to-end C23 codegen tests for expression-body fallible closures (`fn(...) -> T ! E => expr`)."""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import REPO_ROOT, Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT, Stage1TestCase
    from _stage1_harness import run_cmd as _run


class FallibleExprClosureC23Tests(Stage1TestCase):
    work_prefix = "fmx_fallible_expr_cl_"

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

    def test_expr_body_ok_err_capture_and_try(self) -> None:
        src = """module test_fallible_expr_cl_core;

enum MyErr {
    BadInput,
    Zero,
}

fn helper(x: i64) -> i64 ! MyErr {
    if x == 0 {
        fail MyErr.Zero;
    }
    return x * 2;
}

fn run_capture(bias: i64, x: i64) -> i64 ! MyErr {
    let add_bias = fn(v: i64) -> i64 ! MyErr => v + bias;
    return add_bias(x)?;
}

fn run_capture_try(bias: i64, x: i64) -> i64 ! MyErr {
    let step = fn(v: i64) -> i64 ! MyErr => helper(v)? + bias;
    return step(x)?;
}

fn main() -> i64 {
    let ok_cl: fn(i64) -> i64 ! MyErr = fn(x: i64) -> i64 ! MyErr => x + 1;
    let r1: i64 = ok_cl(41) catch 0;
    if r1 != 42 { return 1; }

    let dir_err: fn(i64) -> i64 ! MyErr = fn(_x: i64) -> i64 ! MyErr => MyErr.BadInput;
    let r2: i64 = dir_err(7) catch e => match e {
        MyErr.BadInput => 11,
        MyErr.Zero => 22,
    };
    if r2 != 11 { return 2; }

    let fail_cl: fn(i64) -> i64 ! MyErr = fn(_x: i64) -> i64 ! MyErr => fail MyErr.Zero;
    let r3: i64 = fail_cl(7) catch e => match e {
        MyErr.BadInput => 11,
        MyErr.Zero => 22,
    };
    if r3 != 22 { return 3; }

    let r4: i64 = run_capture(10, 5) catch 99;
    if r4 != 15 { return 4; }

    let try_cl: fn(i64) -> i64 ! MyErr = fn(x: i64) -> i64 ! MyErr => helper(x)? + 1;
    let r5: i64 = try_cl(6) catch 99;
    if r5 != 13 { return 5; }
    let r6: i64 = try_cl(0) catch e => match e {
        MyErr.BadInput => 33,
        MyErr.Zero => 44,
    };
    if r6 != 44 { return 6; }

    let r7: i64 = run_capture_try(3, 4) catch 99;
    if r7 != 11 { return 7; }
    let r8: i64 = run_capture_try(3, 0) catch 77;
    if r8 != 77 { return 8; }

    return 0;
}
"""
        c_text, rc = self._compile_and_run("fallible_expr_cl_core", src)
        self.assertEqual(rc, 0)
        self.assertIn("typedef struct __fmx_res_i64_MyErr", c_text)
        self.assertIn("static __fmx_res_i64_MyErr __fmx_cl_", c_text)
        self.assertIn(".is_ok = 1, .u = { .ok =", c_text)
        self.assertIn(".is_ok = 0, .u = { .err =", c_text)
        self.assertIn("(__fmx_res_i64_MyErr (*)(void *, int64_t))", c_text)

    def test_expr_body_if_match_and_unit(self) -> None:
        src = """module test_fallible_expr_cl_ctrl;

enum MyErr {
    BadInput,
    Zero,
}

fn run_unit_cl(c: fn(i64) -> () ! MyErr, x: i64) -> i64 ! MyErr {
    c(x)?;
    return 7;
}

fn main() -> i64 {
    let if_cl: fn(i64) -> i64 ! MyErr = fn(x: i64) -> i64 ! MyErr => if x == 0 {
        fail MyErr.BadInput;
    } else {
        x + 5
    };
    let r1: i64 = if_cl(4) catch 99;
    if r1 != 9 { return 1; }
    let r2: i64 = if_cl(0) catch e => match e {
        MyErr.BadInput => 55,
        MyErr.Zero => 66,
    };
    if r2 != 55 { return 2; }

    let m_cl: fn(i64) -> i64 ! MyErr = fn(x: i64) -> i64 ! MyErr => match x {
        0 => fail MyErr.Zero,
        _ => x + 10,
    };
    let r3: i64 = m_cl(2) catch 99;
    if r3 != 12 { return 3; }
    let r4: i64 = m_cl(0) catch e => match e {
        MyErr.BadInput => 55,
        MyErr.Zero => 66,
    };
    if r4 != 66 { return 4; }

    let unit_cl: fn(i64) -> () ! MyErr = fn(_x: i64) -> () ! MyErr => ();
    let r5: i64 = run_unit_cl(unit_cl, 0) catch 0;
    if r5 != 7 { return 5; }

    return 0;
}
"""
        c_text, rc = self._compile_and_run("fallible_expr_cl_ctrl", src)
        self.assertEqual(rc, 0)
        self.assertIn("typedef struct __fmx_res_unit_MyErr", c_text)
        self.assertIn("static __fmx_res_unit_MyErr __fmx_cl_", c_text)
        self.assertIn(".is_ok = 1, .u = { ._unit = 0 }", c_text)


if __name__ == "__main__":
    unittest.main()
