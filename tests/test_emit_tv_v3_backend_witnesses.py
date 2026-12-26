"""Contract tests for Stage-1 `emit-tv` fmx-tv-v3 backend witnesses:
- `--mode=native-ret-slot`
- `--mode=closure-effect-scope`
- `--mode=subk-bce`

Validates emitted JSON witnesses structurally (and against `fmx-tv --check` when
a prebuilt `FERMIX_FORMAL_BIN` is provided) plus negative tamper mutations.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
VERIFY_TV_PATH = REPO_ROOT / "scripts" / "verify-translation-validation.py"


def _load_verify_tv_module() -> Any:
    spec = importlib.util.spec_from_file_location("verify_translation_validation", VERIFY_TV_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _resolve_stage1_bin() -> Path:
    for env_key in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    candidate = REPO_ROOT / ("target/fermix1.exe" if os.name == "nt" else "target/fermix1")
    if candidate.is_file():
        return candidate
    raise unittest.SkipTest("FERMIX_STAGE1_BIN / FERMIX1_BIN not set")


def _resolve_fmx_tv_bin() -> Path | None:
    val = os.environ.get("FERMIX_FORMAL_BIN", "").strip()
    if val and Path(val).is_file():
        return Path(val)
    return None


class EmitTvV3BackendWitnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix1 = _resolve_stage1_bin()
        cls.fmx_tv = _resolve_fmx_tv_bin()
        cls.vtv = _load_verify_tv_module()

    def _emit_witness(self, tmp: Path, stem: str, mode: str, source: str) -> tuple[Path, dict[str, Any]]:
        fmx_path = tmp / f"{stem}.fmx"
        json_path = tmp / f"{stem}.json"
        fmx_path.write_text(source, encoding="utf-8")
        # Use relative ASCII paths so Windows ANSI fopen succeeds under non-ASCII repo roots.
        rel_fmx = fmx_path.relative_to(REPO_ROOT).as_posix()
        rel_json = json_path.relative_to(REPO_ROOT).as_posix()
        proc = subprocess.run(
            [str(self.fermix1), "emit-tv", f"--mode={mode}", rel_fmx, rel_json],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"emit-tv {mode} failed:\n{proc.stdout}\n{proc.stderr}")
        witness = json.loads(json_path.read_text(encoding="utf-8"))
        return json_path, witness

    def _check_with_fmx_tv(self, json_path: Path, expect_pass: bool, expected_reason: str | None = None) -> None:
        if self.fmx_tv is None:
            return
        rel_json = json_path.relative_to(REPO_ROOT).as_posix()
        proc = subprocess.run(
            [str(self.fmx_tv), "--check", rel_json],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        verdict = json.loads((proc.stdout or proc.stderr).strip())
        if expect_pass:
            self.assertEqual(proc.returncode, 0, msg=f"fmx-tv failed: {verdict}")
            self.assertEqual(verdict.get("status"), "PASS")
        else:
            self.assertEqual(proc.returncode, 1, msg=f"fmx-tv unexpectedly passed: {verdict}")
            self.assertEqual(verdict.get("status"), "FAIL")
            if expected_reason is not None:
                self.assertEqual(verdict.get("failure", {}).get("reason"), expected_reason)

    def test_native_ret_slot_positive_and_restore_tamper(self) -> None:
        src = (
            "struct Triple { a: i64, b: i64, c: i64 }\n"
            "fn make_t(x: i64) -> Triple { return Triple.{ a: x, b: x + 1, c: x + 2 }; }\n"
            "fn add_t(p: Triple, q: Triple) -> i64 { return p.a + q.a; }\n"
            "fn main() -> i32 { return add_t(make_t(1), make_t(10)) as i32; }\n"
        )
        with tempfile.TemporaryDirectory(prefix="tv_ret_slot_", dir=str(REPO_ROOT)) as td:
            rel_tmp = Path(td)
            json_path, witness = self._emit_witness(rel_tmp, "ret_slot_ok", "native-ret-slot", src)
            self.assertEqual(witness["schema"], "fmx-tv-v3")
            self.assertEqual(witness["kind"], "native-ret-slot")
            self.assertTrue(any("__call_make_t" in fn["name"] for fn in witness["functions"]))
            self.assertTrue(
                any(fn["retSlot"]["size"] >= 32 and fn["subsequentSlots"] for fn in witness["functions"])
            )
            self.vtv.validate_v3_native_ret_slot_witness(witness)
            self._check_with_fmx_tv(json_path, expect_pass=True)

            tampered = copy.deepcopy(witness)
            self.assertTrue(self.vtv.mutate_v3_native_ret_slot_restore_overlap(tampered))
            with self.assertRaises(RuntimeError):
                self.vtv.validate_v3_native_ret_slot_witness(tampered)
            bad_path = rel_tmp / "ret_slot_bad.json"
            bad_path.write_text(json.dumps(tampered) + "\n", encoding="utf-8")
            self._check_with_fmx_tv(bad_path, expect_pass=False, expected_reason="retSlotNotLive")

    def test_closure_effect_scope_positive_and_boundary_tamper(self) -> None:
        src = (
            "enum MyErr { Bad }\n"
            "fn helper(x: i64) -> i64 ! MyErr { return x; }\n"
            "fn main() -> i64 {\n"
            "    let step = fn(v: i64) -> i64 ! MyErr => helper(v)? + 1;\n"
            "    return step(41) catch 0;\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory(prefix="tv_cl_eff_", dir=str(REPO_ROOT)) as td:
            rel_tmp = Path(td)
            json_path, witness = self._emit_witness(rel_tmp, "cl_eff_ok", "closure-effect-scope", src)
            self.assertEqual(witness["schema"], "fmx-tv-v3")
            self.assertEqual(witness["kind"], "closure-effect-scope")
            main_fn = next(fn for fn in witness["functions"] if fn["name"] == "main")
            self.assertIsNone(main_fn["enclosingErrTy"])
            self.assertEqual(main_fn["expr"]["op"], "closureLit")
            self.assertEqual(main_fn["expr"]["bodyKind"], "expr")
            self.assertIsNotNone(main_fn["expr"]["clErrTy"])
            self.assertEqual(main_fn["expr"]["body"]["op"], "tryProp")
            self.vtv.validate_v3_closure_effect_scope_witness(witness)
            self._check_with_fmx_tv(json_path, expect_pass=True)

            tampered = copy.deepcopy(witness)
            self.assertTrue(self.vtv.mutate_v3_closure_effect_boundary(tampered))
            with self.assertRaises(RuntimeError):
                self.vtv.validate_v3_closure_effect_scope_witness(tampered)
            bad_path = rel_tmp / "cl_eff_bad.json"
            bad_path.write_text(json.dumps(tampered) + "\n", encoding="utf-8")
            self._check_with_fmx_tv(bad_path, expect_pass=False, expected_reason="effectScopeViolation")

    def test_subk_bce_positive_and_underflow_tamper(self) -> None:
        src = (
            "fn scan_win(in buf: Slice[u8]) -> u64 using (Simd) {\n"
            "    if buf.len < 8 { return 0; }\n"
            "    var off: usize = 0;\n"
            "    var acc: u64 = 0;\n"
            "    while off <= buf.len - 8 {\n"
            "        acc += buf[off] as u64;\n"
            "        off += vsetvl(8u64);\n"
            "    }\n"
            "    return acc;\n"
            "}\n"
            "fn step_hi(rem: u64) -> usize using (Simd) {\n"
            "    return vsetvl(rem);\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory(prefix="tv_subk_", dir=str(REPO_ROOT)) as td:
            rel_tmp = Path(td)
            json_path, witness = self._emit_witness(rel_tmp, "subk_ok", "subk-bce", src)
            self.assertEqual(witness["schema"], "fmx-tv-v3")
            self.assertEqual(witness["kind"], "subk-bce")
            self.assertTrue(witness["windowChecks"], msg=f"expected windowChecks in {witness}")
            self.assertTrue(witness["vsetvlChecks"], msg=f"expected vsetvlChecks in {witness}")
            self.assertTrue(any(vc["rem"] >= (1 << 63) for vc in witness["vsetvlChecks"]))
            self.vtv.validate_v3_subk_bce_witness(witness)
            self._check_with_fmx_tv(json_path, expect_pass=True)

            tampered = copy.deepcopy(witness)
            self.assertTrue(self.vtv.mutate_v3_subk_underflow_guard(tampered))
            with self.assertRaises(RuntimeError):
                self.vtv.validate_v3_subk_bce_witness(tampered)
            bad_path = rel_tmp / "subk_bad.json"
            bad_path.write_text(json.dumps(tampered) + "\n", encoding="utf-8")
            self._check_with_fmx_tv(bad_path, expect_pass=False, expected_reason="windowUnderflowElided")


if __name__ == "__main__":
    unittest.main()
