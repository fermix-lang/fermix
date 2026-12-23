#!/usr/bin/env python3
"""Tests for Slice 2B (#494): left-to-right ANF evaluation order and emit-tv Table 3 alignment."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from tests._stage1_harness import Stage1TestCase

EVAL_ORDER_PROGRAM = """module anf_eval_order_test;

frozen struct Trace {
    log: [i64; 32],
    len: i64,
    arr: [i64; 8],
}

fn trace_push(inout t: Trace, tag: i64, ret: i64) -> i64 {
    let idx: i64 = t.len;
    if idx >= 0 && idx < 32 {
        t.log[idx] = tag;
        t.len = idx + 1;
    }
    return ret;
}

fn take_three(a: i64, b: i64, c: i64) -> i64 {
    return a * 100 + b * 10 + c;
}

fn load_arr_tag(inout t: Trace, slot: i64, tag: i64) -> i64 {
    let _u: i64 = trace_push(inout t, tag, 0);
    if slot >= 0 && slot < 8 {
        return t.arr[slot];
    }
    return 0;
}

fn run_binop_order(inout t: Trace) -> i64 {
    let r1: i64 = trace_push(inout t, 1, 10) + trace_push(inout t, 2, 20);
    let r2: i64 = trace_push(inout t, 3, 50) - trace_push(inout t, 4, 7);
    let r3: i64 = trace_push(inout t, 5, 2) + trace_push(inout t, 6, 3) + trace_push(inout t, 7, 4);
    let r4: i64 = (trace_push(inout t, 8, 2) + trace_push(inout t, 9, 3)) * trace_push(inout t, 10, 4);
    return r1 + r2 + r3 + r4;
}

fn run_call_arg_order(inout t: Trace) -> i64 {
    return take_three(
        trace_push(inout t, 11, 1),
        trace_push(inout t, 12, 2),
        trace_push(inout t, 13, 3)
    );
}

fn run_indexed_store_order(inout t: Trace) -> i64 {
    t.arr[trace_push(inout t, 14, 1)] = trace_push(inout t, 15, 42);
    t.arr[trace_push(inout t, 16, 1)] += trace_push(inout t, 17, 8);
    t.arr[trace_push(inout t, 18, 2)] = trace_push(inout t, 19, 10) + trace_push(inout t, 20, 5);
    let loaded: i64 = load_arr_tag(inout t, 1, 21) + load_arr_tag(inout t, 2, 22);
    return loaded;
}

fn main() -> i32 {
    var t: Trace = Trace.{
        log: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
              0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        len: 0,
        arr: [0, 0, 0, 0, 0, 0, 0, 0],
    };

    let s1: i64 = run_binop_order(inout t);
    let s2: i64 = run_call_arg_order(inout t);
    let s3: i64 = run_indexed_store_order(inout t);

    if s1 != 102 { return 10; }
    if s2 != 123 { return 11; }
    if s3 != 65 { return 12; }
    if t.len != 22 { return 13; }

    var i: i64 = 0;
    while i < 22 {
        if t.log[i] != i + 1 {
            return 20;
        }
        i += 1;
    }
    if t.arr[1] != 50 { return 30; }
    if t.arr[2] != 15 { return 31; }
    return 0;
}
"""


class FcoreV2AnfEvalOrderTvTests(Stage1TestCase):
    work_prefix = "fmx_anf_eval_order_tv_"
    need_stage1 = True

    def _compile_and_run_c(self, cc: str, c_path: Path, bin_path: Path) -> None:
        std_flag = "-std=c23"
        if cc == "clang":
            probe = subprocess.run(
                [cc, "-std=c23", "-x", "c", "-fsyntax-only", "-"],
                input="int main(void) { return 0; }\n",
                capture_output=True,
                text=True,
                check=False,
            )
            if probe.returncode != 0:
                std_flag = "-std=c2x"
        comp = subprocess.run(
            [cc, std_flag, "-O2", "-Wall", "-Wextra", "-Werror", str(c_path), "-o", str(bin_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            comp.returncode,
            0,
            f"{cc} -O2 compilation failed:\nSTDOUT:\n{comp.stdout}\nSTDERR:\n{comp.stderr}",
        )
        run = subprocess.run([str(bin_path)], capture_output=True, text=True, check=False)
        self.assertEqual(
            run.returncode,
            0,
            f"{cc} -O2 binary returned {run.returncode} (expected 0):\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}",
        )

    def test_left_to_right_side_effect_order_gcc_and_clang_o2(self) -> None:
        src_path = self.write_file("anf_eval_order.fmx", EVAL_ORDER_PROGRAM)
        c_path = Path(self.work_dir.name) / "anf_eval_order.c"

        emit = subprocess.run(
            [str(self.stage1), "emit", str(src_path), str(c_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(emit.returncode, 0, f"stage1 emit failed:\n{emit.stdout}\n{emit.stderr}")

        c_src = c_path.read_text(encoding="utf-8")
        # Verify explicit ANF temporaries were hoisted for binary ops and indexed stores.
        self.assertIn("__fmx_v_", c_src)
        self.assertIn("__fmx_b_", c_src)
        self.assertIn("__fmx_lp_", c_src)

        compilers: list[str] = ["gcc"]
        if shutil.which("clang"):
            compilers.append("clang")

        for cc in compilers:
            self._compile_and_run_c(cc, c_path, Path(self.work_dir.name) / f"anf_eval_order_{cc}")

    def test_emit_tv_core_ir_and_cfg_aligned_with_table3_anf(self) -> None:
        src_path = self.write_file("anf_tv_sample.fmx", EVAL_ORDER_PROGRAM)

        core_out_1 = Path(self.work_dir.name) / "core_ir_1.json"
        core_out_2 = Path(self.work_dir.name) / "core_ir_2.json"
        cfg_out_1 = Path(self.work_dir.name) / "cfg_1.json"
        cfg_out_2 = Path(self.work_dir.name) / "cfg_2.json"

        for mode, out_path in (
            ("core-ir", core_out_1),
            ("core-ir", core_out_2),
            ("cfg", cfg_out_1),
            ("cfg", cfg_out_2),
        ):
            proc = subprocess.run(
                [str(self.stage1), "emit-tv", f"--mode={mode}", str(src_path), str(out_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"emit-tv --mode={mode} failed:\n{proc.stdout}\n{proc.stderr}",
            )

        core_text_1 = core_out_1.read_text(encoding="utf-8")
        core_text_2 = core_out_2.read_text(encoding="utf-8")
        cfg_text_1 = cfg_out_1.read_text(encoding="utf-8")
        cfg_text_2 = cfg_out_2.read_text(encoding="utf-8")

        self.assertEqual(core_text_1, core_text_2, "core-ir emit-tv output must be deterministic")
        self.assertEqual(cfg_text_1, cfg_text_2, "cfg emit-tv output must be deterministic")

        core_doc = json.loads(core_text_1)
        cfg_doc = json.loads(cfg_text_1)

        self.assertEqual(core_doc["schema"], "fmx-tv-v3")
        self.assertEqual(cfg_doc["schema"], "fmx-tv-v3")

        core_fns = {fn["name"]: fn for fn in core_doc["functions"]}
        cfg_fns = {fn["name"]: fn for fn in cfg_doc["functions"]}

        for fn_name in ("run_binop_order", "run_call_arg_order", "run_indexed_store_order"):
            self.assertIn(fn_name, core_fns)
            self.assertIn(fn_name, cfg_fns)

            cfn = core_fns[fn_name]
            gfn = cfg_fns[fn_name]

            self.assertTrue(cfn["table3Aligned"], f"{fn_name} must be aligned with F-Core v2 Table 3")
            self.assertEqual(cfn["anfEvalOrder"], "left-to-right")
            self.assertEqual(gfn["anfEvalOrder"], "left-to-right")

            core_steps = cfn["anfSteps"]
            cfg_bindings = gfn["anfBindings"]
            self.assertGreater(len(core_steps), 0, f"{fn_name} must record Table 3 ANF steps")
            self.assertEqual(
                core_steps,
                cfg_bindings,
                f"{fn_name} core-ir anfSteps and cfg anfBindings must match exactly",
            )
            self.assertEqual([s["seq"] for s in core_steps], list(range(len(core_steps))))

            # Verify core-ir loweringSteps also includes the anf_seq witness entry.
            anf_seq_steps = [s for s in cfn["loweringSteps"] if s.get("kind") == "anf_seq"]
            self.assertEqual(len(anf_seq_steps), 1)
            self.assertEqual(anf_seq_steps[0]["evalOrder"], "left-to-right")
            self.assertEqual(anf_seq_steps[0]["bindingCount"], len(core_steps))

        binop_ops = [s["op"] for s in core_fns["run_binop_order"]["anfSteps"]]
        self.assertIn("call", binop_ops)
        self.assertIn("binop", binop_ops)

        store_ops = [s["op"] for s in core_fns["run_indexed_store_order"]["anfSteps"]]
        self.assertIn("call", store_ops)
        self.assertIn("load_ref", store_ops)
        self.assertIn("binop", store_ops)


if __name__ == "__main__":
    unittest.main()
