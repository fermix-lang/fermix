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
import subprocess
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
EXPECTED_SCHEMA = "fmx-payload-enum-abi-vectors-v1"
EXPECTED_SOURCE_MODULE = "FermixFormal.AbiClassifier"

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


class PayloadEnumAbiVectorTests(Stage1TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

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


if __name__ == "__main__":
    unittest.main()
