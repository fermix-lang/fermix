#!/usr/bin/env python3
"""Core-IR -> Asm differential checks wired into fmx-tv translation validation.

Issue #341 (Track D3):
  - Runs fmx_tv_backend (CoreIR -> RTL -> LTL -> Linear -> Mach -> Asm) and
    cross-checks emitted witnesses against N1 fcore_to_x86_64 (--O0 / --O2)
    assembly across a representative fixture corpus.
  - Verifies mutation / fault-injection negative cases so intentionally broken
    lowering rules, regalloc collisions, pass discontinuities, and missing Asm
    symbols fail closed.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"
FIXTURES_DIR = NATIVE_DIR / "tests" / "fixtures"
TV_SRC = ROOT / "examples" / "native_backend_n3" / "fmx_tv_backend.fmx"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vdiff = _load_module("verify_native_diff", NATIVE_DIR / "tests" / "verify_native_diff.py")
build = _load_module("fermix_native_build", NATIVE_DIR / "build.py")

SYNTHETIC_FCORE = """
fn alg_identities(effects=none) {
  CORE_LET z = const_i64(0)
  CORE_LET one = const_i64(1)
  CORE_LET c1 = const_i64(6)
  CORE_LET c2 = const_i64(7)
  CORE_LET cf_add = expr(c1 + c2)
  CORE_LET cf_mul = expr(c1 * c2)
  CORE_LET a1 = expr(x + z)
  CORE_LET a2 = expr(x - x)
  CORE_LET a3 = expr(x * one)
  CORE_LET a4 = expr(x * z)
  CORE_TAGGED_RET[plain] expr(cf_add + cf_mul + a1 + a2 + a3 + a4)
}
"""

OPT_FIXTURES = frozenset(
    ("test_opt_cse_shl", "test_opt_bitwise_alg", "test_struct_array_ctrl")
)


def _run(cmd: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )


class TestFmxTvNativeDiff(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    stage1: Path
    n1_bin: Path
    tv_bin: Path
    corpus_witnesses: dict[str, dict[str, Any]]
    corpus_asm: dict[str, tuple[str, str]]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_tv_diff_")
        cls.work = Path(cls._tmp.name)
        cls.cc = os.environ.get("CC") or build.find_cc()
        cls.stage1 = build.resolve_stage1(cc=cls.cc, work=cls.work)
        cls.n1_bin = build.resolve_native_bin(
            "FERMIX_N1_BIN",
            cls.stage1,
            NATIVE_DIR / "fcore_to_x86_64.fmx",
            cls.work / "fcore_to_x86_64",
            cc=cls.cc,
            work=cls.work,
        )
        cls.tv_bin = build.emit_and_build(
            cls.stage1,
            TV_SRC,
            cls.work / "fmx_tv_backend",
            cc=cls.cc,
            work=cls.work,
        )
        cls.corpus_witnesses = {}
        cls.corpus_asm = {}
        for name in vdiff.TV_CORPUS:
            fmx = FIXTURES_DIR / f"{name}.fmx"
            fc1 = cls.work / f"{name}.fcore"
            fc2 = cls.work / f"{name}.fcore2"
            p1 = _run([str(cls.stage1), "emit-core", str(fmx), str(fc1)])
            assert p1.returncode == 0, f"emit-core failed for {name}: {p1.stderr}"
            p2 = _run([str(cls.stage1), "emit-fcore-v2", str(fmx), str(fc2)])
            assert p2.returncode == 0, f"emit-fcore-v2 failed for {name}: {p2.stderr}"
            tv_p = _run([str(cls.tv_bin)], input_text=fc1.read_text(encoding="utf-8"))
            assert tv_p.returncode == 0, f"fmx_tv_backend failed for {name}: {tv_p.stderr}"
            cls.corpus_witnesses[name] = json.loads(tv_p.stdout)
            fc2_text = fc2.read_text(encoding="utf-8")
            o0_p = _run([str(cls.n1_bin), "--O0"], input_text=fc2_text)
            o2_p = _run([str(cls.n1_bin), "--O2"], input_text=fc2_text)
            assert o0_p.returncode == 0, f"N1 --O0 failed for {name}: {o0_p.stderr}"
            assert o2_p.returncode == 0, f"N1 --O2 failed for {name}: {o2_p.stderr}"
            cls.corpus_asm[name] = (o0_p.stdout, o2_p.stdout)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_corpus_core_to_asm_tv_passes(self) -> None:
        for name in vdiff.TV_CORPUS:
            with self.subTest(fixture=name):
                witness = self.corpus_witnesses[name]
                asm_o0, asm_o2 = self.corpus_asm[name]
                stats = vdiff.verify_core_to_asm_tv(
                    witness,
                    asm_o0,
                    asm_o2,
                    label=name,
                    require_o2_reduction=(name in OPT_FIXTURES),
                )
                self.assertGreater(stats["n_functions"], 0)
                self.assertGreater(stats["asm_o0_insns"], 0)
                self.assertGreater(stats["asm_o2_insns"], 0)

    def test_spill_stress_exercises_spills_and_const_fold_sub(self) -> None:
        witness = self.corpus_witnesses["test_spill_stress"]
        asm_o0, asm_o2 = self.corpus_asm["test_spill_stress"]
        stats = vdiff.verify_core_to_asm_tv(
            witness,
            asm_o0,
            asm_o2,
            label="test_spill_stress",
            expected_fns=["mix6", "main"],
        )
        self.assertGreater(stats["spills"], 0)
        mix6_rws = witness["functions"][0]["passes"][1]["rewrites"]
        self.assertTrue(
            any(
                rw["rule"] == "const_fold_sub" and rw["cert"] == "2 - 1 = 1"
                for rw in mix6_rws
            ),
            "expected const_fold_sub certificate '2 - 1 = 1' in mix6",
        )

    def test_synthetic_fcore_rewrite_certificates(self) -> None:
        res = _run([str(self.tv_bin)], input_text=SYNTHETIC_FCORE)
        self.assertEqual(res.returncode, 0, res.stderr)
        witness = json.loads(res.stdout)
        vdiff.validate_tv_witness(witness, ["alg_identities"], "synthetic_fcore")
        rules = {rw["rule"] for rw in witness["functions"][0]["passes"][1]["rewrites"]}
        required = {
            "const_fold_add",
            "const_fold_mul",
            "alg_add_zero",
            "alg_sub_self",
            "alg_mul_one",
            "alg_mul_zero",
        }
        self.assertTrue(required.issubset(rules), f"missing rules: {sorted(required - rules)}")

    def test_fault_injection_const_fold_add_fails(self) -> None:
        bad_rw = {
            "pass": "RTL_Peephole",
            "rule": "const_fold_add",
            "inst_idx": 0,
            "dst_vreg": 1,
            "lhs": 6,
            "rhs": 7,
            "result": 14,
            "cert": "6 + 7 = 14",
        }
        with self.assertRaises(AssertionError):
            vdiff.validate_rtl_rewrite(bad_rw)

    def test_fault_injection_alg_mul_zero_fails(self) -> None:
        bad_rw = {
            "pass": "RTL_Peephole",
            "rule": "alg_mul_zero",
            "inst_idx": 0,
            "dst_vreg": 1,
            "lhs": 5,
            "rhs": 0,
            "result": 5,
            "cert": "v5 * 0 = v5",
        }
        with self.assertRaises(AssertionError):
            vdiff.validate_rtl_rewrite(bad_rw)

    def test_fault_injection_alg_sub_self_fails(self) -> None:
        bad_rw = {
            "pass": "RTL_Peephole",
            "rule": "alg_sub_self",
            "inst_idx": 0,
            "dst_vreg": 1,
            "lhs": 3,
            "rhs": 3,
            "result": 1,
            "cert": "v3 - v3 = 1",
        }
        with self.assertRaises(AssertionError):
            vdiff.validate_rtl_rewrite(bad_rw)

    def test_fault_injection_regalloc_preg_collision_fails(self) -> None:
        witness = copy.deepcopy(self.corpus_witnesses["test_loop_sum"])
        regalloc = witness["functions"][0]["passes"][2]["regalloc"]
        live = [e for e in regalloc["alloc_map"] if e["live_end"] >= 0]
        self.assertGreaterEqual(len(live), 2)
        u, v = live[0], live[1]
        u["live_start"] = 0
        u["live_end"] = 5
        v["live_start"] = 2
        v["live_end"] = 6
        u["kind"] = v["kind"] = "preg"
        u["preg_idx"] = v["preg_idx"] = 0
        u["spill_slot"] = v["spill_slot"] = -1
        with self.assertRaises(AssertionError):
            vdiff.validate_tv_witness(witness, None, "mut_preg_collision")

    def test_fault_injection_regalloc_spill_collision_fails(self) -> None:
        witness = copy.deepcopy(self.corpus_witnesses["test_spill_stress"])
        regalloc = witness["functions"][0]["passes"][2]["regalloc"]
        live = [e for e in regalloc["alloc_map"] if e["live_end"] >= 0]
        self.assertGreaterEqual(len(live), 2)
        u, v = live[0], live[1]
        u["live_start"] = 0
        u["live_end"] = 5
        v["live_start"] = 2
        v["live_end"] = 6
        u["kind"] = v["kind"] = "spill_slot"
        u["preg_idx"] = v["preg_idx"] = -1
        u["spill_slot"] = v["spill_slot"] = 0
        with self.assertRaises(AssertionError):
            vdiff.validate_tv_witness(witness, None, "mut_spill_collision")

    def test_fault_injection_regalloc_flag_false_fails(self) -> None:
        witness = copy.deepcopy(self.corpus_witnesses["test_loop_sum"])
        witness["functions"][0]["passes"][2]["regalloc"]["injection_verified"] = False
        with self.assertRaises(AssertionError):
            vdiff.validate_tv_witness(witness, None, "mut_regalloc_flag")

    def test_fault_injection_pass_count_discontinuity_fails(self) -> None:
        witness = copy.deepcopy(self.corpus_witnesses["test_loop_sum"])
        witness["functions"][0]["passes"][1]["before_count"] += 1
        with self.assertRaises(AssertionError):
            vdiff.validate_tv_witness(witness, None, "mut_count_discontinuity")

    def test_fault_injection_missing_asm_symbol_fails(self) -> None:
        witness = copy.deepcopy(self.corpus_witnesses["test_fib_multi"])
        asm_o0, asm_o2 = self.corpus_asm["test_fib_multi"]
        mut_o2 = asm_o2.replace(".globl weighted_add", ".globl missing_symbol_xyz")
        with self.assertRaises(AssertionError):
            vdiff.verify_core_to_asm_tv(
                witness,
                asm_o0,
                mut_o2,
                label="mut_missing_asm_sym",
            )

    def test_fault_injection_broken_lowering_rule_end_to_end(self) -> None:
        """Mutate const_fold_sub lowering rule in a temp copy and verify TV rejects it."""
        src = TV_SRC.read_text(encoding="utf-8")
        needle = "let res: i64 = cval[a] - cval[b];"
        self.assertIn(needle, src, "expected const_fold_sub lowering rule in fmx_tv_backend.fmx")
        mutated = src.replace(needle, "let res: i64 = (cval[a] - cval[b]) + 1;", 1)
        mut_src = self.work / "fmx_tv_backend_mutated.fmx"
        mut_src.write_text(mutated, encoding="utf-8")
        mut_bin = build.emit_and_build(
            self.stage1,
            mut_src,
            self.work / "fmx_tv_backend_mutated",
            cc=self.cc,
            work=self.work,
        )
        fc1 = self.work / "test_spill_stress.fcore"
        proc = _run([str(mut_bin)], input_text=fc1.read_text(encoding="utf-8"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        mut_witness = json.loads(proc.stdout)
        asm_o0, asm_o2 = self.corpus_asm["test_spill_stress"]
        with self.assertRaises(AssertionError):
            vdiff.verify_core_to_asm_tv(
                mut_witness,
                asm_o0,
                asm_o2,
                label="mutated_const_fold_sub_e2e",
                expected_fns=["mix6", "main"],
            )


if __name__ == "__main__":
    unittest.main()
