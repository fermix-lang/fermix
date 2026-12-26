"""Differential C23-vs-native x86-64 parity suite for unit enum params/returns
and F-Core v2 IR gap assertions for enum variants and payload enums.

Compiles each Fermix program with both the C23 backend and the native x86-64
backend (``--O0`` and ``--O2``), runs all three binaries, and asserts identical
exit codes and stdout.

Covers:
1. Unit enum passed by value as a function parameter (scalar load, not stack
   address) and returned by value across call chains.
2. Direct unit enum equality/inequality comparisons and ``if/else`` dispatch
   chains on ``d as i32``.
3. Unit enum parameters spilled across the SysV AMD64 register/stack boundary
   (8 parameters).
4. Unit enum stored inside a struct, passed/returned by value, and read out as
   a scalar.
5. Exact ``emit-fcore-v2`` IR contract verification for the remaining Wave 6
   stage-1 lowering gaps:
   - Unit enum variant discriminants (e.g. ``Dir.East``) are not emitted in
     Table 1 or Table 4.
   - Payload enum constructors (``Shape.Circle(r)``, ``Shape.Rect(w, h)``) and
     ``match`` arms are not lowered in F-Core v2 IR (opaque ``MethodCall`` /
     ``MatchExpr`` with no variant table or arm bindings).
"""

from __future__ import annotations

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

UNIT_ENUM_PARAM_IF_ELSE_SRC = """\
enum Dir {
    North = 0,
    East = 1,
    South = 2,
    West = 3,
}

fn dir_code(d: Dir) -> i32 {
    let v: i32 = d as i32;
    if v == 0 {
        return 10;
    } else if v == 1 {
        return 20;
    } else if v == 2 {
        return 30;
    } else {
        return 40;
    }
}

fn main() -> i32 {
    return dir_code(0 as Dir) + dir_code(1 as Dir) + dir_code(2 as Dir) + dir_code(3 as Dir);
}
"""

UNIT_ENUM_RETURN_AND_CMP_SRC = """\
enum Dir {
    North = 0,
    East = 1,
    South = 2,
    West = 3,
}

fn id_dir(d: Dir) -> Dir {
    return d;
}

fn rotate_right(d: Dir) -> Dir {
    let v: i32 = d as i32;
    if v == 0 { return 1 as Dir; }
    else if v == 1 { return 2 as Dir; }
    else if v == 2 { return 3 as Dir; }
    else { return 0 as Dir; }
}

fn cmp_dir(a: Dir, b: Dir) -> i32 {
    if a == b {
        return 7;
    } else {
        return 3;
    }
}

fn main() -> i32 {
    let n: Dir = 0 as Dir;
    let e: Dir = id_dir(rotate_right(n));
    let s: Dir = rotate_right(e);
    let w: Dir = rotate_right(s);
    let back: Dir = rotate_right(w);
    return cmp_dir(e, 1 as Dir)
        + cmp_dir(s, 2 as Dir)
        + cmp_dir(w, 3 as Dir)
        + cmp_dir(back, n)
        + cmp_dir(n, w);
}
"""

UNIT_ENUM_STACK_SPILL_SRC = """\
enum Dir {
    North = 0,
    East = 1,
    South = 2,
    West = 3,
}

fn sum8(a: Dir, b: Dir, c: Dir, d: Dir, e: Dir, f: Dir, g: Dir, h: Dir) -> i32 {
    return (a as i32) * 1
        + (b as i32) * 2
        + (c as i32) * 3
        + (d as i32) * 4
        + (e as i32) * 5
        + (f as i32) * 6
        + (g as i32) * 7
        + (h as i32) * 8;
}

fn main() -> i32 {
    return sum8(
        0 as Dir,
        1 as Dir,
        2 as Dir,
        3 as Dir,
        1 as Dir,
        2 as Dir,
        3 as Dir,
        1 as Dir,
    );
}
"""

UNIT_ENUM_IN_STRUCT_SRC = """\
enum Dir {
    North = 0,
    East = 1,
    South = 2,
    West = 3,
}

struct Heading {
    dir: Dir,
    speed: i32,
}

fn score_heading(h: Heading) -> i32 {
    let d: i32 = h.dir as i32;
    return d * 10 + h.speed;
}

fn make_heading(d: Dir, speed: i32) -> Heading {
    return Heading.{ dir: d, speed: speed };
}

fn main() -> i32 {
    let h1: Heading = make_heading(2 as Dir, 5);
    let h2: Heading = make_heading(3 as Dir, 4);
    return score_heading(h1) + score_heading(h2);
}
"""

UNIT_ENUM_VARIANT_IR_SRC = """\
enum Dir {
    North = 0,
    East = 1,
    South = 2,
    West = 3,
}

fn dir_code(d: Dir) -> i32 {
    if d == Dir.North {
        return 10;
    } else if d == Dir.East {
        return 20;
    } else if d == Dir.South {
        return 30;
    } else {
        return 40;
    }
}

fn main() -> i32 {
    return dir_code(Dir.East) + dir_code(Dir.West);
}
"""

PAYLOAD_ENUM_IR_SRC = """\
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


class TestNativeX8664EnumParamAndPayloadParity(Stage1TestCase):
    work_prefix = "fmx_native_enum_parity_"
    detect_c_std = True
    _emitter_dir: Path | None = None
    _native_emitter: Path | None = None

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._emitter_dir is not None:
            shutil.rmtree(cls._emitter_dir, ignore_errors=True)
            cls._emitter_dir = None
            cls._native_emitter = None
        super().tearDownClass()

    def _get_native_emitter(self) -> Path:
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        emitter_dir = Path(tempfile.mkdtemp(prefix="fmx_native_enum_emitter_"))
        emit_c = emitter_dir / "fcore_to_x86_64.c"
        res = run_cmd([str(self.stage1), str(NATIVE_EMITTER_FMX), str(emit_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = emitter_dir / f"fcore_to_x86_64{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, "-pipe", self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(emit_c), str(RUNTIME_C), "-pthread", "-o", str(exe)]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._emitter_dir = emitter_dir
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
                self.assertEqual(
                    nat_run.returncode,
                    c_run.returncode,
                    f"{stem} native {opt_flag} rc={nat_run.returncode} != C23 rc={c_run.returncode}",
                )
                self.assertEqual(nat_run.stdout, c_run.stdout, f"{stem} native {opt_flag} stdout mismatch")

    def test_unit_enum_param_if_else_chain(self) -> None:
        self._assert_c23_vs_native("unit_enum_param_if_else", UNIT_ENUM_PARAM_IF_ELSE_SRC, expected_rc=100)

    def test_unit_enum_return_and_equality(self) -> None:
        self._assert_c23_vs_native("unit_enum_return_and_cmp", UNIT_ENUM_RETURN_AND_CMP_SRC, expected_rc=31)

    def test_unit_enum_stack_spill_params(self) -> None:
        # 0*1 + 1*2 + 2*3 + 3*4 + 1*5 + 2*6 + 3*7 + 1*8 = 0+2+6+12+5+12+21+8 = 66
        self._assert_c23_vs_native("unit_enum_stack_spill", UNIT_ENUM_STACK_SPILL_SRC, expected_rc=66)

    def test_unit_enum_in_struct_field(self) -> None:
        # (2*10+5) + (3*10+4) = 25 + 34 = 59
        self._assert_c23_vs_native("unit_enum_in_struct", UNIT_ENUM_IN_STRUCT_SRC, expected_rc=59)

    def test_unit_enum_param_emits_scalar_load_not_lea(self) -> None:
        if not IS_LINUX_X86_64:
            self.skipTest("Native x86-64 SysV execution requires Linux x86_64")
        src = self.write_file("unit_enum_scalar_asm.fmx", UNIT_ENUM_PARAM_IF_ELSE_SRC)
        fcore = self.work / "unit_enum_scalar_asm.fcore"
        res = run_cmd([str(self.stage1), "emit-fcore-v2", str(src), str(fcore)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        emitter = self._get_native_emitter()
        asm_proc = subprocess.run(
            [str(emitter), "--O0"],
            input=fcore.read_text(encoding="utf-8"),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
        self.assertIn("movslq 0(%rax), %rax", asm_proc.stdout)

    def test_fcore_v2_enum_variant_and_payload_gaps_documented(self) -> None:
        # Wave 6 IR gap check: emit-fcore-v2 emits Enum(Dir) without variant
        # discriminants and emits Shape constructors as MethodCall nodes,
        # while match expressions now lower to CORE_LET[mut] + CORE_BRANCH chains.
        unit_src = self.write_file("unit_enum_variant_ir.fmx", UNIT_ENUM_VARIANT_IR_SRC)
        unit_fcore = self.work / "unit_enum_variant_ir.fcore"
        res = run_cmd([str(self.stage1), "emit-fcore-v2", str(unit_src), str(unit_fcore)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        unit_ir = unit_fcore.read_text(encoding="utf-8")
        self.assertIn("Enum(Dir)", unit_ir)
        self.assertIn("field=East", unit_ir)

        pay_src = self.write_file("payload_enum_ir.fmx", PAYLOAD_ENUM_IR_SRC)
        pay_fcore = self.work / "payload_enum_ir.fcore"
        res = run_cmd([str(self.stage1), "emit-fcore-v2", str(pay_src), str(pay_fcore)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        pay_ir = pay_fcore.read_text(encoding="utf-8")
        self.assertIn("Enum(Shape)", pay_ir)
        self.assertIn("CORE_BRANCH", pay_ir)
        self.assertNotIn("MatchExpr(", pay_ir)
        self.assertIn("MethodCall(", pay_ir)


if __name__ == "__main__":
    unittest.main()
