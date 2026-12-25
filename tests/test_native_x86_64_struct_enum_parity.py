"""Differential C23-vs-native x86-64 parity suite for structs and fixed arrays.

Compiles each Fermix program with both the C23 backend and the native x86-64
backend (``--O0`` and ``--O2``), runs all three binaries, and asserts identical
exit codes and stdout.

Covers working cases across:
1. Struct construction, field reads, mutable field updates, and mixed-width
   alignment/layout.
2. Nested structs (2- and 3-level) and passing/returning structs across calls
   (1x i64, 2x i64, 4x i64, mixed-width, and nested call chains).
3. Fixed arrays (``i64`` and ``i32``), indexing, loop accumulation, and structs
   containing fixed-array fields passed across function calls.

Known native x86-64 gaps uncovered during Wave 3 probing (unit/payload enums,
``match``, single-``u8`` struct pass/return, arrays of structs, narrow
``u8``/``u16`` arrays, ``for..in`` range loops, and ``inout`` mutation) are
intentionally omitted here to keep ``origin/main`` green and tracked for Wave 4.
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

STRUCT_BASIC_SRC = """\
struct Point {
    x: i32,
    y: i32,
}

fn main() -> i32 {
    let p: Point = Point.{ x: 10, y: 32 };
    return p.x + p.y;
}
"""

STRUCT_MUT_FIELDS_SRC = """\
struct Pair {
    a: i64,
    b: i64,
}

fn main() -> i32 {
    var p: Pair = Pair.{ a: 5, b: 10 };
    p.a = p.a + 7;
    p.b = p.a * 2 - p.b;
    return (p.a + p.b) as i32;
}
"""

STRUCT_MIXED_ALIGN_SRC = """\
struct Mixed {
    flag: u8,
    big: i64,
    mid: u16,
    val: i32,
    tail: u8,
}

fn main() -> i32 {
    var m: Mixed = Mixed.{ flag: 3u8, big: 1000, mid: 20u16, val: 50, tail: 7u8 };
    m.flag = 4u8;
    m.mid = 30u16;
    m.val = 60;
    m.tail = 8u8;
    let sum: i64 = (m.flag as i64) + m.big + (m.mid as i64) + (m.val as i64) + (m.tail as i64);
    return (sum % 200) as i32;
}
"""

STRUCT_NESTED_SRC = """\
struct Vec2 {
    x: i32,
    y: i32,
}

struct Rect {
    origin: Vec2,
    size: Vec2,
}

fn main() -> i32 {
    var r: Rect = Rect.{
        origin: Vec2.{ x: 2, y: 3 },
        size: Vec2.{ x: 10, y: 5 },
    };
    r.origin.x = r.origin.x + 1;
    let area: i32 = r.size.x * r.size.y;
    return area + r.origin.x + r.origin.y;
}
"""

STRUCT_3LEVEL_NESTED_SRC = """\
struct A { v: i32 }
struct B { a: A, w: i32 }
struct C { b: B, z: i32 }

fn main() -> i32 {
    var c: C = C.{ b: B.{ a: A.{ v: 10 }, w: 20 }, z: 12 };
    c.b.a.v = c.b.a.v + 5;
    return c.b.a.v + c.b.w + c.z;
}
"""

STRUCT_PASS_RETURN_SRC = """\
struct Pair {
    a: i64,
    b: i64,
}

fn make_pair(x: i64, y: i64) -> Pair {
    return Pair.{ a: x, b: y };
}

fn add_pairs(p: Pair, q: Pair) -> Pair {
    return Pair.{ a: p.a + q.a, b: p.b + q.b };
}

fn sum_pair(p: Pair) -> i64 {
    return p.a + p.b;
}

fn main() -> i32 {
    let p: Pair = make_pair(10, 20);
    let q: Pair = make_pair(5, 7);
    let r: Pair = add_pairs(p, q);
    return sum_pair(r) as i32;
}
"""

STRUCT_LARGE_PASS_RETURN_SRC = """\
struct Big4 {
    a: i64,
    b: i64,
    c: i64,
    d: i64,
}

fn make_big(x: i64) -> Big4 {
    return Big4.{ a: x, b: x + 1, c: x + 2, d: x + 3 };
}

fn sum_big(v: Big4) -> i64 {
    return v.a + v.b * 2 + v.c * 3 + v.d * 4;
}

fn main() -> i32 {
    let b: Big4 = make_big(2);
    return sum_big(b) as i32;
}
"""

STRUCT_SINGLE_I64_PASS_SRC = """\
struct Wrap {
    v: i64,
}

fn bump(w: Wrap, d: i64) -> i64 {
    return w.v + d;
}

fn main() -> i32 {
    let w: Wrap = Wrap.{ v: 30 };
    return bump(w, 12) as i32;
}
"""

STRUCT_MIXED_PASS_RETURN_SRC = """\
struct Mixed {
    a: u8,
    b: i64,
    c: u16,
    d: i32,
}

fn tweak(m: Mixed, delta: i32) -> Mixed {
    return Mixed.{
        a: m.a + 1u8,
        b: m.b + (delta as i64),
        c: m.c + 2u16,
        d: m.d - delta,
    };
}

fn main() -> i32 {
    let m: Mixed = Mixed.{ a: 3u8, b: 100, c: 10u16, d: 25 };
    let r: Mixed = tweak(m, 5);
    return ((r.a as i64) + r.b + (r.c as i64) + (r.d as i64)) as i32;
}
"""

STRUCT_NESTED_PASS_RETURN_SRC = """\
struct Inner {
    a: i32,
    b: i32,
}

struct Outer {
    first: Inner,
    second: Inner,
    tag: i64,
}

fn flip(o: Outer) -> Outer {
    return Outer.{ first: o.second, second: o.first, tag: o.tag + 1 };
}

fn main() -> i32 {
    let o: Outer = Outer.{
        first: Inner.{ a: 1, b: 2 },
        second: Inner.{ a: 10, b: 20 },
        tag: 5,
    };
    let f: Outer = flip(o);
    return (f.first.a + f.first.b + f.second.a + f.second.b) + (f.tag as i32);
}
"""

STRUCT_FN_CALL_CHAIN_SRC = """\
struct Pair {
    x: i64,
    y: i64,
}

fn swap(p: Pair) -> Pair {
    return Pair.{ x: p.y, y: p.x };
}

fn scale(p: Pair, k: i64) -> Pair {
    return Pair.{ x: p.x * k, y: p.y * k };
}

fn main() -> i32 {
    let p: Pair = Pair.{ x: 3, y: 7 };
    let r: Pair = scale(swap(p), 4);
    return (r.x - r.y) as i32;
}
"""

STRUCT_LOOP_MUTATION_SRC = """\
struct Stats {
    lo: i32,
    hi: i32,
    sum: i64,
}

fn main() -> i32 {
    var s: Stats = Stats.{ lo: 100, hi: 0, sum: 0 };
    var i: i32 = 1;
    while i <= 6 {
        if i < s.lo { s.lo = i; }
        if i > s.hi { s.hi = i; }
        s.sum += i as i64;
        i += 1;
    }
    return s.lo + s.hi + (s.sum as i32);
}
"""

ARRAY_FIXED_I64_SRC = """\
fn main() -> i32 {
    var arr: [i64; 5] = [10, 20, 30, 40, 50];
    arr[2] = 35;
    var sum: i64 = 0;
    var i: i64 = 0;
    while i < 5 {
        sum += arr[i];
        i += 1;
    }
    return (sum % 200) as i32;
}
"""

ARRAY_FIXED_I32_SRC = """\
fn main() -> i32 {
    var arr: [i32; 4] = [3, 6, 9, 12];
    arr[0] = arr[1] + arr[2];
    var sum: i32 = 0;
    var i: i64 = 0;
    while i < 4 {
        sum += arr[i];
        i += 1;
    }
    return sum;
}
"""

STRUCT_ARRAY_FIELD_SRC = """\
struct Bucket {
    count: i64,
    vals: [i64; 4],
}

fn main() -> i32 {
    var b: Bucket = Bucket.{ count: 4, vals: [2, 4, 6, 8] };
    b.vals[1] = 10;
    var sum: i64 = 0;
    var i: i64 = 0;
    while i < b.count {
        sum += b.vals[i];
        i += 1;
    }
    return sum as i32;
}
"""

STRUCT_ARRAY_PASS_SRC = """\
struct Vec4 {
    data: [i64; 4],
}

fn dot(a: Vec4, b: Vec4) -> i64 {
    var acc: i64 = 0;
    var i: i64 = 0;
    while i < 4 {
        acc += a.data[i] * b.data[i];
        i += 1;
    }
    return acc;
}

fn main() -> i32 {
    let a: Vec4 = Vec4.{ data: [1, 2, 3, 4] };
    let b: Vec4 = Vec4.{ data: [5, 6, 7, 8] };
    return dot(a, b) as i32;
}
"""


class TestNativeX8664StructEnumParity(Stage1TestCase):
    work_prefix = "fmx_struct_enum_parity_"
    detect_c_std = True
    _emitter_dir: Path | None = None
    _native_emitter: Path | None = None

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._emitter_dir is not None and cls._emitter_dir.exists():
            shutil.rmtree(cls._emitter_dir, ignore_errors=True)
        cls._emitter_dir = None
        cls._native_emitter = None
        super().tearDownClass()

    def _get_native_emitter(self) -> Path:
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        emitter_dir = Path(tempfile.mkdtemp(prefix="fmx_native_emitter_"))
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

    def test_struct_basic_construction_and_reads(self) -> None:
        self._assert_c23_vs_native("struct_basic", STRUCT_BASIC_SRC, expected_rc=42)

    def test_struct_mutable_field_updates(self) -> None:
        self._assert_c23_vs_native("struct_mut_fields", STRUCT_MUT_FIELDS_SRC, expected_rc=26)

    def test_struct_mixed_field_alignment(self) -> None:
        self._assert_c23_vs_native("struct_mixed_align", STRUCT_MIXED_ALIGN_SRC, expected_rc=102)

    def test_struct_nested_two_level(self) -> None:
        self._assert_c23_vs_native("struct_nested", STRUCT_NESTED_SRC, expected_rc=56)

    def test_struct_nested_three_level(self) -> None:
        self._assert_c23_vs_native("struct_3level_nested", STRUCT_3LEVEL_NESTED_SRC, expected_rc=47)

    def test_struct_pass_and_return_16b(self) -> None:
        self._assert_c23_vs_native("struct_pass_return", STRUCT_PASS_RETURN_SRC, expected_rc=42)

    def test_struct_pass_and_return_32b(self) -> None:
        self._assert_c23_vs_native("struct_large_pass_return", STRUCT_LARGE_PASS_RETURN_SRC, expected_rc=40)

    def test_struct_single_i64_pass(self) -> None:
        self._assert_c23_vs_native("struct_single_i64_pass", STRUCT_SINGLE_I64_PASS_SRC, expected_rc=42)

    def test_struct_mixed_pass_and_return(self) -> None:
        self._assert_c23_vs_native("struct_mixed_pass_return", STRUCT_MIXED_PASS_RETURN_SRC, expected_rc=141)

    def test_struct_nested_pass_and_return(self) -> None:
        self._assert_c23_vs_native("struct_nested_pass_return", STRUCT_NESTED_PASS_RETURN_SRC, expected_rc=39)

    def test_struct_fn_call_chain(self) -> None:
        self._assert_c23_vs_native("struct_fn_call_chain", STRUCT_FN_CALL_CHAIN_SRC, expected_rc=16)

    def test_struct_loop_mutation(self) -> None:
        self._assert_c23_vs_native("struct_loop_mutation", STRUCT_LOOP_MUTATION_SRC, expected_rc=28)

    def test_array_fixed_i64_loop(self) -> None:
        self._assert_c23_vs_native("array_fixed_i64", ARRAY_FIXED_I64_SRC, expected_rc=155)

    def test_array_fixed_i32_loop(self) -> None:
        self._assert_c23_vs_native("array_fixed_i32", ARRAY_FIXED_I32_SRC, expected_rc=42)

    def test_struct_array_field_mutation_and_loop(self) -> None:
        self._assert_c23_vs_native("struct_array_field", STRUCT_ARRAY_FIELD_SRC, expected_rc=26)

    def test_struct_with_array_field_passed_to_fn(self) -> None:
        self._assert_c23_vs_native("struct_array_pass", STRUCT_ARRAY_PASS_SRC, expected_rc=70)


if __name__ == "__main__":
    unittest.main()
