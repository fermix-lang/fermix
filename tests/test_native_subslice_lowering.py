"""Contract and differential parity tests for native backend `a[lo..hi]` subslice lowering.

Verifies that `backends/native/native_core.fmx` lowers subslice expressions
(`a[lo..hi]`, `a[..hi]`, `a[lo..]`, `a[..]`) on fixed arrays `[T; N]` and
slices `[T]` to `(ptr + lo * elem_size, hi - lo)` with explicit bounds/order
trap guards matching C23 `fmx_subslice_off`:
  * `lo < 0`, `lo > hi`, or `(uint64_t)hi > (uint64_t)len` traps (non-zero exit).
  * Empty slice `lo == hi` with `0 <= lo <= len` succeeds with `len == 0`.
  * Resulting subslices support `.len`, indexing, nested subslicing, passing to
    callees expecting `[T]`, and mutation through mutable / `inout` slices.
  * SysV (`--abi=sysv`) assembly emits clean bounds guards and offset math
    under both `--O0` and `--O2`.
"""

from __future__ import annotations

import os
import platform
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
IS_WIN_X86_64 = os.name == "nt" and platform.machine() in ("x86_64", "AMD64")
WIN_STACK_BYTES = 16 * 1024 * 1024
WIN_ASM_LINK_FLAGS = ["--target=x86_64-pc-windows-msvc", "-fuse-ld=lld", "-llegacy_stdio_definitions"]


def _stage_emit_arg(path: Path) -> str:
    """Use a repo-relative ASCII path on Windows when possible (narrow ACP fopen)."""
    if os.name == "nt":
        try:
            return path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        except ValueError:
            pass
    return str(path)


def _win_cc_flags() -> tuple[list[str], list[str]]:
    if os.name != "nt":
        return [], []
    return ["-D_CRT_SECURE_NO_WARNINGS", f"-Wl,/stack:{WIN_STACK_BYTES}"], ["-Wno-parentheses-equality"]


ARRAY_AND_SLICE_SUBSLICE_SRC = """\
fn sum_slice(s: [i64]) -> i64 {
    var total: i64 = 0;
    var i: i64 = 0;
    while i < s.len as i64 {
        total = total + s[i];
        i = i + 1;
    }
    return total;
}

fn slice_window_sum(s: [i64], lo: i64, hi: i64) -> i64 {
    let sub: [i64] = s[lo..hi];
    return sum_slice(sub) * 10 + (sub.len as i64);
}

fn nested_from_param(s: [i64]) -> i64 {
    let a: [i64] = s[1..5];
    let b: [i64] = a[1..3];
    return sum_slice(b) + b[0];
}

fn open_ended_from_param(s: [i64]) -> i64 {
    let head: [i64] = s[..2];
    let tail: [i64] = s[3..];
    let full: [i64] = s[..];
    return sum_slice(head) + sum_slice(tail) + sum_slice(full);
}

fn main() -> i32 {
    var arr: [i64; 6] = [1, 2, 3, 4, 5, 6];
    let s1: [i64] = arr[1..5];
    if (s1.len as i64) != 4 { return 1; }
    if s1[0] != 2 || s1[3] != 5 { return 2; }

    let s2: [i64] = s1[1..3];
    if (s2.len as i64) != 2 { return 3; }
    if s2[0] != 3 || s2[1] != 4 { return 4; }

    // Empty slices (valid, len == 0, no trap).
    let empty_mid: [i64] = arr[2..2];
    if (empty_mid.len as i64) != 0 || sum_slice(empty_mid) != 0 { return 6; }
    let empty_end: [i64] = arr[6..6];
    if (empty_end.len as i64) != 0 || sum_slice(empty_end) != 0 { return 7; }
    let empty_param: [i64] = s1[4..4];
    if (empty_param.len as i64) != 0 || sum_slice(empty_param) != 0 { return 8; }
    let empty_of_empty: [i64] = empty_mid[0..0];
    if (empty_of_empty.len as i64) != 0 || sum_slice(empty_of_empty) != 0 { return 9; }

    // Open-ended ranges on fixed array and slice parameter.
    let head: [i64] = arr[..3];
    if (head.len as i64) != 3 || sum_slice(head) != 6 { return 10; }
    let tail: [i64] = arr[4..];
    if (tail.len as i64) != 2 || sum_slice(tail) != 11 { return 11; }
    let full: [i64] = arr[..];
    if (full.len as i64) != 6 || sum_slice(full) != 21 { return 12; }
    if open_ended_from_param(full) != (3 + 15 + 21) { return 13; }

    // Passing subslice directly to callee expecting [i64].
    if sum_slice(arr[2..5]) != 12 { return 14; }
    if slice_window_sum(full, 1, 4) != 93 { return 15; }
    if nested_from_param(full) != 10 { return 16; }

    // Dynamic bounds computed from expressions.
    let lo: i64 = 1;
    let hi: i64 = 4;
    let dyn_sub: [i64] = arr[lo + 0..hi + 1];
    if (dyn_sub.len as i64) != 4 || sum_slice(dyn_sub) != 14 { return 19; }

    return 42;
}
"""

CHAINED_SUBSLICE_NATIVE_SRC = """\
fn sum_slice(s: [i64]) -> i64 {
    var total: i64 = 0;
    var i: i64 = 0;
    while i < s.len as i64 {
        total = total + s[i];
        i = i + 1;
    }
    return total;
}

fn main() -> i32 {
    var arr: [i64; 6] = [1, 2, 3, 4, 5, 6];
    let chained: [i64] = arr[1..5][1..3];
    if (chained.len as i64) != 2 || chained[0] != 3 || chained[1] != 4 { return 1; }
    if (arr[1..4].len as i64) != 3 { return 2; }
    if arr[2..5][0] != 3 || arr[2..5][2] != 5 { return 3; }
    if sum_slice(arr[1..5][1..3]) != 7 { return 4; }
    return 0;
}
"""

MUTABLE_AND_INOUT_SUBSLICE_SRC = """\
fn bump_first(inout s: [i64], delta: i64) {
    s[0] = s[0] + delta;
}

fn overwrite_second(inout s: [i64], val: i64) {
    s[1] = val;
}

fn main() -> i32 {
    var arr: [i64; 5] = [10, 20, 30, 40, 50];
    var sub: [i64] = arr[1..4];
    sub[0] = 25;
    bump_first(inout sub, 5);
    overwrite_second(inout sub, 99);
    // Expected arr: [10, 30, 99, 40, 50] -> sum = 229
    let sum: i64 = arr[0] + arr[1] + arr[2] + arr[3] + arr[4];
    if arr[1] != 30 { return 1; }
    if arr[2] != 99 { return 2; }
    if sub[0] != 30 || sub[1] != 99 || sub[2] != 40 { return 3; }
    if sum != 229 { return 4; }
    return 0;
}
"""

NARROW_ELEM_SLICE_SRC = """\
fn sub_u8_sum(s: [u8], lo: i64, hi: i64) -> i64 {
    let sub: [u8] = s[lo..hi];
    var acc: i64 = 0;
    var i: i64 = 0;
    while i < sub.len as i64 {
        acc = acc + (sub[i] as i64);
        i = i + 1;
    }
    return acc * 10 + (sub.len as i64);
}

fn sub_i32_sum(s: [i32], lo: i64, hi: i64) -> i64 {
    let sub: [i32] = s[lo..hi];
    var acc: i64 = 0;
    var i: i64 = 0;
    while i < sub.len as i64 {
        acc = acc + (sub[i] as i64);
        i = i + 1;
    }
    return acc;
}

fn main() -> i32 {
    let raw: [u8] = "abcdef";
    let u8_res: i64 = sub_u8_sum(raw, 1, 4);
    // b(98) + c(99) + d(100) = 297, len = 3 -> 2973
    if u8_res != 2973 { return 1; }
    let u8_empty: i64 = sub_u8_sum(raw, 6, 6);
    if u8_empty != 0 { return 2; }
    return 0;
}
"""

TRAP_REVERSED_ARRAY_SRC = """\
fn main() -> i32 {
    let a: [i64; 5] = [1, 2, 3, 4, 5];
    let lo: i64 = 3;
    let hi: i64 = 2;
    let s: [i64] = a[lo..hi];
    if (s.len as i64) > 0 { return s[0] as i32; }
    return s.len as i32;
}
"""

TRAP_OOB_HI_ARRAY_SRC = """\
fn main() -> i32 {
    let a: [i64; 5] = [1, 2, 3, 4, 5];
    let lo: i64 = 1;
    let hi: i64 = 6;
    let s: [i64] = a[lo..hi];
    if (s.len as i64) > 0 { return s[0] as i32; }
    return s.len as i32;
}
"""

TRAP_NEG_LO_ARRAY_SRC = """\
fn main() -> i32 {
    let a: [i64; 5] = [1, 2, 3, 4, 5];
    let lo: i64 = -1;
    let hi: i64 = 2;
    let s: [i64] = a[lo..hi];
    if (s.len as i64) > 0 { return s[0] as i32; }
    return s.len as i32;
}
"""

TRAP_REVERSED_SLICE_SRC = """\
fn take(s: [i64], lo: i64, hi: i64) -> i32 {
    let t: [i64] = s[lo..hi];
    if (t.len as i64) > 0 { return t[0] as i32; }
    return t.len as i32;
}

fn main() -> i32 {
    let a: [i64; 5] = [1, 2, 3, 4, 5];
    return take(a[..], 4, 2);
}
"""

TRAP_OOB_HI_SLICE_SRC = """\
fn take(s: [i64], lo: i64, hi: i64) -> i32 {
    let t: [i64] = s[lo..hi];
    if (t.len as i64) > 0 { return t[0] as i32; }
    return t.len as i32;
}

fn main() -> i32 {
    let a: [i64; 5] = [1, 2, 3, 4, 5];
    return take(a[1..4], 0, 4);
}
"""

TRAP_NEG_LO_SLICE_SRC = """\
fn take(s: [i64], lo: i64, hi: i64) -> i32 {
    let t: [i64] = s[lo..hi];
    if (t.len as i64) > 0 { return t[0] as i32; }
    return t.len as i32;
}

fn main() -> i32 {
    let a: [i64; 5] = [1, 2, 3, 4, 5];
    return take(a[..], -2, 2);
}
"""

TRAP_NEG_HI_OPEN_LO_SRC = """\
fn take(s: [i64], hi: i64) -> i32 {
    let t: [i64] = s[..hi];
    if (t.len as i64) > 0 { return t[0] as i32; }
    return t.len as i32;
}

fn main() -> i32 {
    let a: [i64; 5] = [1, 2, 3, 4, 5];
    return take(a[..], -1);
}
"""

TRAP_EMPTY_PAST_END_SRC = """\
fn main() -> i32 {
    let a: [i64; 5] = [1, 2, 3, 4, 5];
    let idx: i64 = 6;
    let s: [i64] = a[idx..idx];
    if (s.len as i64) > 0 { return s[0] as i32; }
    return s.len as i32;
}
"""


class TestNativeSubsliceLowering(Stage1TestCase):
    work_prefix = "fmx_subslice_"
    detect_c_std = True
    _native_emitter: Path | None = None

    def _stage_rel_file(self, rel_name: str, content: str) -> Path:
        """Write a file under REPO_ROOT with a relative ASCII path on Windows."""
        if os.name == "nt":
            rel_dir = REPO_ROOT / f"_tmp_fmx_subslice_{os.getpid()}"
            rel_dir.mkdir(exist_ok=True)
            path = rel_dir / rel_name
            self.addCleanup(lambda d=rel_dir: d.rmdir() if d.is_dir() and not any(d.iterdir()) else None)
            self.addCleanup(lambda p=path: p.unlink(missing_ok=True))
            path.write_text(content, encoding="utf-8")
            return path
        return self.write_file(rel_name, content)

    def _emit_with_stage1(self, args: list[str], out_path: Path) -> Path:
        """Invoke stage1 using relative ASCII paths on Windows when required."""
        win_tmp: Path | None = None
        dst_arg = str(out_path)
        if os.name == "nt":
            win_tmp = REPO_ROOT / f"_tmp_fmx_out_{os.getpid()}_{uuid.uuid4().hex[:8]}{out_path.suffix}"
            dst_arg = win_tmp.name
        try:
            res = run_cmd([str(self.stage1), *args, dst_arg])
            self.assertEqual(res.returncode, 0, f"stage1 {args} failed:\n{res.stderr}\n{res.stdout}")
            if win_tmp is not None:
                out_path.write_bytes(win_tmp.read_bytes())
        finally:
            if win_tmp is not None and win_tmp.exists():
                win_tmp.unlink()
        return out_path

    def _get_native_emitter(self) -> Path:
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        emit_c = self.work / "fcore_to_x86_64.c"
        self._emit_with_stage1(["emit", _stage_emit_arg(NATIVE_EMITTER_FMX)], emit_c)
        exe = self.work / f"fcore_to_x86_64{EXE_SUFFIX}"
        win_pre, win_suf = _win_cc_flags()
        cmd = [
            self.cc,
            "-pipe",
            self.c_std,
            "-O2",
            *win_pre,
            f"-I{RUNTIME_DIR}",
            str(emit_c),
            str(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(exe),
            *win_suf,
        ]
        res = run_cmd(cmd)
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._native_emitter = exe
        return exe

    def _emit_fcore(self, src_path: Path, stem: str) -> str:
        fcore = self.work / f"{stem}.fcore"
        self._emit_with_stage1(["emit-fcore-v2", _stage_emit_arg(src_path)], fcore)
        return fcore.read_text(encoding="utf-8")

    def _compile_and_run_c23(self, src_path: Path, stem: str) -> subprocess.CompletedProcess[str]:
        c_out = self.work / f"{stem}.c"
        self._emit_with_stage1(["emit", _stage_emit_arg(src_path)], c_out)
        c_bin = self.work / f"{stem}_c23{EXE_SUFFIX}"
        win_pre, win_suf = _win_cc_flags()
        cmd = [
            self.cc,
            "-pipe",
            self.c_std,
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            *win_pre,
            f"-I{RUNTIME_DIR}",
            str(c_out),
            str(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(c_bin),
            *win_suf,
        ]
        comp = run_cmd(cmd)
        self.assertEqual(comp.returncode, 0, f"C23 compile failed for {stem}:\n{comp.stderr}\n{comp.stdout}")
        return subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)

    def _run_native(self, fcore_text: str, stem: str, opt_flag: str) -> subprocess.CompletedProcess[str]:
        emitter = self._get_native_emitter()
        abi_flag = "--abi=win64" if IS_WIN_X86_64 else "--abi=sysv"
        asm_proc = subprocess.run(
            [str(emitter), opt_flag, abi_flag],
            input=fcore_text,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            asm_proc.returncode,
            0,
            f"native emit failed ({stem} {opt_flag} {abi_flag}):\n{asm_proc.stderr}\n{asm_proc.stdout}",
        )
        asm_path = self.work / f"{stem}_{opt_flag.strip('-')}.s"
        asm_path.write_text(asm_proc.stdout, encoding="utf-8")
        nat_bin = self.work / f"{stem}_{opt_flag.strip('-')}{EXE_SUFFIX}"
        link_flags = WIN_ASM_LINK_FLAGS if IS_WIN_X86_64 else []
        link = run_cmd([self.cc, "-pipe", *link_flags, str(asm_path), "-o", str(nat_bin)])
        self.assertEqual(link.returncode, 0, f"native link failed ({stem} {opt_flag}):\n{link.stderr}\n{link.stdout}")
        return subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)

    def _assert_positive_parity(self, stem: str, source: str, expected_rc: int) -> None:
        src_path = self._stage_rel_file(f"{stem}.fmx", source)
        c_run = self._compile_and_run_c23(src_path, stem)
        self.assertEqual(
            c_run.returncode,
            expected_rc,
            f"{stem} C23 rc={c_run.returncode} != {expected_rc}\nstderr={c_run.stderr}",
        )

        fcore_text = self._emit_fcore(src_path, stem)
        self._assert_sysv_asm_guards(fcore_text, stem)

        if not (IS_LINUX_X86_64 or IS_WIN_X86_64):
            self.skipTest("Native x86-64 execution requires Linux or Windows x86_64")

        for opt_flag in ("--O0", "--O2"):
            with self.subTest(stem=stem, opt=opt_flag):
                nat_run = self._run_native(fcore_text, stem, opt_flag)
                self.assertEqual(
                    nat_run.returncode,
                    c_run.returncode,
                    f"{stem} native {opt_flag} rc={nat_run.returncode} != C23 rc={c_run.returncode}",
                )

    def _assert_trap_parity(self, stem: str, source: str) -> None:
        src_path = self._stage_rel_file(f"{stem}.fmx", source)
        c_run = self._compile_and_run_c23(src_path, stem)
        self.assertNotEqual(c_run.returncode, 0, f"{stem} C23 unexpectedly succeeded with rc=0")

        fcore_text = self._emit_fcore(src_path, stem)
        self._assert_sysv_asm_guards(fcore_text, stem)

        if not (IS_LINUX_X86_64 or IS_WIN_X86_64):
            self.skipTest("Native x86-64 execution requires Linux or Windows x86_64")

        for opt_flag in ("--O0", "--O2"):
            with self.subTest(stem=stem, opt=opt_flag):
                nat_run = self._run_native(fcore_text, stem, opt_flag)
                self.assertNotEqual(
                    nat_run.returncode,
                    0,
                    f"{stem} native {opt_flag} unexpectedly succeeded with rc=0 (expected trap)",
                )

    def _assert_sysv_asm_guards(self, fcore_text: str, stem: str) -> None:
        emitter = self._get_native_emitter()
        for opt_flag in ("--O0", "--O2"):
            with self.subTest(stem=stem, sysv_opt=opt_flag):
                asm_proc = subprocess.run(
                    [str(emitter), opt_flag, "--abi=sysv"],
                    input=fcore_text,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    asm_proc.returncode,
                    0,
                    f"SysV asm emit failed ({stem} {opt_flag}):\n{asm_proc.stderr}\n{asm_proc.stdout}",
                )
                asm = asm_proc.stdout
                self.assertIn("ud2", asm, f"{stem} ({opt_flag}) SysV asm missing trap `ud2`")
                self.assertIn("cmpq", asm, f"{stem} ({opt_flag}) SysV asm missing bounds `cmpq`")
                self.assertIn("jl", asm, f"{stem} ({opt_flag}) SysV asm missing signed lower/order `jl`")
                self.assertIn("ja", asm, f"{stem} ({opt_flag}) SysV asm missing unsigned upper `ja`")
                self.assertIn("subq", asm, f"{stem} ({opt_flag}) SysV asm missing `hi - lo` subtraction")

    def test_array_and_slice_subslice_parity(self) -> None:
        self._assert_positive_parity("arr_slice_subslice", ARRAY_AND_SLICE_SUBSLICE_SRC, expected_rc=42)

    def test_chained_subslice_native_execution(self) -> None:
        src_path = self._stage_rel_file("chained_subslice.fmx", CHAINED_SUBSLICE_NATIVE_SRC)
        fcore_text = self._emit_fcore(src_path, "chained_subslice")
        self._assert_sysv_asm_guards(fcore_text, "chained_subslice")
        if not (IS_LINUX_X86_64 or IS_WIN_X86_64):
            self.skipTest("Native x86-64 execution requires Linux or Windows x86_64")
        for opt_flag in ("--O0", "--O2"):
            with self.subTest(opt=opt_flag):
                nat_run = self._run_native(fcore_text, "chained_subslice", opt_flag)
                self.assertEqual(nat_run.returncode, 0, f"chained native {opt_flag} rc={nat_run.returncode}")

    def test_mutable_and_inout_subslice_parity(self) -> None:
        self._assert_positive_parity("mut_inout_subslice", MUTABLE_AND_INOUT_SUBSLICE_SRC, expected_rc=0)

    def test_sysv_asm_elem_scaling(self) -> None:
        src_path = self._stage_rel_file("narrow_u8.fmx", NARROW_ELEM_SLICE_SRC)
        fcore_text = self._emit_fcore(src_path, "narrow_u8")
        self._assert_sysv_asm_guards(fcore_text, "narrow_u8")

        # Fixed i64 array subslice must scale lo by element size 8 (imulq $8 or shlq $3).
        arr_src = self._stage_rel_file("scale_i64.fmx", ARRAY_AND_SLICE_SUBSLICE_SRC)
        arr_fcore = self._emit_fcore(arr_src, "scale_i64")
        emitter = self._get_native_emitter()
        asm_proc = subprocess.run(
            [str(emitter), "--O0", "--abi=sysv"],
            input=arr_fcore,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
        self.assertIn("imulq $8, %rcx", asm_proc.stdout)

    def test_trap_reversed_bounds_array(self) -> None:
        self._assert_trap_parity("trap_rev_arr", TRAP_REVERSED_ARRAY_SRC)

    def test_trap_oob_hi_array(self) -> None:
        self._assert_trap_parity("trap_oob_hi_arr", TRAP_OOB_HI_ARRAY_SRC)

    def test_trap_neg_lo_array(self) -> None:
        self._assert_trap_parity("trap_neg_lo_arr", TRAP_NEG_LO_ARRAY_SRC)

    def test_trap_reversed_bounds_slice(self) -> None:
        self._assert_trap_parity("trap_rev_slice", TRAP_REVERSED_SLICE_SRC)

    def test_trap_oob_hi_slice(self) -> None:
        self._assert_trap_parity("trap_oob_hi_slice", TRAP_OOB_HI_SLICE_SRC)

    def test_trap_neg_lo_slice(self) -> None:
        self._assert_trap_parity("trap_neg_lo_slice", TRAP_NEG_LO_SLICE_SRC)

    def test_trap_neg_hi_open_lo(self) -> None:
        self._assert_trap_parity("trap_neg_hi_open_lo", TRAP_NEG_HI_OPEN_LO_SRC)

    def test_trap_empty_past_end(self) -> None:
        self._assert_trap_parity("trap_empty_past_end", TRAP_EMPTY_PAST_END_SRC)


if __name__ == "__main__":
    unittest.main()
