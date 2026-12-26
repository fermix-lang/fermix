"""Contract tests for C23 codegen lowering of fallible closures (`fn(...) -> T ! E`)."""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import REPO_ROOT, Stage1TestCase, run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT, Stage1TestCase, run_cmd as _run


class FallibleClosureC23CodegenTests(Stage1TestCase):
    work_prefix = "fmx_fallible_closure_"

    def _compile_and_run(self, name: str, src: str) -> tuple[str, int]:
        fmx = self.work / f"{name}.fmx"
        c_file = self.work / f"{name}.c"
        bin_file = self.work / name
        fmx.write_text(src, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        em = _run([str(self.fermix1), "emit", str(fmx), str(c_file)])
        self.assertEqual(em.returncode, 0, f"emit failed:\n{em.stdout}\n{em.stderr}")

        c_text = c_file.read_text(encoding="utf-8")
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
                "-pthread",
                "-lm",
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

    def test_no_capture_and_capturing_propagate_and_catch(self) -> None:
        src = """module test_fallible_cl_core;

enum Err {
    Zero,
    Neg,
}

fn propagate_no_cap(x: u64) -> u64 ! Err {
    let c = fn(v: u64) -> u64 ! Err {
        if v == 0 {
            fail Err.Zero;
        }
        return v + 1;
    };
    return c(x)?;
}

fn propagate_with_cap(base: u64, x: u64) -> u64 ! Err {
    let c = fn(v: u64) -> u64 ! Err {
        if v == 0 {
            fail Err.Neg;
        }
        return v + base;
    };
    return c(x)?;
}

fn propagate_nested(base: u64, x: u64) -> u64 ! Err {
    let inner: fn(u64) -> u64 ! Err = fn(v: u64) -> u64 ! Err {
        if v == 0 {
            fail Err.Zero;
        }
        return v * 2;
    };
    let outer = fn(w: u64) -> u64 ! Err {
        let d: u64 = inner(w)?;
        return d + base;
    };
    return outer(x)?;
}

fn main() -> i64 {
    let r1: u64 = propagate_no_cap(5) catch 99;
    if r1 != 6 { return 1; }
    let r2: u64 = propagate_no_cap(0) catch 99;
    if r2 != 99 { return 2; }

    let r3: u64 = propagate_with_cap(10, 7) catch 88;
    if r3 != 17 { return 3; }
    let r4: u64 = propagate_with_cap(10, 0) catch e => match e {
        Err.Zero => 77,
        Err.Neg => 88,
    };
    if r4 != 88 { return 4; }

    let r5: u64 = propagate_nested(3, 4) catch 77;
    if r5 != 11 { return 5; }
    let r6: u64 = propagate_nested(3, 0) catch 77;
    if r6 != 77 { return 6; }

    return 0;
}
"""
        c_text, rc = self._compile_and_run("fallible_cl_core", src)
        self.assertEqual(rc, 0)
        self.assertIn("typedef struct __fmx_res_u64_Err", c_text)
        self.assertIn("static __fmx_res_u64_Err __fmx_cl_", c_text)
        self.assertIn("(__fmx_res_u64_Err (*)(void *, uint64_t))", c_text)
        self.assertNotIn("FmxClosure c = fn(", c_text)

    def test_infallible_main_registers_result_and_catches_closure(self) -> None:
        src = """module test_fallible_cl_catch_only;

enum Err {
    Zero,
    Bad,
}

fn main() -> i64 {
    let c: fn(u64) -> u64 ! Err = fn(v: u64) -> u64 ! Err {
        if v == 0 {
            fail Err.Zero;
        }
        if v == 1 {
            fail Err.Bad;
        }
        return v + 100;
    };
    let ok_val: u64 = c(2) catch 55;
    if ok_val != 102 { return 1; }
    let e1: u64 = c(0) catch e => match e {
        Err.Zero => 42,
        Err.Bad => 99,
    };
    if e1 != 42 { return 2; }
    let e2: u64 = c(1) catch e => match e {
        Err.Zero => 42,
        Err.Bad => 99,
    };
    if e2 != 99 { return 3; }
    return 0;
}
"""
        c_text, rc = self._compile_and_run("fallible_cl_catch_only", src)
        self.assertEqual(rc, 0)
        self.assertIn("typedef struct __fmx_res_u64_Err", c_text)
        self.assertIn("static __fmx_res_u64_Err __fmx_cl_", c_text)


if __name__ == "__main__":
    unittest.main()
