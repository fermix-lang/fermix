"""Contract and parity tests for native backend match-arm binder scoping.

Verifies that `backends/native/native_core.fmx` properly scopes symbol bindings
inside statement blocks (`parse_stmt_block`) and resolves shadowed symbols from
innermost to outermost (`find_sym`):
1. Reusing binder name `v` across two arms of the same `match`
   (`FloatPayloadEnum.F64(v)` and `FloatPayloadEnum.F32(v)`), exercising both
   branches with distinct payload types (`f64` vs `f32`).
2. Reusing binder name `v` across two separate `match` statements in the same
   function (`ResultU64Err.Ok(v)` then `FloatPayloadEnum.F64(v)` then
   `LargeShapeEnum.Rect(w, h)` -> `rc = 75`, plus alternate arm combination).
3. Inner `let v` shadowing an outer `let v` inside nested blocks and `match`
   arms, preserving the outer `v` after block exit.
4. Differential parity between C23 reference execution and `backends/native`
   (`--O0` and `--O2`) on Win64 (runtime execution) and SysV (`--abi=sysv`
   assembly slot-isolation check + Linux x86-64 runtime execution).
"""

from __future__ import annotations

import os
import platform
import re
import shutil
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

STAGE1_FMX = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"
IS_LINUX_X86_64 = sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")
IS_WIN_X86_64 = os.name == "nt" and platform.machine() in ("x86_64", "AMD64")
WIN_STACK_BYTES = 16 * 1024 * 1024
WIN_ASM_LINK_FLAGS = ["--target=x86_64-pc-windows-msvc", "-fuse-ld=lld", "-llegacy_stdio_definitions"]

SAME_MATCH_REUSE_V_SRC = """\
enum FloatPayloadEnum {
    F64(f64),
    F32(f32),
}

fn eval_float_enum(x: FloatPayloadEnum) -> i64 {
    var out: i64 = 0;
    match x {
        FloatPayloadEnum.F64(v) => { out += (v as i64) * 2; }
        FloatPayloadEnum.F32(v) => { out += (v as i64) + 100; }
    }
    return out;
}

fn main() -> i32 {
    let a: i64 = eval_float_enum(FloatPayloadEnum.F64(7.5));
    let b: i64 = eval_float_enum(FloatPayloadEnum.F32(9.25));
    // (7 * 2) + (9 + 100) = 14 + 109 = 123
    return (a + b) as i32;
}
"""

SEPARATE_MATCHES_REUSE_V_SRC = """\
enum ResultU64Err {
    Ok(u64),
    Err(i32),
}

enum FloatPayloadEnum {
    F64(f64),
    F32(f32),
}

enum LargeShapeEnum {
    Rect(i64, i64),
    Circle(f64),
}

fn id_res(r: ResultU64Err) -> ResultU64Err {
    return r;
}

fn id_flt(f: FloatPayloadEnum) -> FloatPayloadEnum {
    return f;
}

fn id_shape(s: LargeShapeEnum) -> LargeShapeEnum {
    return s;
}

fn main() -> i32 {
    var out: i64 = 0;
    let r: ResultU64Err = id_res(ResultU64Err.Ok(42u64));
    match r {
        ResultU64Err.Ok(v) => { out += v as i64; }
        ResultU64Err.Err(e) => { out += e as i64; }
    }
    let f: FloatPayloadEnum = id_flt(FloatPayloadEnum.F64(3.5));
    match f {
        FloatPayloadEnum.F64(v) => { out += v as i64; }
        FloatPayloadEnum.F32(v) => { out += v as i64; }
    }
    let s: LargeShapeEnum = id_shape(LargeShapeEnum.Rect(10, 20));
    match s {
        LargeShapeEnum.Rect(w, h) => { out += w + h; }
        LargeShapeEnum.Circle(rad) => { out += rad as i64; }
    }
    // 42 + 3 + 30 = 75
    return out as i32;
}
"""

SEPARATE_MATCHES_ALT_ARMS_SRC = """\
enum ResultU64Err {
    Ok(u64),
    Err(i32),
}

enum FloatPayloadEnum {
    F64(f64),
    F32(f32),
}

enum LargeShapeEnum {
    Rect(i64, i64),
    Circle(f64),
}

fn main() -> i32 {
    var out: i64 = 0;
    let r: ResultU64Err = ResultU64Err.Err(11);
    match r {
        ResultU64Err.Ok(v) => { out += v as i64; }
        ResultU64Err.Err(v) => { out += v as i64; }
    }
    let f: FloatPayloadEnum = FloatPayloadEnum.F32(12.5);
    match f {
        FloatPayloadEnum.F64(v) => { out += v as i64; }
        FloatPayloadEnum.F32(v) => { out += v as i64; }
    }
    let s: LargeShapeEnum = LargeShapeEnum.Circle(13.9);
    match s {
        LargeShapeEnum.Rect(w, h) => { out += w + h; }
        LargeShapeEnum.Circle(v) => { out += v as i64; }
    }
    // 11 + 12 + 13 = 36
    return out as i32;
}
"""

INNER_LET_SHADOWING_SRC = """\
enum BoxVal {
    Int(i64),
    Flt(f64),
}

fn check_shadow(flag: i64, b: BoxVal) -> i64 {
    let v: i64 = 10;
    var acc: i64 = 0;
    if flag != 0 {
        let v: i64 = 15;
        acc += v;
    } else {
        let v: i64 = 99;
        acc += v;
    }
    // Outer v must still be 10 after the if/else block exits.
    acc += v;
    match b {
        BoxVal.Int(v) => { acc += v; }
        BoxVal.Flt(v) => { acc += v as i64; }
    }
    // Outer v must still be 10 after the match arms exit.
    acc += v;
    return acc;
}

fn main() -> i32 {
    // 15 + 10 + 7 + 10 = 42
    let r1: i64 = check_shadow(1, BoxVal.Int(7));
    // 99 + 10 + 3 + 10 = 122
    let r2: i64 = check_shadow(0, BoxVal.Flt(3.8));
    // 42 + 122 = 164
    return (r1 + r2) as i32;
}
"""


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
    return (
        ["-DFMX_SINGLE_THREADED", "-D_CRT_SECURE_NO_WARNINGS", f"-Wl,/stack:{WIN_STACK_BYTES}"],
        ["-Wno-parentheses-equality"],
    )


def _extract_fn_asm(asm_text: str, fn_name: str) -> str:
    pat = re.compile(rf"^{re.escape(fn_name)}:\s*\n(.*?)(?=^[A-Za-z_][A-Za-z0-9_]*:|\Z)", re.MULTILINE | re.DOTALL)
    m = pat.search(asm_text)
    if not m:
        raise AssertionError(f"Function {fn_name!r} not found in emitted assembly")
    return m.group(1)


class TestNativeMatchBinderScoping(Stage1TestCase):
    work_prefix = "fmx_match_scope_"
    detect_c_std = True
    _fresh_stage1: Path | None = None
    _native_emitter: Path | None = None
    _rel_tmp_dir: Path | None = None

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._rel_tmp_dir is not None and cls._rel_tmp_dir.exists():
            shutil.rmtree(cls._rel_tmp_dir, ignore_errors=True)
            cls._rel_tmp_dir = None
        super().tearDownClass()

    def _get_rel_tmp_dir(self) -> Path:
        if self._rel_tmp_dir is None:
            rel_dir = REPO_ROOT / f"_tmp_fmx_match_scope_{os.getpid()}_{uuid.uuid4().hex[:6]}"
            rel_dir.mkdir(parents=True, exist_ok=True)
            self.__class__._rel_tmp_dir = rel_dir
        return self._rel_tmp_dir

    def _stage_rel_file(self, rel_name: str, content: str) -> Path:
        if os.name == "nt":
            path = self._get_rel_tmp_dir() / rel_name
            path.write_text(content, encoding="utf-8")
            return path
        return self.write_file(rel_name, content)

    def _emit_with_compiler(self, compiler: Path, args: list[str], out_path: Path) -> Path:
        win_tmp: Path | None = None
        dst_arg = str(out_path)
        if os.name == "nt":
            win_tmp = self._get_rel_tmp_dir() / f"out_{uuid.uuid4().hex[:8]}{out_path.suffix}"
            dst_arg = _stage_emit_arg(win_tmp)
        try:
            res = run_cmd([str(compiler), *args, dst_arg])
            self.assertEqual(res.returncode, 0, f"{compiler.name} {args} failed:\n{res.stderr}\n{res.stdout}")
            if win_tmp is not None:
                out_path.write_bytes(win_tmp.read_bytes())
        finally:
            if win_tmp is not None and win_tmp.exists():
                win_tmp.unlink()
        return out_path

    def _get_fresh_stage1(self) -> Path:
        for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
            env_bin = os.environ.get(env_key)
            if env_bin and Path(env_bin).is_file():
                return Path(env_bin)
        if self._fresh_stage1 is not None and self._fresh_stage1.is_file():
            return self._fresh_stage1
        stage1_c = self.work / "stage1_boot.c"
        self._emit_with_compiler(self.stage1, [_stage_emit_arg(STAGE1_FMX)], stage1_c)
        exe = self.work / f"stage1_boot{EXE_SUFFIX}"
        win_pre, win_suf = _win_cc_flags()
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                *win_pre,
                f"-I{RUNTIME_DIR}",
                str(stage1_c),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(exe),
                *win_suf,
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._fresh_stage1 = exe
        return exe

    def _get_native_emitter(self) -> Path:
        for env_key in ("FERMIX_NATIVE_EMITTER_BIN",):
            env_bin = os.environ.get(env_key)
            if env_bin and Path(env_bin).is_file():
                return Path(env_bin)
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        stage1 = self._get_fresh_stage1()
        emit_c = self.work / "fcore_to_x86_64.c"
        self._emit_with_compiler(stage1, ["emit", _stage_emit_arg(NATIVE_EMITTER_FMX)], emit_c)
        exe = self.work / f"fcore_to_x86_64{EXE_SUFFIX}"
        win_pre, win_suf = _win_cc_flags()
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                *win_pre,
                f"-I{RUNTIME_DIR}",
                str(emit_c),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(exe),
                *win_suf,
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._native_emitter = exe
        return exe

    def _emit_fcore_and_c23_run(self, stem: str, source: str, expected_rc: int) -> str:
        stage1 = self._get_fresh_stage1()
        src_path = self._stage_rel_file(f"{stem}.fmx", source)
        c_out = self.work / f"{stem}.c"
        self._emit_with_compiler(stage1, ["emit", _stage_emit_arg(src_path)], c_out)
        c_bin = self.work / f"{stem}_c23{EXE_SUFFIX}"
        win_pre, win_suf = _win_cc_flags()
        cc_res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O2",
                "-fwrapv",
                *win_pre,
                f"-I{RUNTIME_DIR}",
                str(c_out),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(c_bin),
                *win_suf,
            ]
        )
        self.assertEqual(cc_res.returncode, 0, cc_res.stderr or cc_res.stdout)
        c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(c_run.returncode, expected_rc, f"{stem} C23 rc={c_run.returncode} != {expected_rc}")

        fcore = self.work / f"{stem}.fcore"
        self._emit_with_compiler(stage1, ["emit-fcore-v2", _stage_emit_arg(src_path)], fcore)
        return fcore.read_text(encoding="utf-8")

    def _emit_asm(self, fcore_text: str, abi: str, opt: str) -> str:
        emitter = self._get_native_emitter()
        proc = subprocess.run(
            [str(emitter), opt, f"--abi={abi}"],
            input=fcore_text,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"{abi} {opt} failed:\n{proc.stderr}\n{proc.stdout}")
        return proc.stdout

    def _run_native_and_assert(self, stem: str, fcore_text: str, expected_rc: int) -> None:
        if not (IS_LINUX_X86_64 or IS_WIN_X86_64):
            return
        abi = "win64" if IS_WIN_X86_64 else "sysv"
        link_flags = WIN_ASM_LINK_FLAGS if IS_WIN_X86_64 else []
        for opt in ("--O0", "--O2"):
            with self.subTest(stem=stem, abi=abi, opt=opt):
                asm = self._emit_asm(fcore_text, abi, opt)
                asm_path = self.work / f"{stem}_{abi}_{opt.strip('-')}.s"
                asm_path.write_text(asm, encoding="utf-8")
                nat_bin = self.work / f"{stem}_{abi}_{opt.strip('-')}{EXE_SUFFIX}"
                link = run_cmd([self.cc, "-pipe", *link_flags, str(asm_path), "-o", str(nat_bin)])
                self.assertEqual(link.returncode, 0, f"{stem} link failed:\n{link.stderr}\n{link.stdout}")
                nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(
                    nat_run.returncode,
                    expected_rc,
                    f"{stem} {abi} {opt} rc={nat_run.returncode} != {expected_rc}",
                )

    def test_same_match_reuses_binder_name_across_float_arms(self) -> None:
        fcore = self._emit_fcore_and_c23_run("same_match_reuse_v", SAME_MATCH_REUSE_V_SRC, expected_rc=123)
        for opt in ("--O0", "--O2"):
            with self.subTest(abi="sysv", opt=opt):
                asm = self._emit_asm(fcore, "sysv", opt)
                fn_asm = _extract_fn_asm(asm, "eval_float_enum")
                f64_store = re.search(r"movsd\s+%xmm0,\s*(-\d+)\(%rbp\)", fn_asm)
                f32_store = re.search(r"movss\s+%xmm0,\s*(-\d+)\(%rbp\)", fn_asm)
                self.assertIsNotNone(f64_store, f"Missing f64 binder store:\n{fn_asm}")
                self.assertIsNotNone(f32_store, f"Missing f32 binder store:\n{fn_asm}")
                self.assertNotEqual(f64_store.group(1), f32_store.group(1), "F64(v) and F32(v) must use distinct slots")
                self.assertIn("cvttsd2siq", fn_asm)
                self.assertIn("cvttss2siq", fn_asm)
        self._run_native_and_assert("same_match_reuse_v", fcore, expected_rc=123)

    def test_separate_matches_reuse_binder_name_in_same_function(self) -> None:
        fcore = self._emit_fcore_and_c23_run("sep_matches_reuse_v", SEPARATE_MATCHES_REUSE_V_SRC, expected_rc=75)
        for opt in ("--O0", "--O2"):
            with self.subTest(abi="sysv", opt=opt):
                asm = self._emit_asm(fcore, "sysv", opt)
                main_asm = _extract_fn_asm(asm, "main")
                # Second match F64(v) must store to a distinct slot and convert via cvttsd2siq,
                # never reading the earlier ResultU64Err.Ok(v) integer slot.
                self.assertIn("cvttsd2siq", main_asm, f"F64(v) resolved to wrong slot:\n{main_asm}")
                self.assertIn("cvttss2siq", main_asm, f"F32(v) resolved to wrong slot:\n{main_asm}")
                f64_store = re.search(r"movsd\s+%xmm0,\s*(-\d+)\(%rbp\)", main_asm)
                f32_store = re.search(r"movss\s+%xmm0,\s*(-\d+)\(%rbp\)", main_asm)
                self.assertIsNotNone(f64_store, f"Missing F64(v) store:\n{main_asm}")
                self.assertIsNotNone(f32_store, f"Missing F32(v) store:\n{main_asm}")
                self.assertNotEqual(f64_store.group(1), f32_store.group(1))
        self._run_native_and_assert("sep_matches_reuse_v", fcore, expected_rc=75)

        fcore_alt = self._emit_fcore_and_c23_run("sep_matches_alt_arms", SEPARATE_MATCHES_ALT_ARMS_SRC, expected_rc=36)
        self._run_native_and_assert("sep_matches_alt_arms", fcore_alt, expected_rc=36)

    def test_inner_let_and_match_binder_shadow_outer_binding(self) -> None:
        fcore = self._emit_fcore_and_c23_run("inner_let_shadow", INNER_LET_SHADOWING_SRC, expected_rc=164)
        for opt in ("--O0", "--O2"):
            with self.subTest(abi="sysv", opt=opt):
                asm = self._emit_asm(fcore, "sysv", opt)
                fn_asm = _extract_fn_asm(asm, "check_shadow")
                self.assertIn("cvttsd2siq", fn_asm, f"BoxVal.Flt(v) did not shadow outer v:\n{fn_asm}")
        self._run_native_and_assert("inner_let_shadow", fcore, expected_rc=164)


if __name__ == "__main__":
    unittest.main()
