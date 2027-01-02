"""Contract and end-to-end tests for F-Core v2 convergence in C23 codegen."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
EMIT_C23 = REPO_ROOT / "bootstrap" / "stage1" / "src" / "emit_c23.fmx"
FCORE_V2 = REPO_ROOT / "bootstrap" / "stage1" / "src" / "fcore_v2.fmx"


def _extract_fn_body(source: str, fn_name: str) -> str:
    match = re.search(rf"^fn\s+{re.escape(fn_name)}\b", source, re.MULTILINE)
    if not match:
        raise AssertionError(f"Function {fn_name} not found")
    brace_start = source.find("{", match.start())
    if brace_start < 0:
        raise AssertionError(f"Opening brace not found for {fn_name}")
    depth = 0
    for idx in range(brace_start, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[match.start() : idx + 1]
    raise AssertionError(f"Unbalanced braces in {fn_name}")


class TestFcoreV2CodegenConvergence(unittest.TestCase):
    def test_emit_definitions_pass_no_v1_lower_module(self) -> None:
        src = EMIT_C23.read_text(encoding="utf-8")
        body = _extract_fn_body(src, "emit_definitions_pass")
        self.assertNotIn("core_lower_module(", body)
        self.assertNotIn("CoreModule", body)

    def test_emit_c23_retires_core_module_double_lowering(self) -> None:
        src = EMIT_C23.read_text(encoding="utf-8")
        self.assertNotIn("core_lower_module(", src)
        self.assertNotIn("CoreModule", src)
        closures_body = _extract_fn_body(src, "emit_lifted_closures_pass")
        self.assertIn("FcoreV2Module", closures_body)
        self.assertNotIn("core_module_new(", closures_body)

    def test_fcore_v2_module_exposes_convergence_tables(self) -> None:
        src = FCORE_V2.read_text(encoding="utf-8")
        for field in (
            "pub matches: IrTableHandle",
            "pub n_matches: IrCount",
            "pub intervals: IrTableHandle",
            "pub n_intervals: IrCount",
            "pub interval_extras: IrTableHandle",
            "pub interval_fns: IrTableHandle",
            "pub n_interval_fns: IrCount",
        ):
            self.assertIn(field, src)
        self.assertIn("fn fc2_find_fn_idx(", src)

    def test_e2e_c23_structs_enums_generics_contracts_defer(self) -> None:
        fermix1 = os.environ.get("FERMIX1_BIN")
        if not fermix1:
            self.skipTest("FERMIX1_BIN not set")

        program = """module convergence_e2e;

pub struct Pair {
    pub a: i64,
    pub b: i64,
}

pub enum Op {
    Add,
    Sub,
}

fn identity[T](x: T) -> T {
    return x;
}

fn apply(p: Pair, op: Op) -> i64 {
    return match op {
        Op.Add => p.a + p.b,
        Op.Sub => p.a - p.b,
    };
}

fn first_elem(xs: [i64]) -> i64 where requires(xs.len >= 1) {
    return xs[0];
}

fn with_defer(x: i64) -> i64 {
    var acc: i64 = x;
    defer { acc = acc + 0; }
    return acc + 1;
}

pub fn main() -> i32 {
    let p: Pair = Pair.{ a: 20, b: 22 };
    let sum: i64 = identity.[i64](apply(p, Op.Add));
    let diff: i64 = apply(p, Op.Sub);
    let arr: [i64; 3] = [10, 20, 30];
    let head: i64 = first_elem(arr);
    let d: i64 = with_defer(4);
    if sum != 42 { return 1; }
    if diff != -2 { return 2; }
    if head != 10 { return 3; }
    if d != 5 { return 4; }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src_path = Path(tmp) / "prog.fmx"
            c_path = Path(tmp) / "prog.c"
            bin_path = Path(tmp) / "prog"
            src_path.write_text(program, encoding="utf-8")

            emit = subprocess.run(
                [fermix1, "emit", str(src_path), str(c_path)],
                capture_output=True,
                text=True,
                cwd=str(REPO_ROOT),
            )
            self.assertEqual(emit.returncode, 0, msg=emit.stdout + emit.stderr)

            cc = subprocess.run(
                ["gcc", "-std=c23", "-O2", "-o", str(bin_path), str(c_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(cc.returncode, 0, msg=cc.stdout + cc.stderr)

            run = subprocess.run([str(bin_path)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, msg=run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
