"""End-to-end verification for single-expression functions (`fn => expr`).

Covers the full pipeline:
  surface (`fn foo(...) -> T => expr;`) -> F-Core v2 -> C23 (compile + run)
  -> `emit-lean` (extracted `def`, `requires`/`ensures` theorems, `#print axioms`,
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


class ExprFnFullChainTests(unittest.TestCase):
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

    def test_expr_fn_check_c23_and_emit_lean_full_chain(self) -> None:
        src = (
            "module expr_fn_chain;\n"
            "fn add2(a: i64, b: i64) -> i64 => a + b;\n"
            "fn inc_bounded(x: i64) -> i64\n"
            "    where requires(x >= 0), requires(x <= 100), ensures(result >= 1 && result <= 101)\n"
            "    => x + 1;\n"
            "fn main() -> i32 {\n"
            "    let s: i64 = add2(inc_bounded(40), 1);\n"
            "    return s as i32;\n"
            "}\n"
        )
        src_path = self.work / "expr_fn_chain.fmx"
        src_path.write_text(src, encoding="utf-8")

        # 1. Static check
        chk = self._run_fmx(["check", str(src_path)])
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        # 2. C23 emit + compile + execute
        out_c = self.work / "expr_fn_chain.c"
        em_c = self._run_fmx(["emit", str(src_path), str(out_c)])
        self.assertEqual(em_c.returncode, 0, em_c.stdout + em_c.stderr)
        c_text = out_c.read_text(encoding="utf-8", errors="replace")
        self.assertIn("add2", c_text)
        self.assertIn("inc_bounded", c_text)

        cc = _resolve_cc()
        if cc is not None:
            out_bin = self.work / ("expr_fn_chain.exe" if os.name == "nt" else "expr_fn_chain")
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
            self.assertEqual(run.returncode, 42)

        # 3. Lean 4 extraction + contract obligations + axiom hygiene
        out_lean = self.work / "expr_fn_chain.lean"
        em_lean = self._run_fmx(["emit-lean", str(src_path), str(out_lean)])
        self.assertEqual(em_lean.returncode, 0, em_lean.stdout + em_lean.stderr)
        lean_text = out_lean.read_text(encoding="utf-8", errors="replace")
        self.assertIn("def add2", lean_text)
        self.assertIn("def inc_bounded", lean_text)
        self.assertIn("theorem obligation_", lean_text)
        self.assertIn("#print axioms obligation_", lean_text)
        self.assertIsNone(re.search(r"\b(sorry|admit|axiom|native_decide)\b", lean_text), lean_text)

    def test_expr_fn_rejects_type_mismatch(self) -> None:
        bad = (
            "module expr_fn_bad;\n"
            "fn bad(x: i64) -> i64 => \"not_an_int\";\n"
            "fn main() -> i32 { return 0; }\n"
        )
        bad_path = self.work / "expr_fn_bad.fmx"
        bad_path.write_text(bad, encoding="utf-8")

        # Lean extraction must not emit an unsound `def bad` for mismatched body
        bad_lean = self.work / "expr_fn_bad.lean"
        em_lean = self._run_fmx(["emit-lean", str(bad_path), str(bad_lean)])
        self.assertEqual(em_lean.returncode, 0, em_lean.stdout + em_lean.stderr)
        lean_text = bad_lean.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("def bad", lean_text)

        # C23 backend compilation must reject returning `fmx_str_t` from `-> i64`
        cc = _resolve_cc()
        if cc is not None:
            bad_c = self.work / "expr_fn_bad.c"
            em_c = self._run_fmx(["emit", str(bad_path), str(bad_c)])
            self.assertEqual(em_c.returncode, 0, em_c.stdout + em_c.stderr)
            out_bin = self.work / ("expr_fn_bad.exe" if os.name == "nt" else "expr_fn_bad")
            comp = subprocess.run(
                [cc, "-std=c23", "-Wall", "-Wextra", "-Werror", str(bad_c), "-o", str(out_bin)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertNotEqual(comp.returncode, 0, comp.stdout + comp.stderr)


if __name__ == "__main__":
    unittest.main()
