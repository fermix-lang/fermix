"""Unit tests for scripts/verify-lean-triple-check.py axiom auditing."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_lean_triple_check() -> ModuleType:
    script = ROOT / "scripts" / "verify-lean-triple-check.py"
    spec = importlib.util.spec_from_file_location("verify_lean_triple_check_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


vltc = _load_verify_lean_triple_check()


class AuditLeanAxiomsTests(unittest.TestCase):
    def test_standard_axioms_pass(self) -> None:
        lean_src = "theorem obligation_0 : True := by trivial\n"
        lean_stdout = (
            "'FermixObligation.obligation_0' depends on axioms: "
            "[propext, Classical.choice, Quot.sound]\n"
        )
        count = vltc.audit_lean_axioms(lean_src, lean_stdout, "demo_std")
        self.assertEqual(count, 1)

    def test_axiom_free_obligation_passes(self) -> None:
        lean_src = "theorem obligation_0 : True := by trivial\n"
        lean_stdout = "'FermixObligation.obligation_0' does not depend on any axioms\n"
        count = vltc.audit_lean_axioms(lean_src, lean_stdout, "demo_free")
        self.assertEqual(count, 1)

    def test_mixed_axiom_free_and_standard_pass(self) -> None:
        lean_src = (
            "theorem obligation_0 : True := by trivial\n"
            "theorem obligation_1 : True := by trivial\n"
        )
        lean_stdout = (
            "'FermixObligation.obligation_0' does not depend on any axioms\n"
            "'FermixObligation.obligation_1' depends on axioms: [propext]\n"
        )
        count = vltc.audit_lean_axioms(lean_src, lean_stdout, "demo_mixed")
        self.assertEqual(count, 2)

    def test_sorry_ax_raises(self) -> None:
        lean_src = "theorem obligation_0 : True := by trivial\n"
        lean_stdout = (
            "'FermixObligation.obligation_0' depends on axioms: [propext, sorryAx]\n"
        )
        with self.assertRaisesRegex(RuntimeError, "sorryAx"):
            vltc.audit_lean_axioms(lean_src, lean_stdout, "demo_sorry")

    def test_missing_obligation_raises(self) -> None:
        lean_src = (
            "theorem obligation_0 : True := by trivial\n"
            "theorem obligation_1 : True := by trivial\n"
        )
        lean_stdout = "'FermixObligation.obligation_0' does not depend on any axioms\n"
        with self.assertRaisesRegex(RuntimeError, "Missing #print axioms output for obligation_1"):
            vltc.audit_lean_axioms(lean_src, lean_stdout, "demo_missing")


if __name__ == "__main__":
    unittest.main()
