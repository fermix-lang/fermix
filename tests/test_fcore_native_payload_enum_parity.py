"""Differential C23-vs-native x86-64 parity suite for payload enums.

Compiles each Fermix program with both the C23 backend and the native x86-64
backend (``--O0`` and ``--O2``), runs all three binaries, and asserts identical
exit codes and stdout.

Covers:
1. Multi-field payload enum passed by value (>16 bytes SysV stack ABI) with
   Table 1 tagged-union layout metadata (``size=24, align=8, stride=24`` and
   ``fields=[tag@0:..., Circle_f0@8:..., Rect_f0@8:..., Rect_f1@16:...]``).
2. Payload enum returned by value (both ``<=16`` bytes ``OptI64`` and ``>16``
   bytes ``Shape`` via ``sret`` hidden pointer).
3. ``bool`` and ``i32`` scalar payload enums (``size=8, align=4``) including
   wildcard pattern bindings (``_``) and fallback ``_ =>`` arms.
4. Mixed-alignment payload enum (``Left(i32)``, ``Right(f64)``, ``size=16, align=8``).
5. ``match`` expression forms (``let``-bound and ``return match``) with
   payload destructuring bindings.
6. Nested ``match`` on two payload enums in the same function (distinct
   ``_fmx_match_N`` temporaries).
7. Inline payload enum constructor passed directly as a call argument.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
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

SHAPE_PARAM_SRC = """\
enum Shape {
    Circle(i64),
    Rect(i64, i64),
    Empty,
}

fn area(s: Shape) -> i64 {
    match s {
        Shape.Circle(r) => { return r * r * 3; }
        Shape.Rect(w, h) => { return w * h; }
        Shape.Empty => { return 0; }
    }
}

fn main() -> i32 {
    let c: Shape = Shape.Circle(4);
    let r: Shape = Shape.Rect(3, 5);
    let e: Shape = Shape.Empty;
    return (area(c) + area(r) + area(e)) as i32;
}
"""

OPT_RETURN_16B_SRC = """\
enum OptI64 {
    None,
    Some(i64),
}

fn maybe_double(flag: bool, x: i64) -> OptI64 {
    if flag {
        return OptI64.Some(x * 2);
    }
    return OptI64.None;
}

fn unwrap_or(o: OptI64, fallback: i64) -> i64 {
    return match o {
        OptI64.Some(v) => v,
        OptI64.None => fallback,
    };
}

fn main() -> i32 {
    let a: OptI64 = maybe_double(true, 17);
    let b: OptI64 = maybe_double(false, 99);
    return (unwrap_or(a, 5) + unwrap_or(b, 5)) as i32;
}
"""

SHAPE_RETURN_SRET_SRC = """\
enum Shape {
    Circle(i64),
    Rect(i64, i64),
    Empty,
}

fn make_shape(kind: i64, a: i64, b: i64) -> Shape {
    if kind == 0 {
        return Shape.Circle(a);
    } else if kind == 1 {
        return Shape.Rect(a, b);
    }
    return Shape.Empty;
}

fn area(s: Shape) -> i64 {
    let res: i64 = match s {
        Shape.Circle(r) => r * r * 3,
        Shape.Rect(w, h) => w * h,
        Shape.Empty => 0,
    };
    return res;
}

fn main() -> i32 {
    let s1: Shape = make_shape(0, 3, 0);
    let s2: Shape = make_shape(1, 4, 6);
    let s3: Shape = make_shape(2, 9, 9);
    return (area(s1) + area(s2) + area(s3)) as i32;
}
"""

BOOL_I32_WILDCARD_SRC = """\
enum FlagVal {
    Off,
    On(bool),
    Code(i32),
    Pair(i32, i32),
}

fn score(f: FlagVal) -> i32 {
    return match f {
        FlagVal.On(b) => {
            if b { return 11; }
            return 2;
        }
        FlagVal.Code(c) => c,
        FlagVal.Pair(_, second) => second * 3,
        _ => 7,
    };
}

fn main() -> i32 {
    return score(FlagVal.Off)
        + score(FlagVal.On(true))
        + score(FlagVal.On(false))
        + score(FlagVal.Code(15))
        + score(FlagVal.Pair(99, 4));
}
"""

MIXED_ALIGN_F64_SRC = """\
enum Either {
    Left(i32),
    Right(f64),
}

fn to_score(e: Either) -> i64 {
    match e {
        Either.Left(v) => { return (v as i64) * 2; }
        Either.Right(x) => { return x as i64; }
    }
}

fn main() -> i32 {
    let a: Either = Either.Left(9);
    let b: Either = Either.Right(25.0);
    return (to_score(a) + to_score(b)) as i32;
}
"""

NESTED_MATCH_SRC = """\
enum Op {
    Add(i64, i64),
    Neg(i64),
}

enum Mode {
    Plain,
    Scale(i64),
}

fn eval_mode(op: Op, mode: Mode) -> i64 {
    match op {
        Op.Add(a, b) => {
            let base: i64 = a + b;
            match mode {
                Mode.Plain => { return base; }
                Mode.Scale(k) => { return base * k; }
            }
        }
        Op.Neg(x) => {
            match mode {
                Mode.Plain => { return 0 - x; }
                Mode.Scale(k) => { return (0 - x) * k; }
            }
        }
    }
}

fn main() -> i32 {
    let r1: i64 = eval_mode(Op.Add(3, 4), Mode.Scale(5));
    let r2: i64 = eval_mode(Op.Neg(2), Mode.Plain);
    let r3: i64 = eval_mode(Op.Add(10, 1), Mode.Plain);
    return (r1 + r2 + r3) as i32;
}
"""


class TestFcoreNativePayloadEnumParity(Stage1TestCase):
    work_prefix = "fmx_native_pay_enum_"
    detect_c_std = True
    _fresh_stage1: Path | None = None
    _emitter_dir: Path | None = None
    _native_emitter: Path | None = None

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._emitter_dir is not None:
            shutil.rmtree(cls._emitter_dir, ignore_errors=True)
            cls._emitter_dir = None
            cls._native_emitter = None
        super().tearDownClass()

    def _get_fresh_stage1(self) -> Path:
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
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(stage1_c),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(exe),
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._fresh_stage1 = exe
        return exe

    def _get_native_emitter(self) -> Path:
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        stage1 = self._get_fresh_stage1()
        emitter_dir = Path(tempfile.mkdtemp(prefix="fmx_native_pay_emitter_"))
        emit_c = emitter_dir / "fcore_to_x86_64.c"
        res = run_cmd([str(stage1), str(NATIVE_EMITTER_FMX), str(emit_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = emitter_dir / f"fcore_to_x86_64{EXE_SUFFIX}"
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(emit_c),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(exe),
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._emitter_dir = emitter_dir
        self.__class__._native_emitter = exe
        return exe

    def _assert_c23_vs_native(self, stem: str, source: str, expected_rc: int) -> str:
        stage1 = self._get_fresh_stage1()
        src = self.write_file(f"{stem}.fmx", source)

        c_out = self.work / f"{stem}.c"
        res = run_cmd([str(stage1), str(src), str(c_out)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_bin = self.work / f"{stem}_c23{EXE_SUFFIX}"
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(c_out),
                str(RUNTIME_C),
                "-pthread",
                "-o",
                str(c_bin),
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(c_run.returncode, expected_rc, f"{stem} C23 rc={c_run.returncode} != {expected_rc}")

        fcore = self.work / f"{stem}.fcore"
        res = run_cmd([str(stage1), "emit-fcore-v2", str(src), str(fcore)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        fcore_text = fcore.read_text(encoding="utf-8")

        if not IS_LINUX_X86_64:
            return fcore_text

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
                self.assertEqual(
                    nat_run.returncode,
                    c_run.returncode,
                    f"{stem} native {opt_flag} rc={nat_run.returncode} != C23 rc={c_run.returncode}",
                )
                self.assertEqual(nat_run.stdout, c_run.stdout, f"{stem} native {opt_flag} stdout mismatch")

        return fcore_text

    def test_shape_param_and_table1_layout(self) -> None:
        # 4*4*3 + 3*5 + 0 = 48 + 15 = 63
        ir = self._assert_c23_vs_native("shape_param", SHAPE_PARAM_SRC, expected_rc=63)
        self.assertIn("concrete(size=24, align=8, stride=24)", ir)
        self.assertIn("tag@0:type[", ir)
        self.assertIn("Circle_f0@8:type[", ir)
        self.assertIn("Rect_f0@8:type[", ir)
        self.assertIn("Rect_f1@16:type[", ir)
        self.assertIn("Shape . { tag : 0 , Circle_f0 : 4 }", ir)
        self.assertIn("Shape . { tag : 1 , Rect_f0 : 3 , Rect_f1 : 5 }", ir)
        self.assertIn("Shape . { tag : 2 }", ir)
        self.assertIn("_fmx_match_0 . tag == 0", ir)
        self.assertIn("CORE_LET r = expr(_fmx_match_0 . Circle_f0)", ir)

    def test_opt_i64_return_16b_abi(self) -> None:
        # 34 + 5 = 39
        self._assert_c23_vs_native("opt_return_16b", OPT_RETURN_16B_SRC, expected_rc=39)

    def test_shape_return_sret_abi(self) -> None:
        # 27 + 24 + 0 = 51
        self._assert_c23_vs_native("shape_return_sret", SHAPE_RETURN_SRET_SRC, expected_rc=51)

    def test_bool_i32_and_wildcard_bindings(self) -> None:
        # 7 + 11 + 2 + 15 + 12 = 47
        self._assert_c23_vs_native("bool_i32_wildcard", BOOL_I32_WILDCARD_SRC, expected_rc=47)

    def test_mixed_alignment_i32_f64_payload(self) -> None:
        # 18 + 25 = 43
        ir = self._assert_c23_vs_native("mixed_align_f64", MIXED_ALIGN_F64_SRC, expected_rc=43)
        self.assertIn("concrete(size=16, align=8, stride=16)", ir)
        self.assertIn("Left_f0@8:type[", ir)
        self.assertIn("Right_f0@8:type[", ir)

    def test_nested_payload_enum_match(self) -> None:
        # 35 + (-2) + 11 = 44
        ir = self._assert_c23_vs_native("nested_match", NESTED_MATCH_SRC, expected_rc=44)
        self.assertIn("_fmx_match_0", ir)
        self.assertIn("_fmx_match_1", ir)

    def test_ref_payload_enum_check_terminates_with_e1001(self) -> None:
        stage1 = self._get_fresh_stage1()
        src = self.write_file(
            "bad_ref_payload.fmx",
            "module t;\nenum Bad { Ref(&i64), Empty }\n",
        )
        res = subprocess.run(
            [str(stage1), "check", str(src)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(res.returncode, 1, res.stderr or res.stdout)
        combined = (res.stdout or "") + (res.stderr or "")
        self.assertIn("E1001", combined)


if __name__ == "__main__":
    unittest.main()
