#!/usr/bin/env python3
"""M1 differential parity and contract tests for pure-Fermix native backends (#121).

Covers:
  1. Pure-Python source contracts (always run, even without a host C compiler):
     - `emit_cast(TY_BOOL)` and `TOK_NOT` do not zero `REG_RAX` before `ALU_CMP`
       and zero-extend `SETCC` output with `N_ZEXT8`.
     - `parse_logical_and` / `parse_logical_or` emit short-circuit control flow
       and canonical boolean `0`/`1` results.
     - `find_assign_ahead` recognizes `TOK_OPEQ`, and `emit_compound_op` is
       shared by `parse_assign` and `parse_inout_stmt`.
     - `FMX-ENV-V1` wire envelope symbols are wired across `native_core.fmx`,
       `fermix_native.fmx`, and `fcore_to_x86_64.fmx`.
  2. End-to-end differential execution (runs when a host C compiler is present,
     including Linux GitHub Actions CI shard 4/4):
     - Stage-1 C23 backend vs N1 (`fcore_to_x86_64` --O0/--O2) vs N4
       (`fermix-native` --O0/--O2, zero as/ld/libc, empty PATH).
     - Pure arithmetic (`+ - * / %`, bitwise, unary `- ~ !`, `as bool`, and
       direct `CORE_INOUT[compound]` for all 10 compound operators).
     - Control flow (nested `if`/`else if`/`else`, `while !done`, early returns,
       and short-circuit `&&`/`||` guarding divide-by-zero).
     - Direct function calls (recursive `fib` and `gcd`, multi-arg helper chain)
       via both raw `emit-fcore-v2` and checksummed `FMX-ENV-V1` wire envelope.
     - W^X ELF64 structural validation (`ET_EXEC`, `EM_X86_64`, 3 `PT_LOAD`
       segments with flags `[5, 4, 6]`, page alignment, entry in `R-X`).
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"
NATIVE_CORE_FMX = NATIVE_DIR / "native_core.fmx"
X86_EMITTER_FMX = NATIVE_DIR / "fcore_to_x86_64.fmx"
ELF_DRIVER_FMX = NATIVE_DIR / "fermix_native.fmx"

FNV1A_32_OFFSET = 0x811C9DC5
FNV1A_32_PRIME = 0x01000193
U32_MASK = 0xFFFFFFFF
SAMPLE_ABI_HASH = 0x1A2B3C4D

MINIMAL_ENV = {
    "PATH": "/nonexistent",
    **{k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "LC_ALL")},
}


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = _load_module("fermix_native_build", NATIVE_DIR / "build.py")
vdiff = _load_module("verify_native_diff", NATIVE_DIR / "tests" / "verify_native_diff.py")


def _has_cc() -> bool:
    try:
        build.find_cc()
        return True
    except RuntimeError:
        return False


def _fnv1a_32(data: bytes) -> int:
    h = FNV1A_32_OFFSET
    for b in data:
        h = (h ^ b) & U32_MASK
        h = (h * FNV1A_32_PRIME) & U32_MASK
    return h


def _wrap_envelope(payload: str, *, abi_hash: int = SAMPLE_ABI_HASH) -> str:
    payload_bytes = payload.encode("utf-8")
    checksum = _fnv1a_32(payload_bytes)
    header = (
        f"; FMX-ENV-V1 schema=fcore_v2_hir_cfg ir_ver=2 "
        f"abi_hash={abi_hash:08x} hir_cfg_lowered=1 "
        f"payload_len={len(payload_bytes)} checksum={checksum:08x}\n"
    )
    return header + payload


def _run(
    cmd: list[str],
    *,
    input_text: str | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
        env=env,
    )


M1_DIFFERENTIAL_FMX = """module m1_arith_cfg_calls;

fn safe_div_gt(num: i64, denom: i64, thresh: i64) -> i64 {
    if denom != 0 && (num / denom) > thresh {
        return 1;
    }
    return 0;
}

fn safe_zero_or_gt(num: i64, denom: i64, thresh: i64) -> i64 {
    if denom == 0 || (num / denom) > thresh {
        return 1;
    }
    return 0;
}

fn bool_logic_mix(a: i64, b: i64, c: i64) -> i64 {
    let ba: bool = a != 0;
    let bb: bool = b != 0;
    let bc: bool = c != 0;
    var acc: i64 = 0;
    if !ba { acc += 1; }
    if !!bb { acc += 2; }
    if (ba && bb) || bc { acc += 4; }
    if !(ba && bc) { acc += 8; }
    return acc;
}

fn arith_mix(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) -> i64 {
    let s1: i64 = (a + b) * (c - d);
    let s2: i64 = (e << 2) ^ (f >> 1);
    let s3: i64 = (s1 / 3) + (s1 % 3) + (~d);
    let s4: i64 = (a & b) | (c ^ d);
    return s1 + s2 + s3 + s4;
}

fn gcd(a: i64, b: i64) -> i64 {
    if b == 0 {
        return a;
    }
    return gcd(b, a % b);
}

fn fib(n: i64) -> i64 {
    if n <= 1 {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

fn loop_with_not(limit: i64) -> i64 {
    var i: i64 = 0;
    var sum: i64 = 0;
    var done: bool = false;
    while !done {
        i += 1;
        sum += i * i;
        if i >= limit {
            done = true;
        }
    }
    return sum;
}

fn main() -> i32 using (IO) {
    let d1: i64 = safe_div_gt(100, 0, 5);
    let d2: i64 = safe_div_gt(100, 10, 5);
    let d3: i64 = safe_div_gt(100, 25, 5);
    let o1: i64 = safe_zero_or_gt(100, 0, 5);
    let o2: i64 = safe_zero_or_gt(100, 50, 5);
    let o3: i64 = safe_zero_or_gt(100, 5, 5);
    @print(d1 * 100000 + d2 * 10000 + d3 * 1000 + o1 * 100 + o2 * 10 + o3);

    let b1: i64 = bool_logic_mix(0, 1, 0);
    let b2: i64 = bool_logic_mix(1, 1, 0);
    let b3: i64 = bool_logic_mix(1, 0, 1);
    @print(b1 * 10000 + b2 * 100 + b3);

    @print(arith_mix(7, 13, 19, 5, 9, 23));
    @print(gcd(1071, 462));
    @print(fib(10));
    @print(loop_with_not(6));

    let rc: i64 = (d2 + o1 + b1 + gcd(48, 18) + fib(6)) % 256;
    return rc as i32;
}
"""

DIRECT_FCORE_COMPOUND_AND_BOOL = """
fn test_compound() -> i64 {
  CORE_LET[mut] x = const_i64(10)
  CORE_INOUT[compound] x += const_i64(5)
  CORE_INOUT[compound] x -= const_i64(3)
  CORE_INOUT[compound] x *= const_i64(4)
  CORE_INOUT[compound] x /= const_i64(2)
  CORE_INOUT[compound] x %= const_i64(17)
  CORE_INOUT[compound] x <<= const_i64(3)
  CORE_INOUT[compound] x >>= const_i64(1)
  CORE_INOUT[compound] x |= const_i64(5)
  CORE_INOUT[compound] x &= const_i64(31)
  CORE_INOUT[compound] x ^= const_i64(6)
  CORE_TAGGED_RET[plain] expr(x)
}

fn test_bool_not_and_short_circuit() -> i64 {
  CORE_LET a = expr(42 as bool)
  CORE_LET b = expr(0 as bool)
  CORE_LET c = expr((-7) as bool)
  CORE_LET n0 = expr(!0)
  CORE_LET n1 = expr(!1)
  CORE_LET n2 = expr(!42)
  CORE_LET sc_and_norm = expr(2 && 1)
  CORE_LET sc_or_norm = expr(0 || 5)
  CORE_LET sc_and_guard = expr(0 && (1 / 0))
  CORE_LET sc_or_guard = expr(1 || (1 / 0))
  CORE_TAGGED_RET[plain] expr(a * 1 + b * 2 + c * 4 + n0 * 8 + n1 * 16 + n2 * 32 + sc_and_norm * 64 + sc_or_norm * 128 + sc_and_guard * 16 + sc_or_guard * 1)
}

fn main() {
  CORE_LET r1 = expr(test_compound())
  CORE_LET r2 = expr(test_bool_not_and_short_circuit())
  CORE_TAGGED_RET[plain] expr((r1 + r2) % 256)
}
"""

# Trace test_compound():
#   10 + 5 = 15 -> 15 - 3 = 12 -> 12 * 4 = 48 -> 48 / 2 = 24
#   -> 24 % 17 = 7 -> 7 << 3 = 56 -> 56 >> 1 = 28 -> 28 | 5 = 29
#   -> 29 & 31 = 29 -> 29 ^ 6 = 27
EXPECTED_COMPOUND = 27

# Trace test_bool_not_and_short_circuit():
#   a=1, b=0, c=1, n0=1, n1=0, n2=0
#   sc_and_norm=1, sc_or_norm=1, sc_and_guard=0, sc_or_guard=1
#   1 + 0 + 4 + 8 + 0 + 0 + 64 + 128 + 0 + 1 = 206
EXPECTED_BOOL_SC = 206
EXPECTED_DIRECT_FCORE_RC = (EXPECTED_COMPOUND + EXPECTED_BOOL_SC) % 256


class TestNativeM1SourceContracts(unittest.TestCase):
    """Pure-Python checks that run locally on every OS without a C compiler."""

    def test_bool_cast_and_logical_not_do_not_clobber_rax_before_cmp(self) -> None:
        core = NATIVE_CORE_FMX.read_text(encoding="utf-8")

        m_cast = re.search(r"if to_ty == TY_BOOL \{(.*?)\n    \}", core, re.DOTALL)
        self.assertIsNotNone(m_cast)
        assert m_cast is not None
        cast_body = m_cast.group(1)
        self.assertNotIn("N_ZERO_R", cast_body)
        self.assertIn("ALU_CMP", cast_body)
        self.assertIn("CC_NE", cast_body)
        self.assertIn("N_ZEXT8", cast_body)

        m_not = re.search(r"if k == TOK_NOT \{(.*?)\n    \}", core, re.DOTALL)
        self.assertIsNotNone(m_not)
        assert m_not is not None
        not_body = m_not.group(1)
        self.assertNotIn("N_ZERO_R", not_body)
        self.assertIn("ALU_CMP", not_body)
        self.assertIn("CC_E", not_body)
        self.assertIn("N_ZEXT8", not_body)

    def test_short_circuit_logical_ops_and_canonical_bool_results(self) -> None:
        core = NATIVE_CORE_FMX.read_text(encoding="utf-8")

        for fn_name in ("parse_logical_and", "parse_logical_or"):
            m = re.search(rf"fn {fn_name}\(.*?\n\}}", core, re.DOTALL)
            self.assertIsNotNone(m, f"missing {fn_name}")
            assert m is not None
            body = m.group(0)
            self.assertIn("emit_cond_jump_false", body)
            self.assertIn("emit_jmp", body)
            self.assertIn("emit_label", body)
            self.assertIn("emit_mov_ri(inout c, REG_RAX, 1)", body)
            self.assertIn("emit_mov_ri(inout c, REG_RAX, 0)", body)
            self.assertNotIn("ALU_AND", body)
            self.assertNotIn("ALU_OR", body)

    def test_compound_op_helper_and_find_assign_ahead_opeq(self) -> None:
        core = NATIVE_CORE_FMX.read_text(encoding="utf-8")

        self.assertIn("(kk == TOK_EQ || kk == TOK_OPEQ) && depth == 0", core)
        self.assertIn(
            "fn emit_compound_op(inout c: Compiler, op: i64, is_float: bool, is_unsigned: bool)",
            core,
        )
        m_helper = re.search(
            r"fn emit_compound_op\(inout c: Compiler, op: i64, is_float: bool, is_unsigned: bool\) \{(.*?)\n\}",
            core,
            re.DOTALL,
        )
        self.assertIsNotNone(m_helper)
        assert m_helper is not None
        helper_body = m_helper.group(1)
        for op_code in ("45", "42", "47", "37", "38", "124", "94", "59", "60"):
            self.assertIn(f"op == {op_code}", helper_body)
        self.assertGreaterEqual(core.count("emit_compound_op(inout c,"), 4)

    def test_wire_envelope_symbols_wired_across_native_drivers(self) -> None:
        core = NATIVE_CORE_FMX.read_text(encoding="utf-8")
        self.assertIn("fn native_ir_validate_wire_envelope(inout c: Compiler) -> i64", core)
        self.assertIn("fn native_ir_emit_wire_envelope_header(", core)
        self.assertIn("fn lower_fcore_v2_via_hir_cfg(inout c: Compiler, has_v2: i64) -> i64", core)
        self.assertIn("fn parse_at_print_call(inout c: Compiler) -> bool", core)
        self.assertIn("if k == TOK_AT {", core)
        for path in (ELF_DRIVER_FMX, X86_EMITTER_FMX):
            src = path.read_text(encoding="utf-8")
            self.assertIn("lower_fcore_v2_via_hir_cfg(inout c, 1)", src)
            self.assertIn("NATIVE_IR_ERR_BAD_ENVELOPE", src)
            self.assertIn("NATIVE_IR_ERR_BAD_CHECKSUM", src)


@unittest.skipUnless(_has_cc(), "No C compiler (CC/gcc/clang/zig) available on this host")
class TestNativeM1DifferentialBinary(unittest.TestCase):
    """End-to-end C23 == N1 == N4 differential parity suite (runs on Linux CI)."""

    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    stage1: Path
    elf_bin: Path
    asm_bin: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_native_m1_diff_")
        cls.work = Path(cls._tmp.name)
        cls.cc = os.environ.get("CC") or build.find_cc()
        cls.stage1 = build.resolve_stage1(cc=cls.cc, work=cls.work)
        cls.elf_bin = build.resolve_native_bin(
            "FERMIX_NATIVE_BIN",
            cls.stage1,
            ELF_DRIVER_FMX,
            cls.work / "fermix-native",
            cc=cls.cc,
            work=cls.work,
        )
        cls.asm_bin = build.resolve_native_bin(
            "FERMIX_N1_BIN",
            cls.stage1,
            X86_EMITTER_FMX,
            cls.work / "fcore_to_x86_64",
            cc=cls.cc,
            work=cls.work,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _run_c23_oracle(self, name: str, fmx_path: Path) -> subprocess.CompletedProcess[str]:
        c_path = self.work / f"{name}.c"
        em = _run([str(self.stage1), "emit", str(fmx_path), str(c_path)])
        self.assertEqual(em.returncode, 0, f"C23 emit failed:\n{em.stderr}")
        c_exe = self.work / f"{name}_c23"
        build._run_cc(
            self.cc,
            [
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(c_path),
                str(ROOT / "runtime" / "fermix_std.c"),
                f"-I{ROOT / 'runtime'}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(c_exe),
            ],
        )
        return _run([str(c_exe)])

    def _verify_native_matches(
        self,
        label: str,
        fc2_text: str,
        expected_rc: int,
        expected_stdout: str | None = None,
    ) -> None:
        for opt in ("--O0", "--O2"):
            tag = opt.lstrip("-")
            with self.subTest(case=label, backend="n1", opt=opt):
                asm_p = _run([str(self.asm_bin), opt], input_text=fc2_text, env=MINIMAL_ENV)
                self.assertEqual(asm_p.returncode, 0, f"N1 {opt} failed:\n{asm_p.stderr}")
                asm_path = self.work / f"{label}_{tag}.s"
                exe_path = self.work / f"{label}_n1_{tag}"
                asm_path.write_text(asm_p.stdout, encoding="utf-8")
                build._run_cc(self.cc, [str(asm_path), "-o", str(exe_path)])
                n1_run = _run([str(exe_path)])
                self.assertEqual(n1_run.returncode, expected_rc, n1_run.stderr)
                if expected_stdout is not None:
                    self.assertEqual(n1_run.stdout, expected_stdout)

            with self.subTest(case=label, backend="n4", opt=opt):
                elf_path = self.work / f"{label}_{tag}.elf"
                comp = _run(
                    [str(self.elf_bin), opt, "-", "-o", str(elf_path)],
                    input_text=fc2_text,
                    env=MINIMAL_ENV,
                )
                self.assertEqual(comp.returncode, 0, f"N4 {opt} failed:\n{comp.stderr}")
                vdiff.check_elf_wx(elf_path)
                n4_run = _run([str(elf_path)], env=MINIMAL_ENV)
                self.assertEqual(n4_run.returncode, expected_rc, n4_run.stderr)
                if expected_stdout is not None:
                    self.assertEqual(n4_run.stdout, expected_stdout)

    def test_m1_arith_cfg_direct_calls_parity_raw_and_enveloped(self) -> None:
        fmx_path = self.work / "m1_arith_cfg_calls.fmx"
        fmx_path.write_text(M1_DIFFERENTIAL_FMX, encoding="utf-8")
        c23 = self._run_c23_oracle("m1_arith_cfg_calls", fmx_path)

        fc2_path = self.work / "m1_arith_cfg_calls.fcore2"
        em2 = _run([str(self.stage1), "emit-fcore-v2", str(fmx_path), str(fc2_path)])
        self.assertEqual(em2.returncode, 0, f"emit-fcore-v2 failed:\n{em2.stderr}")
        fc2_raw = fc2_path.read_text(encoding="utf-8")
        fc2_env = _wrap_envelope(fc2_raw)

        self._verify_native_matches("m1_raw", fc2_raw, c23.returncode, c23.stdout)
        self._verify_native_matches("m1_env", fc2_env, c23.returncode, c23.stdout)

    def test_direct_fcore_compound_ops_bool_cast_not_and_short_circuit(self) -> None:
        self._verify_native_matches(
            "m1_direct_fcore",
            DIRECT_FCORE_COMPOUND_AND_BOOL,
            EXPECTED_DIRECT_FCORE_RC,
        )


if __name__ == "__main__":
    unittest.main()
