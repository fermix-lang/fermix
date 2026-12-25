#!/usr/bin/env python3
"""Regression test for F-Core v2 declaration classification of frozen/resilient enums.

Previously, `bootstrap/stage1/src/fcore_v2.fmx` classified `frozen enum` and
`resilient enum` (with or without `pub`) as `FC2_DECL_STRUCT`, causing
`emit --profile=library` to emit malformed `typedef struct enum { ... } enum;`.
"""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import RUNTIME_DIR, Stage1TestCase, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import RUNTIME_DIR, Stage1TestCase, run_cmd

ENUM_FIXTURE_SRC = """\
export module fcore_v2_frozen_enum;

frozen enum PlainFrozen {
    PF_A = 0,
    PF_B = 2,
}

pub frozen enum PubFrozen {
    PubF_C = 1,
    PubF_D = 3,
}

resilient enum PlainResilient {
    PR_E = 0,
    PR_F = 4,
}

pub resilient enum PubResilient {
    PubR_G = 0,
    PubR_H = 5,
}

pub frozen enum PayloadFrozen {
    Empty,
    Num(i64),
    Pair(i32, i32),
}

pub resilient enum PayloadResilient {
    NoneVal,
    One(i64),
}

pub frozen struct KeepFrozenStruct {
    pub x: i64,
}

pub resilient struct KeepResilientStruct {
    pub y: i64,
}

pub export "C" fn use_pub_frozen(v: PubFrozen) -> i64 {
    return v as i64;
}

pub export "C" fn use_pub_resilient(v: PubResilient) -> i64 {
    return v as i64;
}

pub export "C" fn use_payload_frozen(m: PayloadFrozen) -> i64 {
    match m {
        PayloadFrozen.Empty => { return 0; },
        PayloadFrozen.Num(n) => { return n; },
        PayloadFrozen.Pair(a, b) => { return (a as i64) + (b as i64); },
    }
}

pub export "C" fn use_payload_resilient(m: PayloadResilient) -> i64 {
    match m {
        PayloadResilient.NoneVal => { return 0; },
        PayloadResilient.One(n) => { return n; },
    }
}

pub export "C" fn use_structs(a: KeepFrozenStruct, inout b: KeepResilientStruct) -> i64 {
    b.y = b.y + a.x;
    return b.y;
}
"""


class FcoreV2FrozenEnumTests(Stage1TestCase):
    """Ensure frozen/resilient enums classify as FC2_DECL_ENUM end-to-end."""

    work_prefix = "fermix_fc2_frozen_enum_"

    def test_emit_library_and_strict_c23_compile(self) -> None:
        fmx = self.write_file("fcore_v2_frozen_enum.fmx", ENUM_FIXTURE_SRC)
        c_out = self.work / "fcore_v2_frozen_enum.c"
        obj_out = self.work / "fcore_v2_frozen_enum.o"

        em = self.run_fmx("emit", "--profile=library", str(fmx), str(c_out))
        self.assertEqual(em.returncode, 0, em.stdout + em.stderr)
        c_text = c_out.read_text(encoding="utf-8")

        self.assertNotIn("typedef struct enum", c_text, c_text)
        self.assertNotIn("} enum;", c_text, c_text)
        for expected in (
            "typedef uint32_t PlainFrozen;",
            "typedef uint32_t PubFrozen;",
            "typedef uint32_t PlainResilient;",
            "typedef uint32_t PubResilient;",
            "typedef struct PayloadFrozen {",
            "typedef struct PayloadResilient {",
            "typedef struct KeepFrozenStruct {",
            "typedef struct KeepResilientStruct {",
        ):
            self.assertIn(expected, c_text)

        c_flags = [self.c_std, "-O2", "-Wall", "-Wextra", "-Werror", f"-I{RUNTIME_DIR}"]
        if os.name == "nt":
            c_flags += ["-D_CRT_SECURE_NO_WARNINGS", "-Wno-parentheses-equality"]
        else:
            c_flags.append("-pthread")
        cc_res = run_cmd([self.cc, *c_flags, "-c", str(c_out), "-o", str(obj_out)])
        self.assertEqual(cc_res.returncode, 0, cc_res.stdout + cc_res.stderr)

    def test_emit_fcore_v2_enum_flags(self) -> None:
        fmx = self.write_file("fcore_v2_frozen_enum_ir.fmx", ENUM_FIXTURE_SRC)
        fc2_out = self.work / "fcore_v2_frozen_enum.fcore2"

        em = self.run_fmx("emit-fcore-v2", str(fmx), str(fc2_out))
        self.assertEqual(em.returncode, 0, em.stdout + em.stderr)
        fc2_text = fc2_out.read_text(encoding="utf-8")

        self.assertIn("Enum(PubFrozen)", fc2_text)
        self.assertIn("Enum(PubResilient)", fc2_text)
        self.assertIn("Enum(PayloadFrozen)", fc2_text)
        self.assertIn("Enum(PayloadResilient)", fc2_text)
        self.assertIn("Struct(KeepFrozenStruct)", fc2_text)
        self.assertIn("Struct(KeepResilientStruct)", fc2_text)
        for line in fc2_text.splitlines():
            if "Enum(PubFrozen)" in line or "Enum(PayloadFrozen)" in line:
                self.assertIn("flags=FROZEN", line, line)
            if "Enum(PubResilient)" in line or "Enum(PayloadResilient)" in line:
                self.assertIn("flags=RESILIENT", line, line)


if __name__ == "__main__":
    unittest.main()
