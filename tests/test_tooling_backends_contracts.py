"""Regression tests for Track D (bindgen-rust transitive Eq, emit-core default types, test --format=json compile failure)."""

from __future__ import annotations

import json
import os
import shutil
import unittest

from tests._stage1_harness import REPO_ROOT, Stage1TestCase, run_cmd


class TestToolingBackendsContracts(Stage1TestCase):
    """Verify Track D tooling and secondary backend regressions."""

    work_prefix = "fmx_dag_track_d_"
    need_stage1 = True

    def test_bindgen_rust_transitive_float_eq(self) -> None:
        src = self.work / "nested_float.fmx"
        src.write_text(
            """module nested_float;

pub struct LeafF64 {
    pub x: f64,
}

pub struct LeafF32 {
    pub y: f32,
}

pub struct Mid {
    pub leaf: LeafF64,
}

pub struct Outer {
    pub mid: Mid,
}

pub struct ArrOuter {
    pub items: [LeafF32; 2],
}

pub struct PureInt {
    pub n: i64,
}

pub struct PtrToFloat {
    pub ptr: *LeafF64,
}

pub fn make_outer() -> Outer {
    return Outer.{ mid: Mid.{ leaf: LeafF64.{ x: 1.0 } } };
}
""",
            encoding="utf-8",
        )
        out_rs = self.work / "nested_float.rs"
        proc = run_cmd([str(self.stage1), "bindgen-rust", str(src), "-o", str(out_rs)])
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rs = out_rs.read_text(encoding="utf-8")

        def struct_derive(name: str) -> str:
            marker = f"pub struct {name} {{"
            idx = rs.index(marker)
            prefix = rs[max(0, idx - 120) : idx]
            for line in reversed(prefix.splitlines()):
                if line.startswith("#[derive("):
                    return line
            return ""

        self.assertNotIn("Eq", struct_derive("LeafF64").replace("PartialEq", ""))
        self.assertNotIn("Eq", struct_derive("LeafF32").replace("PartialEq", ""))
        self.assertNotIn("Eq", struct_derive("Mid").replace("PartialEq", ""))
        self.assertNotIn("Eq", struct_derive("Outer").replace("PartialEq", ""))
        self.assertNotIn("Eq", struct_derive("ArrOuter").replace("PartialEq", ""))
        self.assertIn("Eq", struct_derive("PureInt").replace("PartialEq", ""))
        self.assertIn("Eq", struct_derive("PtrToFloat").replace("PartialEq", ""))

        rustc = shutil.which("rustc")
        if rustc:
            rlib = self.work / "nested_float.rlib"
            rc = run_cmd([rustc, "--edition=2021", "--crate-type=lib", str(out_rs), "-o", str(rlib)])
            self.assertEqual(rc.returncode, 0, rc.stderr + rc.stdout)

    def test_emit_core_default_types_before_table2(self) -> None:
        cases = {
            "generic_and_const.fmx": """module generic_and_const;
const ENABLED: bool = true;
const COUNT: i64 = 4;
struct Box[T] { val: T }
fn main() -> i32 {
    if ENABLED {
        let b: Box.[i64] = Box.[i64].{ val: COUNT };
        return (b.val - COUNT) as i32;
    }
    return 1;
}
""",
        }
        for name, body in cases.items():
            fp = self.work / name
            fp.write_text(body, encoding="utf-8")
            for subcmd in ("emit-core", "emit-fcore-v2"):
                op = self.work / f"{name}.{subcmd}.core"
                proc = run_cmd([str(self.stage1), subcmd, str(fp), str(op)])
                self.assertEqual(proc.returncode, 0, f"{subcmd} failed: {proc.stderr}{proc.stdout}")
                text = op.read_text(encoding="utf-8")
                self.assertIn("; verifier: ok", text)
                self.assertNotIn("type[-1]", text)

        for rel in (
            "examples/self_host_primitives.fmx",
            "bootstrap/stage1/tests/test_bare_metal_errdefer_abi.fmx",
            "bootstrap/stage1/tests/test_naked_global_asm_imm.fmx",
            "bootstrap/stage1/tests/test_os_primitives_p1.fmx",
        ):
            fp = REPO_ROOT / rel
            op = self.work / f"{fp.stem}.core"
            proc = run_cmd([str(self.stage1), "emit-core", str(fp), str(op)])
            self.assertEqual(proc.returncode, 0, f"{rel}: rc={proc.returncode} {proc.stderr}{proc.stdout}")
            text = op.read_text(encoding="utf-8")
            self.assertIn("; verifier: ok", text)
            self.assertNotIn("type[-1]", text)

    def test_test_json_compile_failure_contract(self) -> None:
        if os.name == "nt":
            self.skipTest("fermix test uses POSIX mkdir -m 700 /tmp temp directories")
        src = self.work / "link_fail.fmx"
        src.write_text(
            """module link_fail;
extern "C" fn __fmx_nonexistent_link_sym_dag_d() -> i64;
fn test_fail() -> bool using (FFI) {
    return __fmx_nonexistent_link_sym_dag_d() == 0;
}
""",
            encoding="utf-8",
        )
        proc = run_cmd([str(self.stage1), "test", "--format=json", str(src)])
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stderr, "")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["passed"], 0)
        self.assertEqual(payload["failed"], 0)
        self.assertEqual(payload["tests"], [])
        self.assertEqual(payload["error"], "compile_failed")
        self.assertIn("__fmx_nonexistent_link_sym_dag_d", payload["stderr"])


if __name__ == "__main__":
    unittest.main()
