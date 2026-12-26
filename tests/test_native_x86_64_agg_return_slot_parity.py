"""Differential C23-vs-native x86-64 parity suite for aggregate return-slot lifetime.

Verifies that ``parse_call`` in ``backends/native/native_core.fmx`` allocates
each call's aggregate ``ret_slot`` before parsing arguments and restores
``temp_bytes`` only to the end of ``ret_slot`` (never freeing ``ret_slot``
while its address is still live in ``RAX``).

Covers:
1. 24-byte struct returned via ``sret`` and passed directly into a callee
   (``sum_t(make_t(10))``), sibling ``sret`` calls, nested same-type ``sret``
   calls, ``sret`` calls inside struct literals, and ``sret`` mixed with scalar
   arguments.
2. 16-byte integer and mixed ``i64``/``f64`` structs returned by value and
   passed directly into a callee.
3. 24-byte payload enum returned via ``sret`` and passed directly into a
   ``match`` consumer (canonical Table 1 tagged-union F-Core v2 IR).
4. Explicit SysV and Win64 assembly slot-disjointness assertion confirming the
   returned ``ret_slot`` does not overlap the caller's ``arg_slot``.
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
import unittest
import uuid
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

NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"
IS_LINUX_X86_64 = sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")
IS_WINDOWS_X86_64 = os.name == "nt" and platform.machine() in ("x86_64", "AMD64")
HOST_NATIVE_ABI = "win64" if IS_WINDOWS_X86_64 else "sysv"

STRUCT_24B_DIRECT_SRC = """\
struct Triple { a: i64, b: i64, c: i64 }
fn make_t(x: i64) -> Triple { return Triple.{ a: x, b: x + 1, c: x + 2 }; }
fn sum_t(t: Triple) -> i64 { return t.a + t.b + t.c; }
fn main() -> i32 { return sum_t(make_t(10)) as i32; }
"""

STRUCT_24B_SIBLING_SRC = """\
struct Triple { a: i64, b: i64, c: i64 }
fn make_t(x: i64) -> Triple { return Triple.{ a: x, b: x + 1, c: x + 2 }; }
fn add_t(p: Triple, q: Triple) -> i64 { return p.a + p.b + p.c + q.a + q.b + q.c; }
fn main() -> i32 { return add_t(make_t(1), make_t(10)) as i32; }
"""

STRUCT_24B_NESTED_SRC = """\
struct Triple { a: i64, b: i64, c: i64 }
fn make_t(x: i64) -> Triple { return Triple.{ a: x, b: x + 1, c: x + 2 }; }
fn sum_t(t: Triple) -> i64 { return t.a + t.b + t.c; }
fn main() -> i32 { return sum_t(make_t(make_t(10).a)) as i32; }
"""

STRUCT_24B_MIXED_SCALAR_SRC = """\
struct Triple { a: i64, b: i64, c: i64 }
fn make_t(x: i64) -> Triple { return Triple.{ a: x, b: x + 1, c: x + 2 }; }
fn sum_bias(lead: i64, t: Triple, tail: i64) -> i64 { return lead + t.a + t.b + t.c + tail; }
fn main() -> i32 { return sum_bias(10, make_t(10), 20) as i32; }
"""

STRUCT_24B_IN_LITERAL_SRC = """\
struct Triple { a: i64, b: i64, c: i64 }
struct Outer { p: Triple, q: Triple }
fn make_t(x: i64) -> Triple { return Triple.{ a: x, b: x + 1, c: x + 2 }; }
fn outer_sum(o: Outer) -> i64 {
    return o.p.a + o.p.b + o.p.c + o.q.a + o.q.b + o.q.c;
}
fn main() -> i32 {
    return outer_sum(Outer.{ p: make_t(2), q: make_t(5) }) as i32;
}
"""

STRUCT_16B_DIRECT_SRC = """\
struct Pair { a: i64, b: i64 }
fn make_p(a: i64, b: i64) -> Pair { return Pair.{ a: a, b: b }; }
fn sum_p(p: Pair) -> i64 { return p.a + p.b; }
fn main() -> i32 { return sum_p(make_p(19, 23)) as i32; }
"""

STRUCT_16B_SIBLING_SRC = """\
struct Pair { a: i64, b: i64 }
fn make_p(a: i64, b: i64) -> Pair { return Pair.{ a: a, b: b }; }
fn add_p(p: Pair, q: Pair) -> i64 { return p.a + p.b + q.a + q.b; }
fn main() -> i32 { return add_p(make_p(5, 7), make_p(11, 13)) as i32; }
"""

STRUCT_MIXED_F64_DIRECT_SRC = """\
struct FI { a: i64, b: f64 }
fn make_fi(a: i64, b: f64) -> FI { return FI.{ a: a, b: b }; }
fn use_fi(x: FI) -> i64 { return x.a + (x.b as i64); }
fn main() -> i32 { return use_fi(make_fi(17, 25.0)) as i32; }
"""

STRUCT_CASES = (
    ("struct_24b_direct", STRUCT_24B_DIRECT_SRC, 33),
    ("struct_24b_sibling", STRUCT_24B_SIBLING_SRC, 39),
    ("struct_24b_nested", STRUCT_24B_NESTED_SRC, 33),
    ("struct_24b_mixed_scalar", STRUCT_24B_MIXED_SCALAR_SRC, 63),
    ("struct_24b_in_literal", STRUCT_24B_IN_LITERAL_SRC, 27),
    ("struct_16b_direct", STRUCT_16B_DIRECT_SRC, 42),
    ("struct_16b_sibling", STRUCT_16B_SIBLING_SRC, 36),
    ("struct_mixed_f64_direct", STRUCT_MIXED_F64_DIRECT_SRC, 42),
)

SHAPE_1ARG_DIRECT_FCORE = """; F-Core IR v2 (four-table schema + orthogonal primitives <= 10)
; stats: fns=3 nodes=10 types=4 layouts=4 fn_sigs=3 exprs=0 loads=0 stores=0 globals=0 data_blob=0 folded_consts=0 eliminated_asserts=0 intervals=0 contracts=0 ghosts=0 abi_mode=static
; verifier: ok

; === Table 1: Types & Layouts ===
type[0] = Prim(i64) layout=0 flags=none
type[1] = Prim(i32) layout=1 flags=none
type[2] = Enum(Shape) layout=2 flags=none
type[3] = Prim(bool) layout=3 flags=none
layout[0] = concrete(size=8, align=8, stride=8)
layout[1] = concrete(size=4, align=4, stride=4)
layout[2] = concrete(size=24, align=8, stride=24) fields=[tag@0:type[1], Circle_f0@8:type[0], Rect_f0@8:type[0], Rect_f1@16:type[0]]
layout[3] = concrete(size=1, align=1, stride=1)

; === Table 2: Function Signatures ===
fn_sig[0] = make_rect(w:let:type[0]) -> type[2] err=none effects=none abi=INTERNAL
fn_sig[1] = area(s:let:type[2]) -> type[0] err=none effects=none abi=INTERNAL
fn_sig[2] = main() -> type[1] err=none effects=none abi=INTERNAL

; === Table 3: Explicit Expr / Load / Store ===

; === Table 4: Global Data ===

fn make_rect(effects=none) {
  CORE_TAGGED_RET[plain] expr(Shape . { tag : 1 , Rect_f0 : w , Rect_f1 : w + 5 })
}

fn area(effects=none) {
  CORE_LET[mut] _fmx_match_0 = s
  CORE_BRANCH expr(_fmx_match_0 . tag == 1) {
    CORE_LET w = expr(_fmx_match_0 . Rect_f0)
    CORE_LET h = expr(_fmx_match_0 . Rect_f1)
    CORE_TAGGED_RET[plain] expr(w * h)
  } else {
    CORE_TAGGED_RET[plain] const_i64(0)
  }
}

fn main(effects=none) {
  CORE_TAGGED_RET[plain] expr(area ( make_rect ( 4 ) ) as i32)
}
"""


def _cc_compile_args(cc: str, c_std: str, c_src: Path, out_bin: Path) -> list[str]:
    cmd = [cc, c_std, "-O1", "-fwrapv"]
    if os.name == "nt":
        cmd.extend(["-D_CRT_SECURE_NO_WARNINGS", "-Wl,/stack:16777216"])
    cmd.extend([f"-I{RUNTIME_DIR}", str(c_src), str(RUNTIME_C)])
    if os.name != "nt":
        cmd.append("-pthread")
    if os.name == "nt":
        cmd.append("-Wno-parentheses-equality")
    cmd.extend(["-o", str(out_bin)])
    return cmd


def _stage1_emit(stage1: Path, mode_args: list[str], src: Path, dst: Path) -> subprocess.CompletedProcess[str]:
    """Run Stage-1 with repo-relative ASCII paths on Windows (narrow ACP fopen)."""
    if os.name != "nt":
        return run_cmd([str(stage1), *mode_args, str(src), str(dst)], check=False)
    tag = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
    rel_src: Path | None = None
    try:
        src_arg = src.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        rel_src = REPO_ROOT / f"_tmp_fmx_in_{tag}{src.suffix}"
        rel_src.write_bytes(src.read_bytes())
        src_arg = rel_src.name
    rel_dst = REPO_ROOT / f"_tmp_fmx_out_{tag}{dst.suffix}"
    try:
        res = run_cmd([str(stage1), *mode_args, src_arg, rel_dst.name], cwd=REPO_ROOT, check=False)
        if res.returncode == 0 and rel_dst.is_file():
            dst.write_bytes(rel_dst.read_bytes())
        return res
    finally:
        if rel_src is not None and rel_src.exists():
            rel_src.unlink()
        if rel_dst.exists():
            rel_dst.unlink()


def _build_native_emitter(stage1: Path, cc: str, c_std: str, work: Path) -> Path:
    emit_c = work / "fcore_to_x86_64.c"
    res = _stage1_emit(stage1, [], NATIVE_EMITTER_FMX, emit_c)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to emit fcore_to_x86_64.c:\n{res.stderr or res.stdout}")
    exe = work / f"fcore_to_x86_64{EXE_SUFFIX}"
    res = run_cmd(_cc_compile_args(cc, c_std, emit_c, exe), check=False)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to compile fcore_to_x86_64:\n{res.stderr or res.stdout}")
    return exe


def _assert_sret_and_arg_slots_disjoint(asm_text: str, sret_reg: str, callee: str) -> None:
    lines = asm_text.splitlines()
    call_pat = re.compile(rf"\bcall\s+{re.escape(callee)}(?:@PLT)?\b")
    lea_sret_pat = re.compile(rf"leaq\s+(-?\d+)\(%rbp\),\s+%{re.escape(sret_reg)}")
    lea_dst_pat = re.compile(r"leaq\s+(-?\d+)\(%rbp\),\s+%r10")
    call_idx = next((i for i, ln in enumerate(lines) if call_pat.search(ln)), -1)
    if call_idx < 0:
        raise AssertionError(f"Missing call to {callee} in assembly:\n{asm_text}")
    ret_off: int | None = None
    for ln in reversed(lines[:call_idx]):
        m = lea_sret_pat.search(ln)
        if m:
            ret_off = int(m.group(1))
            break
    arg_off: int | None = None
    for ln in lines[call_idx + 1 : call_idx + 10]:
        m = lea_dst_pat.search(ln)
        if m:
            arg_off = int(m.group(1))
            break
    if ret_off is None or arg_off is None:
        raise AssertionError(
            f"Could not locate ret_slot ({ret_off}) / arg_slot ({arg_off}) around call {callee}:\n{asm_text}"
        )
    if abs(ret_off - arg_off) < 24:
        raise AssertionError(
            f"Overlapping 24B sret ret_slot ({ret_off}) and arg_slot ({arg_off}) around call {callee}"
        )


@unittest.skipUnless(
    IS_LINUX_X86_64 or IS_WINDOWS_X86_64,
    "Native x86-64 execution test requires Linux or Windows x86_64",
)
class TestNativeX8664AggReturnSlotParity(Stage1TestCase):
    work_prefix = "fmx_native_agg_ret_"
    detect_c_std = True

    def test_struct_aggregate_return_direct_call_parity(self) -> None:
        emitter = _build_native_emitter(self.stage1, self.cc, self.c_std, self.work)
        for name, source, expected in STRUCT_CASES:
            with self.subTest(case=name):
                src = self.write_file(f"{name}.fmx", source)

                c_out = self.work / f"{name}.c"
                res = _stage1_emit(self.stage1, [], src, c_out)
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
                c_bin = self.work / f"{name}_c23{EXE_SUFFIX}"
                res = run_cmd(_cc_compile_args(self.cc, self.c_std, c_out, c_bin), check=False)
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
                c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(c_run.returncode, expected, f"{name} C23 rc={c_run.returncode} != {expected}")

                fcore = self.work / f"{name}.fcore"
                res = _stage1_emit(self.stage1, ["emit-fcore-v2"], src, fcore)
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
                fcore_text = fcore.read_text(encoding="utf-8")

                for opt_flag in ("--O0", "--O2"):
                    with self.subTest(case=name, opt=opt_flag):
                        asm_proc = subprocess.run(
                            [str(emitter), opt_flag, f"--abi={HOST_NATIVE_ABI}"],
                            input=fcore_text,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
                        asm_path = self.work / f"{name}_{opt_flag.strip('-')}.s"
                        asm_path.write_text(asm_proc.stdout, encoding="utf-8")
                        nat_bin = self.work / f"{name}_{opt_flag.strip('-')}{EXE_SUFFIX}"
                        link = run_cmd([self.cc, str(asm_path), "-o", str(nat_bin)], check=False)
                        self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                        nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                        self.assertEqual(
                            nat_run.returncode,
                            c_run.returncode,
                            f"{name} native {HOST_NATIVE_ABI} {opt_flag} rc={nat_run.returncode} != c23 rc={c_run.returncode}",
                        )
                        self.assertEqual(nat_run.stdout, c_run.stdout)

    def test_payload_enum_24b_direct_call_and_abi_slots_disjoint(self) -> None:
        emitter = _build_native_emitter(self.stage1, self.cc, self.c_std, self.work)
        for abi, sret_reg in (("sysv", "rdi"), ("win64", "rcx")):
            with self.subTest(abi=abi):
                asm_proc = subprocess.run(
                    [str(emitter), "--O0", f"--abi={abi}"],
                    input=SHAPE_1ARG_DIRECT_FCORE,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
                _assert_sret_and_arg_slots_disjoint(asm_proc.stdout, sret_reg, "make_rect")

        for opt_flag in ("--O0", "--O2"):
            with self.subTest(opt=opt_flag, abi=HOST_NATIVE_ABI):
                asm_proc = subprocess.run(
                    [str(emitter), opt_flag, f"--abi={HOST_NATIVE_ABI}"],
                    input=SHAPE_1ARG_DIRECT_FCORE,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
                asm_path = self.work / f"shape_1arg_{opt_flag.strip('-')}.s"
                asm_path.write_text(asm_proc.stdout, encoding="utf-8")
                nat_bin = self.work / f"shape_1arg_{opt_flag.strip('-')}{EXE_SUFFIX}"
                link = run_cmd([self.cc, str(asm_path), "-o", str(nat_bin)], check=False)
                self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(nat_run.returncode, 36)


if __name__ == "__main__":
    unittest.main()
