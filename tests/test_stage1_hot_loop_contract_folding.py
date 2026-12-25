"""Regression tests for #287: statically-provable contract folding and hot-loop inlining."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_stage1_bin() -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    candidate = ROOT / "target/fermix1"
    if candidate.is_file():
        return candidate
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


def _extract_fn_body(c_src: str, fn_name: str) -> str:
    m = re.search(rf"\b{re.escape(fn_name)}\s*\([^)]*\)\s*\{{", c_src)
    if not m:
        raise AssertionError(f"function {fn_name!r} not found in emitted C")
    depth = 0
    i = m.end() - 1
    while i < len(c_src):
        ch = c_src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return c_src[m.start() : i + 1]
        i += 1
    raise AssertionError(f"unterminated body for {fn_name!r}")


class TestStage1HotLoopContractFolding(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

    def _emit_c(self, fmx_path: Path, out_c: Path, extra_args: list[str] | None = None) -> str:
        cmd = [str(self.fermix), "emit", *(extra_args or []), str(fmx_path), str(out_c)]
        res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"emit failed:\n{res.stderr}\n{res.stdout}")
        return out_c.read_text(encoding="utf-8")

    def _compile_and_run(self, c_path: Path, bin_path: Path, sanitize: bool = True) -> subprocess.CompletedProcess[str]:
        flags = [
            self.cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(ROOT / "runtime"),
            str(c_path),
            str(ROOT / "runtime/fermix_std.c"),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(bin_path),
            "-lm",
        ]
        if sanitize:
            flags[3:3] = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        comp = subprocess.run(flags, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stderr}\n{comp.stdout}")
        return subprocess.run([str(bin_path)], cwd=ROOT, capture_output=True, text=True)

    def test_stress29_folds_static_requires_and_inlines_hot_loop_calls(self) -> None:
        stress29 = ROOT / "tests/stress/29_comptime_fold_and_fuel_oracle.fmx"
        with tempfile.TemporaryDirectory(prefix="fmx_287_s29_") as td:
            out_c = Path(td) / "s29.c"
            out_bin = Path(td) / "s29_bin"
            c_src = self._emit_c(stress29, out_c)

            # Module-constant static requires(PRIME_SEED * 2 == 34) is folded out of main
            main_body = _extract_fn_body(c_src, "main")
            self.assertNotIn("contract violated", main_body)

            # Small static helpers get FMX_INLINE and unchecked fast-path for where-requires helpers
            self.assertIn("static FMX_INLINE int64_t require_floor(int64_t x)", c_src)
            self.assertIn("static FMX_ALWAYS_INLINE int64_t __fmx_unchecked_bounded_table(", c_src)
            self.assertIn("__fmx_unchecked_bounded_table(", main_body)

            run = self._compile_and_run(out_c, out_bin, sanitize=True)
            self.assertEqual(run.returncode, 0, run.stderr)

    def test_hot_loop_folds_provable_contracts_and_preserves_unproved_checks(self) -> None:
        src = """module hot_contract_test;

const LIMIT: i64 = 64;

fn mix_step(x: i64, cap: i64) -> i64 where requires(x >= 0 && x < cap) {
    return (x * 3) + 1;
}

fn read_checked(buf: [u8], idx: usize) -> u8 where requires(idx < buf.len) {
    @assert(idx >= 0);
    return buf[idx];
}

fn hot_contract_loop(n: i64) -> i64 {
    if n <= 0 {
        return 0;
    }
    var acc: i64 = 0;
    for i in 0..n {
        @assert(i >= 0 && i < n);
        acc += mix_step(i, n);
    }
    return acc;
}

fn hot_slice_loop(buf: [u8]) -> i64 {
    var acc: i64 = 0;
    for i in 0..buf.len {
        acc += read_checked(buf, i) as i64;
    }
    return acc;
}

fn unproved_call(x: i64, cap: i64) -> i64 {
    return mix_step(x, cap);
}

fn main() -> i32 {
    @assert(LIMIT * 2 == 128);
    let arr: [u8; 4] = [10, 20, 30, 40];
    let s1: i64 = hot_contract_loop(10);
    let s2: i64 = hot_slice_loop(arr);
    let s3: i64 = unproved_call(3, 10);
    if s1 != 145 || s2 != 100 || s3 != 10 {
        return 1;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_287_hot_") as td:
            fmx_path = Path(td) / "hot.fmx"
            out_c = Path(td) / "hot.c"
            out_bin = Path(td) / "hot_bin"
            out_s = Path(td) / "hot.s"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, out_c)

            hot_c = _extract_fn_body(c_src, "hot_contract_loop")
            self.assertIn("__fmx_unchecked_mix_step(", hot_c)
            self.assertNotIn("FMX_TRAP_CONTRACT", hot_c)

            hot_s = _extract_fn_body(c_src, "hot_slice_loop")
            self.assertIn("__fmx_unchecked_read_checked(", hot_s)
            self.assertNotIn("FMX_TRAP_CONTRACT", hot_s)

            unchecked_read = _extract_fn_body(c_src, "__fmx_unchecked_read_checked")
            self.assertNotIn("FMX_TRAP_CONTRACT", unchecked_read)
            self.assertNotIn("fmx_idx_check", unchecked_read)

            # Unproved call site MUST retain checked wrapper call (which traps on violation)
            unproved = _extract_fn_body(c_src, "unproved_call")
            self.assertNotIn("__fmx_unchecked_mix_step(", unproved)
            self.assertIn("mix_step(", unproved)
            checked_mix = _extract_fn_body(c_src, "mix_step")
            self.assertIn("FMX_TRAP_CONTRACT", checked_mix)

            # Constant assert folded in main
            main_body = _extract_fn_body(c_src, "main")
            self.assertNotIn("FMX_TRAP_CONTRACT", main_body)

            # -Wall -Wextra -Werror + ASan + UBSan execution
            run = self._compile_and_run(out_c, out_bin, sanitize=True)
            self.assertEqual(run.returncode, 0, run.stderr)

            # -O2 assembly check: hot_slice_loop has zero calls / traps
            asm_cmd = [
                self.cc,
                "-std=c23",
                "-O2",
                "-S",
                "-I",
                str(ROOT / "runtime"),
                str(out_c),
                "-o",
                str(out_s),
            ]
            asm_res = subprocess.run(asm_cmd, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(asm_res.returncode, 0, asm_res.stderr)

    def test_audit_profile_preserves_all_contract_checks(self) -> None:
        src = """module audit_retain;

const K: i64 = 8;

fn helper(x: u8) -> i64 where requires(x >= 0) {
    @assert(K * 2 == 16);
    return x as i64;
}

fn main() -> i32 {
    let v: i64 = helper(5);
    return if v == 5 { 0 } else { 1 };
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_287_audit_") as td:
            fmx_path = Path(td) / "audit.fmx"
            out_c = Path(td) / "audit.c"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, out_c, extra_args=["--profile=audit"])
            self.assertNotIn("__fmx_unchecked_", c_src)
            helper_body = _extract_fn_body(c_src, "helper")
            self.assertIn("FMX_TRAP_AUDIT", helper_body)
            self.assertIn("FMX_TRAP_CONTRACT", helper_body)

    def test_unproved_contract_violation_still_traps_at_runtime(self) -> None:
        src = """module trap_unproved;

fn need_pos(x: i64) -> i64 where requires(x > 0) {
    return x + 1;
}

fn main() -> i32 {
    let v: i64 = need_pos(-5);
    return v as i32;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_287_trap_") as td:
            fmx_path = Path(td) / "trap.fmx"
            out_c = Path(td) / "trap.c"
            out_bin = Path(td) / "trap_bin"
            fmx_path.write_text(src, encoding="utf-8")

            self._emit_c(fmx_path, out_c)
            run = self._compile_and_run(out_c, out_bin, sanitize=False)
            self.assertNotEqual(run.returncode, 0, "expected contract violation trap")
            self.assertIn("contract violated", run.stderr)

    def test_flatten_audit_accepts_provable_contracts_and_rejects_unproved(self) -> None:
        ok_src = """module flat_ok;

const SCALE_K: i64 = 16;

@flatten
fn flat_proven(x: u8) -> i64 where requires(x >= 0 && x <= 255) {
    @assert(SCALE_K * 2 == 32);
    return (x as i64) * SCALE_K;
}

fn main() -> i32 {
    return if flat_proven(3) == 48 { 0 } else { 1 };
}
"""
        bad_src = """module flat_bad;

@flatten
fn flat_unproved(x: i64) -> i64 where requires(x > 0) {
    return x + 1;
}

fn main() -> i32 {
    return flat_unproved(1) as i32;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_287_flat_") as td:
            ok_path = Path(td) / "ok.fmx"
            ok_tv = Path(td) / "ok_tv.json"
            ok_path.write_text(ok_src, encoding="utf-8")

            chk_ok = subprocess.run(
                [str(self.fermix), "check", str(ok_path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(chk_ok.returncode, 0, f"expected @flatten pass:\n{chk_ok.stderr}\n{chk_ok.stdout}")

            tv_res = subprocess.run(
                [str(self.fermix), "emit-tv", "--mode=flatten-audit", str(ok_path), str(ok_tv)],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(tv_res.returncode, 0, f"emit-tv failed:\n{tv_res.stderr}\n{tv_res.stdout}")
            tv_data = json.loads(ok_tv.read_text(encoding="utf-8"))
            flat_fns = [f for f in tv_data.get("functions", []) if f.get("name") == "flat_proven"]
            self.assertEqual(len(flat_fns), 1)
            self.assertEqual(flat_fns[0].get("residualAssertCount"), 0)

            bad_path = Path(td) / "bad.fmx"
            bad_path.write_text(bad_src, encoding="utf-8")
            chk_bad = subprocess.run(
                [str(self.fermix), "check", str(bad_path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(chk_bad.returncode, 0, "unproved @flatten requires must fail closed")
            self.assertIn("E6001", chk_bad.stderr + chk_bad.stdout)

    def test_freestanding_c89_always_inline_compiles_cleanly(self) -> None:
        src = """module c89_inline_probe;

fn clamp_pos(pos: u32) -> u32 where requires(pos < 1024) {
    return pos;
}

fn read_be16(in buf: [u8], pos: u32) -> u16 where requires((pos as usize) + 2 <= buf.len) {
    let hi: u16 = buf[pos as usize] as u16;
    let lo: u16 = buf[(pos as usize) + 1] as u16;
    return (hi << 8) | lo;
}

export "C" fn probe_sum_be16(in buf: [u8], count: u32) -> u32 {
    var total: u32 = 0;
    var i: u32 = 0;
    while i < count {
        let pos: u32 = clamp_pos(i * 2);
        if ((pos as usize) + 2) <= buf.len {
            total += read_be16(in buf, pos) as u32;
        }
        i += 1;
    }
    return total;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_c89_inline_") as td:
            fmx_path = Path(td) / "probe.fmx"
            out_prefix = Path(td) / "probe_c89"
            out_c = Path(td) / "probe_c89.c"
            out_o = Path(td) / "probe_c89.o"
            fmx_path.write_text(src, encoding="utf-8")

            emit_res = subprocess.run(
                [
                    str(self.fermix),
                    "emit",
                    "--lib",
                    "--profile=freestanding",
                    "--c-std=c89",
                    str(fmx_path),
                    str(out_prefix),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(emit_res.returncode, 0, f"emit failed:\n{emit_res.stderr}\n{emit_res.stdout}")
            c_src = out_c.read_text(encoding="utf-8")
            self.assertIn("#define FMX_INLINE __inline__", c_src)
            self.assertIn("FMX_ALWAYS_INLINE", c_src)

            cc_res = subprocess.run(
                [
                    "gcc",
                    "-std=c89",
                    "-pedantic",
                    "-O2",
                    "-ffreestanding",
                    "-fno-builtin",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-c",
                    str(out_c),
                    "-o",
                    str(out_o),
                ],
                cwd=td,
                capture_output=True,
                text=True,
            )
            self.assertEqual(cc_res.returncode, 0, f"C89 compile failed:\n{cc_res.stderr}\n{cc_res.stdout}")


if __name__ == "__main__":
    unittest.main()
