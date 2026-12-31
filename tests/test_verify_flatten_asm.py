"""Unit tests for scripts/verify-flatten-asm.py (#120 Z3)."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "verify-flatten-asm.py"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("verify_flatten_asm", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["verify_flatten_asm"] = mod
    spec.loader.exec_module(mod)
    return mod


MOD = _load_module()


CLEAN_ASM = """\
\t.text
\t.globl\tflatten_sum_guarded
\t.type\tflatten_sum_guarded, @function
flatten_sum_guarded:
.LFB0:
\t.cfi_startproc
\tsubq\t$16, %rsp
\txorl\t%eax, %eax
\tcmpq\t%rsi, %rdx
\tjb\t.L2
.L3:
\tmovzbl\t(%rdi,%rdx), %ecx
\tleaq\t(%rcx,%rax,2), %rax
\taddq\t$1, %rdx
\tcmpq\t%r8, %rdx
\tjne\t.L3
.L2:
\taddq\t$16, %rsp
\tret
\t.cfi_endproc
.LFE0:
\t.size\tflatten_sum_guarded, .-flatten_sum_guarded
\t.globl\tmain
main:
\tcall\tabort@PLT
\tret
\t.size\tmain, .-main
"""


class TestVerifyFlattenAsm(unittest.TestCase):
    def test_extract_and_pass_clean_assembly(self) -> None:
        body = MOD.extract_asm_function(CLEAN_ASM, "flatten_sum_guarded")
        self.assertIsNotNone(body)
        assert body is not None
        self.assertEqual(MOD.audit_asm_function("flatten_sum_guarded", body), [])

    def test_reject_indirect_call_and_jmp(self) -> None:
        bad_call = "\tmovq\t(%rdi), %rax\n\tcall\t*%rax\n\tret\n"
        errs = MOD.audit_asm_function("bad_indirect", bad_call)
        self.assertEqual(len(errs), 1)
        self.assertIn("indirect call/jump", errs[0])

        bad_jmp = "\tjmp\t*%rdx\n"
        errs2 = MOD.audit_asm_function("bad_jmp", bad_jmp)
        self.assertEqual(len(errs2), 1)
        self.assertIn("indirect call/jump", errs2[0])

    def test_reject_trap_and_abort_calls(self) -> None:
        for insn in ("\tcall\tfermix_trap\n", "\tcall\tfmx_idx_check\n", "\tcall\tabort@PLT\n"):
            errs = MOD.audit_asm_function("bad_trap", insn)
            self.assertEqual(len(errs), 1, f"expected rejection for {insn!r}")
            self.assertIn("runtime trap/abort", errs[0])

    def test_reject_unbounded_stack_alloca(self) -> None:
        bad_vla = "\tsubq\t%rax, %rsp\n\tret\n"
        errs = MOD.audit_asm_function("bad_vla", bad_vla)
        self.assertEqual(len(errs), 1)
        self.assertIn("unbounded stack", errs[0])

        bad_alloca = "\tcall\talloca@PLT\n\tret\n"
        errs2 = MOD.audit_asm_function("bad_alloca", bad_alloca)
        self.assertEqual(len(errs2), 1)
        self.assertIn("unbounded stack", errs2[0])

    def test_witness_validation_positive_and_negative(self) -> None:
        good_witness = {
            "schema": "fmx-tv-v3",
            "kind": "flatten-audit",
            "source": "tests/stress/19_flatten_zero_overhead.fmx",
            "functions": [
                {
                    "name": "flatten_sum_guarded",
                    "flattenAnnotated": True,
                    "escapeMax": "NoEscape",
                    "aliasingDisjoint": True,
                    "indirectCallCount": 0,
                    "topIntervalCount": 0,
                    "residualAssertCount": 0,
                    "effectMask": 0,
                    "symbols": [{"name": "buf", "escape": "NoEscape"}],
                }
            ],
        }
        self.assertEqual(MOD.validate_flatten_audit_witness(good_witness), [])

        bad_witness = {
            "schema": "fmx-tv-v3",
            "kind": "flatten-audit",
            "source": "bad.fmx",
            "functions": [
                {
                    "name": "bad_fn",
                    "flattenAnnotated": True,
                    "escapeMax": "GlobalEscape",
                    "aliasingDisjoint": False,
                    "indirectCallCount": 1,
                    "topIntervalCount": 1,
                    "residualAssertCount": 2,
                    "effectMask": 1,
                    "symbols": [{"name": "x", "escape": "GlobalEscape"}],
                }
            ],
        }
        errs = MOD.validate_flatten_audit_witness(bad_witness)
        self.assertEqual(len(errs), 6)

    def test_witness_rejects_boolean_zero_invariants(self) -> None:
        for field in ("indirectCallCount", "topIntervalCount", "residualAssertCount", "effectMask"):
            witness = {
                "schema": "fmx-tv-v3",
                "kind": "flatten-audit",
                "source": "bool.fmx",
                "functions": [
                    {
                        "name": "bool_fn",
                        "flattenAnnotated": True,
                        "escapeMax": "NoEscape",
                        "aliasingDisjoint": True,
                        "indirectCallCount": 0,
                        "topIntervalCount": 0,
                        "residualAssertCount": 0,
                        "effectMask": 0,
                        "symbols": [],
                    }
                ],
            }
            witness["functions"][0][field] = False
            errs = MOD.validate_flatten_audit_witness(witness)
            self.assertEqual(len(errs), 1, f"{field}: expected a single error, got {errs}")
            self.assertIn(field, errs[0])

    def test_witness_requires_flatten_annotated_function(self) -> None:
        witness = {
            "schema": "fmx-tv-v3",
            "kind": "flatten-audit",
            "source": "no_flatten.fmx",
            "functions": [
                {
                    "name": "plain_fn",
                    "flattenAnnotated": False,
                    "escapeMax": "NoEscape",
                    "aliasingDisjoint": True,
                    "indirectCallCount": 0,
                    "topIntervalCount": 0,
                    "residualAssertCount": 0,
                    "effectMask": 0,
                    "symbols": [],
                }
            ],
        }
        errs = MOD.validate_flatten_audit_witness(witness)
        self.assertEqual(len(errs), 1, f"expected flatten presence error, got {errs}")
        self.assertIn("flattenAnnotated=true", errs[0])

    def test_witness_rejects_non_dict_functions_and_symbols(self) -> None:
        witness = {
            "schema": "fmx-tv-v3",
            "kind": "flatten-audit",
            "source": "malformed.fmx",
            "functions": [
                "not-a-dict",
                {
                    "name": "bad_symbols",
                    "flattenAnnotated": True,
                    "escapeMax": "NoEscape",
                    "aliasingDisjoint": True,
                    "indirectCallCount": 0,
                    "topIntervalCount": 0,
                    "residualAssertCount": 0,
                    "effectMask": 0,
                    "symbols": [42, {"name": "ok", "escape": "NoEscape"}],
                },
            ],
        }
        errs = MOD.validate_flatten_audit_witness(witness)
        self.assertEqual(len(errs), 2, f"expected structured errors, got {errs}")
        self.assertIn("functions[0]", errs[0])
        self.assertIn("bad_symbols.symbols[0]", errs[1])


if __name__ == "__main__":
    unittest.main()
