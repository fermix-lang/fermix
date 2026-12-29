"""End-to-end verification for `for (i, v) in slice` and `for i in a..=b`.

Covers the full pipeline:
  surface -> F-Core v2 (`FC2_STMT_FOR_RANGE`) -> C23 (BCE + compile + run)
  -> `emit-lean` (termination & bounds-safety theorems, `#print axioms`,
  and zero `sorry`/`admit`/`axiom`/`native_decide`).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_stage1() -> Path:
    for env_key in ("FERMIX_STAGE1", "FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
        val = os.environ.get(env_key)
        if val and Path(val).is_file():
            return Path(val)
    candidate = ROOT / "build" / "fermix1"
    if candidate.is_file():
        return candidate
    raise RuntimeError("No Stage-1 compiler binary found")


def _resolve_cc() -> str | None:
    env_cc = os.environ.get("CC")
    if env_cc and shutil.which(env_cc):
        return env_cc
    for name in ("gcc", "clang", "cc"):
        if shutil.which(name):
            return name
    return None


class ForSliceFullChainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stage1 = _resolve_stage1()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.work = Path(self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _run_fmx(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.stage1), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def test_for_indexed_slice_and_inclusive_range_full_chain(self) -> None:
        src = (
            "module for_slice_chain;\n"
            "fn weighted_sum(xs: [i64]) -> i64 {\n"
            "    var total: i64 = 0;\n"
            "    for (i, v) in xs {\n"
            "        total += i * v;\n"
            "    }\n"
            "    return total;\n"
            "}\n"
            "fn tri_inclusive(n: i64) -> i64 {\n"
            "    var acc: i64 = 0;\n"
            "    for k in 0..=n {\n"
            "        acc += k;\n"
            "    }\n"
            "    return acc;\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    let arr: [i64; 4] = [10, 20, 30, 40];\n"
            "    let w: i64 = weighted_sum(arr);\n"
            "    let t: i64 = tri_inclusive(5);\n"
            "    // 0*10 + 1*20 + 2*30 + 3*40 = 200; 0+1+2+3+4+5 = 15\n"
            "    if w != 200 { return 1; }\n"
            "    if t != 15 { return 2; }\n"
            "    return 0;\n"
            "}\n"
        )
        src_path = self.work / "for_slice_chain.fmx"
        src_path.write_text(src, encoding="utf-8")

        # 1. Static check
        chk = self._run_fmx(["check", str(src_path)])
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        # 2. C23 emit + verify zero bounds check inside `weighted_sum` + compile & run
        out_c = self.work / "for_slice_chain.c"
        em_c = self._run_fmx(["emit", str(src_path), str(out_c)])
        self.assertEqual(em_c.returncode, 0, em_c.stdout + em_c.stderr)
        c_text = out_c.read_text(encoding="utf-8", errors="replace")
        ws_match = re.search(r"weighted_sum\([^)]*\)\s*\{(.*?)\n\}", c_text, re.DOTALL)
        self.assertIsNotNone(ws_match, c_text)
        assert ws_match is not None
        self.assertNotIn("fmx_idx_check", ws_match.group(1), ws_match.group(1))

        cc = _resolve_cc()
        if cc is not None:
            out_bin = self.work / ("for_slice_chain.exe" if os.name == "nt" else "for_slice_chain")
            comp = subprocess.run(
                [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(out_c), "-o", str(out_bin)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(comp.returncode, 0, comp.stdout + comp.stderr)
            run = subprocess.run([str(out_bin)], capture_output=True, check=False)
            self.assertEqual(run.returncode, 0)

        # 3. Lean 4 obligations emitted for both `for (i, v) in xs` and `for k in 0..=n`
        out_lean = self.work / "for_slice_chain.lean"
        em_lean = self._run_fmx(["emit-lean", str(src_path), str(out_lean)])
        self.assertEqual(em_lean.returncode, 0, em_lean.stdout + em_lean.stderr)
        lean_text = out_lean.read_text(encoding="utf-8", errors="replace")
        self.assertRegex(lean_text, r"-- for-range \(indexed slice BCE\): \w+::weighted_sum")
        self.assertRegex(lean_text, r"-- for-range \(inclusive\): \w+::tri_inclusive")
        self.assertIn("theorem obligation_", lean_text)
        self.assertIn("#print axioms obligation_", lean_text)
        self.assertIsNone(re.search(r"\b(sorry|admit|axiom|native_decide)\b", lean_text), lean_text)


if __name__ == "__main__":
    unittest.main()
