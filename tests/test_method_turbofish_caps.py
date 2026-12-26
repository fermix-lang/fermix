#!/usr/bin/env python3
"""Contract tests for method call turbofish `obj.method.[T](...)` capability propagation (Refs: #639)."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import EXE_SUFFIX, Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import EXE_SUFFIX, Stage1TestCase


class MethodTurbofishCapsTests(Stage1TestCase):
    work_prefix = "fermix_method_turbofish_caps_"
    detect_c_std = True

    def _run(self, cmd: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            cmd,
            cwd=cwd or self.work,
            capture_output=True,
            text=True,
            check=False,
        )

    def _check_src(self, name: str, src: str) -> subprocess.CompletedProcess[str]:
        fmx: Path = self.write_file(f"{name}.fmx", src)
        return self._run([str(self.stage1), "check", str(fmx)])

    def _build_and_run(self, name: str, src: str) -> None:
        fmx: Path = self.write_file(f"{name}.fmx", src)
        c_path: Path = self.work / f"{name}.c"
        exe_path: Path = self.work / f"{name}{EXE_SUFFIX}"

        emit_res = self._run([str(self.stage1), "emit", str(fmx), str(c_path)])
        self.assertEqual(
            emit_res.returncode,
            0,
            f"expected emit pass for {name}:\n{emit_res.stdout}\n{emit_res.stderr}",
        )
        combined = emit_res.stdout + emit_res.stderr
        self.assertNotIn("E2007", combined)
        self.assertNotIn("E2008", combined)

        cflags = [self.cc, self.c_std, "-O2", "-Wall", "-Wextra", "-Werror"]
        # Pre-existing `emit_c23.fmx` preamble emits `__fmx_cpu_has_*` and `__fmx_vsetvl`
        # without `FMX_MAYBE_UNUSED`, which Clang flags under `-Wunused-function`.
        if "clang" in Path(self.cc).name.lower():
            cflags.append("-Wno-unused-function")
        cc_res = self._run([*cflags, str(c_path), "-o", str(exe_path)])
        self.assertEqual(
            cc_res.returncode,
            0,
            f"expected C23 compile pass for {name}:\n{cc_res.stdout}\n{cc_res.stderr}\n"
            f"--- generated C ---\n{c_path.read_text(encoding='utf-8')}",
        )

        run_res = self._run([str(exe_path)])
        self.assertEqual(
            run_res.returncode,
            0,
            f"expected exit 0 for {name}, got {run_res.returncode}:\n{run_res.stdout}\n{run_res.stderr}",
        )

    def test_simd_method_turbofish_with_using_simd_compiles_and_runs(self) -> None:
        src = """module method_tf_simd_ok;

struct Buf {
    len: i64,
    acc: i64,
}

fn buf_simd_op[T](b: Buf, x: T) -> T using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    let _ = vl;
    return x;
}

fn caller_ok(b: Buf) -> i64 using (Simd) {
    return b.simd_op.[i64](42);
}

fn main() -> i32 using (Simd) {
    let b: Buf = Buf.{ len: 4, acc: 0 };
    if caller_ok(b) != 42 {
        return 1;
    }
    return 0;
}
"""
        self._build_and_run("method_tf_simd_ok", src)

    def test_simd_method_turbofish_cpu_has_guard_and_modes_compile_and_run(self) -> None:
        src_guarded = """module method_tf_guarded_ok;

struct Buf {
    len: i64,
    acc: i64,
}

fn buf_simd_op[T](b: Buf, x: T) -> T using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    let _ = vl;
    return x;
}

fn buf_mut_op[T](inout b: Buf, x: T) -> T using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    b.acc += vl as i64;
    return x;
}

fn buf_pair_op[T, U](b: Buf, x: T, y: U) -> i64 using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    return (vl as i64) + (x as i64) + (y as i64);
}

fn caller_guarded(inout b: Buf) -> i64 {
    if @cpu_has(Avx2) {
        let a: i64 = b.simd_op.[i64](10);
        let c: i64 = b.inout.mut_op.[i64](20);
        let d: i64 = b.pair_op.[i64, u32](3, 4u32);
        return a + c + d;
    }
    return 0;
}

fn main() -> i32 {
    var b: Buf = Buf.{ len: 4, acc: 0 };
    let _ = caller_guarded(inout b);
    return 0;
}
"""
        chk = self._check_src("method_tf_guarded_ok", src_guarded)
        self.assertEqual(chk.returncode, 0, f"expected guarded check pass:\n{chk.stdout}\n{chk.stderr}")
        self.assertNotIn("E2007", chk.stdout + chk.stderr)
        self.assertNotIn("E2008", chk.stdout + chk.stderr)

        c_guarded = self.work / "method_tf_guarded_ok.c"
        emit_res = self._run([str(self.stage1), "emit", str(self.work / "method_tf_guarded_ok.fmx"), str(c_guarded)])
        self.assertEqual(emit_res.returncode, 0, emit_res.stdout + emit_res.stderr)
        c_text = c_guarded.read_text(encoding="utf-8")
        self.assertIn("__fmx_cpu_has_avx2()", c_text)
        self.assertIn("buf_simd_op__i64", c_text)
        self.assertIn("buf_mut_op__i64", c_text)
        self.assertIn("buf_pair_op__i64__u32", c_text)

        src_run = """module method_tf_modes_run;

struct Buf {
    len: i64,
    acc: i64,
}

fn buf_simd_op[T](b: Buf, x: T) -> T using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    let _ = vl;
    return x;
}

fn buf_mut_op[T](inout b: Buf, x: T) -> T using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    b.acc += vl as i64;
    return x;
}

fn buf_take_op[T](sink b: Buf, x: T) -> T using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    let _ = vl;
    return x;
}

fn buf_pair_op[T, U](b: Buf, x: T, y: U) -> i64 using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    return (vl as i64) + (x as i64) + (y as i64);
}

fn caller_modes(inout b: Buf) -> i64 using (Simd) {
    let a: i64 = b.simd_op.[i64](10);
    let c: i64 = b.inout.mut_op.[i64](20);
    let d: i64 = b.pair_op.[i64, u32](3, 4u32);
    return a + c + d;
}

fn caller_sink(b: Buf) -> i64 using (Simd) {
    return b.sink.take_op.[i64](7);
}

fn main() -> i32 using (Simd) {
    var b: Buf = Buf.{ len: 4, acc: 0 };
    let r1: i64 = caller_modes(inout b);
    let acc: i64 = b.acc;
    let r2: i64 = caller_sink(b);
    if r1 != 41 || acc != 4 || r2 != 7 {
        return 1;
    }
    return 0;
}
"""
        self._build_and_run("method_tf_modes_run", src_run)

    def test_simd_method_turbofish_missing_cap_emits_e2007(self) -> None:
        cases = (
            ("plain", "return b.simd_op.[i64](42);", "simd_op"),
            ("inout", "return b.inout.mut_op.[i64](42);", "mut_op"),
            ("sink", "return b.sink.take_op.[i64](42);", "take_op"),
            ("pair", "return b.pair_op.[i64, u32](1, 2u32);", "pair_op"),
        )
        for label, call_stmt, expected_name in cases:
            with self.subTest(case=label):
                src = f"""module method_tf_miss_{label};

struct Buf {{
    len: i64,
}}

fn buf_simd_op[T](b: Buf, x: T) -> T using (Simd) {{
    let vl: usize = vsetvl(b.len as usize);
    let _ = vl;
    return x;
}}

fn buf_mut_op[T](inout b: Buf, x: T) -> T using (Simd) {{
    let vl: usize = vsetvl(b.len as usize);
    let _ = vl;
    return x;
}}

fn buf_take_op[T](sink b: Buf, x: T) -> T using (Simd) {{
    let vl: usize = vsetvl(b.len as usize);
    let _ = vl;
    return x;
}}

fn buf_pair_op[T, U](b: Buf, x: T, y: U) -> i64 using (Simd) {{
    let vl: usize = vsetvl(b.len as usize);
    return (vl as i64) + (x as i64) + (y as i64);
}}

fn caller(inout b: Buf) -> i64 {{
    {call_stmt}
}}

fn main() -> i32 {{
    return 0;
}}
"""
                res = self._check_src(f"method_tf_miss_{label}", src)
                self.assertNotEqual(res.returncode, 0, f"expected E2007 for {label}")
                combined = res.stdout + res.stderr
                self.assertIn("E2007", combined)
                self.assertIn(expected_name, combined)

    def test_pure_method_turbofish_does_not_consume_using_simd(self) -> None:
        src = """module method_tf_pure_unused;

struct Buf {
    len: i64,
}

fn buf_pure_op[T](b: Buf, x: T) -> T {
    let _ = b;
    return x;
}

fn caller_unused(b: Buf) -> i64 using (Simd) {
    return b.pure_op.[i64](42);
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check_src("method_tf_pure_unused", src)
        self.assertNotEqual(res.returncode, 0, "pure method turbofish must not consume Simd")
        self.assertIn("E2008", res.stdout + res.stderr)

    def test_non_call_method_turbofish_does_not_consume_using_simd(self) -> None:
        src = """module method_tf_noncall_unused;

struct Buf {
    len: i64,
}

fn buf_simd_op[T](b: Buf, x: T) -> T using (Simd) {
    let vl: usize = vsetvl(b.len as usize);
    let _ = vl;
    return x;
}

fn caller_noncall(b: Buf) using (Simd) {
    let f = b.simd_op.[i64];
    let _ = f;
}

fn main() -> i32 {
    return 0;
}
"""
        res = self._check_src("method_tf_noncall_unused", src)
        self.assertNotEqual(res.returncode, 0, "non-call method .[i64] must not consume Simd")
        self.assertIn("E2008", res.stdout + res.stderr)

    def test_all_effect_caps_method_turbofish_propagation(self) -> None:
        cases = (
            ("io", "IO", "E2007", "", "let _ = b; return x as i64;"),
            ("alloc", "Alloc", "E2007", "", "let _ = b; return x as i64;"),
            ("mem", "Mem", "E2007", "", "raw(Mem) { let _ = b; } return x as i64;"),
            ("asm", "Asm", "E2007", "", "raw(Asm) { let _ = b; } return x as i64;"),
            ("ffi", "FFI", "E2004", 'extern "C" fn c_nop(x: u64) -> u64;\n', "return c_nop(x as u64) as i64;"),
            ("spawn", "Spawn", "E5002", "", "parallel { let _ = b; } return x as i64;"),
        )
        for label, cap, expected_code, extra_decl, body in cases:
            with self.subTest(cap=cap):
                src_ok = f"""module method_tf_{label}_ok;

{extra_decl}struct Box {{
    v: i64,
}}

fn box_{label}_op[T](b: Box, x: T) -> i64 using ({cap}) {{
    {body}
}}

fn caller_ok(b: Box) -> i64 using ({cap}) {{
    return b.{label}_op.[i64](1);
}}

fn main() -> i32 {{
    return 0;
}}
"""
                res_ok = self._check_src(f"method_tf_{label}_ok", src_ok)
                self.assertEqual(
                    res_ok.returncode,
                    0,
                    f"expected {cap} method turbofish pass:\n{res_ok.stdout}\n{res_ok.stderr}",
                )
                self.assertNotIn("E2008", res_ok.stdout + res_ok.stderr)

                src_bad = f"""module method_tf_{label}_bad;

{extra_decl}struct Box {{
    v: i64,
}}

fn box_{label}_op[T](b: Box, x: T) -> i64 using ({cap}) {{
    {body}
}}

fn caller_bad(b: Box) -> i64 {{
    return b.{label}_op.[i64](1);
}}

fn main() -> i32 {{
    return 0;
}}
"""
                res_bad = self._check_src(f"method_tf_{label}_bad", src_bad)
                self.assertNotEqual(res_bad.returncode, 0, f"expected {expected_code} for {cap}")
                combined = res_bad.stdout + res_bad.stderr
                self.assertIn(expected_code, combined)
                self.assertIn(f"{label}_op", combined)

    def test_impl_method_turbofish_caps(self) -> None:
        src_ok = """module method_tf_impl_ok;

struct Buf {
    len: i64,
}

impl Buf {
    fn simd_op[T](self: Buf, x: T) -> T using (Simd) {
        let vl: usize = vsetvl(self.len as usize);
        let _ = vl;
        return x;
    }
}

fn caller_ok(b: Buf) -> i64 using (Simd) {
    return b.simd_op.[i64](42);
}

fn main() -> i32 {
    return 0;
}
"""
        res_ok = self._check_src("method_tf_impl_ok", src_ok)
        self.assertEqual(res_ok.returncode, 0, f"expected impl pass:\n{res_ok.stdout}\n{res_ok.stderr}")
        self.assertNotIn("E2008", res_ok.stdout + res_ok.stderr)

        src_bad = """module method_tf_impl_bad;

struct Buf {
    len: i64,
}

impl Buf {
    fn simd_op[T](self: Buf, x: T) -> T using (Simd) {
        let vl: usize = vsetvl(self.len as usize);
        let _ = vl;
        return x;
    }
}

fn caller_bad(b: Buf) -> i64 {
    return b.simd_op.[i64](42);
}

fn main() -> i32 {
    return 0;
}
"""
        res_bad = self._check_src("method_tf_impl_bad", src_bad)
        self.assertNotEqual(res_bad.returncode, 0)
        combined = res_bad.stdout + res_bad.stderr
        self.assertIn("E2007", combined)
        self.assertIn("simd_op", combined)


if __name__ == "__main__":
    unittest.main()
