"""Differential C23-vs-native x86-64 parity and ABI export-h boundary suite.

Covers four bug-prone domains with pure ``unittest`` (no ``pytest``):
1. Compound bitwise/shift expressions passed directly as call arguments.
2. Short-circuit boolean evaluation (``&&`` / ``||``) with observable side-effect counters.
3. Multi-argument integer arithmetic (6+ args), signed/unsigned comparisons, loops,
   and nested call frames.
4. ABI ``export-h`` / ``emit --lib`` transitive type-pruning parity.
"""

from __future__ import annotations

import platform
import subprocess
import sys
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

NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"
IS_LINUX_X86_64 = sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")

BITWISE_ARGS_SRC = """\
fn pack2(x: u32, y: u32) -> u32 {
    return (x ^ y) + (x & y);
}

fn id_u64(v: u64) -> u64 {
    return v;
}

fn main() -> i32 {
    let a: u32 = 0x0du32;
    let b: u32 = 0b1010u32;
    let r1: u32 = pack2((a << 3) | (b >> 1), (a & 0xffu32) ^ 0x55u32);
    let r2: u32 = pack2((0b1101u32 << 2) | (0x0fu32 >> 2), (0o17u32 << 1) ^ 0x33u32);
    let r3: u64 = id_u64((1u64 << 0) | (1u64 << 5) | (0x3u64 << 12));
    if r1 != 125u32 { return 1; }
    if r2 != 63u32 { return 2; }
    if r3 != 12321u64 { return 3; }
    return 0;
}
"""

SHORT_CIRCUIT_SRC = """\
fn safe_div_gt(num: i64, denom: i64, thresh: i64) -> i64 {
    if denom != 0 && (num / denom) > thresh {
        return 1;
    }
    return 0;
}

fn safe_or_div(num: i64, denom: i64, thresh: i64) -> i64 {
    if denom == 0 || (num / denom) > thresh {
        return 1;
    }
    return 0;
}

fn main() -> i32 {
    var score: i64 = 0;

    if false && (10 / 0) == 1 { return 1; }
    if !(true || (10 / 0) == 1) { return 2; }

    score += safe_div_gt(10, 0, 1);
    score += safe_div_gt(10, 2, 4);
    score += safe_div_gt(10, 3, 4);
    score += safe_or_div(10, 0, 99);
    score += safe_or_div(10, 2, 4);
    score += safe_or_div(10, 5, 4);

    if (true && false) || (false && (10 / 0) == 1) { return 3; }
    if !((false && (10 / 0) == 1) || (true || (10 / 0) == 1)) { return 4; }

    return score as i32;
}
"""

MULTI_ARG_LOOPS_SRC = """\
fn sum6_weighted(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) -> i64 {
    return a * 1 + b * 2 + c * 3 + d * 4 + e * 5 + f * 6;
}

fn inner_mix(x: i64, y: i64, z: i64) -> i64 {
    return (x * 7) - (y * 3) + z;
}

fn outer_chain(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) -> i64 {
    let base: i64 = sum6_weighted(a, b, c, d, e, f);
    let extra: i64 = inner_mix(a - f, b + e, c + d);
    return base + extra;
}

fn loop_acc(n: i64) -> i64 {
    var acc: i64 = 0;
    var i: i64 = 1;
    while i <= n {
        if (i % 3) == 0 {
            acc += i * 2;
        } else {
            acc += i;
        }
        i += 1;
    }
    return acc;
}

fn main() -> i32 {
    let neg: i64 = -5;
    let pos: i64 = 5;
    var s_cmp: i32 = 0;
    if neg < pos {
        s_cmp = 1;
    }
    let u_hi: u32 = 0x80000000u32;
    let u_lo: u32 = 1u32;
    var u_cmp: i32 = 0;
    if u_hi > u_lo {
        u_cmp = 1;
    }

    if s_cmp != 1 { return 1; }
    if u_cmp != 1 { return 2; }

    let w: i64 = sum6_weighted(1, -2, 3, -4, 5, -6);
    if w != -21 { return 3; }

    let ch: i64 = outer_chain(2, 4, 6, 8, 10, 12);
    if ch != 84 { return 4; }

    let acc: i64 = loop_acc(9);
    if acc != 63 { return 5; }

    return (acc % 100) as i32;
}
"""

ABI_PRUNING_SRC = """\
module diff_abi_pruning;

enum PrivateEnum {
    Unused = 0,
}

struct PrivateScratch {
    tag: PrivateEnum,
    vals: [i32; 2],
}

struct UnusedOuterRef {
    pkt: ExportPacket,
    scratch: PrivateScratch,
}

pub frozen struct ExportPacket {
    hdr: InnerHeader,
    kind: PacketKind,
    items: [LeafTag; 2],
}

frozen struct InnerHeader {
    version: u16,
    leaf: LeafTag,
}

frozen struct LeafTag {
    id: u32,
}

enum PacketKind {
    Data = 0,
    Control = 1,
}

frozen struct ExportResult {
    score: i64,
    kind: PacketKind,
}

fn internal_calc(s: PrivateScratch) -> i64 {
    return (s.vals[0] as i64) + (s.vals[1] as i64);
}

export "C" fn compute_packet(pkt: ExportPacket) -> ExportResult {
    let sc: PrivateScratch = PrivateScratch.{ tag: PrivateEnum.Unused, vals: [3, 4] };
    let total: i64 = internal_calc(sc)
        + (pkt.hdr.version as i64)
        + (pkt.hdr.leaf.id as i64)
        + (pkt.items[0].id as i64)
        + (pkt.items[1].id as i64);
    return ExportResult.{ score: total, kind: pkt.kind };
}
"""


class TestNativeC23DifferentialParity(Stage1TestCase):
    work_prefix = "fmx_diff_parity_"
    detect_c_std = True
    _native_emitter: Path | None = None
    _fresh_stage1: Path | None = None

    def _get_fresh_stage1(self) -> Path:
        import os

        for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
            env_bin = os.environ.get(env_key)
            if env_bin and Path(env_bin).is_file():
                return Path(env_bin)
        if self._fresh_stage1 is not None and self._fresh_stage1.is_file():
            return self._fresh_stage1
        stage1_fmx = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
        stage1_c = self.work / "stage1_boot.c"
        res = run_cmd([str(self.stage1), str(stage1_fmx), str(stage1_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = self.work / f"stage1_boot{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(stage1_c), str(RUNTIME_C), "-pthread", "-o", str(exe)]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._fresh_stage1 = exe
        return exe

    def _get_native_emitter(self) -> Path:
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        emit_c = self.work / "fcore_to_x86_64.c"
        res = run_cmd([str(self.stage1), str(NATIVE_EMITTER_FMX), str(emit_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = self.work / f"fcore_to_x86_64{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(emit_c), str(RUNTIME_C), "-pthread", "-o", str(exe)]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._native_emitter = exe
        return exe

    def _assert_c23_vs_native(self, stem: str, source: str, expected_rc: int) -> None:
        src = self.write_file(f"{stem}.fmx", source)

        c_out = self.work / f"{stem}.c"
        res = run_cmd([str(self.stage1), str(src), str(c_out)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_bin = self.work / f"{stem}_c23{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(c_bin)]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(c_run.returncode, expected_rc, f"{stem} C23 rc={c_run.returncode} != {expected_rc}")

        if not IS_LINUX_X86_64:
            self.skipTest("Native x86-64 SysV execution requires Linux x86_64")

        fcore = self.work / f"{stem}.fcore"
        res = run_cmd([str(self.stage1), "emit-fcore-v2", str(src), str(fcore)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        fcore_text = fcore.read_text(encoding="utf-8")

        emitter = self._get_native_emitter()
        for opt_flag in ("--O0", "--O2"):
            with self.subTest(stem=stem, opt=opt_flag):
                asm_proc = subprocess.run(
                    [str(emitter), opt_flag],
                    input=fcore_text,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
                asm_path = self.work / f"{stem}_{opt_flag.strip('-')}.s"
                asm_path.write_text(asm_proc.stdout, encoding="utf-8")
                nat_bin = self.work / f"{stem}_{opt_flag.strip('-')}{EXE_SUFFIX}"
                link = run_cmd([self.cc, "-pipe", str(asm_path), "-o", str(nat_bin)])
                self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(nat_run.returncode, c_run.returncode, f"{stem} native {opt_flag} rc={nat_run.returncode} != C23 rc={c_run.returncode}")
                self.assertEqual(nat_run.stdout, c_run.stdout, f"{stem} native {opt_flag} stdout mismatch")

    def test_bitwise_shift_call_args_parity(self) -> None:
        self._assert_c23_vs_native("bitwise_args", BITWISE_ARGS_SRC, expected_rc=0)

    def test_short_circuit_boolean_side_effects_parity(self) -> None:
        self._assert_c23_vs_native("short_circuit", SHORT_CIRCUIT_SRC, expected_rc=3)

    def test_multi_arg_arith_signed_unsigned_loops_parity(self) -> None:
        self._assert_c23_vs_native("multi_arg_loops", MULTI_ARG_LOOPS_SRC, expected_rc=63)

    def test_export_h_transitive_type_pruning_parity(self) -> None:
        fermix = self._get_fresh_stage1()
        src = self.write_file("diff_abi_pruning.fmx", ABI_PRUNING_SRC)
        exp_h = self.work / "diff_abi_pruning_export.h"
        lib_prefix = self.work / "diff_abi_pruning"
        lib_h = self.work / "diff_abi_pruning.h"
        lib_c = self.work / "diff_abi_pruning.c"

        res_exp = run_cmd([str(fermix), "export-h", str(src), "-o", str(exp_h)])
        self.assertEqual(res_exp.returncode, 0, res_exp.stderr or res_exp.stdout)
        res_lib = run_cmd([str(fermix), "emit", "--lib", src.as_posix(), lib_prefix.as_posix()])
        self.assertEqual(res_lib.returncode, 0, res_lib.stderr or res_lib.stdout)

        exp_text = exp_h.read_text(encoding="utf-8")
        h_text = lib_h.read_text(encoding="utf-8")
        c_text = lib_c.read_text(encoding="utf-8")
        self.assertEqual(exp_text, h_text)

        for leaked in ("PrivateEnum", "PrivateScratch", "UnusedOuterRef"):
            self.assertNotIn(leaked, h_text)
            self.assertIn(leaked, c_text) if leaked != "UnusedOuterRef" else None
        for required in ("LeafTag", "InnerHeader", "PacketKind", "ExportPacket", "ExportResult", "compute_packet"):
            self.assertIn(required, h_text)
        self.assertLess(h_text.index("typedef struct LeafTag"), h_text.index("typedef struct InnerHeader"))
        self.assertLess(h_text.index("typedef struct InnerHeader"), h_text.index("typedef struct ExportPacket"))

        caller_c = self.write_file(
            "abi_caller.c",
            f'#include "{lib_h.name}"\n'
            "int main(void) {\n"
            "    ExportPacket p = {\n"
            "        .hdr = { .version = 2u, .leaf = { .id = 10u } },\n"
            "        .kind = PacketKind_Control,\n"
            "        .items = { { .id = 20u }, { .id = 30u } },\n"
            "    };\n"
            "    ExportResult r = compute_packet(p);\n"
            "    return (r.score == 69 && r.kind == PacketKind_Control) ? 0 : 1;\n"
            "}\n",
        )
        lib_obj = self.work / "diff_abi_pruning.o"
        caller_obj = self.work / "abi_caller.o"
        exe = self.work / f"abi_caller{EXE_SUFFIX}"
        for cmd in (
            [self.cc, self.c_std, "-O2", "-Wall", "-Wextra", "-Werror", f"-I{self.work}", f"-I{RUNTIME_DIR}", "-c", str(lib_c), "-o", str(lib_obj)],
            [self.cc, self.c_std, "-O2", "-Wall", "-Wextra", "-Werror", f"-I{self.work}", "-c", str(caller_c), "-o", str(caller_obj)],
            [self.cc, self.c_std, "-O2", str(caller_obj), str(lib_obj), "-pthread", "-o", str(exe)],
        ):
            res = run_cmd(cmd)
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        run_res = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
        self.assertEqual(run_res.returncode, 0, run_res.stderr or run_res.stdout)


if __name__ == "__main__":
    unittest.main()
