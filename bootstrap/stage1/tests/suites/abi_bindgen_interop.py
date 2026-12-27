#!/usr/bin/env python3
"""Regression test suite for Issue #142 (R1-R6):
harden `bindgen-rust` and `export-h` for Cargo `include!()`, `@align(N)`,
multi-segment include guards, raw-pointer `pub unsafe fn` soundness,
`core::result::Result<T, E>` fallible wrappers, and `#![no_std]` compatibility.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def _find_c_compiler() -> str:
    for candidate in (os.environ.get("CC"), "gcc", "clang"):
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (CC/gcc/clang) found on PATH")


def _find_rustc() -> str | None:
    for candidate in (os.environ.get("RUSTC"), "rustc"):
        if candidate and (shutil.which(candidate) or Path(candidate).is_file()):
            return shutil.which(candidate) or candidate
    return None


class TestAbiBindgenRustExportH142(unittest.TestCase):
    """End-to-end tests for Issue #142 R1 through R6."""

    _tmp_ctx: tempfile.TemporaryDirectory[str]
    work_dir: Path
    cc: str
    stage1: Path
    rustc: str | None

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_ctx = tempfile.TemporaryDirectory(prefix="fermix_abi_142_")
        cls.work_dir = Path(cls._tmp_ctx.name)
        cls.cc = _find_c_compiler()
        cls.rustc = _find_rustc()

        prebuilt = os.environ.get("FERMIX_STAGE1_BIN")
        if prebuilt and Path(prebuilt).is_file():
            cls.stage1 = Path(prebuilt).resolve()
            return

        seed = ROOT / "bootstrap" / "seed" / "fermix1.c"
        std_c = ROOT / "runtime" / "fermix_std.c"
        std_inc = ROOT / "runtime"
        exe = ".exe" if os.name == "nt" else ""
        cls.stage1 = cls.work_dir / f"stage1_seed{exe}"

        subprocess.run(
            [
                cls.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(seed),
                str(std_c),
                f"-I{std_inc}",
                *(["-pthread"] if os.name != "nt" else []),
                "-o",
                str(cls.stage1),
            ],
            cwd=ROOT,
            check=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_ctx.cleanup()

    def _run(self, cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            cmd,
            cwd=cwd or self.work_dir,
            check=True,
            text=True,
            capture_output=True,
        )

    def test_r1_r2_r3_r4_r5_r6_codegen_and_c_interop(self) -> None:
        """Verify R1-R6 on multi-segment modules with @align(64), raw pointers, and T ! E."""
        mod_a = self.work_dir / "rust_interop.fmx"
        mod_a.write_text(
            """export module demo.rust_interop;

pub enum CalcErr {
    DivByZero,
    BadInput,
}

@align(64)
pub frozen struct CacheLineBox {
    pub val: u64,
}

@packed
pub frozen struct PackedPair {
    pub tag: u8,
    pub code: u32,
}

pub frozen struct EmptyMarker {
}

pub frozen enum ShapeTag {
    Dot,
    Circle(u32),
    Rect(u32, u32),
}

export "C" fn box_get(b: CacheLineBox) -> u64 {
    return b.val;
}

export "C" fn sum_fixed(a: [i64; 3]) -> i64 {
    return a[0] + a[1] + a[2];
}

export "C" fn fill_fixed(inout a: [i64; 3]) -> i64 {
    a[0] = 7;
    return a[0] + a[1];
}

export "C" fn apply_closure(cb: fn(i64) -> i64, x: i64) -> i64 {
    return cb(x);
}

export "C" fn checked_div(a: i64, b: i64) -> i64 ! CalcErr {
    if b == 0 {
        fail CalcErr.DivByZero;
    }
    return a / b;
}

export "C" fn check_flag(flag: u32) -> () ! CalcErr {
    if flag == 0 {
        fail CalcErr.BadInput;
    }
    return ();
}

export "C" fn touch_raw_ptrs(name: str, ptr: *var u32) -> i64 {
    return 0;
}

export "C" fn slice_len_safe(data: [u8]) -> usize {
    return data.len;
}
""",
            encoding="utf-8",
        )

        mod_b = self.work_dir / "probe_align.fmx"
        mod_b.write_text(
            """export module demo.probe_align;

@align(32)
pub frozen struct AlignedVec32 {
    pub tag: u32,
}

export "C" fn probe_tag(v: AlignedVec32) -> u32 {
    return v.tag;
}
""",
            encoding="utf-8",
        )

        h_a = self.work_dir / "rust_interop.h"
        h_b = self.work_dir / "probe_align.h"
        h_lib = self.work_dir / "rust_interop_library.h"
        rs_a = self.work_dir / "rust_interop.rs"

        self._run([str(self.stage1), "export-h", str(mod_a), "-o", str(h_a)])
        self._run([str(self.stage1), "export-h", str(mod_b), "-o", str(h_b)])
        self._run([str(self.stage1), "export-h", "--profile=library", str(mod_a), "-o", str(h_lib)])
        self._run([str(self.stage1), "bindgen-rust", str(mod_a), "-o", str(rs_a)])

        h_a_text = h_a.read_text(encoding="utf-8")
        h_b_text = h_b.read_text(encoding="utf-8")
        h_lib_text = h_lib.read_text(encoding="utf-8")
        rs_a_text = rs_a.read_text(encoding="utf-8")

        # R1: @align(64) preserved in both export-h and bindgen-rust.
        self.assertIn("__attribute__((aligned(64)))", h_a_text)
        self.assertIn("#[repr(C, align(64))]", rs_a_text)
        self.assertIn("__attribute__((aligned(32)))", h_b_text)

        # R2: Multi-segment module include guards are unique and never collide.
        self.assertIn("#ifndef FERMIX_ABI_DEMO_RUST_INTEROP_H", h_a_text)
        self.assertIn("#define FERMIX_ABI_DEMO_RUST_INTEROP_H", h_a_text)
        self.assertIn("#endif /* FERMIX_ABI_DEMO_RUST_INTEROP_H */", h_a_text)
        self.assertIn("#ifndef FERMIX_ABI_DEMO_PROBE_ALIGN_H", h_b_text)
        self.assertIn("#define FERMIX_ABI_DEMO_PROBE_ALIGN_H", h_b_text)
        self.assertIn("#endif /* FERMIX_ABI_DEMO_PROBE_ALIGN_H */", h_b_text)

        # #220: Header guards, Windows macros, endian guard, and library trap contract.
        self.assertIn("#ifndef FMX_RES_demo_rust_interop_i64_CalcErr_DEFINED", h_a_text)
        self.assertIn("#define FMX_RES_demo_rust_interop_i64_CalcErr_DEFINED", h_a_text)
        self.assertIn("__ORDER_BIG_ENDIAN__", h_a_text)
        self.assertIn("#error", h_a_text)
        self.assertIn("#elif defined(_MSC_VER)", h_a_text)
        self.assertIn("#define FMX_NORETURN __declspec(noreturn)", h_a_text)
        self.assertIn("#define FMX_EXPORT __declspec(dllimport)", h_a_text)
        self.assertIn("FMX_WEAK", h_a_text)
        self.assertIn("FMX_PACKED", h_a_text)
        self.assertIn("library profile trap-hook contract", h_lib_text)
        self.assertIn("fmx_set_trap_handler(fmx_trap_handler_t fn);", h_lib_text)
        self.assertIn("FMX_TRAP_OOB", h_lib_text)

        # R2 + R1 C23 dual-header compilation & layout assertion.
        c_probe = self.work_dir / "dual_header_probe.c"
        c_probe.write_text(
            """#include <stdalign.h>
#include "rust_interop.h"
#include "probe_align.h"

_Static_assert(sizeof(CacheLineBox) == 64, "CacheLineBox sizeof must be 64");
_Static_assert(alignof(CacheLineBox) == 64, "CacheLineBox alignof must be 64");
_Static_assert(sizeof(AlignedVec32) == 32, "AlignedVec32 sizeof must be 32");
_Static_assert(alignof(AlignedVec32) == 32, "AlignedVec32 alignof must be 32");
_Static_assert(sizeof(FmxClosure) == 2 * sizeof(void *), "FmxClosure must be two words");
_Static_assert(sizeof(PackedPair) == 5, "PackedPair sizeof must be 5");
_Static_assert(alignof(PackedPair) == 1, "PackedPair alignof must be 1");
_Static_assert(sizeof(EmptyMarker) == 1, "EmptyMarker sizeof must be 1");
_Static_assert(sizeof(ShapeTag) == 12, "ShapeTag sizeof must be 12");

uint64_t use_both(CacheLineBox b, AlignedVec32 v) {
    return box_get(b) + (uint64_t)probe_tag(v);
}
""",
            encoding="utf-8",
        )
        self._run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(c_probe),
                f"-I{self.work_dir}",
                "-o",
                str(self.work_dir / "dual_header_probe.o"),
            ]
        )

        # R3: Raw pointer wrapper is `pub unsafe fn`; safe wrappers stay `pub fn`.
        self.assertIn("pub unsafe fn touch_raw_ptrs(name: *const c_char, ptr: *mut u32) -> i64", rs_a_text)
        self.assertIn("pub fn box_get(b: CacheLineBox) -> u64", rs_a_text)
        self.assertIn("pub fn slice_len_safe(data: &[u8]) -> usize", rs_a_text)

        # #220: Rust cross-language ABI parity fixes.
        self.assertIn("pub struct FmxClosure", rs_a_text)
        self.assertIn("pub fn_ptr: Option<unsafe extern \"C\" fn()>", rs_a_text)
        self.assertIn("pub env: *mut c_void", rs_a_text)
        self.assertIn("#[repr(C, packed)]", rs_a_text)
        self.assertIn("pub struct EmptyMarker {\n    pub _empty: u8,\n}", rs_a_text)
        self.assertIn("pub union ShapeTag_payload", rs_a_text)
        self.assertIn("pub struct ShapeTag {", rs_a_text)
        self.assertIn("pub(super) fn sum_fixed(a: *const i64) -> i64;", rs_a_text)
        self.assertIn("pub(super) fn fill_fixed(a: *mut i64) -> i64;", rs_a_text)
        self.assertIn("pub fn sum_fixed(a: [i64; 3]) -> i64", rs_a_text)
        self.assertIn("pub fn fill_fixed(a: &mut [i64; 3]) -> i64", rs_a_text)
        self.assertIn("ffi::sum_fixed(a.as_ptr())", rs_a_text)
        self.assertIn("ffi::fill_fixed(a.as_mut_ptr())", rs_a_text)

        # R4: Zero top-level `#![` inner attributes anywhere in generated `.rs`.
        self.assertNotIn("#![", rs_a_text)

        # R5: Fallible functions return `core::result::Result<T, E>` / `Result<(), E>`.
        self.assertIn("pub fn checked_div(a: i64, b: i64) -> core::result::Result<i64, CalcErr>", rs_a_text)
        self.assertIn("pub fn check_flag(flag: u32) -> core::result::Result<(), CalcErr>", rs_a_text)
        self.assertIn("if raw.is_ok != 0", rs_a_text)
        self.assertIn("core::result::Result::Ok(raw.u.ok)", rs_a_text)
        self.assertIn("core::result::Result::Ok(())", rs_a_text)
        self.assertIn("core::result::Result::Err(raw.u.err)", rs_a_text)

        # R6: `#![no_std]` compatible via `core::ffi`, zero `std::` references.
        self.assertIn("use core::ffi::{c_char, c_void};", rs_a_text)
        self.assertNotIn("std::", rs_a_text)

        if self.rustc is None:
            return

        # R4 + R6 + R1: Compile `#![no_std]` crate using `include!()` under Edition 2021 and 2024 with `-D warnings`.
        nostd_lib = self.work_dir / "nostd_include_crate.rs"
        nostd_lib.write_text(
            f"""#![no_std]

pub mod fmx {{
    include!("{rs_a.as_posix()}");
}}

const _: () = {{
    assert!(core::mem::size_of::<fmx::CacheLineBox>() == 64);
    assert!(core::mem::align_of::<fmx::CacheLineBox>() == 64);
    assert!(core::mem::size_of::<fmx::FmxClosure>() == 2 * core::mem::size_of::<usize>());
    assert!(core::mem::size_of::<fmx::PackedPair>() == 5);
    assert!(core::mem::align_of::<fmx::PackedPair>() == 1);
    assert!(core::mem::size_of::<fmx::EmptyMarker>() == 1);
    assert!(core::mem::size_of::<fmx::ShapeTag>() == 12);
}};

pub fn safe_call_checked_div(a: i64, b: i64) -> core::result::Result<i64, fmx::CalcErr> {{
    fmx::checked_div(a, b)
}}

pub fn safe_call_check_flag(flag: u32) -> core::result::Result<(), fmx::CalcErr> {{
    fmx::check_flag(flag)
}}
""",
            encoding="utf-8",
        )
        for edition in ("2021", "2024"):
            self._run(
                [
                    self.rustc,
                    "--edition",
                    edition,
                    "-D",
                    "warnings",
                    "--crate-type",
                    "lib",
                    str(nostd_lib),
                    "-o",
                    str(self.work_dir / f"libnostd_ed{edition}.rlib"),
                ]
            )

        # R1 + R5 end-to-end FFI runtime execution: compile `.fmx` -> C23 `.o` and link with `rustc`.
        lib_prefix = self.work_dir / "rust_interop_lib"
        self._run([str(self.stage1), "emit", "--lib", str(mod_a), str(lib_prefix)])
        lib_obj = self.work_dir / "rust_interop_lib.o"
        self._run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Wno-unused-parameter",
                "-c",
                f"{lib_prefix}.c",
                f"-I{self.work_dir}",
                f"-I{ROOT / 'runtime'}",
                "-o",
                str(lib_obj),
            ]
        )

        driver_rs = self.work_dir / "e2e_driver.rs"
        driver_rs.write_text(
            f"""pub mod fmx {{
    include!("{rs_a.as_posix()}");
}}

fn main() {{
    assert_eq!(core::mem::size_of::<fmx::CacheLineBox>(), 64);
    assert_eq!(core::mem::align_of::<fmx::CacheLineBox>(), 64);

    let b = fmx::CacheLineBox {{ val: 12345 }};
    assert_eq!(fmx::box_get(b), 12345);
    assert_eq!(fmx::checked_div(42, 7), Ok(6));
    assert_eq!(fmx::checked_div(1, 0), Err(fmx::CalcErr::DivByZero));
    assert_eq!(fmx::check_flag(1), Ok(()));
    assert_eq!(fmx::check_flag(0), Err(fmx::CalcErr::BadInput));
    assert_eq!(fmx::slice_len_safe(&[1, 2, 3, 4]), 4);
    assert_eq!(fmx::sum_fixed([1, 2, 3]), 6);
    let mut arr = [1, 2, 3];
    assert_eq!(fmx::fill_fixed(&mut arr), 9);
    assert_eq!(arr[0], 7);
}}
""",
            encoding="utf-8",
        )
        exe = ".exe" if os.name == "nt" else ""
        driver_bin = self.work_dir / f"e2e_driver{exe}"
        self._run(
            [
                self.rustc,
                "--edition",
                "2024",
                "-D",
                "warnings",
                str(driver_rs),
                "-C",
                f"link-arg={lib_obj}",
                "-o",
                str(driver_bin),
            ]
        )
        self._run([str(driver_bin)])


if __name__ == "__main__":
    unittest.main()
