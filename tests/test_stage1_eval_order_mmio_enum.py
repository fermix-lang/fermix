#!/usr/bin/env python3
"""End-to-end verification for fermix#432 Part B:
1. Left-to-right ANF call-argument evaluation order (GCC 15 & Clang)
2. @volatile_read / @volatile_write alignment, width, and memory-barrier guards
3. @checked_discriminant for raw(Mem) enum decoding
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent


def _find_default_stage3() -> Path:
    for env_key in ("FERMIX_STAGE1", "STAGE1_BIN"):
        val = os.environ.get(env_key)
        if val and Path(val).is_file():
            return Path(val)
    for cand in (
        Path("/tmp/fermix-432b-build/stage3"),
        ROOT / "build" / "stage3",
        ROOT / "bootstrap" / "stage1" / "fermix1",
    ):
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        "Could not locate stage3 compiler binary; pass --stage1 <path>"
    )


def _clang_flags() -> list[str]:
    clang = shutil.which("clang")
    if not clang:
        return []
    # Check if Clang supports -std=c23 or falls back to -std=c17 / -std=gnu17
    probe = subprocess.run(
        [clang, "-std=c23", "-x", "c", "-", "-o", "/dev/null"],
        input=b"int main(void){return 0;}\n",
        capture_output=True,
    )
    std = "-std=c23" if probe.returncode == 0 else "-std=gnu17"
    return [std, "-O2", "-Wall", "-Wextra", "-Werror"]


def _compile_fmx_to_c(stage1: Path, work: Path, name: str, src: str) -> Path:
    fmx_path = work / f"{name}.fmx"
    c_path = work / f"{name}.c"
    fmx_path.write_text(src, encoding="utf-8")
    proc = subprocess.run(
        [str(stage1), str(fmx_path), str(c_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"Expected {name}.fmx to compile, got rc={proc.returncode}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    return c_path


def _expect_compile_error(stage1: Path, work: Path, name: str, src: str, code: str) -> None:
    fmx_path = work / f"{name}.fmx"
    c_path = work / f"{name}.c"
    fmx_path.write_text(src, encoding="utf-8")
    proc = subprocess.run(
        [str(stage1), str(fmx_path), str(c_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode != 0, (
        f"Expected {name}.fmx to fail with {code}, but it compiled cleanly!"
    )
    assert code in combined, (
        f"Expected diagnostic {code} for {name}.fmx, got:\n{combined}"
    )


def _build_and_run(cc: str, flags: list[str], c_path: Path, bin_path: Path) -> subprocess.CompletedProcess[str]:
    subprocess.run(
        [cc, *flags, str(c_path), "-o", str(bin_path)],
        cwd=ROOT,
        check=True,
    )
    return subprocess.run(
        [str(bin_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def test_eval_order_left_to_right(stage1: Path, gcc: str, clang: str | None) -> None:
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
    with tempfile.TemporaryDirectory(prefix="fmx_eval_order_") as tmp:
        work = Path(tmp)
        c_path = _compile_fmx_to_c(stage1, work, "eval_order", src)
        gen_c = c_path.read_text(encoding="utf-8")
        assert "__fmx_a_" in gen_c, "Expected ANF sequencing temporaries in generated C"
        harness_path = work / "harness.c"
        harness_path.write_text(harness_c, encoding="utf-8")

        # Test under GCC 15
        gcc_bin = work / "eval_order_gcc"
        subprocess.run(
            [gcc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(c_path), str(harness_path), "-o", str(gcc_bin)],
            cwd=ROOT,
            check=True,
        )
        proc = subprocess.run([str(gcc_bin)], cwd=ROOT, capture_output=True, text=True)
        assert proc.returncode == 0, f"GCC eval order failed with rc={proc.returncode}"
        print("PASS: eval_order (GCC 15)")

        # Test under Clang (if available)
        if clang:
            clang_flags = _clang_flags()
            clang_bin = work / "eval_order_clang"
            subprocess.run(
                [clang, *clang_flags, str(c_path), str(harness_path), "-o", str(clang_bin)],
                cwd=ROOT,
                check=True,
            )
            proc_c = subprocess.run([str(clang_bin)], cwd=ROOT, capture_output=True, text=True)
            assert proc_c.returncode == 0, f"Clang eval order failed with rc={proc_c.returncode}"
            print(f"PASS: eval_order (Clang {' '.join(clang_flags)})")


def test_volatile_mmio_guards(stage1: Path, gcc: str) -> None:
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
    with tempfile.TemporaryDirectory(prefix="fmx_vol_") as tmp:
        work = Path(tmp)
        c_pos = _compile_fmx_to_c(stage1, work, "vol_pos", pos_src)
        gen_c = c_pos.read_text(encoding="utf-8")
        assert "fmx_vol_read_u8(" in gen_c
        assert "fmx_vol_read_u16(" in gen_c
        assert "fmx_vol_read_u32(" in gen_c
        assert "fmx_vol_read_u64(" in gen_c
        assert "FMX_MMIO_BARRIER()" in gen_c
        proc = _build_and_run(gcc, ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"], c_pos, work / "vol_pos")
        assert proc.returncode == 0, f"vol_pos failed with rc={proc.returncode}"
        print("PASS: volatile_mmio positive (1/2/4/8-byte + barrier)")

        c_mis = _compile_fmx_to_c(stage1, work, "vol_misalign", misalign_src)
        proc_mis = _build_and_run(gcc, ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"], c_mis, work / "vol_misalign")
        assert proc_mis.returncode != 0, "Expected misaligned @volatile_read.[u32] to trap!"
        assert "FERMIX TRAP: code 2" in proc_mis.stderr, f"Unexpected stderr: {proc_mis.stderr!r}"
        print("PASS: volatile_mmio misaligned trap (code 2)")

        _expect_compile_error(
            stage1,
            work,
            "vol_bad_u128",
            "module bad_u128;\nfn f(p: *u8) -> u64 using (Mem) { return raw(Mem) { @volatile_read.[u128](p) }; }\n",
            "E2007",
        )
        _expect_compile_error(
            stage1,
            work,
            "vol_bad_struct",
            "module bad_struct;\nstruct S { x: u32, y: u32 }\nfn f(p: *u8, v: S) using (Mem) { raw(Mem) { @volatile_write.[S](p, v); } }\n",
            "E2007",
        )
        _expect_compile_error(
            stage1,
            work,
            "mmio_bad_u128",
            "module bad_mmio_u128;\nfn f(a: usize) -> u64 using (Mem) { return raw(Mem) { @mmio_read.[u128](a) }; }\n",
            "E2007",
        )
        print("PASS: volatile_mmio unsupported width rejection (E2007)")


def test_checked_discriminant(stage1: Path, gcc: str) -> None:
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
    with tempfile.TemporaryDirectory(prefix="fmx_cd_") as tmp:
        work = Path(tmp)
        c_pos = _compile_fmx_to_c(stage1, work, "cd_pos", pos_src)
        proc = _build_and_run(gcc, ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"], c_pos, work / "cd_pos")
        assert proc.returncode == 0, f"cd_pos failed with rc={proc.returncode}"
        print("PASS: checked_discriminant positive (valid tags 0/1/2)")

        for label, src in (("cd_oor", trap_oor_src), ("cd_neg", trap_neg_src)):
            c_neg = _compile_fmx_to_c(stage1, work, label, src)
            proc_neg = _build_and_run(gcc, ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"], c_neg, work / label)
            assert proc_neg.returncode != 0, f"Expected {label} to trap!"
            assert "FERMIX TRAP: code 2" in proc_neg.stderr, f"Unexpected stderr for {label}: {proc_neg.stderr!r}"
        print("PASS: checked_discriminant negative traps (out-of-range 99 & -1, code 2)")

        _expect_compile_error(
            stage1,
            work,
            "cd_no_raw",
            "module cd_no_raw;\nenum E { A, B }\nfn f(t: i64) -> E { return @checked_discriminant.[E](t); }\n",
            "E2007",
        )
        _expect_compile_error(
            stage1,
            work,
            "cd_not_enum",
            "module cd_not_enum;\nfn f(t: i64) -> i64 using (Mem) { return raw(Mem) { @checked_discriminant.[Missing](t) }; }\n",
            "E2007",
        )
        print("PASS: checked_discriminant compile-time rejection (E2007)")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage1", type=Path, default=None)
    parser.add_argument("--cc", default="gcc")
    args = parser.parse_args()

    stage1 = args.stage1 or _find_default_stage3()
    clang = shutil.which("clang")
    print(f"Using stage1 compiler: {stage1}")
    print(f"Using GCC: {args.cc}, Clang: {clang or '(not found)'}")

    test_eval_order_left_to_right(stage1, args.cc, clang)
    test_volatile_mmio_guards(stage1, args.cc)
    test_checked_discriminant(stage1, args.cc)
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
