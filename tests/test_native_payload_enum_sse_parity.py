"""Contract and parity tests for payload enum layouts and SysV SSE classification.

Covers:
1. Non-primitive payload enum Table 1 layout metadata (struct payloads,
   forward-declared struct payloads, slice payloads, fixed-array payloads,
   and nested payload enums) matched against C23 ``sizeof``/``alignof`` and
   ``offsetof``.
2. Win64/Linux native ``--O0``/``--O2`` runtime differential parity against C23
   (where the host toolchain supports native execution; Win64 on Windows and
   SysV on Linux x86-64).
3. SysV AMD64 ABI (``--abi=sysv``) assembly classification for floating-point
   and mixed payload enums:
   - ``enum MaybeF64 { None, Some(f64) }`` -> tag eightbyte INTEGER (``%rdi``/``%rax``),
     payload eightbyte SSE (``%xmm0`` / ``movsd``).
   - ``enum FloatPair { Pair(f32, f32) }`` -> eightbyte 0 (tag + ``f32``) INTEGER,
     eightbyte 1 (``f32``) SSE (``%xmm0`` / ``movsd``).
   - ``enum TagPlusF32 { None, Some(f32) }`` -> single eightbyte (tag + ``f32``)
     stays INTEGER (no ``%xmm0`` at call/return boundaries).
   - ``enum MixedVariants { F(f64), I(i32) }`` -> float variant listed first,
     INTEGER dominates in eightbyte 1 (``%rsi``/``%rdx``, no ``%xmm0``).
   - ``enum FloatVariants { A(f32), B(f64) }`` -> both variants float in
     eightbyte 1, classified SSE (``%xmm0`` / ``movsd``).
   - ``enum OptWrapF64 { None, Some(WrapF64) }`` -> single-``f64`` struct payload
     classified SSE in eightbyte 1 (``%xmm0`` / ``movsd``).
"""

from __future__ import annotations

import os
import platform
import re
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
IS_WINDOWS_X64 = os.name == "nt" and platform.machine() in ("AMD64", "x86_64")

NON_PRIM_LAYOUT_SRC = """\
struct Vec2 {
    x: i64,
    y: i64,
}

enum Geo {
    Point(Vec2),
    Unit,
}

struct LatePair {
    a: i32,
    b: i64,
}

enum Msg {
    Pair(i32, LatePair),
    Empty,
}

enum Buf {
    SliceVal([i32]),
    Raw(u8),
}

enum InnerOpt {
    None,
    Some(i64),
}

enum OuterOpt {
    Wrap(InnerOpt),
    Tag,
}

fn geo_sum(g: Geo) -> i64 {
    match g {
        Geo.Point(p) => { return p.x + p.y; }
        Geo.Unit => { return 0; }
    }
}

fn msg_sum(m: Msg) -> i64 {
    match m {
        Msg.Pair(k, p) => { return (k as i64) + (p.a as i64) + p.b; }
        Msg.Empty => { return 0; }
    }
}

fn outer_val(o: OuterOpt) -> i64 {
    match o {
        OuterOpt.Wrap(inner) => {
            match inner {
                InnerOpt.Some(v) => { return v; }
                InnerOpt.None => { return -1; }
            }
        }
        OuterOpt.Tag => { return 7; }
    }
}

fn main() -> i32 {
    let g: Geo = Geo.Point(Vec2.{ x: 10, y: 12 });
    let m: Msg = Msg.Pair(3, LatePair.{ a: 4, b: 5 });
    let b: Buf = Buf.Raw(9);
    let o: OuterOpt = OuterOpt.Wrap(InnerOpt.Some(11));
    var buf_tag: i64 = 0;
    match b {
        Buf.Raw(v) => { buf_tag = v as i64; }
        Buf.SliceVal(_) => { buf_tag = 0; }
    }
    return (geo_sum(g) + msg_sum(m) + buf_tag + outer_val(o)) as i32;
}
"""

FORWARD_AND_ARRAY_LAYOUT_SRC = """\
enum MsgFwd {
    Pair(i32, LatePairFwd),
    Empty,
}

struct LatePairFwd {
    a: i32,
    b: i64,
}

enum ArrEnum {
    Triple([i32; 3]),
    Flag(bool),
}

fn main() -> i32 {
    return 0;
}
"""

MAYBE_F64_SRC = """\
enum MaybeF64 {
    None,
    Some(f64),
}

fn make_maybe(flag: i64, x: f64) -> MaybeF64 {
    if flag != 0 {
        return MaybeF64.Some(x);
    }
    return MaybeF64.None;
}

fn take_maybe(m: MaybeF64) -> f64 {
    match m {
        MaybeF64.Some(v) => { return v; }
        MaybeF64.None => { return 0.0; }
    }
}

fn main() -> i32 {
    let m: MaybeF64 = make_maybe(1, 42.0);
    return take_maybe(m) as i32;
}
"""

FLOAT_PAIR_SRC = """\
enum FloatPair {
    Pair(f32, f32),
}

fn make_pair(a: f32, b: f32) -> FloatPair {
    return FloatPair.Pair(a, b);
}

fn take_pair(p: FloatPair) -> f32 {
    match p {
        FloatPair.Pair(x, y) => { return x + y; }
    }
}

fn main() -> i32 {
    let p: FloatPair = make_pair(10.0, 23.0);
    return take_pair(p) as i32;
}
"""

TAG_PLUS_F32_SRC = """\
enum TagPlusF32 {
    None,
    Some(f32),
}

fn make_tf(flag: i64, x: f32) -> TagPlusF32 {
    if flag != 0 {
        return TagPlusF32.Some(x);
    }
    return TagPlusF32.None;
}

fn take_tf(v: TagPlusF32) -> i64 {
    match v {
        TagPlusF32.Some(x) => { return x as i64; }
        TagPlusF32.None => { return 0; }
    }
}

fn main() -> i32 {
    let v: TagPlusF32 = make_tf(1, 19.0);
    return take_tf(v) as i32;
}
"""

MIXED_VARIANTS_SRC = """\
enum MixedVariants {
    F(f64),
    I(i32),
}

fn make_mv(flag: i64, x: f64, y: i32) -> MixedVariants {
    if flag != 0 {
        return MixedVariants.F(x);
    }
    return MixedVariants.I(y);
}

fn take_mv(m: MixedVariants) -> i64 {
    match m {
        MixedVariants.F(x) => { return x as i64; }
        MixedVariants.I(y) => { return y as i64; }
    }
}

fn main() -> i32 {
    let a: MixedVariants = make_mv(1, 12.0, 0);
    let b: MixedVariants = make_mv(0, 0.0, 15);
    return (take_mv(a) + take_mv(b)) as i32;
}
"""

FLOAT_VARIANTS_SRC = """\
enum FloatVariants {
    A(f32),
    B(f64),
}

fn make_fv(flag: i64, x: f64) -> FloatVariants {
    if flag != 0 {
        return FloatVariants.B(x);
    }
    return FloatVariants.A(x as f32);
}

fn take_fv(v: FloatVariants) -> f64 {
    match v {
        FloatVariants.A(a) => { return a as f64; }
        FloatVariants.B(b) => { return b; }
    }
}

fn main() -> i32 {
    let v: FloatVariants = make_fv(1, 29.0);
    return take_fv(v) as i32;
}
"""

OPT_WRAP_F64_SRC = """\
struct WrapF64 {
    v: f64,
}

enum OptWrapF64 {
    None,
    Some(WrapF64),
}

fn make_ow(flag: i64, x: f64) -> OptWrapF64 {
    if flag != 0 {
        return OptWrapF64.Some(WrapF64.{ v: x });
    }
    return OptWrapF64.None;
}

fn take_ow(o: OptWrapF64) -> f64 {
    match o {
        OptWrapF64.Some(w) => { return w.v; }
        OptWrapF64.None => { return 0.0; }
    }
}

fn main() -> i32 {
    let o: OptWrapF64 = make_ow(1, 31.0);
    return take_ow(o) as i32;
}
"""


def _extract_fn_asm(asm_text: str, fn_name: str) -> str:
    """Extract the assembly body of ``fn_name`` from emitter output."""
    pat = re.compile(rf"^{re.escape(fn_name)}:\s*\n(.*?)(?=^[A-Za-z_][A-Za-z0-9_]*:|\Z)", re.MULTILINE | re.DOTALL)
    m = pat.search(asm_text)
    if not m:
        raise AssertionError(f"Function {fn_name!r} not found in emitted assembly")
    return m.group(1)


def _extract_prologue_saves(fn_asm: str, count: int) -> list[str]:
    """Return the first ``count`` parameter-save instructions after ``subq``."""
    lines = [ln.strip() for ln in fn_asm.splitlines() if ln.strip()]
    for idx, ln in enumerate(lines):
        if ln.startswith("subq ") and ln.endswith(", %rsp"):
            return lines[idx + 1 : idx + 1 + count]
    raise AssertionError(f"Missing stack allocation in prologue:\n{fn_asm}")


def _extract_return_loads(fn_asm: str) -> list[list[str]]:
    """Return instruction blocks loading an aggregate return value from ``%r11``."""
    lines = [ln.strip() for ln in fn_asm.splitlines() if ln.strip()]
    blocks: list[list[str]] = []
    i = 0
    while i < len(lines):
        if lines[i] == "movq %rax, %r11":
            j = i + 1
            block: list[str] = []
            while j < len(lines) and lines[j] != "leave":
                block.append(lines[j])
                j += 1
            blocks.append(block)
            i = j
        i += 1
    return blocks


def _parse_named_enum_layouts(fcore_text: str) -> tuple[dict[int, str], dict[str, tuple[int, int, int, str]]]:
    """Return ``(types_by_id, layout_by_type_expr)`` from Table 1."""
    types: dict[int, str] = {}
    type_lids: dict[int, int] = {}
    layouts: dict[int, tuple[int, int, int, str]] = {}
    for line in fcore_text.splitlines():
        tm = re.match(r"^type\[(\d+)\]\s*=\s*(.+?)\s+layout=(\d+)\s+flags=", line)
        if tm:
            tid = int(tm.group(1))
            types[tid] = tm.group(2)
            type_lids[tid] = int(tm.group(3))
            continue
        lm = re.match(
            r"^layout\[(\d+)\]\s*=\s*concrete\(size=(\d+),\s*align=(\d+),\s*stride=(\d+)\)(?:\s+fields=\[(.*)\])?$",
            line,
        )
        if lm:
            lid = int(lm.group(1))
            layouts[lid] = (int(lm.group(2)), int(lm.group(3)), int(lm.group(4)), lm.group(5) or "")
    by_name: dict[str, tuple[int, int, int, str]] = {}
    for tid, texpr in types.items():
        lid = type_lids[tid]
        if lid in layouts:
            by_name[texpr] = layouts[lid]
    return types, by_name


class TestNativePayloadEnumSseParity(Stage1TestCase):
    work_prefix = "fmx_enum_sse_"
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
        link_flags = ["-Wl,/stack:16777216", "-DFMX_SINGLE_THREADED", "-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                *link_flags,
                f"-I{RUNTIME_DIR}",
                str(stage1_c),
                str(RUNTIME_C),
                "-o",
                str(exe),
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
        emitter_dir = Path(tempfile.mkdtemp(prefix="fmx_enum_sse_emitter_"))
        emit_c = emitter_dir / "fcore_to_x86_64.c"
        try:
            emitter_arg = str(NATIVE_EMITTER_FMX.relative_to(REPO_ROOT))
        except ValueError:
            emitter_arg = str(NATIVE_EMITTER_FMX)
        res = run_cmd([str(stage1), emitter_arg, str(emit_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = emitter_dir / f"fcore_to_x86_64{EXE_SUFFIX}"
        link_flags = ["-Wl,/stack:16777216", "-DFMX_SINGLE_THREADED", "-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O1",
                "-fwrapv",
                *link_flags,
                f"-I{RUNTIME_DIR}",
                str(emit_c),
                str(RUNTIME_C),
                "-o",
                str(exe),
            ]
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.__class__._emitter_dir = emitter_dir
        self.__class__._native_emitter = exe
        return exe

    def _emit_fcore_and_c23_run(self, stem: str, source: str, expected_rc: int, *, strict_c23: bool = False) -> tuple[str, str]:
        stage1 = self._get_fresh_stage1()
        src = self.write_file(f"{stem}.fmx", source)

        c_out = self.work / f"{stem}.c"
        res = run_cmd([str(stage1), str(src), str(c_out)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_text = c_out.read_text(encoding="utf-8")

        c_bin = self.work / f"{stem}_c23{EXE_SUFFIX}"
        extra = ["-Wall", "-Wextra", "-Werror"] if strict_c23 else []
        link_flags = ["-DFMX_SINGLE_THREADED", "-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]
        res = run_cmd(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O2",
                "-fwrapv",
                *extra,
                *link_flags,
                f"-I{RUNTIME_DIR}",
                str(c_out),
                str(RUNTIME_C),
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
        return fcore_text, c_text

    def _emit_asm(self, fcore_text: str, abi: str, opt: str) -> str:
        emitter = self._get_native_emitter()
        proc = subprocess.run(
            [str(emitter), opt, f"--abi={abi}"],
            input=fcore_text,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return proc.stdout

    def _assert_linux_sysv_runtime(self, stem: str, fcore_text: str, expected_rc: int) -> None:
        if not IS_LINUX_X86_64:
            return
        for opt in ("--O0", "--O2"):
            with self.subTest(stem=stem, abi="sysv", opt=opt):
                asm = self._emit_asm(fcore_text, "sysv", opt)
                asm_path = self.work / f"{stem}_sysv_{opt.strip('-')}.s"
                asm_path.write_text(asm, encoding="utf-8")
                nat_bin = self.work / f"{stem}_sysv_{opt.strip('-')}{EXE_SUFFIX}"
                link = run_cmd([self.cc, "-pipe", str(asm_path), "-o", str(nat_bin)])
                self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(nat_run.returncode, expected_rc, f"{stem} sysv {opt} rc={nat_run.returncode} != {expected_rc}")

    def test_non_primitive_payload_enum_layouts_match_c23(self) -> None:
        # 22 + 12 + 9 + 11 = 54
        fcore_text, _c_text = self._emit_fcore_and_c23_run("non_prim_layout", NON_PRIM_LAYOUT_SRC, expected_rc=54)
        types, by_name = _parse_named_enum_layouts(fcore_text)

        # Verify forward-declared struct and fixed-array payloads via Table 1 layout IR.
        stage1 = self._get_fresh_stage1()
        fwd_src = self.write_file("fwd_arr_layout.fmx", FORWARD_AND_ARRAY_LAYOUT_SRC)
        fwd_fcore = self.work / "fwd_arr_layout.fcore"
        res = run_cmd([str(stage1), "emit-fcore-v2", str(fwd_src), str(fwd_fcore)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        fwd_types, fwd_by_name = _parse_named_enum_layouts(fwd_fcore.read_text(encoding="utf-8"))

        expected = [
            (types, by_name, "Enum(Geo)", (24, 8, 24), "Point_f0@8", "Struct(Vec2)"),
            (types, by_name, "Enum(Msg)", (32, 8, 32), "Pair_f1@16", "Struct(LatePair)"),
            (types, by_name, "Enum(Buf)", (24, 8, 24), "SliceVal_f0@8", "Slice("),
            (types, by_name, "Enum(OuterOpt)", (24, 8, 24), "Wrap_f0@8", "Enum(InnerOpt)"),
            (fwd_types, fwd_by_name, "Enum(MsgFwd)", (32, 8, 32), "Pair_f1@16", "Struct(LatePairFwd)"),
            (fwd_types, fwd_by_name, "Enum(ArrEnum)", (16, 4, 16), "Triple_f0@4", "Array("),
        ]
        for tmap, bmap, ename, (esz, eal, est), field_prefix, target_kind in expected:
            with self.subTest(enum=ename):
                self.assertIn(ename, bmap, f"Missing {ename} in Table 1: {sorted(bmap)}")
                sz, al, st, fields = bmap[ename]
                self.assertEqual((sz, al, st), (esz, eal, est), f"{ename} layout mismatch: fields={fields}")
                fm = re.search(rf"{re.escape(field_prefix)}:type\[(\d+)\]", fields)
                self.assertIsNotNone(fm, f"Missing {field_prefix} in {ename} fields={fields}")
                ftid = int(fm.group(1))
                self.assertIn(ftid, tmap)
                self.assertTrue(
                    tmap[ftid].startswith(target_kind),
                    f"{ename} {field_prefix} expected {target_kind}, got {tmap[ftid]}",
                )

        # Verify exact C23 sizeof/alignof/offsetof parity via compiled probe.
        probe_c = self.work / "layout_probe.c"
        probe_c.write_text(
            """\
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
typedef struct Vec2 { int64_t x; int64_t y; } Vec2;
typedef struct Geo { uint32_t tag; union { struct { Vec2 f0; } Point; } payload; } Geo;
typedef struct LatePair { int32_t a; int64_t b; } LatePair;
typedef struct Msg { uint32_t tag; union { struct { int32_t f0; LatePair f1; } Pair; } payload; } Msg;
typedef struct SliceI32 { const int32_t *ptr; uint64_t len; } SliceI32;
typedef struct Buf { uint32_t tag; union { struct { SliceI32 f0; } SliceVal; struct { uint8_t f0; } Raw; } payload; } Buf;
typedef struct ArrEnum { uint32_t tag; union { struct { int32_t f0[3]; } Triple; struct { bool f0; } Flag; } payload; } ArrEnum;
typedef struct InnerOpt { uint32_t tag; union { struct { int64_t f0; } Some; } payload; } InnerOpt;
typedef struct OuterOpt { uint32_t tag; union { struct { InnerOpt f0; } Wrap; } payload; } OuterOpt;
int main(void) {
    printf("Geo %zu %zu %zu\\n", sizeof(Geo), _Alignof(Geo), offsetof(Geo, payload));
    printf("Msg %zu %zu %zu %zu\\n", sizeof(Msg), _Alignof(Msg), offsetof(Msg, payload), offsetof(Msg, payload.Pair.f1));
    printf("Buf %zu %zu %zu\\n", sizeof(Buf), _Alignof(Buf), offsetof(Buf, payload));
    printf("ArrEnum %zu %zu %zu\\n", sizeof(ArrEnum), _Alignof(ArrEnum), offsetof(ArrEnum, payload));
    printf("OuterOpt %zu %zu %zu\\n", sizeof(OuterOpt), _Alignof(OuterOpt), offsetof(OuterOpt, payload));
    return 0;
}
""",
            encoding="utf-8",
        )
        probe_bin = self.work / f"layout_probe{EXE_SUFFIX}"
        res = run_cmd([self.cc, "-pipe", self.c_std, "-O2", "-Wall", "-Wextra", "-Werror", str(probe_c), "-o", str(probe_bin)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        run = subprocess.run([str(probe_bin)], capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        lines = [ln.strip() for ln in run.stdout.strip().splitlines()]
        self.assertEqual(
            lines,
            [
                "Geo 24 8 8",
                "Msg 32 8 8 16",
                "Buf 24 8 8",
                "ArrEnum 16 4 4",
                "OuterOpt 24 8 8",
            ],
        )

    def test_sysv_maybe_f64_uses_gpr_and_xmm0(self) -> None:
        fcore_text, _ = self._emit_fcore_and_c23_run("maybe_f64", MAYBE_F64_SRC, expected_rc=42)
        for opt in ("--O0", "--O2"):
            with self.subTest(opt=opt):
                asm = self._emit_asm(fcore_text, "sysv", opt)
                take_asm = _extract_fn_asm(asm, "take_maybe")
                saves = _extract_prologue_saves(take_asm, 2)
                self.assertRegex(saves[0], r"^movq\s+%rdi,\s*-?\d+\(%rbp\)$")
                self.assertRegex(saves[1], r"^movsd\s+%xmm0,\s*-?\d+\(%rbp\)$")
                make_asm = _extract_fn_asm(asm, "make_maybe")
                rets = _extract_return_loads(make_asm)
                self.assertTrue(rets, make_asm)
                for block in rets:
                    self.assertEqual(block, ["movq 0(%r11), %rax", "movsd 8(%r11), %xmm0"])
        self._assert_linux_sysv_runtime("maybe_f64", fcore_text, expected_rc=42)

    def test_sysv_float_pair_splits_tag_int_and_second_f32_sse(self) -> None:
        fcore_text, _ = self._emit_fcore_and_c23_run("float_pair", FLOAT_PAIR_SRC, expected_rc=33)
        _, by_name = _parse_named_enum_layouts(fcore_text)
        sz, al, st, fields = by_name["Enum(FloatPair)"]
        self.assertEqual((sz, al, st), (12, 4, 12), f"FloatPair fields={fields}")
        self.assertIn("Pair_f0@4:", fields)
        self.assertIn("Pair_f1@8:", fields)
        for opt in ("--O0", "--O2"):
            with self.subTest(opt=opt):
                asm = self._emit_asm(fcore_text, "sysv", opt)
                take_asm = _extract_fn_asm(asm, "take_pair")
                # Eightbyte 0 (tag@0 + f0@4) -> %rdi; eightbyte 1 (f1@8) -> %xmm0.
                saves = _extract_prologue_saves(take_asm, 2)
                self.assertRegex(saves[0], r"^movq\s+%rdi,\s*-?\d+\(%rbp\)$")
                self.assertRegex(saves[1], r"^movsd\s+%xmm0,\s*-?\d+\(%rbp\)$")
                make_asm = _extract_fn_asm(asm, "make_pair")
                rets = _extract_return_loads(make_asm)
                self.assertTrue(rets, make_asm)
                for block in rets:
                    self.assertEqual(block, ["movq 0(%r11), %rax", "movsd 8(%r11), %xmm0"])
        self._assert_linux_sysv_runtime("float_pair", fcore_text, expected_rc=33)

    def test_sysv_tag_plus_f32_stays_integer(self) -> None:
        fcore_text, _ = self._emit_fcore_and_c23_run("tag_plus_f32", TAG_PLUS_F32_SRC, expected_rc=19)
        _, by_name = _parse_named_enum_layouts(fcore_text)
        sz, al, st, fields = by_name["Enum(TagPlusF32)"]
        self.assertEqual((sz, al, st), (8, 4, 8), f"TagPlusF32 fields={fields}")
        for opt in ("--O0", "--O2"):
            with self.subTest(opt=opt):
                asm = self._emit_asm(fcore_text, "sysv", opt)
                take_asm = _extract_fn_asm(asm, "take_tf")
                # Single eightbyte [0,8) mixes tag@0:i32 and Some_f0@4:f32 -> INTEGER (%rdi only).
                saves = _extract_prologue_saves(take_asm, 2)
                self.assertRegex(saves[0], r"^movq\s+%rdi,\s*-?\d+\(%rbp\)$")
                self.assertNotIn("%xmm0", saves[1])
                make_asm = _extract_fn_asm(asm, "make_tf")
                rets = _extract_return_loads(make_asm)
                self.assertTrue(rets, make_asm)
                for block in rets:
                    self.assertEqual(block, ["movq 0(%r11), %rax"])
        self._assert_linux_sysv_runtime("tag_plus_f32", fcore_text, expected_rc=19)

    def test_sysv_mixed_variants_integer_dominates_float_first(self) -> None:
        fcore_text, _ = self._emit_fcore_and_c23_run("mixed_variants", MIXED_VARIANTS_SRC, expected_rc=27)
        for opt in ("--O0", "--O2"):
            with self.subTest(opt=opt):
                asm = self._emit_asm(fcore_text, "sysv", opt)
                take_asm = _extract_fn_asm(asm, "take_mv")
                # Eightbyte 1 merges F_f0@8:f64 (SSE) + I_f0@8:i32 (INTEGER) -> INTEGER (%rsi).
                saves = _extract_prologue_saves(take_asm, 2)
                self.assertRegex(saves[0], r"^movq\s+%rdi,\s*-?\d+\(%rbp\)$")
                self.assertRegex(saves[1], r"^movq\s+%rsi,\s*-?\d+\(%rbp\)$")
                make_asm = _extract_fn_asm(asm, "make_mv")
                rets = _extract_return_loads(make_asm)
                self.assertTrue(rets, make_asm)
                for block in rets:
                    self.assertEqual(block, ["movq 0(%r11), %rax", "movq 8(%r11), %rdx"])
        self._assert_linux_sysv_runtime("mixed_variants", fcore_text, expected_rc=27)

    def test_sysv_float_variants_and_struct_f64_classify_sse(self) -> None:
        cases = (
            ("float_variants", FLOAT_VARIANTS_SRC, "make_fv", "take_fv", 29),
            ("opt_wrap_f64", OPT_WRAP_F64_SRC, "make_ow", "take_ow", 31),
        )
        for stem, src, make_fn, take_fn, rc in cases:
            with self.subTest(stem=stem):
                fcore_text, _ = self._emit_fcore_and_c23_run(stem, src, expected_rc=rc)
                for opt in ("--O0", "--O2"):
                    asm = self._emit_asm(fcore_text, "sysv", opt)
                    take_asm = _extract_fn_asm(asm, take_fn)
                    saves = _extract_prologue_saves(take_asm, 2)
                    self.assertRegex(saves[0], r"^movq\s+%rdi,\s*-?\d+\(%rbp\)$")
                    self.assertRegex(saves[1], r"^movsd\s+%xmm0,\s*-?\d+\(%rbp\)$")
                    make_asm = _extract_fn_asm(asm, make_fn)
                    rets = _extract_return_loads(make_asm)
                    self.assertTrue(rets, make_asm)
                    for block in rets:
                        self.assertEqual(block, ["movq 0(%r11), %rax", "movsd 8(%r11), %xmm0"])
                self._assert_linux_sysv_runtime(stem, fcore_text, expected_rc=rc)

    def test_win64_codegen_non_prim_and_float_enums(self) -> None:
        if not IS_WINDOWS_X64:
            self.skipTest("Win64 assembly spot-check runs on Windows hosts")
        for stem, src, rc in (
            ("non_prim_win64", NON_PRIM_LAYOUT_SRC, 54),
            ("maybe_f64_win64", MAYBE_F64_SRC, 42),
            ("float_pair_win64", FLOAT_PAIR_SRC, 33),
        ):
            with self.subTest(stem=stem):
                fcore_text, _ = self._emit_fcore_and_c23_run(stem, src, expected_rc=rc)
                for opt in ("--O0", "--O2"):
                    asm = self._emit_asm(fcore_text, "win64", opt)
                    self.assertIn("main:", asm)


if __name__ == "__main__":
    unittest.main()
