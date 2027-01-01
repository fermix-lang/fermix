"""Contract tests verifying backend consumers use FcoreV2Module read-only views and typed accessors."""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"

LOWERING_PATH = SRC_DIR / "lowering.fmx"
EMIT_C23_PATH = SRC_DIR / "emit_c23.fmx"

_RAW_TABLE_RE = re.compile(
    r"fmx_ast_(?:tag|a|b|c)\s*\(\s*(?:v2|m|em)\.(?:types|type_flags|fn_sigs|fn_sig_aux|exprs|expr_aux)\b"
)
_LEGACY_SCAN_RE = {
    "tok_is_kw": re.compile(r"\btok_is_kw\s*\("),
    "skip_balanced": re.compile(r"\bskip_balanced\s*\("),
    "tok_kind": re.compile(r"\btok_kind\s*\("),
}


def _strip_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


class TestBackendViewConsumers(unittest.TestCase):
    def test_lowering_uses_expr_view(self) -> None:
        code = _strip_comments(LOWERING_PATH.read_text(encoding="utf-8"))

        self.assertIn("Fc2ExprView", code)
        self.assertIn("fc2_expr_view(", code)

        self.assertEqual(_RAW_TABLE_RE.findall(code), [])
        self.assertNotRegex(code, r"\bfc2_expr_(?:op|aux|lhs|rhs)\s*\(")

    def test_emit_c23_uses_type_view_and_fn_ret_type_id(self) -> None:
        code = _strip_comments(EMIT_C23_PATH.read_text(encoding="utf-8"))

        self.assertIn("Fc2TypeView", code)
        self.assertIn("fc2_type_view(", code)
        self.assertIn("fc2_fn_ret_type_id(", code)

        self.assertEqual(_RAW_TABLE_RE.findall(code), [])
        self.assertNotRegex(code, r"\bfc2_fn_ret_type\s*\(")

    def test_backend_consumers_keep_zero_raw_token_scans(self) -> None:
        for path in (LOWERING_PATH, EMIT_C23_PATH):
            code = _strip_comments(path.read_text(encoding="utf-8"))
            for name, pat in _LEGACY_SCAN_RE.items():
                self.assertEqual(
                    len(pat.findall(code)),
                    0,
                    f"{path.name} must keep 0 {name} calls",
                )


if __name__ == "__main__":
    unittest.main()
