#!/usr/bin/env python3
"""PE/COFF64 direct `.obj` emitter contract and differential test suite (Issue #121 N4).

Covers:
  1. Pure-Python static contracts (run on all OSes including Linux CI):
     - `coff64_direct.fmx` PE/COFF64 constants (Machine 0x8664, 5 sections,
       IMAGE_REL_AMD64_ADDR32NB=3, IMAGE_REL_AMD64_REL32=4, section flags,
       Win64 SEH UNWIND_INFO v1 opcodes).
     - Reuse of `native_core.fmx` with `TARGET_ASM` + `ABI_WIN64`, binary write
       via `fermix_io_write_file`, and encoding hygiene (`emit_u8` on
       `N_SEXT8`/`N_SEXT16`/`N_ZEXT8`/`N_ZEXT16`, REX on `N_SETCC`, `ud2` on
       `N_TRAP`, flag-preserving `N_MOV_RI`).
  2. Live Windows execution tests (run on Windows hosts with Win64 clang,
     lld-link, and llvm-objdump; cleanly skipped on non-Windows hosts):
     - Builds `coff64_direct.exe` and `fcore_to_x86_64.exe` from `stage1`.
     - Negative CLI flag & error checks (fail closed).
     - Direct `.obj` binary header validation (zero external assembler!) plus
       `llvm-objdump -h -r -u -d` verification of sections, relocations,
       disassembly hygiene (no `(bad)` opcodes), and SEH `UNWIND_INFO`.
     - Differential parity: `C23 == N1 Win64 == direct COFF64 .obj` (`--O0` &
       `--O2`) on all runnable fixtures (dynamically skipping
       `test_opt_bitwise_alg` only if the active seed emits the pre-#590
       `CORE_VALUE expr(else if` form).
     - `1B/2B/4B/8B/12B/16B/24B` struct ABI boundaries.
     - External C non-variadic & variadic (`va_probe == 22`) interop.
     - Long symbol names (> 8 bytes) exercising the COFF string table.
     - `>4096B` stack frame exercising `call __chkstk` and `UOP_AllocLarge`.
     - Callee-saved `rdi`/`rsi` preservation across direct COFF64 call.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"
COFF_DIRECT_FMX = NATIVE_DIR / "coff64_direct.fmx"
X86_EMITTER_FMX = NATIVE_DIR / "fcore_to_x86_64.fmx"
FIXTURES_DIR = NATIVE_DIR / "tests" / "fixtures"
STD_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_DIR = ROOT / "runtime"

TARGET_FLAGS = ["--target=x86_64-pc-windows-msvc"]
LINK_FLAGS = [*TARGET_FLAGS, "-fuse-ld=lld", "-llegacy_stdio_definitions"]

EXPECTED_STDOUT: dict[str, str] = {
    "strings_io": "42\nsum = 5\nhello\ntrue\nfalse\n",
    "floats_abi": "7.5\n3.75\n1\n0.5\n-2.25\n1\n10\n7.5\n",
    "struct_abi": "3\n7.5\n30\n1.25\n",
    "arrays_algo": "27\n6\n55\n",
    "varargs_abi": "79\n",
    "test_opt_bitwise_alg": "17\n282\n484\n356\n-8\n432099\n",
    "test_struct_array_ctrl": "181\n28\n3\n63\n",
}

SMOKE_EXPECTED_RC: dict[str, int] = {
    "test_fib_multi": 46,
    "test_loop_sum": 45,
    "test_opt_cse_shl": 45,
    "test_spill_stress": 63,
}

INTEROP_C = r"""#include <stdarg.h>
#include <stdint.h>
typedef struct { int32_t a, b; } C8;
typedef struct { int32_t a, b, c; } C12;
typedef struct { int64_t a, b; } C16;
typedef struct { int64_t a, b, c; } C24;

int64_t va_probe(int64_t n, ...) {
    va_list ap;
    va_start(ap, n);
    int64_t a = va_arg(ap, int64_t);
    double b = va_arg(ap, double);
    int64_t c = va_arg(ap, int64_t);
    double d = va_arg(ap, double);
    va_end(ap);
    return n + a + (int64_t)(b * 4.0) + c + (int64_t)(d * 4.0);
}
C8 c_mk8(int64_t a, int64_t b) { C8 s = {(int32_t)a, (int32_t)b}; return s; }
int64_t c_sum8(C8 s) { return (int64_t)s.a + (int64_t)s.b; }
C12 c_mk12(int64_t a, int64_t b, int64_t c) { C12 s = {(int32_t)a, (int32_t)b, (int32_t)c}; return s; }
int64_t c_sum12(C12 s) { return (int64_t)s.a + (int64_t)s.b + (int64_t)s.c; }
C16 c_mk16(int64_t a, int64_t b) { C16 s = {a, b}; return s; }
int64_t c_sum16(C16 s) { return s.a + s.b; }
C24 c_mk24(int64_t a, int64_t b, int64_t c) { C24 s = {a, b, c}; return s; }
int64_t c_sum24(C24 s) { return s.a + s.b + s.c; }
int64_t c_sum6_mix(int64_t a, double x, int64_t b, double y, int64_t c, double z) {
    return a + (int64_t)(x * 2.0) + b + (int64_t)(y * 2.0) + c + (int64_t)(z * 2.0);
}
int64_t external_long_symbol_name_helper(int64_t x, int64_t y) {
    return x * 10 + y;
}
"""


def _load_build_module() -> Any:
    spec = importlib.util.spec_from_file_location("fermix_native_build_coff64", NATIVE_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = _load_build_module()


def _find_tool(name: str) -> str | None:
    if os.name != "nt":
        return None
    env_cc = os.environ.get("CC")
    if name == "clang" and env_cc and Path(env_cc).is_file() and "clang" in Path(env_cc).stem.lower():
        return env_cc
    found = shutil.which(name)
    if found is not None:
        return found
    default_path = Path(rf"C:\Program Files\LLVM\bin\{name}.exe")
    if default_path.is_file():
        return str(default_path)
    return None


def _can_run_coff64_tests() -> bool:
    return (
        os.name == "nt"
        and _find_tool("clang") is not None
        and _find_tool("lld-link") is not None
        and _find_tool("llvm-objdump") is not None
    )


def _run_bytes(
    cmd: list[str],
    *,
    cwd: Path = ROOT,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(cmd, cwd=cwd, input=input_bytes, capture_output=True, check=False)


class TestCoff64StaticContracts(unittest.TestCase):
    """Cross-platform static contracts for coff64_direct.fmx."""

    def test_coff64_constants_and_container_contract(self) -> None:
        src = COFF_DIRECT_FMX.read_text(encoding="utf-8")
        for token in (
            "const IMAGE_FILE_MACHINE_AMD64: i64 = 34404;",
            "const COFF_HDR_BYTES: i64 = 20;",
            "const COFF_SHDR_BYTES: i64 = 40;",
            "const COFF_NUM_SECTIONS: i64 = 5;",
            "const COFF_RELOC_BYTES: i64 = 10;",
            "const COFF_SYM_BYTES: i64 = 18;",
            "const IMAGE_REL_AMD64_ADDR32NB: i64 = 3;",
            "const IMAGE_REL_AMD64_REL32: i64 = 4;",
            "const IMAGE_SYM_CLASS_EXTERNAL: i64 = 2;",
            "const IMAGE_SYM_CLASS_STATIC: i64 = 3;",
            "const SCN_TEXT_FLAGS: i64 = 1615855648;",
            "const SCN_RDATA_FLAGS: i64 = 1078984768;",
            "const SCN_DATA_FLAGS: i64 = 3226468416;",
            "const SCN_XPDATA_FLAGS: i64 = 1076887616;",
            'cb_emit_section_hdr(inout obj, ".text",',
            'cb_emit_section_hdr(inout obj, ".rdata",',
            'cb_emit_section_hdr(inout obj, ".data",',
            'cb_emit_section_hdr(inout obj, ".xdata",',
            'cb_emit_section_hdr(inout obj, ".pdata",',
        ):
            self.assertIn(token, src, f"missing COFF64 contract token: {token}")

    def test_native_core_reuse_and_encoding_guards(self) -> None:
        src = COFF_DIRECT_FMX.read_text(encoding="utf-8")
        for token in (
            'import "native_core.fmx";',
            "c.target = TARGET_ASM;",
            "c.abi = ABI_WIN64;",
            "fermix_io_write_file(",
            'intern_cstr(inout c, "__chkstk")',
            "UWOP_PUSH_NONVOL",
            "UWOP_ALLOC_LARGE",
            "UWOP_ALLOC_SMALL",
            "UWOP_SET_FPREG",
            "UWOP_SAVE_NONVOL",
            "UWOP_SAVE_XMM128",
            "if av >= 4 {\n                emit_u8(inout c, rex_byte(0, 0, 0, av));",
            "emit_u8(inout c, 15);\n            emit_u8(inout c, 11); // ud2",
        ):
            self.assertIn(token, src, f"missing encoder/ABI contract token: {token}")
        # Ensure fermix_native.fmx's missing emit_u8 bug is not duplicated here.
        self.assertNotIn("emit_modrm_rr(", src)
        self.assertNotIn("@PLT", src)


@unittest.skipUnless(
    _can_run_coff64_tests(),
    "requires Windows host with Win64 clang, lld-link, and llvm-objdump",
)
class TestCoff64DirectExecution(unittest.TestCase):
    """End-to-end direct PE/COFF64 `.obj` emission, inspection, linking, and parity."""

    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    clang: str
    objdump: str
    stage1: Path
    n1_exe: Path
    coff_exe: Path

    @classmethod
    def setUpClass(cls) -> None:
        clang = _find_tool("clang")
        objdump = _find_tool("llvm-objdump")
        assert clang is not None and objdump is not None
        cls.clang = clang
        cls.objdump = objdump
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_coff64_direct_")
        cls.work = Path(cls._tmp.name)
        cls.stage1 = build.resolve_stage1(cc=cls.clang, work=cls.work)
        cls.n1_exe = build.emit_and_build(
            cls.stage1,
            X86_EMITTER_FMX,
            cls.work / "fcore_to_x86_64.exe",
            cc=cls.clang,
            work=cls.work,
        )
        cls.coff_exe = build.emit_and_build(
            cls.stage1,
            COFF_DIRECT_FMX,
            cls.work / "coff64_direct.exe",
            cc=cls.clang,
            work=cls.work,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _host_cc_flags(self) -> list[str]:
        return [
            *TARGET_FLAGS,
            "-std=c23",
            "-O2",
            "-D_CRT_SECURE_NO_WARNINGS",
            "-Wno-parentheses-equality",
            "-fuse-ld=lld",
            f"-Wl,/stack:{build.WIN_STACK_BYTES}",
        ]

    def _stage_rel_name(self, tag: str, ext: str) -> str:
        return f"_tmp_c64_{os.getpid()}_{uuid.uuid4().hex[:8]}_{tag}{ext}"

    def _emit_fcore_v2(self, name: str, *, fmx_path: Path | None = None, fmx_text: str | None = None) -> bytes:
        rel_fmx = self._stage_rel_name(name, ".fmx")
        rel_fc2 = self._stage_rel_name(name, ".fcore2")
        abs_fmx = ROOT / rel_fmx
        abs_fc2 = ROOT / rel_fc2
        try:
            if fmx_path is not None:
                src_rel = fmx_path.resolve().relative_to(ROOT.resolve()).as_posix()
            else:
                assert fmx_text is not None
                abs_fmx.write_text(fmx_text, encoding="utf-8", newline="\n")
                src_rel = rel_fmx
            proc = _run_bytes([str(self.stage1), "emit-fcore-v2", src_rel, rel_fc2])
            self.assertEqual(
                proc.returncode,
                0,
                f"{name}: emit-fcore-v2 failed:\n{proc.stderr.decode(errors='replace')}",
            )
            return abs_fc2.read_bytes()
        finally:
            for p in (abs_fmx, abs_fc2):
                if p.exists():
                    p.unlink()

    def _verify_coff64_obj(self, name: str, opt: str, obj_path: Path) -> tuple[str, str, str]:
        raw = obj_path.read_bytes()
        self.assertGreaterEqual(len(raw), 20 + 5 * 40, f"{name} {opt}: truncated COFF header")
        machine, n_secs, timestamp, sym_ptr, n_syms, opt_hdr_sz, chars = struct.unpack_from("<HHIIIHH", raw, 0)
        self.assertEqual(machine, 0x8664, f"{name} {opt}: wrong Machine field")
        self.assertEqual(n_secs, 5, f"{name} {opt}: expected 5 COFF sections")
        self.assertEqual(timestamp, 0, f"{name} {opt}: expected deterministic zero timestamp")
        self.assertGreater(sym_ptr, 0)
        self.assertGreaterEqual(n_syms, 10)
        self.assertEqual(opt_hdr_sz, 0)
        self.assertEqual(chars, 0)
        self.assertLessEqual(sym_ptr + n_syms * 18 + 4, len(raw))

        sec_names = [
            raw[20 + idx * 40 : 20 + idx * 40 + 8].split(b"\x00", 1)[0].decode("ascii")
            for idx in range(5)
        ]
        self.assertEqual(sec_names, [".text", ".rdata", ".data", ".xdata", ".pdata"])

        hp = _run_bytes([self.objdump, "-h", "-r", "-u", str(obj_path)])
        self.assertEqual(hp.returncode, 0, f"{name} {opt}: objdump -h/-r/-u failed:\n{hp.stderr.decode(errors='replace')}")
        hru_txt = hp.stdout.decode("utf-8", errors="replace")
        self.assertIn("file format coff-x86-64", hru_txt)
        for sname in (".text", ".rdata", ".data", ".xdata", ".pdata"):
            self.assertIn(sname, hru_txt)
        self.assertIn("IMAGE_REL_AMD64_ADDR32NB", hru_txt)
        self.assertIn("UOP_PushNonVol RBP", hru_txt)
        self.assertIn("UOP_SetFPReg", hru_txt)
        self.assertIn("UOP_SaveNonVol RDI", hru_txt)
        self.assertIn("UOP_SaveNonVol RSI", hru_txt)

        dp = _run_bytes([self.objdump, "-d", "-r", str(obj_path)])
        self.assertEqual(dp.returncode, 0, f"{name} {opt}: objdump -d/-r failed:\n{dp.stderr.decode(errors='replace')}")
        dis_txt = dp.stdout.decode("utf-8", errors="replace")
        self.assertNotIn("(bad)", dis_txt, f"{name} {opt}: invalid x86_64 encoding:\n{dis_txt}")
        self.assertNotIn("@PLT", dis_txt)

        tp = _run_bytes([self.objdump, "-t", str(obj_path)])
        self.assertEqual(tp.returncode, 0, f"{name} {opt}: objdump -t failed:\n{tp.stderr.decode(errors='replace')}")
        sym_txt = tp.stdout.decode("utf-8", errors="replace")
        return hru_txt, dis_txt, sym_txt

    def _run_coff_diff(
        self,
        name: str,
        *,
        fmx_path: Path | None = None,
        fmx_text: str | None = None,
        extra_c: str | None = None,
        expect_stdout: str | None = None,
        expect_rc: int | None = None,
        check_obj: Any = None,
    ) -> None:
        case_dir = self.work / f"case_{name}"
        case_dir.mkdir(parents=True, exist_ok=True)
        rel_fmx = self._stage_rel_name(name, ".fmx")
        rel_c = self._stage_rel_name(name, ".c")
        rel_fc2 = self._stage_rel_name(name, ".fcore2")
        abs_fmx = ROOT / rel_fmx
        abs_c = ROOT / rel_c
        abs_fc2 = ROOT / rel_fc2
        try:
            if fmx_path is not None:
                src_rel = fmx_path.resolve().relative_to(ROOT.resolve()).as_posix()
            else:
                assert fmx_text is not None
                abs_fmx.write_text(fmx_text, encoding="utf-8", newline="\n")
                src_rel = rel_fmx

            # 1. C23 reference oracle
            em_c = _run_bytes([str(self.stage1), "emit", src_rel, rel_c])
            self.assertEqual(em_c.returncode, 0, f"{name}: emit C failed: {em_c.stderr.decode(errors='replace')}")
            c_file = case_dir / f"{name}.c"
            c_file.write_bytes(abs_c.read_bytes())

            c_inputs = [str(c_file), str(STD_C), f"-I{RUNTIME_DIR}"]
            extra_c_file: Path | None = None
            if extra_c is not None:
                extra_c_file = case_dir / f"{name}_extra.c"
                extra_c_file.write_text(extra_c, encoding="utf-8", newline="\n")
                c_inputs.append(str(extra_c_file))

            c23_exe = case_dir / f"{name}_c23.exe"
            cp = _run_bytes([self.clang, *self._host_cc_flags(), *c_inputs, "-o", str(c23_exe)])
            self.assertEqual(cp.returncode, 0, f"{name}: C23 compile failed:\n{cp.stderr.decode(errors='replace')}")
            c23_run = _run_bytes([str(c23_exe)])
            c23_out = c23_run.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
            if expect_rc is not None:
                self.assertEqual(c23_run.returncode, expect_rc, f"{name}: C23 rc mismatch")
            if expect_stdout is not None:
                self.assertEqual(c23_out, expect_stdout, f"{name}: C23 stdout mismatch")

            # 2. Emit F-Core v2
            em2 = _run_bytes([str(self.stage1), "emit-fcore-v2", src_rel, rel_fc2])
            self.assertEqual(em2.returncode, 0, f"{name}: emit-fcore-v2 failed: {em2.stderr.decode(errors='replace')}")
            fc2_bytes = abs_fc2.read_bytes()
            fc2_file = case_dir / f"{name}.fcore2"
            fc2_file.write_bytes(fc2_bytes)

            # 3. Differential check: C23 == N1 Win64 == direct COFF64 .obj (--O0 and --O2)
            for opt in ("--O0", "--O2"):
                tag = opt.lstrip("-")
                # N1 Win64 asm
                ap = _run_bytes([str(self.n1_exe), "--target=x86_64-pc-windows-msvc", opt], input_bytes=fc2_bytes)
                self.assertEqual(ap.returncode, 0, f"{name} {opt}: N1 Win64 failed: {ap.stderr.decode(errors='replace')}")
                s_file = case_dir / f"{name}_n1_{tag}.s"
                s_file.write_bytes(ap.stdout)
                n1_inputs = [str(s_file)] + ([str(extra_c_file)] if extra_c_file is not None else [])
                n1_exe = case_dir / f"{name}_n1_{tag}.exe"
                nl = _run_bytes([self.clang, *LINK_FLAGS, *n1_inputs, "-o", str(n1_exe)])
                self.assertEqual(nl.returncode, 0, f"{name} {opt}: N1 link failed:\n{nl.stderr.decode(errors='replace')}")
                n1_run = _run_bytes([str(n1_exe)])
                n1_out = n1_run.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
                self.assertEqual(n1_run.returncode, c23_run.returncode, f"{name} {opt}: N1 vs C23 rc mismatch")
                self.assertEqual(n1_out, c23_out, f"{name} {opt}: N1 vs C23 stdout mismatch")

                # Direct COFF64 .obj (zero external assembler!)
                obj_file = case_dir / f"{name}_direct_{tag}.obj"
                dp = _run_bytes([str(self.coff_exe), opt, str(fc2_file), "-o", str(obj_file)])
                self.assertEqual(
                    dp.returncode,
                    0,
                    f"{name} {opt}: coff64_direct failed:\n{dp.stderr.decode(errors='replace')}",
                )
                hru_txt, dis_txt, sym_txt = self._verify_coff64_obj(name, opt, obj_file)
                if check_obj is not None:
                    check_obj(opt, hru_txt, dis_txt, sym_txt)

                c64_inputs = [str(obj_file)] + ([str(extra_c_file)] if extra_c_file is not None else [])
                c64_exe = case_dir / f"{name}_direct_{tag}.exe"
                cl = _run_bytes([self.clang, *LINK_FLAGS, *c64_inputs, "-o", str(c64_exe)])
                self.assertEqual(
                    cl.returncode,
                    0,
                    f"{name} {opt}: direct COFF64 link failed:\n{cl.stderr.decode(errors='replace')}",
                )
                c64_run = _run_bytes([str(c64_exe)])
                c64_out = c64_run.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
                self.assertEqual(c64_run.returncode, c23_run.returncode, f"{name} {opt}: COFF64 vs C23 rc mismatch")
                self.assertEqual(c64_out, c23_out, f"{name} {opt}: COFF64 vs C23 stdout mismatch")
        finally:
            for p in (abs_fmx, abs_c, abs_fc2):
                if p.exists():
                    p.unlink()

    def test_cli_help_and_fail_closed_args(self) -> None:
        hp = _run_bytes([str(self.coff_exe), "--help"])
        self.assertEqual(hp.returncode, 0)
        self.assertIn("coff64_direct", hp.stdout.decode("utf-8", errors="replace"))
        for bad_args in (
            [],
            ["-o"],
            ["--bogus", "-o", str(self.work / "x.obj")],
            [str(self.work / "nonexistent.fcore2"), "-o", str(self.work / "x.obj")],
            ["a.fcore2", "b.obj", "extra.arg"],
        ):
            with self.subTest(args=bad_args):
                bp = _run_bytes([str(self.coff_exe), *bad_args])
                self.assertNotEqual(bp.returncode, 0)

    def test_all_runnable_fixtures_parity(self) -> None:
        fixtures = sorted(FIXTURES_DIR.glob("*.fmx"))
        self.assertGreaterEqual(len(fixtures), 11)
        ran_count = 0
        for fmx in fixtures:
            name = fmx.stem
            if name == "test_opt_bitwise_alg":
                fc2_preview = self._emit_fcore_v2(name, fmx_path=fmx).decode("utf-8", errors="replace")
                if "CORE_VALUE expr(else if" in fc2_preview:
                    continue
            ran_count += 1
            with self.subTest(fixture=name):
                self._run_coff_diff(
                    name,
                    fmx_path=fmx,
                    expect_stdout=EXPECTED_STDOUT.get(name),
                    expect_rc=SMOKE_EXPECTED_RC.get(name, 0),
                )
        self.assertGreaterEqual(ran_count, 10)

    def test_struct_abi_boundaries(self) -> None:
        fmx = """module coff64_struct_bounds;
struct S1 { a: u8 }
struct S2 { a: u16 }
struct S4 { a: i32 }
struct S8 { a: i32, b: i32 }
struct S12 { a: i32, b: i32, c: i32 }
struct S16 { a: i64, b: i64 }
struct S24 { a: i64, b: i64, c: i64 }

fn mk1(x: i64) -> S1 { return S1.{ a: x as u8 }; }
fn mk2(x: i64) -> S2 { return S2.{ a: x as u16 }; }
fn mk4(x: i64) -> S4 { return S4.{ a: x as i32 }; }
fn mk8(a: i64, b: i64) -> S8 { return S8.{ a: a as i32, b: b as i32 }; }
fn mk12(a: i64, b: i64, c: i64) -> S12 { return S12.{ a: a as i32, b: b as i32, c: c as i32 }; }
fn mk16(a: i64, b: i64) -> S16 { return S16.{ a: a, b: b }; }
fn mk24(a: i64, b: i64, c: i64) -> S24 { return S24.{ a: a, b: b, c: c }; }

fn sum1(s: S1) -> i64 { return s.a as i64; }
fn sum2(s: S2) -> i64 { return s.a as i64; }
fn sum4(s: S4) -> i64 { return s.a as i64; }
fn sum8(s: S8) -> i64 { return (s.a as i64) + (s.b as i64); }
fn sum12(s: S12) -> i64 { return (s.a as i64) + (s.b as i64) + (s.c as i64); }
fn sum16(s: S16) -> i64 { return s.a + s.b; }
fn sum24(s: S24) -> i64 { return s.a + s.b + s.c; }

fn main() -> i32 using (IO) {
    @print(sum1(mk1(7)));
    @print(sum2(mk2(300)));
    @print(sum4(mk4(-42)));
    @print(sum8(mk8(11, 22)));
    @print(sum12(mk12(10, 20, 30)));
    @print(sum16(mk16(100, 200)));
    @print(sum24(mk24(1, 2, 3)));
    return 0;
}
"""
        self._run_coff_diff(
            "coff64_struct_bounds",
            fmx_text=fmx,
            expect_stdout="7\n300\n-42\n33\n60\n300\n6\n",
        )

    def test_external_c_interop_and_long_symbols(self) -> None:
        fmx = """module coff64_c_interop;
struct C8 { a: i32, b: i32 }
struct C12 { a: i32, b: i32, c: i32 }
struct C16 { a: i64, b: i64 }
struct C24 { a: i64, b: i64, c: i64 }
extern "C" fn c_mk8(a: i64, b: i64) -> C8;
extern "C" fn c_sum8(s: C8) -> i64;
extern "C" fn c_mk12(a: i64, b: i64, c: i64) -> C12;
extern "C" fn c_sum12(s: C12) -> i64;
extern "C" fn c_mk16(a: i64, b: i64) -> C16;
extern "C" fn c_sum16(s: C16) -> i64;
extern "C" fn c_mk24(a: i64, b: i64, c: i64) -> C24;
extern "C" fn c_sum24(s: C24) -> i64;
extern "C" fn c_sum6_mix(a: i64, x: f64, b: i64, y: f64, c: i64, z: f64) -> i64;
extern "C" fn external_long_symbol_name_helper(x: i64, y: i64) -> i64;

fn defined_long_symbol_name_wrapper(a: i64, b: i64) -> i64 using (FFI) {
    return external_long_symbol_name_helper(a, b);
}

fn main() -> i32 using (FFI, IO) {
    @print(c_sum8(c_mk8(12, 30)));
    @print(c_sum12(c_mk12(5, 6, 7)));
    @print(c_sum16(c_mk16(40, 2)));
    @print(c_sum24(c_mk24(10, 20, 30)));
    @print(c_sum6_mix(1, 2.5, 3, 4.5, 5, 6.5));
    @print(defined_long_symbol_name_wrapper(4, 2));
    return 0;
}
"""

        def _chk(_opt: str, _hru: str, dis: str, sym: str) -> None:
            self.assertIn("defined_long_symbol_name_wrapper", sym)
            self.assertIn("external_long_symbol_name_helper", sym)
            self.assertIn("IMAGE_REL_AMD64_REL32\texternal_long_symbol_name_helper", dis)

        self._run_coff_diff(
            "coff64_c_interop",
            fmx_text=fmx,
            extra_c=INTEROP_C,
            expect_stdout="42\n18\n42\n60\n36\n42\n",
            check_obj=_chk,
        )

    def test_external_c_variadic_va_probe(self) -> None:
        fmx = (
            "module coff64_va_interop;\n"
            'extern "C" fn va_probe(n: i64, a: i64, b: f64, c: i64, d: f64) -> i64;\n'
            "fn main() -> i32 using (FFI, IO) {\n"
            "    @print(va_probe(1, 2, 1.5, 4, 2.25));\n"
            "    return 0;\n"
            "}\n"
        )
        fc2 = self._emit_fcore_v2("coff64_va_interop", fmx_text=fmx)
        case_dir = self.work / "case_coff64_va_interop"
        case_dir.mkdir(parents=True, exist_ok=True)
        fc2_file = case_dir / "va.fcore2"
        fc2_file.write_bytes(fc2)
        extra_c = case_dir / "va_probe.c"
        extra_c.write_text(INTEROP_C, encoding="utf-8", newline="\n")
        for opt in ("--O0", "--O2"):
            with self.subTest(opt=opt):
                obj_file = case_dir / f"va_{opt.lstrip('-')}.obj"
                dp = _run_bytes([str(self.coff_exe), opt, str(fc2_file), "-o", str(obj_file)])
                self.assertEqual(dp.returncode, 0, dp.stderr.decode(errors="replace"))
                _hru, dis, _sym = self._verify_coff64_obj("coff64_va_interop", opt, obj_file)
                self.assertRegex(dis, r"movq\s+%xmm2,\s+%r8")
                self.assertIn("IMAGE_REL_AMD64_REL32\tva_probe", dis)
                exe_file = case_dir / f"va_{opt.lstrip('-')}.exe"
                lp = _run_bytes([self.clang, *LINK_FLAGS, str(obj_file), str(extra_c), "-o", str(exe_file)])
                self.assertEqual(lp.returncode, 0, lp.stderr.decode(errors="replace"))
                rr = _run_bytes([str(exe_file)])
                self.assertEqual(rr.returncode, 0)
                self.assertEqual(rr.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"), "22\n")

    def test_large_frame_chkstk_and_unwind(self) -> None:
        big_struct = "struct Big { " + ", ".join(f"f{i}: i64" for i in range(64)) + " }\n"
        big_flds = ", ".join(f"f{i}: {i}" for i in range(64))
        args_sum = " + ".join(f"b{k}.f{k}" for k in range(8))
        big_params = ", ".join(f"b{k}: Big" for k in range(8))
        big_call_args = ", ".join(f"Big.{{ {big_flds} }}" for _ in range(8))
        fmx = (
            "module coff64_chkstk;\n"
            + big_struct
            + f"fn take8({big_params}) -> i64 {{ return {args_sum}; }}\n"
            + f"fn main() -> i32 using (IO) {{ @print(take8({big_call_args})); return 0; }}\n"
        )

        def _chk(_opt: str, hru: str, dis: str, _sym: str) -> None:
            self.assertIn("IMAGE_REL_AMD64_REL32\t__chkstk", dis)
            self.assertIn("UOP_AllocLarge", hru)

        self._run_coff_diff(
            "coff64_chkstk",
            fmx_text=fmx,
            expect_stdout="28\n",
            check_obj=_chk,
        )

    def test_callee_saved_rdi_rsi_preserved(self) -> None:
        fmx = (
            "module coff64_callee_save;\n"
            "fn work(a: i64, x: f64, b: i64, y: f64) -> f64 {\n"
            "    return (a as f64) + x + (b as f64) + y;\n"
            "}\n"
        )
        fc2 = self._emit_fcore_v2("coff64_callee_save", fmx_text=fmx)
        case_dir = self.work / "case_coff64_callee_save"
        case_dir.mkdir(parents=True, exist_ok=True)
        fc2_file = case_dir / "callee.fcore2"
        fc2_file.write_bytes(fc2)
        obj_file = case_dir / "callee.obj"
        dp = _run_bytes([str(self.coff_exe), "--O2", str(fc2_file), "-o", str(obj_file)])
        self.assertEqual(dp.returncode, 0, dp.stderr.decode(errors="replace"))
        self._verify_coff64_obj("coff64_callee_save", "--O2", obj_file)

        c_file = case_dir / "harness.c"
        c_file.write_text(
            "#include <stdio.h>\n"
            "#include <stdint.h>\n"
            "extern double work(int64_t a, double x, int64_t b, double y);\n"
            "int main(void) {\n"
            '    register int64_t rdi_v __asm__("rdi") = 0x1122334455667788LL;\n'
            '    register int64_t rsi_v __asm__("rsi") = 0x0102030405060708LL;\n'
            "    double r = work(1, 2.5, 3, 4.5);\n"
            "    int ok = (r == 11.0 && rdi_v == 0x1122334455667788LL && rsi_v == 0x0102030405060708LL);\n"
            '    printf("%d\\n", ok);\n'
            "    return ok ? 0 : 1;\n"
            "}\n",
            encoding="utf-8",
            newline="\n",
        )
        exe_file = case_dir / "callee.exe"
        lp = _run_bytes([self.clang, *LINK_FLAGS, "-O2", str(obj_file), str(c_file), "-o", str(exe_file)])
        self.assertEqual(lp.returncode, 0, lp.stderr.decode(errors="replace"))
        rr = _run_bytes([str(exe_file)])
        self.assertEqual(rr.returncode, 0)
        self.assertEqual(rr.stdout.decode("utf-8").strip(), "1")


if __name__ == "__main__":
    unittest.main()
