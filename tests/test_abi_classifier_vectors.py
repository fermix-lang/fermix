#!/usr/bin/env python3
"""ABI 1.0 SSOT JSON vector consumer & differential test suite (#631 Phase 1).

Verifies:
  1. Schema & structural invariants across all 20 vectors in
     `tests/fixtures/abi_vectors_v1.json` emitted by
     `FermixFormal.AbiClassifier` (`fmx-abi-vectors-v1`).
  2. Optional byte-for-byte regeneration check when `FERMIX_FORMAL_TV_BIN`
     is set (skips cleanly when unset so CI in `fermix` stays self-contained).
  3. Live compiled differential verification on Linux x86-64 between C23/GCC
     and `fermix1` (C23 backend + native x86-64 SysV backend where supported)
     for concrete interop probes matching the SSOT vectors:
       - `sysv_extern_c_sum24`
       - `sysv_internal_c_sum24`
       - `sysv_extern_c_mk24`
       - `sysv_extern_pairVal_id`
       - `sysv_extern_variadic_printf_f64`
       - `sysv_extern_7_ints_stack_spill`
       - `sysv_extern_bitset_u32`
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )

FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "abi_vectors_v1.json"
NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"
EXPECTED_SCHEMA = "fmx-abi-vectors-v1"
EXPECTED_SOURCE_MODULE = "FermixFormal.AbiClassifier"
EXPECTED_VECTOR_COUNT = 20

SYSV_INTEROP_SRC = """\
module abi_vector_probes;

struct C24 { a: i64, b: i64, c: i64 }
struct PairVal { a: i64, b: i64 }

extern "C" fn c_mk24(a: i64, b: i64, c: i64) -> C24;
extern "C" fn c_sum24(s: C24) -> i64;
extern "C" fn pairval_id(p: PairVal) -> PairVal;
extern "C" fn va_f64_probe(tag: i64, ...) -> i64;
extern "C" fn sum7(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64) -> i64;
extern "C" fn bitset_mix(mask: u32) -> i64;

fn internal_sum24(s: C24) -> i64 {
    return s.a + s.b + s.c;
}

fn main() -> i32 using (FFI, IO) {
    let v24: C24 = c_mk24(10, 20, 30);
    @print(c_sum24(v24));
    @print(internal_sum24(v24));
    let p: PairVal = pairval_id(PairVal.{ a: 17, b: 25 });
    @print(p.a + p.b);
    @print(va_f64_probe(10, 3.25));
    @print(sum7(1, 2, 3, 4, 5, 6, 7));
    @print(bitset_mix((1u32 << 0) | (1u32 << 2) | (1u32 << 5)));
    return 0;
}
"""

SYSV_NATIVE_SUBSET_SRC = """\
module abi_vector_native_probes;

struct C24 { a: i64, b: i64, c: i64 }
struct PairVal { a: i64, b: i64 }

extern "C" fn c_mk24(a: i64, b: i64, c: i64) -> C24;
extern "C" fn c_sum24(s: C24) -> i64;
extern "C" fn pairval_id(p: PairVal) -> PairVal;
extern "C" fn sum7(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64) -> i64;
extern "C" fn bitset_mix(mask: u32) -> i64;

fn internal_sum24(s: C24) -> i64 {
    return s.a + s.b + s.c;
}

fn main() -> i32 using (FFI, IO) {
    let v24: C24 = c_mk24(10, 20, 30);
    @print(c_sum24(v24));
    @print(internal_sum24(v24));
    let p: PairVal = pairval_id(PairVal.{ a: 17, b: 25 });
    @print(p.a + p.b);
    @print(sum7(1, 2, 3, 4, 5, 6, 7));
    let mask: u32 = 37;
    @print(bitset_mix(mask));
    return 0;
}
"""

C_HELPERS_SRC = r"""\
#include <stdarg.h>
#include <stdint.h>

typedef struct { int64_t a, b, c; } C24;
typedef struct { int64_t a, b; } PairVal;

C24 c_mk24(int64_t a, int64_t b, int64_t c) {
    C24 s = { a, b, c };
    return s;
}

int64_t c_sum24(C24 s) {
    return s.a + s.b + s.c;
}

PairVal pairval_id(PairVal p) {
    return p;
}

int64_t va_f64_probe(int64_t tag, ...) {
    va_list ap;
    va_start(ap, tag);
    double x = va_arg(ap, double);
    va_end(ap);
    return tag + (int64_t)(x * 4.0);
}

int64_t sum7(int64_t a, int64_t b, int64_t c, int64_t d, int64_t e, int64_t f, int64_t g) {
    return a + b + c + d + e + f + g;
}

int64_t bitset_mix(uint32_t mask) {
    return (int64_t)mask * 2;
}
"""


def _collect_arg_regs(arg: dict) -> list[str]:
    mode = arg["mode"]
    if mode in ("reg", "by_ptr_reg"):
        return [arg["reg"]]
    if mode == "two_regs":
        return [arg["reg0"], arg["reg1"]]
    if mode == "reg_and_mirror_gpr":
        return [arg["xmm"], arg["gpr"]]
    if mode == "by_val_stack":
        return []
    raise AssertionError(f"Unsupported arg mode: {mode!r}")


def _is_xmm_reg(reg: str) -> bool:
    return reg.startswith("xmm")


def _build_native_emitter(stage1: Path, cc: str, c_std: str, work: Path) -> Path:
    c_rel = f"_tmp_abivec_n1_{os.getpid()}.c"
    c_abs = REPO_ROOT / c_rel
    exe_abs = work / f"fcore_to_x86_64{EXE_SUFFIX}"
    try:
        src_rel = NATIVE_EMITTER_FMX.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        em = run_cmd([str(stage1), "emit", src_rel, c_rel], cwd=REPO_ROOT)
        if em.returncode != 0:
            raise RuntimeError(f"Failed to emit native emitter:\n{em.stdout}\n{em.stderr}")
        c_copy = work / "fcore_to_x86_64.c"
        c_copy.write_bytes(c_abs.read_bytes())
        cc_flags = [c_std, "-O2", "-fwrapv", "-pipe"]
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


class AbiVectorSchemaTests(unittest.TestCase):
    """Schema & structural invariants for `tests/fixtures/abi_vectors_v1.json`."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_bytes = FIXTURE_PATH.read_bytes()
        cls.data = json.loads(cls.raw_bytes.decode("utf-8"))
        cls.vectors = cls.data["vectors"]
        cls.by_name = {v["name"]: v for v in cls.vectors}

    def test_schema_header_and_count(self) -> None:
        self.assertEqual(self.data.get("schema"), EXPECTED_SCHEMA)
        self.assertEqual(self.data.get("source_module"), EXPECTED_SOURCE_MODULE)
        self.assertEqual(len(self.vectors), EXPECTED_VECTOR_COUNT)
        self.assertEqual(len(self.by_name), EXPECTED_VECTOR_COUNT, "Duplicate vector names detected")

    def test_register_collision_freedom(self) -> None:
        for vec in self.vectors:
            with self.subTest(vector=vec["name"]):
                used_regs: list[str] = []
                ret = vec["ret"]
                if ret["mode"] == "sret":
                    used_regs.append(ret["reg"])
                for arg in vec["args"]:
                    used_regs.extend(_collect_arg_regs(arg))
                self.assertEqual(
                    len(used_regs),
                    len(set(used_regs)),
                    f"Duplicate register assignment in {vec['name']}: {used_regs}",
                )

    def test_stack_and_frame_alignment(self) -> None:
        for vec in self.vectors:
            with self.subTest(vector=vec["name"]):
                out_stack = vec["out_stack_bytes"]
                frame = vec["call_site_frame_bytes"]
                self.assertEqual(out_stack % 8, 0, f"out_stack_bytes not 8B-aligned: {out_stack}")
                self.assertEqual(frame % 16, 0, f"call_site_frame_bytes not 16B-aligned: {frame}")
                self.assertGreaterEqual(frame, out_stack)
                for arg in vec["args"]:
                    if arg["mode"] == "by_val_stack":
                        self.assertEqual(arg["offset"] % 8, 0, f"stack arg offset not 8B-aligned: {arg}")
                        self.assertGreater(arg["size"], 0)

    def test_win64_invariants(self) -> None:
        win64_vecs = [v for v in self.vectors if v["target"] == "win64_msvc"]
        self.assertGreater(len(win64_vecs), 0)
        for vec in win64_vecs:
            with self.subTest(vector=vec["name"]):
                self.assertEqual(vec["shadow_space_bytes"], 32)
                self.assertGreaterEqual(vec["out_stack_bytes"], 32)
                self.assertTrue(vec["win64_needs_unwind_info"])
                self.assertIsNone(vec["sysv_al_sse_count"])
                for arg in vec["args"]:
                    if arg["mode"] == "by_val_stack":
                        self.assertGreaterEqual(arg["offset"], 32)
                    if vec["is_variadic"]:
                        if arg["mode"] == "reg_and_mirror_gpr":
                            self.assertTrue(_is_xmm_reg(arg["xmm"]))
                            self.assertFalse(_is_xmm_reg(arg["gpr"]))

        va_win = self.by_name["win64_extern_variadic_printf_f64"]
        mirror_args = [a for a in va_win["args"] if a["mode"] == "reg_and_mirror_gpr"]
        self.assertEqual(len(mirror_args), 1)
        self.assertEqual(mirror_args[0]["xmm"], "xmm1")
        self.assertEqual(mirror_args[0]["gpr"], "rdx")

    def test_sysv_invariants(self) -> None:
        sysv_vecs = [v for v in self.vectors if v["target"] == "sysv_amd64"]
        self.assertGreater(len(sysv_vecs), 0)
        for vec in sysv_vecs:
            with self.subTest(vector=vec["name"]):
                self.assertEqual(vec["shadow_space_bytes"], 0)
                self.assertFalse(vec["win64_needs_unwind_info"])
                if vec["is_variadic"]:
                    self.assertIsNotNone(vec["sysv_al_sse_count"])
                    xmm_count = sum(
                        1
                        for arg in vec["args"]
                        for r in _collect_arg_regs(arg)
                        if _is_xmm_reg(r)
                    )
                    self.assertLessEqual(vec["sysv_al_sse_count"], 8)
                    self.assertEqual(vec["sysv_al_sse_count"], xmm_count)
                else:
                    self.assertIsNone(vec["sysv_al_sse_count"])

        ext_sum24 = self.by_name["sysv_extern_c_sum24"]
        self.assertEqual(ext_sum24["linkage"], "extern_c")
        self.assertEqual(ext_sum24["args"], [{"mode": "by_val_stack", "offset": 0, "size": 24}])

        int_sum24 = self.by_name["sysv_internal_c_sum24"]
        self.assertEqual(int_sum24["linkage"], "internal_static")
        self.assertEqual(int_sum24["args"], [{"mode": "by_ptr_reg", "reg": "rdi"}])

        mk24 = self.by_name["sysv_extern_c_mk24"]
        self.assertEqual(mk24["ret"], {"mode": "sret", "reg": "rdi"})
        self.assertEqual(
            mk24["args"],
            [
                {"mode": "reg", "reg": "rsi"},
                {"mode": "reg", "reg": "rdx"},
                {"mode": "reg", "reg": "rcx"},
            ],
        )

    def test_optional_live_fmx_tv_regeneration(self) -> None:
        tv_bin = os.environ.get("FERMIX_FORMAL_TV_BIN")
        if not tv_bin:
            self.skipTest("FERMIX_FORMAL_TV_BIN not set; skipping live regeneration check")
        proc = subprocess.run(
            [tv_bin, "--emit-abi-vectors"],
            capture_output=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"fmx-tv --emit-abi-vectors failed:\n{proc.stderr.decode('utf-8', errors='replace')}",
        )
        self.assertEqual(
            proc.stdout,
            self.raw_bytes,
            "Live fmx-tv --emit-abi-vectors output differs from tests/fixtures/abi_vectors_v1.json",
        )


class AbiVectorDifferentialTests(Stage1TestCase):
    """Live compiled differential probes matching the SSOT SysV AMD64 vectors."""

    work_prefix = "fermix_abi_vec_"
    detect_c_std = True

    def test_c23_backend_matches_gcc_abi(self) -> None:
        fmx = self.write_file("abi_vector_probes.fmx", SYSV_INTEROP_SRC)
        c_gen = self.work / "abi_vector_probes.c"
        helper_c = self.write_file("abi_vector_helpers.c", C_HELPERS_SRC)
        exe = self.work / f"abi_vector_probes{EXE_SUFFIX}"

        em = self.run_fmx("emit", str(fmx), str(c_gen))
        self.assertEqual(em.returncode, 0, em.stdout + em.stderr)

        c_flags = [self.c_std, "-O2", "-pipe", f"-I{RUNTIME_DIR}"]
        if os.name == "nt":
            c_flags += ["-D_CRT_SECURE_NO_WARNINGS", "-Wno-parentheses-equality", "-Wl,/stack:16777216"]
        else:
            c_flags.append("-pthread")
        cc_res = run_cmd([self.cc, *c_flags, str(c_gen), str(helper_c), str(RUNTIME_C), "-o", str(exe)])
        self.assertEqual(cc_res.returncode, 0, cc_res.stdout + cc_res.stderr)

        run_res = run_cmd([str(exe)])
        self.assertEqual(run_res.returncode, 0, run_res.stdout + run_res.stderr)
        self.assertEqual(run_res.stdout.replace("\r\n", "\n"), "60\n60\n42\n23\n28\n74\n")

    def test_native_sysv_backend_matches_c23_oracle(self) -> None:
        if os.name != "posix" or platform.machine().lower() not in ("x86_64", "amd64"):
            self.skipTest("Native SysV x86-64 execution check requires Linux/POSIX x86-64")
        if not NATIVE_EMITTER_FMX.is_file():
            self.skipTest("backends/native/fcore_to_x86_64.fmx not found")

        n1_exe = _build_native_emitter(self.stage1, self.cc, self.c_std, self.work)
        rel_fmx = f"_tmp_abivec_{os.getpid()}.fmx"
        rel_fc2 = f"_tmp_abivec_{os.getpid()}.fcore2"
        rel_c = f"_tmp_abivec_{os.getpid()}.c"
        abs_fmx = REPO_ROOT / rel_fmx
        abs_fc2 = REPO_ROOT / rel_fc2
        abs_c = REPO_ROOT / rel_c
        try:
            abs_fmx.write_text(SYSV_NATIVE_SUBSET_SRC, encoding="utf-8", newline="\n")
            helper_c = self.write_file("abi_vector_native_helpers.c", C_HELPERS_SRC)

            # 1. C23 oracle
            em_c = run_cmd([str(self.stage1), "emit", rel_fmx, rel_c], cwd=REPO_ROOT)
            self.assertEqual(em_c.returncode, 0, em_c.stdout + em_c.stderr)
            c_out = self.work / "oracle.c"
            c_out.write_bytes(abs_c.read_bytes())
            c_exe = self.work / "oracle"
            cc_res = run_cmd(
                [self.cc, self.c_std, "-O2", "-pipe", "-pthread", f"-I{RUNTIME_DIR}", str(c_out), str(helper_c), str(RUNTIME_C), "-o", str(c_exe)]
            )
            self.assertEqual(cc_res.returncode, 0, cc_res.stdout + cc_res.stderr)
            c_run = run_cmd([str(c_exe)])
            self.assertEqual(c_run.returncode, 0, c_run.stdout + c_run.stderr)
            expected_stdout = c_run.stdout.replace("\r\n", "\n")
            self.assertEqual(expected_stdout, "60\n60\n42\n28\n74\n")

            # 2. Emit F-Core v2 -> SysV x86-64 assembly
            em2 = run_cmd([str(self.stage1), "emit-fcore-v2", rel_fmx, rel_fc2], cwd=REPO_ROOT)
            self.assertEqual(em2.returncode, 0, em2.stdout + em2.stderr)
            fc2_text = abs_fc2.read_text(encoding="utf-8")

            sysv_res = run_cmd([str(n1_exe), "--O2"], input_text=fc2_text)
            self.assertEqual(sysv_res.returncode, 0, sysv_res.stderr)
            sysv_asm = sysv_res.stdout.replace("\r\n", "\n")

            # Verify c_sum24 passes >16B extern "C" struct by value on stack (offset 0).
            mk24_end = sysv_asm.index("call c_mk24@PLT") + len("call c_mk24@PLT")
            sum24_call_idx = sysv_asm.index("call c_sum24@PLT")
            sum24_window = sysv_asm[mk24_end:sum24_call_idx]
            self.assertIn("0(%rsp)", sum24_window, sum24_window)
            self.assertIn("8(%rsp)", sum24_window, sum24_window)
            self.assertIn("16(%rsp)", sum24_window, sum24_window)
            self.assertNotIn("%rdi", sum24_window, sum24_window)

            # Verify link & runtime agreement with C23 oracle.
            sysv_s = self.write_file("sysv_probes.s", sysv_asm)
            sysv_exe = self.work / "sysv_probes"
            lc = run_cmd([self.cc, "-pipe", str(sysv_s), str(helper_c), "-o", str(sysv_exe)])
            self.assertEqual(lc.returncode, 0, lc.stdout + lc.stderr)
            sr = run_cmd([str(sysv_exe)])
            self.assertEqual(sr.returncode, 0, sr.stdout + sr.stderr)
            self.assertEqual(sr.stdout.replace("\r\n", "\n"), expected_stdout)
        finally:
            for p in (abs_fmx, abs_fc2, abs_c):
                if p.exists():
                    p.unlink()


if __name__ == "__main__":
    unittest.main()
