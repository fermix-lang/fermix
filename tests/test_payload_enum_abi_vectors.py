#!/usr/bin/env python3
"""Payload Enum / Tagged Union ABI SSOT JSON vector consumer & differential test (#631).

Verifies:
  1. Schema, layout, and SysV AMD64 / Win64 MSVC call-plan invariants across all
     tagged-union vectors in `tests/fixtures/payload_enum_abi_vectors_v1.json`
     exported by Lean 4 `FermixFormal.AbiClassifier` (`fmx-tv --emit-payload-enum-abi-vectors`).
  2. Optional live regeneration check when `FERMIX_FORMAL_TV_BIN` is set.
  3. Live Linux x86-64 C23 physical layout parity (`sizeof`, `_Alignof`, `offsetof`)
     against the Lean 4 `AbiClassifier` golden numbers, plus live `fermix1`
     compilation & execution of matching Fermix payload enums.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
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

FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "payload_enum_abi_vectors_v1.json"
NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"
EXPECTED_SCHEMA = "fmx-payload-enum-abi-vectors-v1"
EXPECTED_SOURCE_MODULE = "FermixFormal.AbiClassifier"
IS_LINUX_X86_64 = platform.system() == "Linux" and platform.machine() in ("x86_64", "AMD64")
IS_WINDOWS_X64 = os.name == "nt" and platform.machine() in ("AMD64", "x86_64")

C23_LAYOUT_PROBE_SRC = r"""
#include <stdalign.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

typedef struct {
    int32_t tag;
    union {
        uint64_t ok_val;
        int32_t err_code;
    } payload;
} ResultU64Err;

typedef struct {
    int32_t tag;
    union {
        double f64_val;
        float f32_val;
    } payload;
} FloatPayloadEnum;

typedef struct {
    int32_t tag;
    union {
        struct { int64_t x; int64_t y; } rect;
        double radius;
    } payload;
} LargeShapeEnum;

_Static_assert(sizeof(ResultU64Err) == 16, "ResultU64Err total_size");
_Static_assert(alignof(ResultU64Err) == 8, "ResultU64Err total_align");
_Static_assert(offsetof(ResultU64Err, payload) == 8, "ResultU64Err payload_offset");

_Static_assert(sizeof(FloatPayloadEnum) == 16, "FloatPayloadEnum total_size");
_Static_assert(alignof(FloatPayloadEnum) == 8, "FloatPayloadEnum total_align");
_Static_assert(offsetof(FloatPayloadEnum, payload) == 8, "FloatPayloadEnum payload_offset");

_Static_assert(sizeof(LargeShapeEnum) == 24, "LargeShapeEnum total_size");
_Static_assert(alignof(LargeShapeEnum) == 8, "LargeShapeEnum total_align");
_Static_assert(offsetof(LargeShapeEnum, payload) == 8, "LargeShapeEnum payload_offset");

int main(void) {
    printf("%zu %zu %zu\n", sizeof(ResultU64Err), sizeof(FloatPayloadEnum), sizeof(LargeShapeEnum));
    return 0;
}
"""

FMX_PAYLOAD_ENUM_PROBE_SRC = """\
module payload_enum_abi_probe;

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

fn main() -> i32 using (IO) {
    let r: ResultU64Err = id_res(ResultU64Err.Ok(42u64));
    match r {
        ResultU64Err.Ok(v) => { @print(v); },
        ResultU64Err.Err(e) => { @print(e); },
    }
    let f: FloatPayloadEnum = id_flt(FloatPayloadEnum.F64(3.5));
    match f {
        FloatPayloadEnum.F64(v) => { @print(v as i64); },
        FloatPayloadEnum.F32(v) => { @print(v as i64); },
    }
    let s: LargeShapeEnum = id_shape(LargeShapeEnum.Rect(10, 20));
    match s {
        LargeShapeEnum.Rect(w, h) => { @print(w + h); },
        LargeShapeEnum.Circle(rad) => { @print(rad as i64); },
    }
    return 0;
}
"""

FMX_NATIVE_PAYLOAD_ENUM_PROBE_SRC = """\
module payload_enum_native_probe;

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
    let r: ResultU64Err = id_res(ResultU64Err.Ok(42u64));
    var out: i64 = 0;
    match r {
        ResultU64Err.Ok(ok_v) => { out += ok_v as i64; }
        ResultU64Err.Err(err_c) => { out += err_c as i64; }
    }
    let f: FloatPayloadEnum = id_flt(FloatPayloadEnum.F64(3.5));
    match f {
        FloatPayloadEnum.F64(f64_v) => { out += f64_v as i64; }
        FloatPayloadEnum.F32(f32_v) => { out += f32_v as i64; }
    }
    let s: LargeShapeEnum = id_shape(LargeShapeEnum.Rect(10, 20));
    match s {
        LargeShapeEnum.Rect(w, h) => { out += w + h; }
        LargeShapeEnum.Circle(rad) => { out += rad as i64; }
    }
    return out as i32;
}
"""


def _extract_fn_asm(asm: str, fn_name: str) -> str:
    m = re.search(rf"^{re.escape(fn_name)}:\n(.*?)(?=^\s*\.globl\s|^\s*\.section\s|\Z)", asm, re.MULTILINE | re.DOTALL)
    if m is None:
        raise AssertionError(f"Function {fn_name} not found in assembly")
    return m.group(1)


def _extract_prologue_saves(fn_asm: str, count: int, *, skip_win64_callee_saves: bool = False) -> list[str]:
    lines = [ln.strip() for ln in fn_asm.splitlines() if ln.strip()]
    start = 0
    for i, ln in enumerate(lines):
        if re.match(r"^subq\s+\$\d+,\s+%rsp$", ln):
            start = i + 1
            break
    pat = (
        r"^(movq|movsd|movss|movl)\s+%(rcx|rdx|r8|r9|xmm\d+),"
        if skip_win64_callee_saves
        else r"^(movq|movsd|movss|movl)\s+%(rdi|rsi|rdx|rcx|r8|r9|xmm\d+),"
    )
    saves = [ln for ln in lines[start:] if re.match(pat, ln)]
    return saves[:count]


def _extract_return_loads(fn_asm: str) -> list[str]:
    lines = [ln.strip() for ln in fn_asm.splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if ln == "ret":
            j = i - 1
            if j >= 0 and lines[j] == "leave":
                j -= 1
            block: list[str] = []
            while j >= 0 and re.match(r"^(movq|movsd)\s+\d+\(%r11\),\s+%(rax|rdx|xmm0|xmm1)$", lines[j]):
                block.append(lines[j])
                j -= 1
            block.reverse()
            return block
    return []


def _parse_enum_table1_layouts(fcore_text: str) -> dict[str, tuple[int, int, int, str]]:
    types: dict[int, str] = {}
    type_lids: dict[int, int] = {}
    layouts: dict[int, tuple[int, int, int, str]] = {}
    for line in fcore_text.splitlines():
        tm = re.match(r"^type\[(\d+)\]\s*=\s*(.+?)\s+layout=(\d+)\s+flags=", line)
        if tm:
            types[int(tm.group(1))] = tm.group(2)
            type_lids[int(tm.group(1))] = int(tm.group(3))
            continue
        lm = re.match(
            r"^layout\[(\d+)\]\s*=\s*concrete\(size=(\d+),\s*align=(\d+),\s*stride=(\d+)\)(?:\s+fields=\[(.*)\])?$",
            line,
        )
        if lm:
            layouts[int(lm.group(1))] = (int(lm.group(2)), int(lm.group(3)), int(lm.group(4)), lm.group(5) or "")
    by_name: dict[str, tuple[int, int, int, str]] = {}
    for tid, texpr in types.items():
        lid = type_lids[tid]
        if lid in layouts:
            by_name[texpr] = layouts[lid]
    return by_name


class PayloadEnumAbiVectorTests(Stage1TestCase):
    work_prefix = "fmx_pe_abi_"
    detect_c_std = True
    _fresh_stage1: Path | None = None
    _emitter_dir: Path | None = None
    _native_emitter: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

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
        link_flags = (
            ["-Wl,/stack:16777216", "-DFMX_SINGLE_THREADED", "-D_CRT_SECURE_NO_WARNINGS"]
            if os.name == "nt"
            else ["-pthread"]
        )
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
        env_bin = os.environ.get("FERMIX_NATIVE_EMITTER_BIN")
        if env_bin and Path(env_bin).is_file():
            return Path(env_bin)
        if self._native_emitter is not None and self._native_emitter.is_file():
            return self._native_emitter
        stage1 = self._get_fresh_stage1()
        emitter_dir = Path(tempfile.mkdtemp(prefix="fmx_pe_emitter_"))
        emit_c = emitter_dir / "fcore_to_x86_64.c"
        try:
            emitter_arg = str(NATIVE_EMITTER_FMX.relative_to(REPO_ROOT))
        except ValueError:
            emitter_arg = str(NATIVE_EMITTER_FMX)
        res = run_cmd([str(stage1), emitter_arg, str(emit_c)])
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        exe = emitter_dir / f"fcore_to_x86_64{EXE_SUFFIX}"
        link_flags = (
            ["-Wl,/stack:16777216", "-DFMX_SINGLE_THREADED", "-D_CRT_SECURE_NO_WARNINGS"]
            if os.name == "nt"
            else ["-pthread"]
        )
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

    def test_schema_and_golden_payload_enum_invariants(self) -> None:
        self.assertEqual(self.fixture["schema"], EXPECTED_SCHEMA)
        self.assertEqual(self.fixture["source_module"], EXPECTED_SOURCE_MODULE)
        vectors = self.fixture["vectors"]
        self.assertEqual(len(vectors), 3)

        by_name = {v["name"]: v for v in vectors}
        self.assertEqual(
            set(by_name.keys()),
            {"ResultU64Err", "FloatPayloadEnum", "LargeShapeEnum"},
        )

        # Universal tagged-union layout invariants
        for name, v in by_name.items():
            self.assertGreaterEqual(v["payload_offset"], v["tag_size"], name)
            self.assertEqual(v["total_size"] % v["total_align"], 0, name)
            self.assertGreaterEqual(v["total_size"], v["payload_offset"] + v["max_payload_size"], name)
            self.assertEqual(len(v["plans"]), 3, name)
            if v["total_size"] <= 16:
                self.assertEqual(v["sysv_eb0"], "integer", f"{name}: tag eightbyte must be integer")
            else:
                self.assertEqual(v["sysv_eb0"], "memory", name)
                self.assertEqual(v["sysv_eb1"], "memory", name)

        # ResultU64Err: 16B (integer, integer)
        r = by_name["ResultU64Err"]
        self.assertEqual((r["tag_size"], r["payload_offset"], r["total_align"], r["total_size"]), (4, 8, 8, 16))
        self.assertEqual((r["sysv_eb0"], r["sysv_eb1"]), ("integer", "integer"))
        r_plans = {p["name"]: p for p in r["plans"]}
        self.assertEqual(r_plans["sysv_extern_c_ResultU64Err_id"]["ret"], {"mode": "two_regs", "reg0": "rax", "reg1": "rdx"})
        self.assertEqual(r_plans["sysv_extern_c_ResultU64Err_id"]["args"], [{"mode": "two_regs", "reg0": "rdi", "reg1": "rsi"}])
        self.assertEqual(r_plans["win64_extern_c_ResultU64Err_id"]["ret"], {"mode": "sret", "reg": "rcx"})
        self.assertEqual(r_plans["win64_extern_c_ResultU64Err_id"]["shadow_space_bytes"], 32)

        # FloatPayloadEnum: 16B (integer, sse)
        f = by_name["FloatPayloadEnum"]
        self.assertEqual((f["tag_size"], f["payload_offset"], f["total_align"], f["total_size"]), (4, 8, 8, 16))
        self.assertEqual((f["sysv_eb0"], f["sysv_eb1"]), ("integer", "sse"))
        f_plans = {p["name"]: p for p in f["plans"]}
        self.assertEqual(f_plans["sysv_extern_c_FloatPayloadEnum_id"]["ret"], {"mode": "two_regs", "reg0": "rax", "reg1": "xmm0"})
        self.assertEqual(f_plans["sysv_extern_c_FloatPayloadEnum_id"]["args"], [{"mode": "two_regs", "reg0": "rdi", "reg1": "xmm0"}])

        # LargeShapeEnum: 24B (memory, memory)
        s = by_name["LargeShapeEnum"]
        self.assertEqual((s["tag_size"], s["payload_offset"], s["total_align"], s["total_size"]), (4, 8, 8, 24))
        self.assertEqual((s["sysv_eb0"], s["sysv_eb1"]), ("memory", "memory"))
        s_plans = {p["name"]: p for p in s["plans"]}
        self.assertEqual(s_plans["sysv_extern_c_LargeShapeEnum_id"]["ret"], {"mode": "sret", "reg": "rdi"})
        self.assertEqual(s_plans["sysv_extern_c_LargeShapeEnum_id"]["args"], [{"mode": "by_val_stack", "offset": 0, "size": 24}])
        self.assertEqual(s_plans["sysv_internal_LargeShapeEnum_id"]["args"], [{"mode": "by_ptr_reg", "reg": "rsi"}])

    def test_optional_live_fmx_tv_regeneration_matches_fixture(self) -> None:
        tv_bin = os.environ.get("FERMIX_FORMAL_TV_BIN")
        if not tv_bin:
            self.skipTest("FERMIX_FORMAL_TV_BIN not set")
        proc = subprocess.run([tv_bin, "--emit-payload-enum-abi-vectors"], capture_output=True, check=False)
        self.assertEqual(
            proc.returncode,
            0,
            f"fmx-tv --emit-payload-enum-abi-vectors failed:\n{proc.stderr.decode('utf-8', errors='replace')}",
        )
        live = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(
            live,
            self.fixture,
            "Live fmx-tv --emit-payload-enum-abi-vectors differs from tests/fixtures/payload_enum_abi_vectors_v1.json",
        )

    def test_live_c23_physical_layout_and_fermix1_execution_parity(self) -> None:
        if platform.system() != "Linux" or platform.machine() not in ("x86_64", "AMD64"):
            self.skipTest("Linux x86-64 only")

        td = self.work / "payload_enum_abi"
        td.mkdir(parents=True, exist_ok=True)
        # 1. Compile and run C23 _Static_assert physical layout probe
        c_probe = td / "layout_probe.c"
        c_exe = td / f"layout_probe{EXE_SUFFIX}"
        c_probe.write_text(C23_LAYOUT_PROBE_SRC, encoding="utf-8")
        c_res = run_cmd([self.cc, self.c_std, "-pipe", "-Wall", "-Wextra", "-Werror", str(c_probe), "-o", str(c_exe)])
        self.assertEqual(c_res.returncode, 0, f"C23 layout probe failed:\n{c_res.stderr}")
        c_run = run_cmd([str(c_exe)])
        self.assertEqual(c_run.returncode, 0, c_run.stderr)
        self.assertEqual(c_run.stdout.strip(), "16 16 24")

        # 2. Compile and run Fermix payload enum probe through fermix1 C23 backend
        fmx_src = td / "probe.fmx"
        fmx_c = td / "probe.c"
        fmx_exe = td / f"probe{EXE_SUFFIX}"
        fmx_src.write_text(FMX_PAYLOAD_ENUM_PROBE_SRC, encoding="utf-8")
        emit_res = self.run_fmx("emit", str(fmx_src), str(fmx_c))
        self.assertEqual(emit_res.returncode, 0, f"fermix1 emit-c failed:\n{emit_res.stderr}")
        cc_res = run_cmd(
            [
                self.cc,
                self.c_std,
                "-pipe",
                "-fwrapv", "-pthread",
                f"-I{RUNTIME_DIR}",
                str(fmx_c),
                str(RUNTIME_C),
                "-o",
                str(fmx_exe),
                "-lm",
            ]
        )
        self.assertEqual(cc_res.returncode, 0, f"C23 compile failed:\n{cc_res.stderr}")
        fmx_run = run_cmd([str(fmx_exe)])
        self.assertEqual(fmx_run.returncode, 0, fmx_run.stderr)
        self.assertEqual(fmx_run.stdout.strip().splitlines(), ["42", "3", "30"])

    def test_three_way_native_backend_payload_enum_parity(self) -> None:
        by_name = {v["name"]: v for v in self.fixture["vectors"]}
        stage1 = self._get_fresh_stage1()
        emitter = self._get_native_emitter()

        if os.name == "nt":
            td_abs = Path(tempfile.mkdtemp(prefix="_fmx_pe_3way_", dir=str(REPO_ROOT)))
            self.addCleanup(shutil.rmtree, td_abs, True)
            td = td_abs.relative_to(REPO_ROOT)
        else:
            td = self.work / "pe_3way"
            td.mkdir(parents=True, exist_ok=True)
        src = td / "native_probe.fmx"
        c_out = td / "native_probe.c"
        fcore_out = td / "native_probe.fcore"
        src.write_text(FMX_NATIVE_PAYLOAD_ENUM_PROBE_SRC, encoding="utf-8")

        # 1. C23 backend reference execution (rc = 42 + 3 + 30 = 75)
        expected_rc = 75
        r_emit = run_cmd([str(stage1), "emit", str(src), str(c_out)])
        self.assertEqual(r_emit.returncode, 0, r_emit.stderr or r_emit.stdout)
        c_exe = td / f"native_probe_c23{EXE_SUFFIX}"
        link_flags = (
            ["-DFMX_SINGLE_THREADED", "-D_CRT_SECURE_NO_WARNINGS"]
            if os.name == "nt"
            else ["-pthread", "-lm"]
        )
        r_cc = run_cmd(
            [
                self.cc,
                self.c_std,
                "-pipe",
                "-O2",
                "-fwrapv",
                *link_flags,
                f"-I{RUNTIME_DIR}",
                str(c_out),
                str(RUNTIME_C),
                "-o",
                str(c_exe),
            ]
        )
        self.assertEqual(r_cc.returncode, 0, r_cc.stderr or r_cc.stdout)
        c_run = subprocess.run([str(c_exe)], capture_output=True, text=True, check=False)
        self.assertEqual(c_run.returncode, expected_rc, f"C23 rc={c_run.returncode} != {expected_rc}")

        # 2. F-Core v2 Table 1 layouts match Lean 4 AbiClassifier golden vectors
        r_fc = run_cmd([str(stage1), "emit-fcore-v2", str(src), str(fcore_out)])
        self.assertEqual(r_fc.returncode, 0, r_fc.stderr or r_fc.stdout)
        fcore_text = fcore_out.read_text(encoding="utf-8")
        layouts = _parse_enum_table1_layouts(fcore_text)
        for ename in ("ResultU64Err", "FloatPayloadEnum", "LargeShapeEnum"):
            vec = by_name[ename]
            key = f"Enum({ename})"
            self.assertIn(key, layouts, f"Missing {key} in Table 1: {sorted(layouts)}")
            sz, al, st, fields = layouts[key]
            self.assertEqual(
                (sz, al, st),
                (vec["total_size"], vec["total_align"], vec["total_size"]),
                f"{ename} Table 1 mismatch: fields={fields}",
            )
            self.assertIn(f"@{vec['payload_offset']}:", fields, f"{ename} payload offset mismatch: {fields}")

        # 3. SysV AMD64 assembly matches Lean 4 call-plan registers (--O0 / --O2)
        for opt in ("--O0", "--O2"):
            with self.subTest(abi="sysv", opt=opt):
                proc = subprocess.run(
                    [str(emitter), opt, "--abi=sysv"],
                    input=fcore_text,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                asm = proc.stdout

                # ResultU64Err: 16B (integer, integer) -> rdi/rsi arg, rax/rdx ret
                id_res_asm = _extract_fn_asm(asm, "id_res")
                res_saves = _extract_prologue_saves(id_res_asm, 2)
                self.assertRegex(res_saves[0], r"^movq\s+%rdi,\s*-?\d+\(%rbp\)$")
                self.assertRegex(res_saves[1], r"^movq\s+%rsi,\s*-?\d+\(%rbp\)$")
                self.assertEqual(_extract_return_loads(id_res_asm), ["movq 0(%r11), %rax", "movq 8(%r11), %rdx"])

                # FloatPayloadEnum: 16B (integer, sse) -> rdi/xmm0 arg, rax/xmm0 ret
                id_flt_asm = _extract_fn_asm(asm, "id_flt")
                flt_saves = _extract_prologue_saves(id_flt_asm, 2)
                self.assertRegex(flt_saves[0], r"^movq\s+%rdi,\s*-?\d+\(%rbp\)$")
                self.assertRegex(flt_saves[1], r"^movsd\s+%xmm0,\s*-?\d+\(%rbp\)$")
                self.assertEqual(_extract_return_loads(id_flt_asm), ["movq 0(%r11), %rax", "movsd 8(%r11), %xmm0"])

                # LargeShapeEnum: 24B internal -> sret in rdi, by_ptr_reg in rsi
                id_shape_asm = _extract_fn_asm(asm, "id_shape")
                shape_saves = _extract_prologue_saves(id_shape_asm, 2)
                self.assertRegex(shape_saves[0], r"^movq\s+%rdi,\s*-?\d+\(%rbp\)$")
                self.assertRegex(shape_saves[1], r"^movq\s+%rsi,\s*-?\d+\(%rbp\)$")

                # Execute native SysV binary on Linux x86-64
                if IS_LINUX_X86_64:
                    asm_path = td / f"native_probe_sysv_{opt.strip('-')}.s"
                    nat_exe = td / f"native_probe_sysv_{opt.strip('-')}{EXE_SUFFIX}"
                    asm_path.write_text(asm, encoding="utf-8")
                    link = run_cmd([self.cc, "-pipe", str(asm_path), "-o", str(nat_exe)])
                    self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                    nat_run = subprocess.run([str(nat_exe)], capture_output=True, text=True, check=False)
                    self.assertEqual(nat_run.returncode, expected_rc, f"sysv {opt} rc={nat_run.returncode} != {expected_rc}")

        # 4. Win64 MSVC assembly & runtime execution on Windows x64 (--O0 / --O2)
        if IS_WINDOWS_X64:
            for opt in ("--O0", "--O2"):
                with self.subTest(abi="win64", opt=opt):
                    proc = subprocess.run(
                        [str(emitter), opt, "--abi=win64"],
                        input=fcore_text,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                    asm = proc.stdout
                    for fn_name in ("id_res", "id_flt", "id_shape"):
                        fn_asm = _extract_fn_asm(asm, fn_name)
                        saves = _extract_prologue_saves(fn_asm, 2, skip_win64_callee_saves=True)
                        self.assertRegex(saves[0], r"^movq\s+%rcx,\s*-?\d+\(%rbp\)$")
                        self.assertRegex(saves[1], r"^movq\s+%rdx,\s*-?\d+\(%rbp\)$")
                    asm_path = td / f"native_probe_win64_{opt.strip('-')}.s"
                    nat_exe = td / f"native_probe_win64_{opt.strip('-')}{EXE_SUFFIX}"
                    asm_path.write_text(asm, encoding="utf-8")
                    link = run_cmd([self.cc, "--target=x86_64-pc-windows-msvc", "-fuse-ld=lld", str(asm_path), "-o", str(nat_exe)])
                    self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                    nat_run = subprocess.run([str(nat_exe)], capture_output=True, text=True, check=False)
                    self.assertEqual(nat_run.returncode, expected_rc, f"win64 {opt} rc={nat_run.returncode} != {expected_rc}")


if __name__ == "__main__":
    unittest.main()
