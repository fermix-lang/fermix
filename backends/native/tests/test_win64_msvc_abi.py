#!/usr/bin/env python3
"""Win64/MSVC ABI contract and differential tests for the N1 x86_64 backend.

Covers:
  1. Pure-Python / static contracts (run on all platforms including Linux CI):
     - `native_core.fmx` Win64 ABI constants, register/aggregate helpers,
       176-byte callee-save frame reservation, and 32-byte shadow space.
     - `fcore_to_x86_64.fmx` COFF/SEH directives (`.seh_proc`, `.seh_endproc`,
       `.seh_pushreg`, `.seh_setframe`, `.seh_stackalloc`, `__chkstk`,
       `.seh_savereg`, `.seh_savexmm`, `.seh_endprologue`), COFF `.rdata`,
       suppression of `@PLT` and `.note.GNU-stack`, and fail-closed CLI flags.
     - `backends/native/build.py` Windows-only compiler flag gating so Linux
       GCC/Clang command lines remain completely unchanged.
  2. End-to-end Windows execution tests (run on Windows hosts with Win64 clang
     and llvm-objdump; cleanly skipped on non-Windows hosts):
     - Negative CLI flags fail closed (`--abi=bogus`, `--target=invalid-triple`).
     - Runnable fixtures in `backends/native/tests/fixtures/` (skipping
       `test_opt_bitwise_alg` due to upstream issue #584): C23 == N1 Win64
       (`--O0` & `--O2`), plus default SysV asm hygiene.
     - Struct ABI boundaries: 1B/2B/4B/8B by-value vs 12B/16B/24B sret/by-ptr.
     - External C non-variadic interop (8B/12B/16B/24B structs + 6-arg mixed
       int/float with stack args).
     - External C variadic interop (`va_probe(1, 2, 1.5, 4, 2.25) == 22`,
       asserting `movq %xmm2, %r8`, no SysV AL setup, no `@PLT`; C23 oracle
       omitted due to upstream issue #585).
     - Large stack frame (>4096B) triggering `call __chkstk` and verified via
       `llvm-objdump -u` COFF SEH unwind codes.
     - Callee-saved `rdi`/`rsi` preservation across N1 Win64 callee execution.
     - Callee-saved `xmm6..xmm15` save/restore sequence + `UOP_SaveXMM128`
       16-byte aligned unwind codes (defense-in-depth; see method docstring).
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import uuid
from collections.abc import Callable
from pathlib import Path, PureWindowsPath
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"
NATIVE_CORE_FMX = NATIVE_DIR / "native_core.fmx"
X86_EMITTER_FMX = NATIVE_DIR / "fcore_to_x86_64.fmx"
FIXTURES_DIR = NATIVE_DIR / "tests" / "fixtures"
STD_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_DIR = ROOT / "runtime"

TARGET_FLAGS = ["--target=x86_64-pc-windows-msvc"]
ASM_LINK_FLAGS = [*TARGET_FLAGS, "-fuse-ld=lld", "-llegacy_stdio_definitions"]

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
"""


def _load_build_module() -> Any:
    spec = importlib.util.spec_from_file_location("fermix_native_build_win64", NATIVE_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = _load_build_module()


def _find_win64_clang() -> str | None:
    if os.name != "nt":
        return None
    env_cc = os.environ.get("CC")
    if env_cc and Path(env_cc).is_file() and "clang" in Path(env_cc).stem.lower():
        return env_cc
    which_clang = shutil.which("clang")
    if which_clang is not None:
        return which_clang
    default_llvm = Path(r"C:\Program Files\LLVM\bin\clang.exe")
    if default_llvm.is_file():
        return str(default_llvm)
    return None


def _find_llvm_objdump() -> str | None:
    if os.name != "nt":
        return None
    which_od = shutil.which("llvm-objdump")
    if which_od is not None:
        return which_od
    default_od = Path(r"C:\Program Files\LLVM\bin\llvm-objdump.exe")
    if default_od.is_file():
        return str(default_od)
    return None


def _can_run_win64_tests() -> bool:
    return os.name == "nt" and _find_win64_clang() is not None and _find_llvm_objdump() is not None


def _run_bytes(
    cmd: list[str],
    *,
    cwd: Path = ROOT,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(cmd, cwd=cwd, input=input_bytes, capture_output=True, check=False)


class TestWin64StaticContracts(unittest.TestCase):
    """Source-level and builder-helper contracts that run on every OS."""

    def test_native_core_win64_abi_definitions(self) -> None:
        src = NATIVE_CORE_FMX.read_text(encoding="utf-8")
        for token in (
            "const ABI_SYSV: i64 = 0;",
            "const ABI_WIN64: i64 = 1;",
            "cur_win64_save_xmm: i64,",
            "fn win64_int_reg_by_idx(",
            "fn win64_agg_by_value_size(",
            "fn nir_uses_win64_xmm_callee_saved(",
            "c.locals_bytes = 176;",
            "if c.abi == ABI_WIN64 && c.max_out < 32 {",
        ):
            self.assertIn(token, src, f"missing Win64 contract in native_core.fmx: {token}")
        self.assertIn("c.nir_av[i] >= 6", src)
        self.assertIn("c.nir_bv[i] >= 6", src)
        self.assertIn("c.nir_cv[i] >= 6", src)
        self.assertIn("c.nir_dv[i] >= 6", src)

    def test_x86_64_emitter_win64_seh_and_xmm_helpers(self) -> None:
        src = X86_EMITTER_FMX.read_text(encoding="utf-8")
        for token in (
            "fn emit_win64_xmm_save(frame: i64)",
            "fn emit_win64_xmm_restore()",
            ".seh_pushreg %rbp",
            ".seh_setframe %rbp, 0",
            "call __chkstk",
            ".seh_stackalloc ",
            ".seh_savereg %rdi, ",
            ".seh_savereg %rsi, ",
            ".seh_savexmm ",
            ".seh_endprologue",
            ".seh_proc ",
            ".seh_endproc",
            '.section .rdata,\\"dr\\"',
            'cstr_eq(arg, "--abi=win64")',
            'cstr_eq(arg, "--target=x86_64-pc-windows-msvc")',
            'cstr_starts_with(arg, "--abi=") || cstr_starts_with(arg, "--target=")',
        ):
            self.assertIn(token, src, f"missing Win64 contract in fcore_to_x86_64.fmx: {token}")

        # Verify save/restore loop bounds match 10 callee-saved XMM regs at -32..-176(%rbp).
        self.assertIn("var x: i64 = 6;\n    var disp: i64 = 32;\n    while x <= 15 {", src)
        self.assertIn("var x: i64 = 15;\n    var disp: i64 = 176;\n    while x >= 6 {", src)

    def test_build_py_windows_flags_are_gated(self) -> None:
        c_args = ["-O2", "-Wall", "-Werror", "a.c", "-o", "out"]
        with mock.patch.object(build.os, "name", "posix"):
            self.assertEqual(build._windows_cc_flags("gcc", c_args), ([], []))
            self.assertEqual(build._windows_cc_flags("clang", c_args), ([], []))
            self.assertEqual(build._exe_path(Path("fermix-native")), Path("fermix-native"))
        with mock.patch.object(build.os, "name", "nt"):
            prefix, suffix = build._windows_cc_flags("clang", c_args)
            self.assertIn("-D_CRT_SECURE_NO_WARNINGS", prefix)
            self.assertIn(f"-Wl,/stack:{build.WIN_STACK_BYTES}", prefix)
            self.assertIn("-Wno-parentheses-equality", suffix)
            self.assertEqual(
                build._exe_path(PureWindowsPath("fcore_to_x86_64")),
                PureWindowsPath("fcore_to_x86_64.exe"),
            )
            self.assertEqual(
                build._exe_path(PureWindowsPath("already.exe")),
                PureWindowsPath("already.exe"),
            )


@unittest.skipUnless(
    _can_run_win64_tests(),
    "requires Windows host with Win64-capable clang and llvm-objdump",
)
class TestWin64MsvcAbiExecution(unittest.TestCase):
    """Differential and ABI execution tests against x86_64-pc-windows-msvc."""

    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    clang: str
    objdump: str
    stage1: Path
    n1_exe: Path

    @classmethod
    def setUpClass(cls) -> None:
        clang = _find_win64_clang()
        objdump = _find_llvm_objdump()
        assert clang is not None and objdump is not None
        cls.clang = clang
        cls.objdump = objdump
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_win64_abi_")
        cls.work = Path(cls._tmp.name)
        cls.stage1 = build.resolve_stage1(cc=cls.clang, work=cls.work)
        cls.n1_exe = build.emit_and_build(
            cls.stage1,
            X86_EMITTER_FMX,
            cls.work / "fcore_to_x86_64.exe",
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
        return f"_tmp_w64_{os.getpid()}_{uuid.uuid4().hex[:8]}_{tag}{ext}"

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

    def _assert_win64_asm_hygiene(self, name: str, opt: str, asm_text: str) -> None:
        self.assertNotIn("@PLT", asm_text, f"{name} {opt}: unexpected @PLT in Win64 asm")
        self.assertNotIn(".note.GNU-stack", asm_text, f"{name} {opt}: unexpected .note.GNU-stack in Win64 asm")
        self.assertIn(".seh_proc ", asm_text, f"{name} {opt}: missing .seh_proc")
        self.assertIn(".seh_endproc", asm_text, f"{name} {opt}: missing .seh_endproc")
        self.assertIn(".seh_endprologue", asm_text, f"{name} {opt}: missing .seh_endprologue")
        self.assertIn('.section .rdata,"dr"', asm_text, f"{name} {opt}: missing COFF .rdata")
        self.assertIsNone(
            re.search(r"movl \$[0-9]+, %eax\n\s+call (?!__chkstk\b)", asm_text),
            f"{name} {opt}: unexpected SysV AL setup before non-__chkstk call",
        )

    def _run_fmx_diff(
        self,
        name: str,
        *,
        fmx_path: Path | None = None,
        fmx_text: str | None = None,
        extra_c: str | None = None,
        expect_stdout: str | None = None,
        expect_rc: int | None = None,
        check_asm: Callable[[str, str], None] | None = None,
    ) -> dict[str, Path]:
        case_dir = self.work / f"case_{name}"
        case_dir.mkdir(parents=True, exist_ok=True)
        rel_fmx = self._stage_rel_name(name, ".fmx")
        rel_c = self._stage_rel_name(name, ".c")
        rel_fc2 = self._stage_rel_name(name, ".fcore2")
        abs_fmx = ROOT / rel_fmx
        abs_c = ROOT / rel_c
        abs_fc2 = ROOT / rel_fc2
        asm_paths: dict[str, Path] = {}
        try:
            if fmx_path is not None:
                src_rel = fmx_path.resolve().relative_to(ROOT.resolve()).as_posix()
            else:
                assert fmx_text is not None
                abs_fmx.write_text(fmx_text, encoding="utf-8", newline="\n")
                src_rel = rel_fmx

            # C23 reference oracle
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
            cc_p = _run_bytes([self.clang, *self._host_cc_flags(), *c_inputs, "-o", str(c23_exe)])
            self.assertEqual(cc_p.returncode, 0, f"{name}: C23 compile failed:\n{cc_p.stderr.decode(errors='replace')}")
            c23_run = _run_bytes([str(c23_exe)])
            c23_out = c23_run.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")

            if expect_rc is not None:
                self.assertEqual(c23_run.returncode, expect_rc, f"{name}: C23 rc mismatch")
            if expect_stdout is not None:
                self.assertEqual(c23_out, expect_stdout, f"{name}: C23 stdout mismatch")

            # F-Core v2
            em2 = _run_bytes([str(self.stage1), "emit-fcore-v2", src_rel, rel_fc2])
            self.assertEqual(em2.returncode, 0, f"{name}: emit-fcore-v2 failed: {em2.stderr.decode(errors='replace')}")
            fc2_bytes = abs_fc2.read_bytes()

            # N1 Win64 (--O0 and --O2)
            for opt in ("--O0", "--O2"):
                tag = opt.lstrip("-")
                asm_p = _run_bytes([str(self.n1_exe), "--target=x86_64-pc-windows-msvc", opt], input_bytes=fc2_bytes)
                self.assertEqual(
                    asm_p.returncode,
                    0,
                    f"{name} {opt}: N1 Win64 failed: {asm_p.stderr.decode(errors='replace')}",
                )
                asm_text = asm_p.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
                asm_file = case_dir / f"{name}_win64_{tag}.s"
                asm_file.write_text(asm_text, encoding="utf-8", newline="\n")
                asm_paths[opt] = asm_file

                self._assert_win64_asm_hygiene(name, opt, asm_text)
                if check_asm is not None:
                    check_asm(opt, asm_text)

                link_inputs = [str(asm_file)]
                if extra_c_file is not None:
                    link_inputs.append(str(extra_c_file))
                n1_exe = case_dir / f"{name}_win64_{tag}.exe"
                lp = _run_bytes([self.clang, *ASM_LINK_FLAGS, *link_inputs, "-o", str(n1_exe)])
                self.assertEqual(lp.returncode, 0, f"{name} {opt}: link failed:\n{lp.stderr.decode(errors='replace')}")
                nr = _run_bytes([str(n1_exe)])
                n1_out = nr.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
                self.assertEqual(nr.returncode, c23_run.returncode, f"{name} {opt}: rc mismatch")
                self.assertEqual(n1_out, c23_out, f"{name} {opt}: stdout mismatch")

            # Default SysV output must stay clean (no .seh_proc, keeps .note.GNU-stack).
            sysv_p = _run_bytes([str(self.n1_exe), "--O2"], input_bytes=fc2_bytes)
            self.assertEqual(sysv_p.returncode, 0, f"{name}: default SysV emit failed")
            sysv_txt = sysv_p.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
            self.assertNotIn(".seh_proc", sysv_txt, f"{name}: SysV output leaked .seh_proc")
            self.assertIn(".note.GNU-stack", sysv_txt, f"{name}: SysV output missing .note.GNU-stack")
            return asm_paths
        finally:
            for p in (abs_fmx, abs_c, abs_fc2):
                if p.exists():
                    p.unlink()

    def test_negative_cli_flags_fail_closed(self) -> None:
        bad_abi = _run_bytes([str(self.n1_exe), "--abi=bogus"], input_bytes=b"")
        self.assertNotEqual(bad_abi.returncode, 0)
        bad_target = _run_bytes([str(self.n1_exe), "--target=invalid-triple"], input_bytes=b"")
        self.assertNotEqual(bad_target.returncode, 0)

    @unittest.skip("upstream bug #584: emit-fcore-v2 emits chained else if as CORE_VALUE expr(else if ...)")
    def test_fixture_opt_bitwise_alg_skipped_584(self) -> None:
        self._run_fmx_diff(
            "test_opt_bitwise_alg",
            fmx_path=FIXTURES_DIR / "test_opt_bitwise_alg.fmx",
            expect_stdout=EXPECTED_STDOUT["test_opt_bitwise_alg"],
            expect_rc=0,
        )

    def test_existing_fixtures_parity_and_sysv_hygiene(self) -> None:
        fixtures = sorted(p for p in FIXTURES_DIR.glob("*.fmx") if p.stem != "test_opt_bitwise_alg")
        self.assertGreaterEqual(len(fixtures), 10)
        for fmx in fixtures:
            name = fmx.stem
            with self.subTest(fixture=name):

                def _chk(opt: str, asm: str, _n: str = name) -> None:
                    if _n == "varargs_abi" and opt == "--O2":
                        self.assertIn("call weighted3\n", asm)
                        self.assertIn("movq %xmm1, %rdx", asm)
                    if _n == "floats_abi" and opt == "--O2":
                        self.assertIn("movq %xmm1, %rdx", asm)
                        self.assertIn("movq %xmm3, %r9", asm)

                self._run_fmx_diff(
                    name,
                    fmx_path=fmx,
                    expect_stdout=EXPECTED_STDOUT.get(name),
                    expect_rc=SMOKE_EXPECTED_RC.get(name, 0),
                    check_asm=_chk,
                )

    def test_struct_abi_boundaries(self) -> None:
        fmx = """module win64_struct_bounds;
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

        def _chk(opt: str, asm: str) -> None:
            if opt == "--O2":
                for fn in ("mk12", "mk16", "mk24"):
                    m = re.search(rf"^{fn}:.*?\.seh_endproc", asm, re.DOTALL | re.MULTILINE)
                    self.assertIsNotNone(m, f"missing {fn}")
                    assert m is not None
                    self.assertIn("movq %rcx, ", m.group(0), f"{fn} should save sret ptr from %rcx")

        self._run_fmx_diff(
            "win64_struct_bounds",
            fmx_text=fmx,
            expect_stdout="7\n300\n-42\n33\n60\n300\n6\n",
            check_asm=_chk,
        )

    def test_external_c_non_variadic_interop(self) -> None:
        fmx = """module win64_c_interop;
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

fn main() -> i32 using (FFI, IO) {
    @print(c_sum8(c_mk8(12, 30)));
    @print(c_sum12(c_mk12(5, 6, 7)));
    @print(c_sum16(c_mk16(40, 2)));
    @print(c_sum24(c_mk24(10, 20, 30)));
    @print(c_sum6_mix(1, 2.5, 3, 4.5, 5, 6.5));
    return 0;
}
"""
        self._run_fmx_diff(
            "win64_c_interop",
            fmx_text=fmx,
            extra_c=INTEROP_C,
            expect_stdout="42\n18\n42\n60\n36\n",
        )

    def test_external_c_variadic_interop(self) -> None:
        # Upstream bug #585: emit_c23 emits a non-variadic prototype for extern "C"
        # varargs calls (checker_lowlevel.fmx rejects `...` with E1006), so Win64
        # clang does not mirror xmm2->r8 in the C23 oracle. Verify N1 Win64 directly.
        fmx = (
            "module win64_va_interop;\n"
            'extern "C" fn va_probe(n: i64, a: i64, b: f64, c: i64, d: f64) -> i64;\n'
            "fn main() -> i32 using (FFI, IO) {\n"
            "    @print(va_probe(1, 2, 1.5, 4, 2.25));\n"
            "    return 0;\n"
            "}\n"
        )
        fc2 = self._emit_fcore_v2("win64_va_interop", fmx_text=fmx)
        case_dir = self.work / "case_win64_va_interop"
        case_dir.mkdir(parents=True, exist_ok=True)
        extra_c = case_dir / "va_probe.c"
        extra_c.write_text(INTEROP_C, encoding="utf-8", newline="\n")
        for opt in ("--O0", "--O2"):
            with self.subTest(opt=opt):
                ap = _run_bytes([str(self.n1_exe), "--abi=win64", opt], input_bytes=fc2)
                self.assertEqual(ap.returncode, 0, ap.stderr.decode(errors="replace"))
                asm = ap.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
                self._assert_win64_asm_hygiene("win64_va_interop", opt, asm)
                self.assertIn("movq %xmm2, %r8", asm)
                self.assertIn("call va_probe\n", asm)
                s_file = case_dir / f"va_{opt.lstrip('-')}.s"
                s_file.write_text(asm, encoding="utf-8", newline="\n")
                exe_file = case_dir / f"va_{opt.lstrip('-')}.exe"
                lp = _run_bytes([self.clang, *ASM_LINK_FLAGS, str(s_file), str(extra_c), "-o", str(exe_file)])
                self.assertEqual(lp.returncode, 0, lp.stderr.decode(errors="replace"))
                rr = _run_bytes([str(exe_file)])
                out = rr.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
                self.assertEqual(rr.returncode, 0)
                self.assertEqual(out, "22\n")

    def test_large_frame_chkstk_and_coff_seh_unwind(self) -> None:
        big_struct = "struct Big { " + ", ".join(f"f{i}: i64" for i in range(64)) + " }\n"
        big_flds = ", ".join(f"f{i}: {i}" for i in range(64))
        args_sum = " + ".join(f"b{k}.f{k}" for k in range(8))
        big_params = ", ".join(f"b{k}: Big" for k in range(8))
        big_call_args = ", ".join(f"Big.{{ {big_flds} }}" for _ in range(8))
        fmx = (
            "module win64_chkstk;\n"
            + big_struct
            + f"fn take8({big_params}) -> i64 {{ return {args_sum}; }}\n"
            + f"fn main() -> i32 using (IO) {{ @print(take8({big_call_args})); return 0; }}\n"
        )

        def _chk(opt: str, asm: str) -> None:
            self.assertIn("call __chkstk", asm, f"expected call __chkstk for >4096B frame ({opt})")

        asm_paths = self._run_fmx_diff(
            "win64_chkstk",
            fmx_text=fmx,
            expect_stdout="28\n",
            check_asm=_chk,
        )
        obj_path = self.work / "win64_chkstk_check.obj"
        op = _run_bytes([self.clang, *TARGET_FLAGS, "-c", str(asm_paths["--O2"]), "-o", str(obj_path)])
        self.assertEqual(op.returncode, 0, op.stderr.decode(errors="replace"))
        up = _run_bytes([self.objdump, "-u", str(obj_path)])
        self.assertEqual(up.returncode, 0, up.stderr.decode(errors="replace"))
        utxt = up.stdout.decode("utf-8", errors="replace")
        for expected_code in (
            "UOP_PushNonVol RBP",
            "UOP_SetFPReg",
            "UOP_AllocLarge",
            "UOP_SaveNonVol RDI",
            "UOP_SaveNonVol RSI",
        ):
            self.assertIn(expected_code, utxt, f"missing COFF unwind code {expected_code!r}:\n{utxt}")

    def test_callee_saved_rdi_rsi_preserved(self) -> None:
        fmx = (
            "module win64_callee_save;\n"
            "fn work(a: i64, x: f64, b: i64, y: f64) -> f64 {\n"
            "    return (a as f64) + x + (b as f64) + y;\n"
            "}\n"
        )
        fc2 = self._emit_fcore_v2("win64_callee_save", fmx_text=fmx)
        asm_p = _run_bytes([str(self.n1_exe), "--abi=win64", "--O2"], input_bytes=fc2)
        self.assertEqual(asm_p.returncode, 0, asm_p.stderr.decode(errors="replace"))
        case_dir = self.work / "case_win64_callee_save"
        case_dir.mkdir(parents=True, exist_ok=True)
        s_file = case_dir / "callee.s"
        s_file.write_bytes(asm_p.stdout)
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
        lp = _run_bytes([self.clang, *ASM_LINK_FLAGS, "-O2", str(s_file), str(c_file), "-o", str(exe_file)])
        self.assertEqual(lp.returncode, 0, lp.stderr.decode(errors="replace"))
        rr = _run_bytes([str(exe_file)])
        self.assertEqual(rr.returncode, 0)
        self.assertEqual(rr.stdout.decode("utf-8").strip(), "1")

    def test_callee_saved_xmm6_to_xmm15_save_restore_and_unwind(self) -> None:
        """Verify emit_win64_xmm_save/emit_win64_xmm_restore prologue/epilogue sequence.

        `native_core.fmx` currently only allocates xmm0..xmm3 under Win64, so
        `cur_win64_save_xmm` is defense-in-depth for future register allocation
        and cannot be triggered by a valid F-Core v2 input today. Assemble the
        exact prologue/epilogue sequence emitted by `fcore_to_x86_64.fmx` with
        clobbers of xmm6..xmm15 in the callee body, verify byte-for-byte
        preservation across the call, and verify all 10 UOP_SaveXMM128 unwind
        codes and 16-byte aligned offsets (FRAME - 32 .. FRAME - 176).
        """
        frame = 208  # 176 locals reservation + 32 shadow space (16-byte aligned)
        save_lines: list[str] = []
        disp = 32
        for x in range(6, 16):
            save_lines.append(f"    movaps %xmm{x}, -{disp}(%rbp)")
            save_lines.append(f"    .seh_savexmm %xmm{x}, {frame - disp}")
            disp += 16
        restore_lines: list[str] = []
        disp = 176
        for x in range(15, 5, -1):
            restore_lines.append(f"    movaps -{disp}(%rbp), %xmm{x}")
            disp -= 16

        # Sanity-check our assembled sequence matches fcore_to_x86_64.fmx literals.
        emitter_src = X86_EMITTER_FMX.read_text(encoding="utf-8")
        self.assertIn("var disp: i64 = 32;", emitter_src)
        self.assertIn(".seh_savexmm ", emitter_src)
        self.assertIn("asm_i64(frame - disp);", emitter_src)
        self.assertIn("var disp: i64 = 176;", emitter_src)

        asm = "\n".join(
            [
                "    .text",
                "    .globl xmm_clobber_callee",
                "xmm_clobber_callee:",
                "    .seh_proc xmm_clobber_callee",
                "    pushq %rbp",
                "    .seh_pushreg %rbp",
                "    movq %rsp, %rbp",
                "    .seh_setframe %rbp, 0",
                f"    subq ${frame}, %rsp",
                f"    .seh_stackalloc {frame}",
                "    movq %rdi, -8(%rbp)",
                f"    .seh_savereg %rdi, {frame - 8}",
                "    movq %rsi, -16(%rbp)",
                f"    .seh_savereg %rsi, {frame - 16}",
                *save_lines,
                "    .seh_endprologue",
                *[f"    pcmpeqd %xmm{x}, %xmm{x}" for x in range(6, 16)],
                *restore_lines,
                "    movq -16(%rbp), %rsi",
                "    movq -8(%rbp), %rdi",
                "    movq %rbp, %rsp",
                "    popq %rbp",
                "    ret",
                "    .seh_endproc",
                "",
            ]
        )
        case_dir = self.work / "case_win64_xmm_save"
        case_dir.mkdir(parents=True, exist_ok=True)
        s_file = case_dir / "xmm_save.s"
        o_file = case_dir / "xmm_save.obj"
        c_file = case_dir / "xmm_harness.c"
        exe_file = case_dir / "xmm_save.exe"
        s_file.write_text(asm, encoding="utf-8", newline="\n")

        op = _run_bytes([self.clang, *TARGET_FLAGS, "-c", str(s_file), "-o", str(o_file)])
        self.assertEqual(op.returncode, 0, op.stderr.decode(errors="replace"))
        up = _run_bytes([self.objdump, "-u", str(o_file)])
        self.assertEqual(up.returncode, 0, up.stderr.decode(errors="replace"))
        utxt = up.stdout.decode("utf-8", errors="replace")
        for x, disp_val in zip(range(6, 16), range(32, 177, 16), strict=True):
            off = frame - disp_val
            self.assertEqual(off % 16, 0)
            needle = f"UOP_SaveXMM128 XMM{x} [0x{off:04x}]"
            self.assertIn(needle, utxt, f"missing {needle!r} in unwind dump:\n{utxt}")

        load_stmts = "\n".join(
            f'    __asm__ volatile("movdqu %0, %%xmm{x}" :: "m"(expected[{x - 6}]));' for x in range(6, 16)
        )
        store_stmts = "\n".join(
            f'    __asm__ volatile("movdqu %%xmm{x}, %0" : "=m"(actual[{x - 6}]));' for x in range(6, 16)
        )
        c_file.write_text(
            "#include <stdint.h>\n"
            "#include <stdio.h>\n"
            "#include <string.h>\n"
            "extern void xmm_clobber_callee(void);\n"
            "int main(void) {\n"
            "    uint8_t expected[10][16];\n"
            "    uint8_t actual[10][16];\n"
            "    for (int i = 0; i < 10; i++) {\n"
            "        for (int j = 0; j < 16; j++) {\n"
            "            expected[i][j] = (uint8_t)(0xA0 + i * 17 + j * 3);\n"
            "            actual[i][j] = 0;\n"
            "        }\n"
            "    }\n"
            f"{load_stmts}\n"
            "    xmm_clobber_callee();\n"
            f"{store_stmts}\n"
            "    for (int i = 0; i < 10; i++) {\n"
            "        if (memcmp(expected[i], actual[i], 16) != 0) {\n"
            '            printf("FAIL xmm%d\\n", i + 6);\n'
            "            return 1;\n"
            "        }\n"
            "    }\n"
            '    printf("OK\\n");\n'
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
            newline="\n",
        )
        lp = _run_bytes([self.clang, *ASM_LINK_FLAGS, "-O2", str(o_file), str(c_file), "-o", str(exe_file)])
        self.assertEqual(lp.returncode, 0, lp.stderr.decode(errors="replace"))
        rr = _run_bytes([str(exe_file)])
        self.assertEqual(rr.returncode, 0, rr.stdout.decode(errors="replace"))
        self.assertEqual(rr.stdout.decode("utf-8").strip(), "OK")


if __name__ == "__main__":
    unittest.main()
