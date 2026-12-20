#!/usr/bin/env python3
"""End-to-end unittest suite for fermix#432 Part B:
1. Left-to-right ANF call-argument evaluation order (GCC 15 & Clang)
2. @volatile_read / @volatile_write alignment, width, and memory-barrier guards
3. @checked_discriminant for raw(Mem) enum decoding
"""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import REPO_ROOT, Stage1TestCase, find_cc
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT, Stage1TestCase, find_cc

CC = find_cc()


def _clang_flags() -> list[str]:
    clang = shutil.which("clang")
    if not clang:
        return []
    probe = subprocess.run(
        [clang, "-std=c23", "-x", "c", "-", "-o", "/dev/null"],
        input=b"int main(void){return 0;}\n",
        capture_output=True,
    )
    std = "-std=c23" if probe.returncode == 0 else "-std=gnu17"
    return [std, "-O2", "-Wall", "-Wextra", "-Werror"]


class TestStage1EvalOrderMmioEnum(Stage1TestCase):
    work_prefix = "fmx_eval_order_mmio_enum_"

    def _compile_fmx_to_c(self, name: str, src: str) -> Path:
        fmx_path = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        fmx_path.write_text(src, encoding="utf-8")
        proc = subprocess.run(
            [str(self.fermix1), str(fmx_path), str(c_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Expected {name}.fmx to compile, got rc={proc.returncode}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return c_path

    def _expect_compile_error(self, name: str, src: str, code: str) -> None:
        fmx_path = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        fmx_path.write_text(src, encoding="utf-8")
        proc = subprocess.run(
            [str(self.fermix1), str(fmx_path), str(c_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        combined = proc.stdout + "\n" + proc.stderr
        self.assertNotEqual(
            proc.returncode,
            0,
            f"Expected {name}.fmx to fail with {code}, but it compiled cleanly!",
        )
        self.assertIn(
            code,
            combined,
            f"Expected diagnostic {code} for {name}.fmx, got:\n{combined}",
        )

    def _build_and_run(
        self,
        cc: str,
        flags: list[str],
        c_paths: list[Path],
        bin_path: Path,
    ) -> subprocess.CompletedProcess[str]:
        subprocess.run(
            [cc, *flags, *(str(p) for p in c_paths), "-o", str(bin_path)],
            cwd=REPO_ROOT,
            check=True,
        )
        return subprocess.run(
            [str(bin_path)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )

    def test_eval_order_left_to_right(self) -> None:
        src = """module test_eval_order_432;

extern "C" fn fmx_ord_reset();
extern "C" fn fmx_ord_step(tag: i64) -> i64;
extern "C" fn fmx_ord_log() -> i64;
extern "C" fn fmx_ord_take3(a: i64, b: i64, c: i64) -> i64;
extern "C" fn fmx_ord_take2(a: i64, b: i64) -> i64;
extern "C" fn fmx_ord_cur() -> i64;
extern "C" fn fmx_ord_bump() -> i64;

fn ret_seq() -> i64 using (FFI) {
    return fmx_ord_take2(fmx_ord_step(1), fmx_ord_step(2));
}

fn main() -> i32 using (FFI) {
    // 1. let binding with 3 side-effecting args
    fmx_ord_reset();
    let r1: i64 = fmx_ord_take3(fmx_ord_step(1), fmx_ord_step(2), fmx_ord_step(3));
    if r1 != 123 || fmx_ord_log() != 123 { return 1; }

    // 2. return statement with 2 side-effecting args
    fmx_ord_reset();
    let r2: i64 = ret_seq();
    if r2 != 12 || fmx_ord_log() != 12 { return 2; }

    // 3. assignment RHS with 2 side-effecting args
    fmx_ord_reset();
    var r3: i64 = 0;
    r3 = fmx_ord_take2(fmx_ord_step(4), fmx_ord_step(5));
    if r3 != 45 || fmx_ord_log() != 45 { return 3; }

    // 4. standalone call with 2 side-effecting args
    fmx_ord_reset();
    fmx_ord_take2(fmx_ord_step(6), fmx_ord_step(7));
    if fmx_ord_log() != 67 { return 4; }

    // 5. non-literal arg before side-effecting arg captures pre-mutation value
    fmx_ord_reset();
    let r5: i64 = fmx_ord_take2(fmx_ord_cur(), fmx_ord_bump());
    // cur() returns 10 before bump() mutates state to 20 and returns 20
    if r5 != 1020 { return 5; }

    return 0;
}
"""
        harness_c = """
#include <stdint.h>
static int64_t g_log = 0;
static int64_t g_cur = 10;
void fmx_ord_reset(void) { g_log = 0; g_cur = 10; }
int64_t fmx_ord_step(int64_t tag) { g_log = g_log * 10 + tag; return tag; }
int64_t fmx_ord_log(void) { return g_log; }
int64_t fmx_ord_take3(int64_t a, int64_t b, int64_t c) { return a * 100 + b * 10 + c; }
int64_t fmx_ord_take2(int64_t a, int64_t b) { return (a >= 10 || b >= 10) ? (a * 100 + b) : (a * 10 + b); }
int64_t fmx_ord_cur(void) { return g_cur; }
int64_t fmx_ord_bump(void) { g_cur = 20; return g_cur; }
"""
        c_path = self._compile_fmx_to_c("eval_order", src)
        gen_c = c_path.read_text(encoding="utf-8")
        self.assertIn("__fmx_a_", gen_c, "Expected ANF sequencing temporaries in generated C")
        harness_path = self.work / "harness.c"
        harness_path.write_text(harness_c, encoding="utf-8")

        proc = self._build_and_run(
            CC,
            ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"],
            [c_path, harness_path],
            self.work / "eval_order_gcc",
        )
        self.assertEqual(proc.returncode, 0, f"GCC eval order failed with rc={proc.returncode}")

        clang = shutil.which("clang")
        if clang:
            clang_flags = _clang_flags()
            proc_c = self._build_and_run(
                clang,
                clang_flags,
                [c_path, harness_path],
                self.work / "eval_order_clang",
            )
            self.assertEqual(
                proc_c.returncode,
                0,
                f"Clang ({' '.join(clang_flags)}) eval order failed with rc={proc_c.returncode}",
            )

    def test_volatile_mmio_guards(self) -> None:
        pos_src = """module test_vol_pos_432;

fn main() -> i32 using (Mem) {
    var b1: u8 = 0;
    var b2: u16 = 0;
    var b4: u32 = 0;
    var b8: u64 = 0;
    var ok: bool = true;

    raw(Mem) {
        @volatile_write.[u8](@ptr_mut(inout b1), 0xAB);
        @volatile_write.[u16](@ptr_mut(inout b2), 0x1234);
        @volatile_write.[u32](@ptr_mut(inout b4), 0xDEAD_BEEF);
        @volatile_write.[u64](@ptr_mut(inout b8), 0x0102_0304_0506_0708);

        let r1: u8 = @volatile_read.[u8](@ptr_mut(inout b1));
        let r2: u16 = @volatile_read.[u16](@ptr_mut(inout b2));
        let r4: u32 = @volatile_read.[u32](@ptr_mut(inout b4));
        let r8: u64 = @volatile_read.[u64](@ptr_mut(inout b8));

        if r1 != 0xAB { ok = false; }
        if r2 != 0x1234 { ok = false; }
        if r4 != 0xDEAD_BEEF { ok = false; }
        if r8 != 0x0102_0304_0506_0708 { ok = false; }
    }
    if !ok { return 1; }
    return 0;
}
"""
        misalign_src = """module test_vol_misalign_432;

fn main() -> i32 using (Mem) {
    var buf: u64 = 0;
    var v: u32 = 0;
    raw(Mem) {
        let base: usize = @ptr_to_int(@ptr_mut(inout buf));
        v = @mmio_read.[u32](base + 1);
    }
    return if v == 0 { 0 } else { 1 };
}
"""
        c_pos = self._compile_fmx_to_c("vol_pos", pos_src)
        gen_c = c_pos.read_text(encoding="utf-8")
        self.assertIn("fmx_vol_read_u8(", gen_c)
        self.assertIn("fmx_vol_read_u16(", gen_c)
        self.assertIn("fmx_vol_read_u32(", gen_c)
        self.assertIn("fmx_vol_read_u64(", gen_c)
        self.assertIn("FMX_MMIO_BARRIER()", gen_c)
        proc = self._build_and_run(
            CC,
            ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"],
            [c_pos],
            self.work / "vol_pos",
        )
        self.assertEqual(proc.returncode, 0, f"vol_pos failed with rc={proc.returncode}")

        c_mis = self._compile_fmx_to_c("vol_misalign", misalign_src)
        proc_mis = self._build_and_run(
            CC,
            ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"],
            [c_mis],
            self.work / "vol_misalign",
        )
        self.assertNotEqual(proc_mis.returncode, 0, "Expected misaligned @mmio_read.[u32] to trap!")
        self.assertIn(
            "FERMIX TRAP: code 2",
            proc_mis.stderr,
            f"Unexpected stderr: {proc_mis.stderr!r}",
        )

        self._expect_compile_error(
            "vol_bad_u128",
            "module bad_u128;\nfn f(p: *u8) -> u64 using (Mem) { return raw(Mem) { @volatile_read.[u128](p) }; }\n",
            "E2007",
        )
        self._expect_compile_error(
            "vol_bad_struct",
            "module bad_struct;\nstruct S { x: u32, y: u32 }\nfn f(p: *u8, v: S) using (Mem) { raw(Mem) { @volatile_write.[S](p, v); } }\n",
            "E2007",
        )
        self._expect_compile_error(
            "mmio_bad_u128",
            "module bad_mmio_u128;\nfn f(a: usize) -> u64 using (Mem) { return raw(Mem) { @mmio_read.[u128](a) }; }\n",
            "E2007",
        )

    def test_checked_discriminant(self) -> None:
        pos_src = """module test_cd_pos_432;

enum Mode {
    Idle,
    Run,
    Fault,
}

fn decode(tag: i64) -> Mode using (Mem) {
    var m: Mode = Mode.Idle;
    raw(Mem) {
        m = @checked_discriminant.[Mode](tag);
    }
    return m;
}

fn main() -> i32 using (Mem) {
    let m1: Mode = decode(0);
    let m2: Mode = decode(1);
    let m3: Mode = decode(2);
    if m1 != Mode.Idle { return 1; }
    if m2 != Mode.Run { return 2; }
    if m3 != Mode.Fault { return 3; }
    return 0;
}
"""
        trap_oor_src = """module test_cd_oor_432;

enum Mode {
    Idle,
    Run,
    Fault,
}

fn main() -> i32 using (Mem) {
    var m: Mode = Mode.Idle;
    raw(Mem) {
        m = @checked_discriminant.[Mode](99);
    }
    return if m == Mode.Idle { 0 } else { 1 };
}
"""
        trap_neg_src = """module test_cd_neg_432;

enum Mode {
    Idle,
    Run,
    Fault,
}

fn main() -> i32 using (Mem) {
    var m: Mode = Mode.Idle;
    raw(Mem) {
        m = @checked_discriminant.[Mode](-1);
    }
    return if m == Mode.Idle { 0 } else { 1 };
}
"""
        c_pos = self._compile_fmx_to_c("cd_pos", pos_src)
        proc = self._build_and_run(
            CC,
            ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"],
            [c_pos],
            self.work / "cd_pos",
        )
        self.assertEqual(proc.returncode, 0, f"cd_pos failed with rc={proc.returncode}")

        for label, src in (("cd_oor", trap_oor_src), ("cd_neg", trap_neg_src)):
            c_neg = self._compile_fmx_to_c(label, src)
            proc_neg = self._build_and_run(
                CC,
                ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"],
                [c_neg],
                self.work / label,
            )
            self.assertNotEqual(proc_neg.returncode, 0, f"Expected {label} to trap!")
            self.assertIn(
                "FERMIX TRAP: code 2",
                proc_neg.stderr,
                f"Unexpected stderr for {label}: {proc_neg.stderr!r}",
            )

        self._expect_compile_error(
            "cd_no_raw",
            "module cd_no_raw;\nenum E { A, B }\nfn f(t: i64) -> E { return @checked_discriminant.[E](t); }\n",
            "E2007",
        )
        self._expect_compile_error(
            "cd_not_enum",
            "module cd_not_enum;\nfn f(t: i64) -> i64 using (Mem) { return raw(Mem) { @checked_discriminant.[Missing](t) }; }\n",
            "E2007",
        )


if __name__ == "__main__":
    unittest.main()
