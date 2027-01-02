"""Contract tests for #1227 Phase 2B HIR<-FcoreV2 type bridge and prim enum parity."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "bootstrap" / "stage1" / "src"


def _parse_int_consts(path: Path, prefix: str) -> dict[str, int]:
    pat = re.compile(rf"^const ({re.escape(prefix)}\w+)\s*:\s*i64\s*=\s*(-?\d+)\s*;", re.MULTILINE)
    return {m.group(1)[len(prefix) :]: int(m.group(2)) for m in pat.finditer(path.read_text(encoding="utf-8"))}


class TestIrPhase2BTypeBridge(unittest.TestCase):
    def test_fc2_prim_and_abi_prim_exact_parity(self) -> None:
        fc2_prims = _parse_int_consts(SRC / "fcore_v2.fmx", "FC2_PRIM_")
        abi_prims = _parse_int_consts(SRC / "abi_ir.fmx", "ABI_PRIM_")
        self.assertGreaterEqual(len(fc2_prims), 17)
        self.assertEqual(fc2_prims, abi_prims)

    def test_hir_cfg_consumes_fc2_fn_param_type_via_sealed_accessors(self) -> None:
        hir_text = (SRC / "hir_cfg.fmx").read_text(encoding="utf-8")
        self.assertIn("fn hir_type_info_from_fc2_type(", hir_text)
        self.assertIn("let ptid: TypeId = fc2_fn_param_type(v2, fn_id, pi);", hir_text)
        self.assertNotIn("let _ptid: TypeId = fc2_fn_param_type(v2, fn_id, pi);", hir_text)
        self.assertIn("hir_type_info_from_fc2_type(v2, ptid,", hir_text)
        self.assertNotIn("fmx_ast_a(v2.types", hir_text)
        for prim_const in (
            "FC2_PRIM_BOOL",
            "FC2_PRIM_STR",
            "FC2_PRIM_F32",
            "FC2_PRIM_F64",
            "FC2_PRIM_I8",
            "FC2_PRIM_USIZE",
            "FC2_PRIM_VOID",
        ):
            self.assertIn(prim_const, hir_text)


if __name__ == "__main__":
    unittest.main()
