"""Contract tests verifying abi_ir.fmx consumes fcore_v2.fmx FC2_PRIM_* SSOT and stays 0/0/0 on raw token scans."""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"

ABI_IR_PATH = SRC_DIR / "abi_ir.fmx"
FC2_PATH = SRC_DIR / "fcore_v2.fmx"

_CONST_RE = re.compile(r"^\s*const\s+([A-Z0-9_]+)\s*:\s*i64\s*=\s*(-?\d+)\s*;", re.MULTILINE)


def _extract_consts(path: Path, prefix: str) -> dict[str, int]:
    text = path.read_text(encoding="utf-8")
    return {name: int(val) for name, val in _CONST_RE.findall(text) if name.startswith(prefix)}


class TestAbiIrPrimUnification(unittest.TestCase):
    def test_abi_prim_synced_with_fc2_prim_ssot(self) -> None:
        fc2_prims = _extract_consts(FC2_PATH, "FC2_PRIM_")
        abi_prims = _extract_consts(ABI_IR_PATH, "ABI_PRIM_")

        self.assertEqual(len(fc2_prims), 17)
        self.assertEqual(len(abi_prims), 17)
        for abi_name, abi_val in abi_prims.items():
            fc2_name = "FC2_PRIM_" + abi_name[len("ABI_PRIM_") :]
            self.assertIn(fc2_name, fc2_prims)
            self.assertEqual(abi_val, fc2_prims[fc2_name])

    def test_abi_ir_consumes_fc2_prim_constants_and_helpers(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")

        self.assertIn("fc2_prim_is_valid(", text)
        self.assertIn("fc2_prim_is_float(", text)
        for prim_name in (
            "FC2_PRIM_VOID",
            "FC2_PRIM_BOOL",
            "FC2_PRIM_I8",
            "FC2_PRIM_I16",
            "FC2_PRIM_I32",
            "FC2_PRIM_I64",
            "FC2_PRIM_U8",
            "FC2_PRIM_U16",
            "FC2_PRIM_U32",
            "FC2_PRIM_U64",
            "FC2_PRIM_ISIZE",
            "FC2_PRIM_USIZE",
            "FC2_PRIM_F32",
            "FC2_PRIM_F64",
            "FC2_PRIM_STR",
            "FC2_PRIM_CLOSURE",
            "FC2_PRIM_CSTR",
        ):
            self.assertIn(prim_name, text, f"abi_ir.fmx should consume {prim_name} directly")

    def test_abi_ir_keeps_zero_raw_token_scans(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"\btok_is_kw\b", text)), 0)
        self.assertEqual(len(re.findall(r"\bskip_balanced\b", text)), 0)
        self.assertEqual(len(re.findall(r"\btok_kind\b", text)), 0)


if __name__ == "__main__":
    unittest.main()
