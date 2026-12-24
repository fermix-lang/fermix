"""Contract tests for #532 Wave 2B:
1. Tick-free labeled block/loop break-with-value (`label: { ... }`, `label: for/while/loop`,
   `break :label [expr]`, `continue :label`) with strict LIFO Drop/defer unwinding.
2. Explicit 1-word stateless C function pointer type (`extern "C" fn(A, B) -> R`).
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_stage1_bin() -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    candidate = ROOT / "target/fermix1"
    if candidate.is_file():
        return candidate
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


class TestSugarLabeledBreakAndCFn(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

    def _run_fmx(
        self,
        source: str,
        name: str,
        extra_c_src: str | None = None,
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
        with tempfile.TemporaryDirectory() as td:
            fmx_path = Path(td) / f"{name}.fmx"
            c_path = Path(td) / f"{name}.c"
            bin_path = Path(td) / name
            fmx_path.write_text(source, encoding="utf-8")

            chk = subprocess.run([str(self.fermix), "check", str(fmx_path)], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stderr}\n{chk.stdout}")

            emit = subprocess.run([str(self.fermix), "emit", str(fmx_path), str(c_path)], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stderr}\n{emit.stdout}")
            c_src = c_path.read_text(encoding="utf-8")

            sources = [str(c_path)]
            if extra_c_src is not None:
                helper_c = Path(td) / f"{name}_helper.c"
                helper_c.write_text(extra_c_src, encoding="utf-8")
                sources.append(str(helper_c))

            cc_cmd = [
                self.cc,
                "-std=c23",
                "-O1",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                *sources,
                "-o",
                str(bin_path),
            ]
            comp = subprocess.run(cc_cmd, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(comp.returncode, 0, f"gcc failed:\n{comp.stderr}\n--- C ---\n{c_src}")

            run = subprocess.run([str(bin_path)], cwd=ROOT, capture_output=True, text=True)
            return c_src, run

    def _check_fails(self, source: str, name: str, expected_substr: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as td:
            fmx_path = Path(td) / f"{name}.fmx"
            fmx_path.write_text(source, encoding="utf-8")
            chk = subprocess.run([str(self.fermix), "check", str(fmx_path)], cwd=ROOT, capture_output=True, text=True)
            self.assertNotEqual(chk.returncode, 0, f"expected check failure for {name}")
            combined = chk.stdout + chk.stderr
            self.assertIn(expected_substr, combined, f"expected {expected_substr!r} in:\n{combined}")
            return chk

    def test_labeled_block_expr_typed_and_inferred(self) -> None:
        src = """module lbl_block_expr;

fn main() -> i32 {
    let a: i64 = blk: {
        let base: i64 = 10;
        if base > 5 {
            break :blk base * 4 + 2;
        }
        break :blk 0;
    };
    @assert(a == 42);

    let b = inner: {
        let x: i64 = 7;
        break :inner x + 3;
    };
    @assert(b == 10);

    // Nested labeled blocks
    let c: i64 = outer: {
        let mid: i64 = inner2: {
            if a == 42 {
                break :outer 99;
            }
            break :inner2 1;
        };
        break :outer mid;
    };
    @assert(c == 99);
    return 0;
}
"""
        _, run = self._run_fmx(src, "lbl_block_expr")
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_nested_labeled_loops_break_value_and_continue(self) -> None:
        src = """module lbl_nested_loops;

fn find_pair(n: i64, target: i64) -> i64 {
    let found: i64 = search: for i in 0..n {
        for j in 0..n {
            if i * 10 + j == target {
                break :search i * 100 + j;
            }
        }
    };
    return found;
}

fn sum_skip_inner(n: i64) -> i64 {
    var total: i64 = 0;
    outer: for i in 0..n {
        for j in 0..n {
            if j == 2 {
                continue :outer;
            }
            total = total + i * 10 + j;
        }
    }
    return total;
}

fn labeled_while_and_loop() -> i64 {
    var i: i64 = 0;
    let w: i64 = wlbl: while i < 10 {
        i = i + 1;
        if i == 6 {
            break :wlbl i * 7;
        }
    };
    @assert(w == 42);

    var k: i64 = 0;
    let l: i64 = llbl: loop {
        k = k + 1;
        if k == 3 {
            continue :llbl;
        }
        if k == 5 {
            break :llbl k + 100;
        }
    };
    return l;
}

fn main() -> i32 {
    @assert(find_pair(6, 34) == 304);
    @assert(find_pair(6, 99) == 0);
    // For each i in 0..3, inner adds j=0 and j=1 then continues :outer
    // i=0: 0+1=1, i=1: 10+11=21, i=2: 20+21=41 => 63
    @assert(sum_skip_inner(3) == 63);
    @assert(labeled_while_and_loop() == 105);
    return 0;
}
"""
        _, run = self._run_fmx(src, "lbl_nested_loops")
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_labeled_break_continue_lifo_drop_and_defer(self) -> None:
        src = """module lbl_lifo_unwind;

struct Guard { id: i64 }

impl Drop for Guard {
    fn drop(sink self: Guard) using (IO) {
        @print("D");
        @print(self.id);
    }
}

fn main() -> i32 using (IO) {
    // 1. Multi-level break :outer runs Drop + defer in strict LIFO order
    @print("[1:");
    let res: i64 = outer: {
        let g1: Guard = Guard.{ id: 1 };
        defer { @print("F2"); }
        inner: {
            let g3: Guard = Guard.{ id: 3 };
            defer { @print("F4"); }
            break :outer 77;
        }
    };
    @assert(res == 77);
    @print("]");

    // 2. Multi-level continue :outer_loop unwinds inner scopes cleanly
    @print("[2:");
    var iter: i64 = 0;
    outer_loop: while iter < 2 {
        iter = iter + 1;
        let a: Guard = Guard.{ id: 1 };
        defer { @print("F2"); }
        {
            let b: Guard = Guard.{ id: 3 };
            defer { @print("F4"); }
            continue :outer_loop;
        }
    }
    @print("]");

    // 3. Moved-out Drop value is NOT dropped during break :mv unwind
    @print("[3:");
    let moved: Guard = mv: {
        let outer_g: Guard = Guard.{ id: 9 };
        let val: Guard = Guard.{ id: 5 };
        break :mv val;
    };
    @assert(moved.id == 5);
    @print("]");
    return 0;
}
"""
        _, run = self._run_fmx(src, "lbl_lifo_unwind")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.replace("\n", ""), "[1:F4D3F2D1][2:F4D3F2D1F4D3F2D1][3:D9]D5")

    def test_labeled_break_error_unknown_label(self) -> None:
        src = """module lbl_err_unknown;

fn main() -> i32 {
    outer: for i in 0..3 {
        break :missing;
    }
    return 0;
}
"""
        self._check_fails(src, "lbl_err_unknown", "E1010")

    def test_labeled_continue_on_block_error(self) -> None:
        src = """module lbl_err_cont_block;

fn main() -> i32 {
    blk: {
        continue :blk;
    }
    return 0;
}
"""
        self._check_fails(src, "lbl_err_cont_block", "E1010")

    def test_labeled_break_mismatched_types_error(self) -> None:
        src = """module lbl_err_mismatch;

fn main() -> i32 {
    let x: i64 = blk: {
        if true {
            break :blk 42;
        }
        break :blk "oops";
    };
    return 0;
}
"""
        self._check_fails(src, "lbl_err_mismatch", "E1006")

    def test_extern_c_fn_ptr_named_lambda_ffi_and_sizeof(self) -> None:
        src = """module extern_cfn_basic;

extern "C" fn c_apply_binop(cb: extern "C" fn(i64, i64) -> i64, a: i64, b: i64) -> i64;
extern "C" fn c_sizeof_ptr() -> usize;

fn add_i64(a: i64, b: i64) -> i64 {
    return a + b;
}

fn call_via_param(cb: extern "C" fn(i64, i64) -> i64, x: i64, y: i64) -> i64 {
    return cb(x, y);
}

fn main() -> i32 using (FFI) {
    // 1. Named function assigned to 1-word extern "C" fn pointer
    let f_named: extern "C" fn(i64, i64) -> i64 = add_i64;
    @assert(f_named(19, 23) == 42);
    @assert(call_via_param(f_named, 10, 5) == 15);
    @assert(c_apply_binop(f_named, 7, 8) == 15);
    @assert(c_apply_binop(add_i64, 100, 23) == 123);

    // 2. Non-capturing lambda assigned and passed directly to C FFI
    let f_lam: extern "C" fn(i64, i64) -> i64 = fn(a: i64, b: i64) -> i64 {
        return a * b;
    };
    @assert(f_lam(6, 7) == 42);
    @assert(c_apply_binop(f_lam, 9, 5) == 45);
    @assert(c_apply_binop(fn(a: i64, b: i64) -> i64 => a - b, 50, 8) == 42);

    // 3. Exactly 1 word (sizeof(void*))
    @assert(@size_of(extern "C" fn(i64, i64) -> i64) == c_sizeof_ptr());
    return 0;
}
"""
        helper_c = """#include <stddef.h>
#include <stdint.h>

int64_t c_apply_binop(int64_t (*cb)(int64_t, int64_t), int64_t a, int64_t b) {
    return cb(a, b);
}

size_t c_sizeof_ptr(void) {
    return sizeof(void *);
}
"""
        _, run = self._run_fmx(src, "extern_cfn_basic", extra_c_src=helper_c)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_extern_c_fn_ptr_rejects_capturing_closure_assign(self) -> None:
        src = """module extern_cfn_cap_assign;

fn main() -> i32 {
    let k: i64 = 10;
    let f: extern "C" fn(i64, i64) -> i64 = fn(a: i64, b: i64) -> i64 {
        return a + b + k;
    };
    @assert(f(1, 2) == 13);
    return 0;
}
"""
        self._check_fails(src, "extern_cfn_cap_assign", "E1006")

    def test_extern_c_fn_ptr_rejects_capturing_closure_call_arg(self) -> None:
        src = """module extern_cfn_cap_arg;

extern "C" fn c_apply_binop(cb: extern "C" fn(i64, i64) -> i64, a: i64, b: i64) -> i64;

fn main() -> i32 using (FFI) {
    let k: i64 = 10;
    let r: i64 = c_apply_binop(fn(a: i64, b: i64) -> i64 => a + b + k, 1, 2);
    @assert(r == 13);
    return 0;
}
"""
        self._check_fails(src, "extern_cfn_cap_arg", "E1006")


if __name__ == "__main__":
    unittest.main()
