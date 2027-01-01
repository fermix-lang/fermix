"""Contract tests for FcoreV2Module typed handles, read-only views, and canonical primitives."""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"

FC2_PATH = SRC_DIR / "fcore_v2.fmx"
FC2_STMT_PATH = SRC_DIR / "fcore_v2_stmt.fmx"
ABI_IR_PATH = SRC_DIR / "abi_ir.fmx"
HIR_CFG_PATH = SRC_DIR / "hir_cfg.fmx"

_CONST_RE = re.compile(r"^\s*const\s+([A-Z0-9_]+)\s*:\s*i64\s*=\s*(-?\d+)\s*;", re.MULTILINE)


def _extract_consts(path: Path, prefix: str) -> dict[str, int]:
    text = path.read_text(encoding="utf-8")
    return {name: int(val) for name, val in _CONST_RE.findall(text) if name.startswith(prefix)}


class TestFcoreV2TypedHandles(unittest.TestCase):
    def test_typed_handle_structs_present(self) -> None:
        fc2_text = FC2_PATH.read_text(encoding="utf-8")
        stmt_text = FC2_STMT_PATH.read_text(encoding="utf-8")

        for name in (
            "TypeId",
            "LayoutId",
            "FnId",
            "GlobalId",
            "ExprId",
            "LoadId",
            "StoreId",
            "DeclId",
            "SymId",
        ):
            self.assertRegex(fc2_text, rf"pub\s+struct\s+{name}\s*\{{")

        for name in ("StmtId", "BlockId"):
            self.assertRegex(stmt_text, rf"pub\s+struct\s+{name}\s*\{{")
            self.assertNotRegex(fc2_text, rf"pub\s+struct\s+{name}\s*\{{")

        for fn_name in ("stmt_id_make", "stmt_id_valid", "block_id_make", "block_id_valid"):
            self.assertRegex(fc2_text, rf"fn\s+{fn_name}\s*\(")

    def test_fc2_prim_matches_abi_prim_one_to_one(self) -> None:
        fc2_prims = _extract_consts(FC2_PATH, "FC2_PRIM_")
        abi_prims = _extract_consts(ABI_IR_PATH, "ABI_PRIM_")

        self.assertEqual(len(abi_prims), 17)
        self.assertEqual(len(fc2_prims), len(abi_prims))

        for abi_name, abi_val in abi_prims.items():
            fc2_name = "FC2_PRIM_" + abi_name[len("ABI_PRIM_") :]
            self.assertIn(fc2_name, fc2_prims, f"Missing canonical constant {fc2_name}")
            self.assertEqual(fc2_prims[fc2_name], abi_val, f"Mismatch for {fc2_name} vs {abi_name}")

        self.assertEqual(set(fc2_prims.values()), set(range(17)))

    def test_prim_classification_helpers_and_coarse_hir_mapping(self) -> None:
        fc2_text = FC2_PATH.read_text(encoding="utf-8")
        hir_tys = _extract_consts(HIR_CFG_PATH, "HIR_TY_")

        for fn_name in (
            "fc2_prim_is_valid",
            "fc2_prim_is_int",
            "fc2_prim_is_signed_int",
            "fc2_prim_is_float",
            "fc2_prim_to_coarse_hir_kind",
        ):
            self.assertRegex(fc2_text, rf"fn\s+{fn_name}\s*\(")

        self.assertEqual(hir_tys.get("HIR_TY_UNKNOWN"), 0)
        self.assertEqual(hir_tys.get("HIR_TY_INT"), 1)
        self.assertEqual(hir_tys.get("HIR_TY_FLOAT"), 2)
        self.assertEqual(hir_tys.get("HIR_TY_BOOL"), 3)
        self.assertEqual(hir_tys.get("HIR_TY_STR"), 4)
        self.assertEqual(hir_tys.get("HIR_TY_RAW_PTR"), 5)

    def test_readonly_view_structs_and_bounds_checked_accessors(self) -> None:
        fc2_text = FC2_PATH.read_text(encoding="utf-8")

        for view_name in ("Fc2TypeView", "Fc2FnView", "Fc2ExprView"):
            self.assertRegex(fc2_text, rf"pub\s+struct\s+{view_name}\s*\{{")

        for fn_name in (
            "fc2_type_view",
            "fc2_fn_view",
            "fc2_expr_view",
            "fc2_type_kind_by_id",
            "fc2_type_layout_by_id",
            "fc2_fn_ret_type_id",
            "fc2_expr_op_by_id",
            "fc2_expr_type_by_id",
        ):
            self.assertRegex(fc2_text, rf"fn\s+{fn_name}\s*\(")

        # Ensure view constructors and accessors check bounds against module counts.
        self.assertIn("m.n_types", fc2_text)
        self.assertIn("m.n_fn_sigs", fc2_text)
        self.assertIn("m.n_exprs", fc2_text)


if __name__ == "__main__":
    unittest.main()
