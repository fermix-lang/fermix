#!/usr/bin/env python3
"""ELF64 exit-code and fail-closed tests for x86_64 control flow & SysV AMD64 ABI.

Covers:
  - Nested if/else, chained else CORE_BRANCH, loops, and early returns
  - System V AMD64 calling conventions (>6 int args, >8 float args without xmm0 clobber)
  - Callee-saved register preservation & stack alignment across C interop
  - Float literal indexing beyond token 2048 (FBIT_CAP regression)
  - Negative fail-closed tests for malformed/unsupported IR and capacity overflows
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"

MINIMAL_ENV = {
    "PATH": "/nonexistent",
    **{k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "LC_ALL")},
}


def _load_build_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "fermix_native_build",
        NATIVE_DIR / "build.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
        env=env if env is not None else MINIMAL_ENV,
    )


def _select_cc(build: Any) -> str:
    env_cc = os.environ.get("CC")
    if env_cc:
        return env_cc
    return str(build.find_cc())


class TestX8664ControlFlowAndABI(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    build: Any
    cc: str
    stage1: Path
    native_bin: Path
    n1_bin: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_x86_cf_abi_")
        cls.work = Path(cls._tmp.name)
        cls.build = _load_build_module()
        cls.cc = _select_cc(cls.build)
        cls.stage1 = cls.build.resolve_stage1(cc=cls.cc, work=cls.work)
        cls.native_bin = cls.build.resolve_native_bin(
            "FERMIX_NATIVE_BIN",
            cls.stage1,
            NATIVE_DIR / "fermix_native.fmx",
            cls.work / "fermix-native",
            cc=cls.cc,
            work=cls.work,
        )
        cls.n1_bin = cls.build.resolve_native_bin(
            "FERMIX_N1_BIN",
            cls.stage1,
            NATIVE_DIR / "fcore_to_x86_64.fmx",
            cls.work / "fcore_to_x86_64",
            cc=cls.cc,
            work=cls.work,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _emit_fcore_v2(self, name: str, fmx_src: str) -> Path:
        fmx = self.work / f"{name}.fmx"
        fcore = self.work / f"{name}.fcore2"
        fmx.write_text(fmx_src, encoding="utf-8")
        proc = _run([str(self.stage1), "emit-fcore-v2", str(fmx), str(fcore)])
        self.assertEqual(proc.returncode, 0, f"emit-fcore-v2 failed:\n{proc.stderr}")
        return fcore

    def _write_fcore(self, name: str, body: str) -> Path:
        path = self.work / f"{name}.fcore2"
        path.write_text(body, encoding="utf-8")
        return path

    def _compile_and_run_n1(self, name: str, fcore: Path, opt: str) -> tuple[int, str]:
        fcore_text = fcore.read_text(encoding="utf-8")
        asm_proc = _run([str(self.n1_bin), opt], input_text=fcore_text)
        self.assertEqual(asm_proc.returncode, 0, f"N1 {opt} failed:\n{asm_proc.stderr}")
        tag = opt.lstrip("-")
        asm_path = self.work / f"{name}_{tag}.s"
        exe_path = self.work / f"{name}_n1_{tag}"
        asm_path.write_text(asm_proc.stdout, encoding="utf-8")
        self.build._run_cc(self.cc, [str(asm_path), "-o", str(exe_path)])
        run_proc = _run([str(exe_path)])
        return run_proc.returncode, asm_proc.stdout

    def _compile_and_run_n4(self, name: str, fcore: Path, opt: str) -> int:
        tag = opt.lstrip("-")
        elf_path = self.work / f"{name}_{tag}.elf"
        comp = _run([str(self.native_bin), opt, str(fcore), "-o", str(elf_path)])
        self.assertEqual(comp.returncode, 0, f"N4 {opt} failed:\n{comp.stderr}")
        self.assertTrue(elf_path.is_file())
        return _run([str(elf_path)]).returncode

    def _assert_both_backends_exit(self, name: str, fcore: Path, expected_rc: int) -> str:
        last_asm = ""
        for opt in ("--O0", "--O2"):
            n1_rc, asm_text = self._compile_and_run_n1(name, fcore, opt)
            self.assertEqual(
                n1_rc,
                expected_rc,
                f"{name} N1 {opt}: expected rc={expected_rc}, got {n1_rc}",
            )
            n4_rc = self._compile_and_run_n4(name, fcore, opt)
            self.assertEqual(
                n4_rc,
                expected_rc,
                f"{name} N4 {opt}: expected rc={expected_rc}, got {n4_rc}",
            )
            last_asm = asm_text
        return last_asm

    def test_nested_if_else_and_early_return_exit_codes(self) -> None:
        src = (
            "module nested_cf;\n"
            "fn classify(x: i64, y: i64) -> i64 {\n"
            "    if x < 0 {\n"
            "        if y < 0 { return 11; }\n"
            "        return 12;\n"
            "    } else if x == 0 {\n"
            "        if y == 0 { return 21; }\n"
            "        else { return 22; }\n"
            "    } else {\n"
            "        if y > 5 {\n"
            "            if x > 10 { return 31; }\n"
            "            return 32;\n"
            "        }\n"
            "        return 33;\n"
            "    }\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    let a: i64 = classify(-1, -1);\n"
            "    let b: i64 = classify(-1, 2);\n"
            "    let c: i64 = classify(0, 0);\n"
            "    let d: i64 = classify(0, 3);\n"
            "    let e: i64 = classify(12, 6);\n"
            "    let f: i64 = classify(4, 6);\n"
            "    let g: i64 = classify(4, 1);\n"
            "    return ((a + b + c + d + e + f + g) % 256) as i32;\n"
            "}\n"
        )
        expected = (11 + 12 + 21 + 22 + 31 + 32 + 33) % 256
        fcore = self._emit_fcore_v2("nested_cf", src)
        self._assert_both_backends_exit("nested_cf", fcore, expected)

    def test_chained_else_core_branch_exit_code(self) -> None:
        fcore = self._write_fcore(
            "chained_else",
            "fn pick(x: i64) -> i64 {\n"
            "  CORE_BRANCH expr(x == 1) {\n"
            "    CORE_TAGGED_RET[plain] const_i64(17)\n"
            "  } else CORE_BRANCH expr(x == 2) {\n"
            "    CORE_TAGGED_RET[plain] const_i64(29)\n"
            "  } else CORE_BRANCH expr(x == 3) {\n"
            "    CORE_TAGGED_RET[plain] const_i64(43)\n"
            "  } else {\n"
            "    CORE_TAGGED_RET[plain] const_i64(5)\n"
            "  }\n"
            "}\n"
            "fn main() {\n"
            "  CORE_LET a = expr(pick(1))\n"
            "  CORE_LET b = expr(pick(2))\n"
            "  CORE_LET c = expr(pick(3))\n"
            "  CORE_LET d = expr(pick(9))\n"
            "  CORE_TAGGED_RET[plain] expr(a + b + c + d)\n"
            "}\n",
        )
        self._assert_both_backends_exit("chained_else", fcore, 17 + 29 + 43 + 5)

    def test_nested_loops_with_early_return_exit_code(self) -> None:
        src = (
            "module nested_loops;\n"
            "fn find_sum(limit: i64) -> i64 {\n"
            "    var total: i64 = 0;\n"
            "    var i: i64 = 1;\n"
            "    while i <= 10 {\n"
            "        var j: i64 = 1;\n"
            "        while j <= 10 {\n"
            "            total += i + j;\n"
            "            if total >= limit {\n"
            "                return total;\n"
            "            }\n"
            "            j += 1;\n"
            "        }\n"
            "        i += 1;\n"
            "    }\n"
            "    return total;\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    return find_sum(50) as i32;\n"
            "}\n"
        )
        # Recompute expected value in Python
        total = 0
        for i in range(1, 11):
            for j in range(1, 11):
                total += i + j
                if total >= 50:
                    break
            if total >= 50:
                break
        fcore = self._emit_fcore_v2("nested_loops", src)
        self._assert_both_backends_exit("nested_loops", fcore, total % 256)

    def test_sysv_gt6_int_args_stack_spill_exit_code(self) -> None:
        src = (
            "module many_i64_mod;\n"
            "fn sum10(a: i64, b: i64, c: i64, d: i64, e: i64, "
            "f: i64, g: i64, h: i64, i: i64, j: i64) -> i64 {\n"
            "    return a * 1 + b * 2 + c * 3 + d * 4 + e * 5 + "
            "f * 6 + g * 7 + h * 8 + i * 9 + j * 10;\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    return (sum10(2, 1, 3, 2, 1, 4, 5, 3, 2, 1) % 256) as i32;\n"
            "}\n"
        )
        args = (2, 1, 3, 2, 1, 4, 5, 3, 2, 1)
        expected = sum(val * (idx + 1) for idx, val in enumerate(args)) % 256
        fcore = self._emit_fcore_v2("many_i64_mod", src)
        self._assert_both_backends_exit("many_i64_mod", fcore, expected)

    def test_sysv_gt8_float_args_no_xmm0_clobber_exit_code(self) -> None:
        src = (
            "module many_f64_mod;\n"
            "fn weighted10(\n"
            "    a: f64, b: f64, c: f64, d: f64, e: f64,\n"
            "    f: f64, g: f64, h: f64, i: f64, j: f64\n"
            ") -> f64 {\n"
            "    return a * 17.0 + b + c + d + e + f + g + h + i * 3.0 + j * 5.0;\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    let r: f64 = weighted10(2.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 4.0, 6.0);\n"
            "    return (r as i32);\n"
            "}\n"
        )
        expected = int(2.0 * 17.0 + 7.0 + 4.0 * 3.0 + 6.0 * 5.0)
        fcore = self._emit_fcore_v2("many_f64_mod", src)
        asm_o2 = self._assert_both_backends_exit("many_f64_mod", fcore, expected)
        # Verify spilled float args are copied through %r11 instead of clobbering %xmm0
        self.assertIn("movq %r11, 0(%rsp)", asm_o2)
        self.assertIn("movq %r11, 8(%rsp)", asm_o2)

    def test_sysv_float_literal_after_token_2048(self) -> None:
        pad = "\n".join(f"expr[{idx}] : type[0] = ConstInt({idx})" for idx in range(300))
        fcore = self._write_fcore(
            "fbit_past_2048",
            "type[0] = Prim(i64) layout=0 flags=none\n"
            "type[1] = Prim(f64) layout=1 flags=none\n"
            "layout[0] = concrete(size=8, align=8, stride=8)\n"
            "layout[1] = concrete(size=8, align=8, stride=8)\n"
            "fn_sig[0] = main() -> type[0] err=none effects=none abi=INTERNAL\n"
            f"{pad}\n"
            "fn main(effects=none) {\n"
            "  CORE_LET v = expr(21.5 + 20.5)\n"
            "  CORE_TAGGED_RET[plain] expr(v)\n"
            "}\n",
        )
        self._assert_both_backends_exit("fbit_past_2048", fcore, 42)

    def test_sysv_callee_saved_and_alignment_c_interop(self) -> None:
        fcore = self._write_fcore(
            "interop_callee",
            "type[0] = Prim(i64) layout=0 flags=none\n"
            "layout[0] = concrete(size=8, align=8, stride=8)\n"
            "fn_sig[0] = mix8(a:let:type[0], b:let:type[0], c:let:type[0], d:let:type[0], "
            "e:let:type[0], f:let:type[0], g:let:type[0], h:let:type[0]) -> type[0] "
            "err=none effects=none abi=INTERNAL\n"
            "fn mix8(effects=none) {\n"
            "  CORE_LET s = expr(a + b + c + d + e + f + g * 2 + h * 3)\n"
            "  CORE_TAGGED_RET[plain] expr(s)\n"
            "}\n",
        )
        asm_proc = _run([str(self.n1_bin), "--O2"], input_text=fcore.read_text(encoding="utf-8"))
        self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr)
        asm_path = self.work / "interop_callee.s"
        asm_path.write_text(asm_proc.stdout, encoding="utf-8")

        check_s = self.work / "interop_check.s"
        check_s.write_text(
            "    .text\n"
            "    .globl check_mix8\n"
            "check_mix8:\n"
            "    pushq %rbx\n"
            "    pushq %r12\n"
            "    pushq %r13\n"
            "    pushq %r14\n"
            "    pushq %r15\n"
            "    movq $0x1111, %rbx\n"
            "    movq $0x2222, %r12\n"
            "    movq $0x3333, %r13\n"
            "    movq $0x4444, %r14\n"
            "    movq $0x5555, %r15\n"
            "    pushq $8\n"
            "    pushq $7\n"
            "    movq $1, %rdi\n"
            "    movq $2, %rsi\n"
            "    movq $3, %rdx\n"
            "    movq $4, %rcx\n"
            "    movq $5, %r8\n"
            "    movq $6, %r9\n"
            "    call mix8\n"
            "    addq $16, %rsp\n"
            "    cmpq $0x1111, %rbx\n"
            "    jne .Lfail\n"
            "    cmpq $0x2222, %r12\n"
            "    jne .Lfail\n"
            "    cmpq $0x3333, %r13\n"
            "    jne .Lfail\n"
            "    cmpq $0x4444, %r14\n"
            "    jne .Lfail\n"
            "    cmpq $0x5555, %r15\n"
            "    jne .Lfail\n"
            "    jmp .Ldone\n"
            ".Lfail:\n"
            "    movq $99, %rax\n"
            ".Ldone:\n"
            "    popq %r15\n"
            "    popq %r14\n"
            "    popq %r13\n"
            "    popq %r12\n"
            "    popq %rbx\n"
            "    ret\n"
            '    .section .note.GNU-stack,"",@progbits\n',
            encoding="utf-8",
        )
        c_path = self.work / "interop_harness.c"
        c_path.write_text(
            "#include <stdint.h>\n"
            "extern int64_t check_mix8(void);\n"
            "int main(void) { return (int)check_mix8(); }\n",
            encoding="utf-8",
        )
        exe_path = self.work / "interop_exe"
        self.build._run_cc(
            self.cc,
            [str(asm_path), str(check_s), str(c_path), "-o", str(exe_path)],
        )
        rc = _run([str(exe_path)]).returncode
        expected = 1 + 2 + 3 + 4 + 5 + 6 + 7 * 2 + 8 * 3
        self.assertEqual(rc, expected)

    def test_sysv_local_spill_stress_across_calls(self) -> None:
        src = (
            "module spill_calls;\n"
            "fn leaf(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64) -> i64 {\n"
            "    return a + b + c + d + e + f + g;\n"
            "}\n"
            "fn outer(x: i64) -> i64 {\n"
            "    let v1: i64 = x + 1;\n"
            "    let v2: i64 = x + 2;\n"
            "    let v3: i64 = leaf(v1, v2, 1, 2, 3, 4, 5);\n"
            "    let v4: i64 = leaf(v3, v1, v2, 1, 1, 1, 1);\n"
            "    return v1 + v2 + v3 + v4;\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    return (outer(3) % 256) as i32;\n"
            "}\n"
        )
        v1 = 4
        v2 = 5
        v3 = v1 + v2 + 1 + 2 + 3 + 4 + 5
        v4 = v3 + v1 + v2 + 4
        expected = (v1 + v2 + v3 + v4) % 256
        fcore = self._emit_fcore_v2("spill_calls", src)
        self._assert_both_backends_exit("spill_calls", fcore, expected)

    def test_unclosed_block_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "unclosed_block",
            "fn main() {\n  CORE_TAGGED_RET[plain] const_i64(0)\n",
        )
        n1 = _run([str(self.n1_bin)], input_text=fcore.read_text(encoding="utf-8"))
        self.assertNotEqual(n1.returncode, 0, "N1 must fail closed on unclosed block")
        self.assertIn("malformed", n1.stderr.lower())

    def test_missing_open_brace_fails_closed(self) -> None:
        fcore = self._write_fcore(
            "missing_lbrace",
            "fn main() {\n"
            "  CORE_BRANCH expr(1)\n"
            "    CORE_TAGGED_RET[plain] const_i64(1)\n"
            "}\n",
        )
        n1 = _run([str(self.n1_bin)], input_text=fcore.read_text(encoding="utf-8"))
        self.assertNotEqual(n1.returncode, 0, "N1 must fail closed on missing '{'")
        self.assertIn("malformed", n1.stderr.lower())

    def test_call_exceeding_32_args_fails_closed(self) -> None:
        args = ", ".join(str(i) for i in range(33))
        fcore = self._write_fcore(
            "too_many_args",
            "type[0] = Prim(i64) layout=0 flags=none\n"
            "layout[0] = concrete(size=8, align=8, stride=8)\n"
            "fn_sig[0] = foo() -> type[0] err=none effects=none abi=INTERNAL\n"
            "fn_sig[1] = main() -> type[0] err=none effects=none abi=INTERNAL\n"
            f"fn main(effects=none) {{\n  CORE_LET x = expr(foo({args}))\n"
            "  CORE_TAGGED_RET[plain] const_i64(0)\n}\n",
        )
        n1 = _run([str(self.n1_bin)], input_text=fcore.read_text(encoding="utf-8"))
        self.assertNotEqual(n1.returncode, 0, "N1 must fail closed when nargs > 32")
        self.assertIn("capacity overflow", n1.stderr)

        out_elf = self.work / "too_many_args.elf"
        n4 = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertNotEqual(n4.returncode, 0, "N4 must fail closed when nargs > 32")
        self.assertIn("capacity overflow", n4.stderr)
        self.assertFalse(out_elf.exists())

    def test_float_literal_table_overflow_fails_closed(self) -> None:
        stmts = "\n".join(f"  CORE_LET f{i} = expr(1.5)" for i in range(2050))
        fcore = self._write_fcore(
            "fbit_overflow",
            f"fn main() {{\n{stmts}\n  CORE_TAGGED_RET[plain] const_i64(0)\n}}\n",
        )
        n1 = _run([str(self.n1_bin)], input_text=fcore.read_text(encoding="utf-8"))
        self.assertNotEqual(n1.returncode, 0, "N1 must fail closed on FBIT_CAP overflow")
        self.assertIn("capacity overflow", n1.stderr)

        out_elf = self.work / "fbit_overflow.elf"
        n4 = _run([str(self.native_bin), str(fcore), "-o", str(out_elf)])
        self.assertNotEqual(n4.returncode, 0, "N4 must fail closed on FBIT_CAP overflow")
        self.assertIn("capacity overflow", n4.stderr)
        self.assertFalse(out_elf.exists())


if __name__ == "__main__":
    unittest.main()
