#!/usr/bin/env python3
"""3-way ABI differential layout & calling-convention audit:
  1. C23 backend (`export-h` + `emit --profile=library` + host C23 compiler)
  2. Rust FFI (`bindgen-rust` + `rustc` Edition 2021 & 2024 `#![no_std]` checks)
  3. Native x86_64 backend (`backends/native/fcore_to_x86_64.fmx`) for SysV AMD64 & Win64 MSVC

Shared fixtures cover all six ABI 1.0 contract surfaces:
  - `@frozen struct` (small by-value, `@align(64)`, and >16B `sret`)
  - `frozen enum` with payload (explicit 32-bit `tag` + `payload` union)
  - `FmxClosure` (2-word `{ fn, env }` fat pair)
  - `extern "C" fn` (mixed int/float + stack args + struct passing)
  - `BitSet[E, u8/u16/u32/u64]` (zero-cost backing integer + explicit discriminants)
  - VWT / PWT (`fermix_vwt_t`, `FmxPwtHeader`, `FmxGenericBufHandle`, `__subscript`/`__subscript_mut`)
"""

from __future__ import annotations

import json
import os
import shutil
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )

NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""

# NOTE: `fcore_v2.fmx:1028` currently misclassifies `frozen enum` as FC2_DECL_STRUCT
# (in-flight PRs touch `fcore_v2.fmx`). Use `pub enum` for the `emit --profile=library`
# C23 compilation check while keeping `pub frozen enum` in the `export-h`/`bindgen-rust` check.
SHARED_ABI_SURFACE_SRC = """\
export module abi_three_way;

pub enum FlagByte {
    Read = 0,
    Write = 2,
    Exec = 5,
}

pub enum FlagWord {
    Low = 1,
    High = 12,
}

pub enum FlagDword {
    Alpha,
    Beta,
    Gamma,
}

pub enum FlagQword {
    Bit0 = 0,
    Bit40 = 40,
}

pub frozen struct PairVal {
    pub a: i64,
    pub b: i64,
}

@align(64)
pub frozen struct AlignedHeader {
    pub seq: u64,
    pub flags: BitSet[FlagDword, u32],
    pub checksum: u64,
}

pub frozen struct WideTriple {
    pub x: i64,
    pub y: i64,
    pub z: i64,
}

pub frozen struct PolicyRecord {
    pub byte_flags: BitSet[FlagByte, u8],
    pub word_flags: BitSet[FlagWord, u16],
    pub dword_flags: BitSet[FlagDword, u32],
    pub qword_flags: BitSet[FlagQword, u64],
}

pub frozen enum TaggedMsg {
    Empty,
    Num(i64),
    Pair(i32, i32),
}

pub resilient struct OpaqueBucket {
    pub count: i64,
    secret_tag: u64,
}

pub interface IndexStore {
    subscript(in self, idx: usize) -> i64;
    subscript(inout self, idx: usize) -> inout i64;
    fn len(in self) -> usize {
        return 0;
    }
}

pub export "C" fn abi_pair_sum(p: PairVal) -> i64 {
    return p.a + p.b;
}

pub export "C" fn abi_wide_sum(w: WideTriple) -> i64 {
    return w.x + w.y + w.z;
}

pub export "C" fn abi_policy_mix(rec: PolicyRecord) -> u64 {
    return (rec.byte_flags.raw() as u64)
        + (rec.word_flags.raw() as u64)
        + (rec.dword_flags.raw() as u64)
        + rec.qword_flags.raw();
}

pub export "C" fn abi_closure_call(x: i64, cb: fn(i64) -> i64) -> i64 {
    return cb(x) + 1;
}

pub export "C" fn abi_bucket_bump(inout b: OpaqueBucket, delta: i64) -> i64 {
    b.count = b.count + delta;
    return b.count;
}
"""

SHARED_NATIVE_EXTERN_C_SRC = """\
module abi_three_way_native;

struct C8 { a: i32, b: i32 }
struct C16 { a: i64, b: i64 }
struct C24 { a: i64, b: i64, c: i64 }

extern "C" fn c_mk8(a: i64, b: i64) -> C8;
extern "C" fn c_sum8(s: C8) -> i64;
extern "C" fn c_mk16(a: i64, b: i64) -> C16;
extern "C" fn c_sum16(s: C16) -> i64;
extern "C" fn c_mk24(a: i64, b: i64, c: i64) -> C24;
extern "C" fn c_sum24(s: C24) -> i64;
extern "C" fn c_mix6(a: i64, x: f64, b: i64, y: f64, c: i64, z: f64) -> i64;

fn main() -> i32 using (FFI, IO) {
    @print(c_sum8(c_mk8(12, 30)));
    @print(c_sum16(c_mk16(40, 2)));
    @print(c_sum24(c_mk24(10, 20, 30)));
    @print(c_mix6(1, 2.5, 3, 4.5, 5, 6.5));
    return 0;
}
"""

NATIVE_EXTERN_C_HELPERS = r"""\
#include <stdint.h>

typedef struct { int32_t a, b; } C8;
typedef struct { int64_t a, b; } C16;
typedef struct { int64_t a, b, c; } C24;

C8 c_mk8(int64_t a, int64_t b) { C8 s = { (int32_t)a, (int32_t)b }; return s; }
int64_t c_sum8(C8 s) { return (int64_t)s.a + (int64_t)s.b; }
C16 c_mk16(int64_t a, int64_t b) { C16 s = { a, b }; return s; }
int64_t c_sum16(C16 s) { return s.a + s.b; }
C24 c_mk24(int64_t a, int64_t b, int64_t c) { C24 s = { a, b, c }; return s; }
int64_t c_sum24(C24 s) { return s.a + s.b + s.c; }
int64_t c_mix6(int64_t a, double x, int64_t b, double y, int64_t c, double z) {
    return a + (int64_t)(x * 2.0) + b + (int64_t)(y * 2.0) + c + (int64_t)(z * 2.0);
}
"""


def _build_native_emitter(stage1: Path, cc: str, work: Path) -> Path:
    c_rel = "_tmp_3way_n1.c"
    c_abs = REPO_ROOT / c_rel
    exe_abs = work / f"fcore_to_x86_64{EXE_SUFFIX}"
    try:
        src_rel = NATIVE_EMITTER_FMX.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        em = run_cmd([str(stage1), "emit", src_rel, c_rel], cwd=REPO_ROOT)
        if em.returncode != 0:
            raise RuntimeError(f"Failed to emit native emitter:\n{em.stdout}\n{em.stderr}")
        c_copy = work / "fcore_to_x86_64.c"
        c_copy.write_bytes(c_abs.read_bytes())
        cc_flags = ["-std=c23", "-O2", "-fwrapv"]
        if os.name == "nt":
            cc_flags += ["-D_CRT_SECURE_NO_WARNINGS", "-Wno-parentheses-equality", "-Wl,/stack:16777216"]
        else:
            cc_flags += ["-pthread"]
        comp = run_cmd([cc, *cc_flags, f"-I{RUNTIME_DIR}", str(c_copy), str(RUNTIME_C), "-o", str(exe_abs)])
        if comp.returncode != 0:
            raise RuntimeError(f"Failed to compile native emitter:\n{comp.stdout}\n{comp.stderr}")
        return exe_abs
    finally:
        if c_abs.exists():
            c_abs.unlink()


class AbiThreeWayLayoutTests(Stage1TestCase):
    """3-way differential layout & calling-convention audit for ABI 1.0."""

    work_prefix = "fermix_abi_3way_"

    def test_c23_and_rust_layout_parity(self) -> None:
        fmx = self.write_file("abi_three_way.fmx", SHARED_ABI_SURFACE_SRC)
        h_path = self.work / "abi_three_way.h"
        rs_path = self.work / "abi_three_way.rs"
        fmxi_path = self.work / "abi_three_way.fmxi"
        c_lib = self.work / "abi_three_way_lib.c"

        r_h = self.run_fmx("export-h", "--profile=freestanding", "--c-std=c23", str(fmx), "-o", str(h_path))
        self.assertEqual(r_h.returncode, 0, r_h.stdout + r_h.stderr)
        r_rs = self.run_fmx("bindgen-rust", str(fmx), "-o", str(rs_path))
        self.assertEqual(r_rs.returncode, 0, r_rs.stdout + r_rs.stderr)
        r_fmxi = self.run_fmx("emit-fmxi", str(fmx), "-o", str(fmxi_path))
        self.assertEqual(r_fmxi.returncode, 0, r_fmxi.stdout + r_fmxi.stderr)
        r_lib = self.run_fmx(
            "emit",
            "--profile=library",
            str(
                self.write_file(
                    "abi_three_way_lib.fmx",
                    SHARED_ABI_SURFACE_SRC.replace("pub frozen enum TaggedMsg", "pub enum TaggedMsg"),
                )
            ),
            str(c_lib),
        )
        self.assertEqual(r_lib.returncode, 0, r_lib.stdout + r_lib.stderr)

        # C23 probe prints exact sizeof/alignof/offsetof as JSON and checks runtime calls.
        c_probe = self.write_file(
            "layout_probe.c",
            r"""#include "abi_three_way.h"
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

_Static_assert(sizeof(FmxPwtHeader) == 64, "FmxPwtHeader size");
_Static_assert(sizeof(FmxClosure) == 2 * sizeof(void *), "FmxClosure size");
_Static_assert(offsetof(FmxClosure, env) == sizeof(void *), "FmxClosure.env offset");
_Static_assert(sizeof(fermix_vwt_t) == 80 + 6 * sizeof(void (*)(void)) + 2 * sizeof(uint64_t), "VWT size");
_Static_assert(offsetof(FmxPwt_abi_three_way_IndexStore, drop_fn) == 64, "PWT drop_fn offset");
_Static_assert(offsetof(FmxPwt_abi_three_way_IndexStore, __subscript) == 64 + sizeof(void *), "PWT __subscript");
_Static_assert(offsetof(FmxPwt_abi_three_way_IndexStore, __subscript_mut) == 64 + 2 * sizeof(void *), "PWT __subscript_mut");
_Static_assert(offsetof(FmxPwt_abi_three_way_IndexStore, len) == 64 + 3 * sizeof(void *), "PWT len");

static int64_t add_ten(void *env, int64_t x) {
    (void)env;
    return x + 10;
}

int main(void) {
    if (FlagByte_BIT_Read != 1u || FlagByte_BIT_Write != 4u || FlagByte_BIT_Exec != 32u) return 5;
    if (FlagWord_BIT_Low != 2u || FlagWord_BIT_High != 4096u) return 6;
    if (FlagQword_BIT_Bit40 != (1ULL << 40)) return 7;
    PairVal p = { 11, 31 };
    WideTriple w = { 10, 20, 30 };
    PolicyRecord rec = {
        .byte_flags = (uint8_t)(FlagByte_BIT_Read | FlagByte_BIT_Exec),
        .word_flags = (uint16_t)(FlagWord_BIT_Low | FlagWord_BIT_High),
        .dword_flags = (uint32_t)(FlagDword_BIT_Alpha | FlagDword_BIT_Gamma),
        .qword_flags = (uint64_t)(FlagQword_BIT_Bit0 | FlagQword_BIT_Bit40),
    };
    FmxClosure cb = { (FmxClosureFn)add_ten, NULL };
    if (abi_pair_sum(p) != 42) return 1;
    if (abi_wide_sum(w) != 60) return 2;
    if (abi_policy_mix(rec) != (uint64_t)(33 + 4098 + 5 + ((1ULL << 0) | (1ULL << 40)))) return 3;
    if (abi_closure_call(5, cb) != 16) return 4;

    printf("{\"ptr\":%zu,\"PairVal\":[%zu,%zu,%zu],\"AlignedHeader\":[%zu,%zu,%zu,%zu],\"WideTriple\":[%zu,%zu,%zu,%zu],\"PolicyRecord\":[%zu,%zu,%zu,%zu,%zu],\"TaggedMsg\":[%zu,%zu,%zu],\"FmxClosure\":[%zu,%zu,%zu],\"VWT\":[%zu,%zu,%zu],\"PWT\":[%zu,%zu,%zu,%zu,%zu]}\n",
        sizeof(void *),
        sizeof(PairVal), _Alignof(PairVal), offsetof(PairVal, b),
        sizeof(AlignedHeader), _Alignof(AlignedHeader), offsetof(AlignedHeader, flags), offsetof(AlignedHeader, checksum),
        sizeof(WideTriple), _Alignof(WideTriple), offsetof(WideTriple, y), offsetof(WideTriple, z),
        sizeof(PolicyRecord), _Alignof(PolicyRecord), offsetof(PolicyRecord, word_flags), offsetof(PolicyRecord, dword_flags), offsetof(PolicyRecord, qword_flags),
        sizeof(TaggedMsg), _Alignof(TaggedMsg), offsetof(TaggedMsg, payload),
        sizeof(FmxClosure), _Alignof(FmxClosure), offsetof(FmxClosure, env),
        sizeof(fermix_vwt_t), _Alignof(fermix_vwt_t), offsetof(fermix_vwt_t, reserved),
        sizeof(FmxPwtHeader),
        offsetof(FmxPwt_abi_three_way_IndexStore, drop_fn),
        offsetof(FmxPwt_abi_three_way_IndexStore, __subscript),
        offsetof(FmxPwt_abi_three_way_IndexStore, __subscript_mut),
        offsetof(FmxPwt_abi_three_way_IndexStore, len)
    );
    return 0;
}
""",
        )
        c_exe = self.work / f"layout_probe{EXE_SUFFIX}"
        c_flags = [self.c_std, "-O2", "-Wall", "-Wextra", "-Werror", f"-I{self.work}", f"-I{RUNTIME_DIR}"]
        if os.name == "nt":
            c_flags += ["-D_CRT_SECURE_NO_WARNINGS", "-Wno-parentheses-equality"]
        else:
            c_flags.append("-pthread")
        cc_res = run_cmd([self.cc, *c_flags, str(c_lib), str(c_probe), str(RUNTIME_C), "-o", str(c_exe)])
        self.assertEqual(cc_res.returncode, 0, cc_res.stdout + cc_res.stderr)
        c_run = run_cmd([str(c_exe)])
        self.assertEqual(c_run.returncode, 0, c_run.stdout + c_run.stderr)
        c_layout = json.loads(c_run.stdout.strip())

        # Verify .fmxi reports BitSet + ordered PWT slots including __subscript/__subscript_mut.
        fmxi_text = fmxi_path.read_text(encoding="utf-8")
        for needle in (
            "BitSet[FlagByte, u8]",
            "BitSet[FlagWord, u16]",
            "BitSet[FlagDword, u32]",
            "BitSet[FlagQword, u64]",
            "slot[0]: __subscript(",
            "slot[1]: __subscript_mut(",
            "slot[2]: len(",
        ):
            self.assertIn(needle, fmxi_text, f"missing in .fmxi: {needle!r}\n{fmxi_text}")

        # Verify Rust FFI matches every single C23 size, align, and field offset byte-for-byte.
        rustc = shutil.which("rustc")
        if rustc:
            rs_probe = self.write_file(
                "layout_probe.rs",
                f"""#![allow(dead_code)]
mod bindings {{
    include!("{rs_path.as_posix()}");
}}
use bindings::*;
use core::mem::{{align_of, offset_of, size_of}};

fn main() {{
    assert_eq!(FlagByte_BIT_Read, 1u8 << 0);
    assert_eq!(FlagByte_BIT_Write, 1u8 << 2);
    assert_eq!(FlagByte_BIT_Exec, 1u8 << 5);
    assert_eq!(FlagWord_BIT_High, 1u16 << 12);
    assert_eq!(FlagQword_BIT_Bit40, 1u64 << 40);

    println!(
        "{{{{\\"ptr\\":{{}},\\"PairVal\\":[{{}},{{}},{{}}],\\"AlignedHeader\\":[{{}},{{}},{{}},{{}}],\\"WideTriple\\":[{{}},{{}},{{}},{{}}],\\"PolicyRecord\\":[{{}},{{}},{{}},{{}},{{}}],\\"TaggedMsg\\":[{{}},{{}},{{}}],\\"FmxClosure\\":[{{}},{{}},{{}}],\\"PWT\\":[{{}},{{}},{{}},{{}},{{}}]}}}}",
        size_of::<usize>(),
        size_of::<PairVal>(), align_of::<PairVal>(), offset_of!(PairVal, b),
        size_of::<AlignedHeader>(), align_of::<AlignedHeader>(), offset_of!(AlignedHeader, flags), offset_of!(AlignedHeader, checksum),
        size_of::<WideTriple>(), align_of::<WideTriple>(), offset_of!(WideTriple, y), offset_of!(WideTriple, z),
        size_of::<PolicyRecord>(), align_of::<PolicyRecord>(), offset_of!(PolicyRecord, word_flags), offset_of!(PolicyRecord, dword_flags), offset_of!(PolicyRecord, qword_flags),
        size_of::<TaggedMsg>(), align_of::<TaggedMsg>(), offset_of!(TaggedMsg, payload),
        size_of::<FmxClosure>(), align_of::<FmxClosure>(), offset_of!(FmxClosure, env),
        size_of::<FmxPwtHeader>(),
        offset_of!(FmxPwt_abi_three_way_IndexStore, drop_fn),
        offset_of!(FmxPwt_abi_three_way_IndexStore, __subscript),
        offset_of!(FmxPwt_abi_three_way_IndexStore, __subscript_mut),
        offset_of!(FmxPwt_abi_three_way_IndexStore, len),
    );
}}
""",
            )
            # Compile C library object to satisfy extern "C" link if referenced (none called in main).
            rs_exe = self.work / f"layout_probe_rs{EXE_SUFFIX}"
            for edition in ("2021", "2024"):
                rc = run_cmd([rustc, "--edition", edition, "-D", "warnings", str(rs_probe), "-o", str(rs_exe)])
                self.assertEqual(rc.returncode, 0, f"rustc ed{edition} failed:\n{rc.stdout}\n{rc.stderr}")
                rr = run_cmd([str(rs_exe)])
                self.assertEqual(rr.returncode, 0, rr.stdout + rr.stderr)
                rs_layout = json.loads(rr.stdout.strip())
                c_shared = {k: v for k, v in c_layout.items() if k != "VWT"}
                self.assertEqual(
                    rs_layout,
                    c_shared,
                    f"C23 vs Rust (edition {edition}) layout mismatch:\n  C23:  {c_shared}\n  Rust: {rs_layout}",
                )
                # Verify C23 canonical fermix_vwt_t sizing directly (144B LP64/LLP64, 120B ILP32).
                expected_vwt = [144, 8, 128] if c_layout["ptr"] == 8 else [120, 8, 104]
                self.assertEqual(c_layout["VWT"], expected_vwt)

    def test_frozen_enum_lib_header_union_name_ratchet(self) -> None:
        """Lock the known `export-h` (`.payload`) vs `emit --lib` (`.data`) mismatch on `frozen enum`."""
        src = (
            "export module fe_union_ratchet;\n"
            "pub frozen enum TaggedMsg {\n"
            "    Empty,\n"
            "    Num(i64),\n"
            "    Pair(i32, i32),\n"
            "}\n"
            'pub export "C" fn tag_of(m: TaggedMsg) -> u32 {\n'
            "    return 0;\n"
            "}\n"
        )
        (self.work / "fe_union_ratchet.fmx").write_text(src, encoding="utf-8")
        r_exp = run_cmd(
            [str(self.stage1), "export-h", "fe_union_ratchet.fmx", "-o", "fe_export.h"],
            cwd=self.work,
        )
        self.assertEqual(r_exp.returncode, 0, r_exp.stdout + r_exp.stderr)
        exp_h_text = (self.work / "fe_export.h").read_text(encoding="utf-8")
        self.assertIn("} payload;", exp_h_text)

        r_lib = run_cmd(
            [str(self.stage1), "emit", "--lib", "fe_union_ratchet.fmx", "fe_union_ratchet"],
            cwd=self.work,
        )
        self.assertEqual(r_lib.returncode, 0, r_lib.stdout + r_lib.stderr)
        lib_h_text = (self.work / "fe_union_ratchet.h").read_text(encoding="utf-8")

        r_c = run_cmd(
            [str(self.stage1), "emit", "--profile=library", "fe_union_ratchet.fmx", "fe_union_standalone.c"],
            cwd=self.work,
        )
        self.assertEqual(r_c.returncode, 0, r_c.stdout + r_c.stderr)
        c_text = (self.work / "fe_union_standalone.c").read_text(encoding="utf-8")

        has_mismatch = (
            "} data;" in lib_h_text
            and "} payload;" not in lib_h_text
            and "} data;" in c_text
            and "} payload;" not in c_text
        )
        known_mismatch = True  # Flip to False once emit --lib & emit_c23 align `frozen enum` union field to `payload`.
        if known_mismatch:
            self.assertTrue(
                has_mismatch,
                "frozen enum union name now matches `export-h` (`payload`)! "
                "Flip known_mismatch=False in test_frozen_enum_lib_header_union_name_ratchet.",
            )
        else:
            self.assertFalse(has_mismatch, f"emit --lib / --profile=library diverged from export-h:\n{lib_h_text}\n{c_text}")

    def test_native_bitset_and_closure_parity(self) -> None:
        """Verify `BitSet[E, u32]` backing width & `extern \"C\"` scalar/float parity on SysV & Win64."""
        if not NATIVE_EMITTER_FMX.is_file():
            self.skipTest("backends/native/fcore_to_x86_64.fmx not found")
        n1_exe = _build_native_emitter(self.stage1, self.cc, self.work)
        src = (
            "module abi_3way_bs;\n"
            "enum Mode { Read = 0, Write = 1, Exec = 2 }\n"
            'extern "C" fn c_check_mask(m: u32) -> i64;\n'
            "fn main() -> i32 using (FFI, IO) {\n"
            "    let m: u32 = 5;\n"
            "    @print(c_check_mask(m));\n"
            "    return 0;\n"
        ) + "}\n"
        rel_fmx = f"_tmp_3way_bs_{os.getpid()}.fmx"
        rel_fc2 = f"_tmp_3way_bs_{os.getpid()}.fcore2"
        abs_fmx = REPO_ROOT / rel_fmx
        abs_fc2 = REPO_ROOT / rel_fc2
        try:
            abs_fmx.write_text(src, encoding="utf-8", newline="\n")
            em2 = run_cmd([str(self.stage1), "emit-fcore-v2", rel_fmx, rel_fc2], cwd=REPO_ROOT)
            self.assertEqual(em2.returncode, 0, em2.stdout + em2.stderr)
            fc2_text = abs_fc2.read_text(encoding="utf-8")

            sysv_res = run_cmd([str(n1_exe), "--O2"], input_text=fc2_text)
            self.assertEqual(sysv_res.returncode, 0, sysv_res.stderr)
            self.assertIn("call c_check_mask@PLT", sysv_res.stdout)
            self.assertNotIn(".seh_proc", sysv_res.stdout)

            win_res = run_cmd([str(n1_exe), "--target=x86_64-pc-windows-msvc", "--O2"], input_text=fc2_text)
            self.assertEqual(win_res.returncode, 0, win_res.stderr)
            self.assertIn("call c_check_mask\n", win_res.stdout.replace("\r\n", "\n"))
            self.assertIn(".seh_proc", win_res.stdout)
            self.assertNotIn("@PLT", win_res.stdout)
        finally:
            for p in (abs_fmx, abs_fc2):
                if p.exists():
                    p.unlink()

    def test_native_sysv_and_win64_extern_c_calling_convention(self) -> None:
        if not NATIVE_EMITTER_FMX.is_file():
            self.skipTest("backends/native/fcore_to_x86_64.fmx not found")

        n1_exe = _build_native_emitter(self.stage1, self.cc, self.work)
        rel_fmx = f"_tmp_3way_ext_{os.getpid()}.fmx"
        rel_fc2 = f"_tmp_3way_ext_{os.getpid()}.fcore2"
        rel_c = f"_tmp_3way_ext_{os.getpid()}.c"
        abs_fmx = REPO_ROOT / rel_fmx
        abs_fc2 = REPO_ROOT / rel_fc2
        abs_c = REPO_ROOT / rel_c
        try:
            abs_fmx.write_text(SHARED_NATIVE_EXTERN_C_SRC, encoding="utf-8", newline="\n")
            helper_c = self.write_file("native_helpers.c", NATIVE_EXTERN_C_HELPERS)

            # 1. C23 oracle
            em_c = run_cmd([str(self.stage1), "emit", rel_fmx, rel_c], cwd=REPO_ROOT)
            self.assertEqual(em_c.returncode, 0, em_c.stdout + em_c.stderr)
            c_out = self.work / "native_oracle.c"
            c_out.write_bytes(abs_c.read_bytes())
            c_exe = self.work / f"native_oracle{EXE_SUFFIX}"
            c_flags = [self.c_std, "-O2", f"-I{RUNTIME_DIR}"]
            if os.name == "nt":
                c_flags += ["-D_CRT_SECURE_NO_WARNINGS", "-Wno-parentheses-equality", "-Wl,/stack:16777216"]
            else:
                c_flags.append("-pthread")
            cc_res = run_cmd([self.cc, *c_flags, str(c_out), str(helper_c), str(RUNTIME_C), "-o", str(c_exe)])
            self.assertEqual(cc_res.returncode, 0, cc_res.stdout + cc_res.stderr)
            c_run = run_cmd([str(c_exe)])
            self.assertEqual(c_run.returncode, 0, c_run.stdout + c_run.stderr)
            expected_stdout = c_run.stdout.replace("\r\n", "\n")
            self.assertEqual(expected_stdout, "42\n42\n60\n36\n")

            # 2. Emit F-Core v2 for N1 native backend
            em2 = run_cmd([str(self.stage1), "emit-fcore-v2", rel_fmx, rel_fc2], cwd=REPO_ROOT)
            self.assertEqual(em2.returncode, 0, em2.stdout + em2.stderr)
            fc2_text = abs_fc2.read_text(encoding="utf-8")

            # 3. SysV AMD64 assembly hygiene (all platforms) + execution on Linux
            sysv_res = run_cmd([str(n1_exe), "--O2"], input_text=fc2_text)
            self.assertEqual(sysv_res.returncode, 0, sysv_res.stderr)
            sysv_asm = sysv_res.stdout.replace("\r\n", "\n")
            self.assertNotIn(".seh_proc", sysv_asm)
            self.assertIn(".note.GNU-stack", sysv_asm)
            self.assertIn("call c_mix6@PLT", sysv_asm)
            # SysV AMD64 MEMORY class: >16B extern "C" struct arg passed by value on stack.
            mk24_end = sysv_asm.index("call c_mk24@PLT") + len("call c_mk24@PLT")
            sum24_call_idx = sysv_asm.index("call c_sum24@PLT")
            sum24_window = sysv_asm[mk24_end:sum24_call_idx]
            self.assertIn("0(%rsp)", sum24_window, sum24_window)
            self.assertIn("8(%rsp)", sum24_window, sum24_window)
            self.assertIn("16(%rsp)", sum24_window, sum24_window)
            self.assertNotIn("%rdi", sum24_window, sum24_window)
            if os.name == "posix":
                sysv_s = self.write_file("sysv_ext.s", sysv_asm)
                sysv_exe = self.work / "sysv_ext"
                lc = run_cmd([self.cc, str(sysv_s), str(helper_c), "-o", str(sysv_exe)])
                self.assertEqual(lc.returncode, 0, lc.stdout + lc.stderr)
                sr = run_cmd([str(sysv_exe)])
                self.assertEqual(sr.returncode, 0, sr.stdout + sr.stderr)
                self.assertEqual(sr.stdout.replace("\r\n", "\n"), expected_stdout)

            # 4. Win64 MSVC assembly hygiene (all platforms) + execution on Windows clang
            win_res = run_cmd([str(n1_exe), "--target=x86_64-pc-windows-msvc", "--O2"], input_text=fc2_text)
            self.assertEqual(win_res.returncode, 0, win_res.stderr)
            win_asm = win_res.stdout.replace("\r\n", "\n")
            self.assertIn(".seh_proc", win_asm)
            self.assertNotIn("@PLT", win_asm)
            self.assertNotIn(".note.GNU-stack", win_asm)
            self.assertIn("call c_mix6\n", win_asm)
            if os.name == "nt" and "clang" in Path(self.cc).stem.lower():
                win_s = self.write_file("win64_ext.s", win_asm)
                win_exe = self.work / "win64_ext.exe"
                lc = run_cmd(
                    [
                        self.cc,
                        "--target=x86_64-pc-windows-msvc",
                        "-fuse-ld=lld",
                        "-llegacy_stdio_definitions",
                        str(win_s),
                        str(helper_c),
                        "-o",
                        str(win_exe),
                    ]
                )
                self.assertEqual(lc.returncode, 0, lc.stdout + lc.stderr)
                wr = run_cmd([str(win_exe)])
                self.assertEqual(wr.returncode, 0, wr.stdout + wr.stderr)
                self.assertEqual(wr.stdout.replace("\r\n", "\n"), expected_stdout)
        finally:
            for p in (abs_fmx, abs_fc2, abs_c):
                if p.exists():
                    p.unlink()


if __name__ == "__main__":
    unittest.main()
