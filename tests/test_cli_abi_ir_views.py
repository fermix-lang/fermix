"""Contract tests for bounds-checked read-only IR views used by cli.fmx and abi_ir.fmx."""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"
FCORE_V2_PATH = SRC_DIR / "fcore_v2.fmx"
ABI_IR_PATH = SRC_DIR / "abi_ir.fmx"
CLI_PATH = SRC_DIR / "cli.fmx"

_CLI_RAW_READ_RE = re.compile(r"\bfmx_ast_[a-z]+\s*\(\s*m\.")
_ABI_MOD_STRUCT_ENUM_RE = re.compile(
    r"\bfmx_ast_(?:tag|a|b|c)\s*\(\s*m\.(?:structs|enums)\b"
)
_BANNED_PRIMITIVES = ("tok_is_kw", "skip_balanced", "tok_kind", "desugar_passes")


def _strip_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def _extract_fn_body(text: str, fn_name: str) -> str:
    match = re.search(rf"^fn\s+{re.escape(fn_name)}\s*\(", text, re.MULTILINE)
    if not match:
        return ""
    start = match.start()
    brace = text.find("{", start)
    if brace < 0:
        return ""
    depth = 0
    for idx in range(brace, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return text[start:]


class TestCliAbiIrViews(unittest.TestCase):
    def test_fcore_v2_fn_param_and_layout_views_fail_closed(self) -> None:
        text = FCORE_V2_PATH.read_text(encoding="utf-8")
        for struct_name in ("Fc2FnParamView", "Fc2LayoutView"):
            self.assertRegex(
                text,
                rf"\bpub\s+struct\s+{re.escape(struct_name)}\b",
                f"Missing view struct {struct_name} in fcore_v2.fmx",
            )

        param_body = _extract_fn_body(text, "fc2_fn_param_view")
        self.assertTrue(param_body, "Missing fc2_fn_param_view in fcore_v2.fmx")
        self.assertIn("idx < 0 || idx >= m.n_fn_params", param_body)
        self.assertIn("valid: false", param_body)
        self.assertIn("ty: type_id_none()", param_body)

        layout_body = _extract_fn_body(text, "fc2_layout_view")
        self.assertTrue(layout_body, "Missing fc2_layout_view in fcore_v2.fmx")
        self.assertIn("lid.idx < 0 || lid.idx >= m.n_layouts", layout_body)
        self.assertIn("valid: false", layout_body)
        self.assertIn("id: layout_id_none()", layout_body)

    def test_abi_ir_struct_and_enum_views_fail_closed(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")
        for struct_name in ("AbiStructView", "AbiEnumView"):
            self.assertRegex(
                text,
                rf"\bpub\s+struct\s+{re.escape(struct_name)}\b",
                f"Missing view struct {struct_name} in abi_ir.fmx",
            )

        struct_body = _extract_fn_body(text, "abi_struct_view")
        self.assertTrue(struct_body, "Missing abi_struct_view in abi_ir.fmx")
        self.assertIn("idx < 0 || idx >= m.n_structs", struct_body)
        self.assertIn("valid: false", struct_body)
        self.assertIn("first_field: -1", struct_body)

        enum_body = _extract_fn_body(text, "abi_enum_view")
        self.assertTrue(enum_body, "Missing abi_enum_view in abi_ir.fmx")
        self.assertIn("idx < 0 || idx >= m.n_enums", enum_body)
        self.assertIn("valid: false", enum_body)
        self.assertIn("first_variant: -1", enum_body)

    def test_cli_has_zero_direct_m_table_reads(self) -> None:
        code = _strip_comments(CLI_PATH.read_text(encoding="utf-8"))
        hits = _CLI_RAW_READ_RE.findall(code)
        self.assertEqual(
            hits,
            [],
            f"cli.fmx must have zero direct fmx_ast_*(m.*) reads: {hits}",
        )
        for view_call in ("abi_decl_view(", "fc2_fn_param_view(", "fc2_layout_view("):
            self.assertIn(view_call, code, f"cli.fmx must use {view_call}")

    def test_abi_ir_no_direct_m_structs_or_enums_outside_views(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")
        stripped = text
        for fn_name in ("abi_struct_view", "abi_enum_view"):
            body = _extract_fn_body(stripped, fn_name)
            self.assertTrue(body, f"Could not extract body for {fn_name}")
            stripped = stripped.replace(body, "")

        code = _strip_comments(stripped)
        hits = _ABI_MOD_STRUCT_ENUM_RE.findall(code)
        self.assertEqual(
            hits,
            [],
            f"abi_ir.fmx must not read m.structs/m.enums outside view constructors: {hits}",
        )

    def test_no_banned_raw_token_primitives_in_new_views(self) -> None:
        fc2_text = FCORE_V2_PATH.read_text(encoding="utf-8")
        abi_text = ABI_IR_PATH.read_text(encoding="utf-8")
        targets = {
            "fc2_fn_param_view": _extract_fn_body(fc2_text, "fc2_fn_param_view"),
            "fc2_layout_view": _extract_fn_body(fc2_text, "fc2_layout_view"),
            "abi_struct_view": _extract_fn_body(abi_text, "abi_struct_view"),
            "abi_enum_view": _extract_fn_body(abi_text, "abi_enum_view"),
            "abi_ir.fmx": _strip_comments(abi_text),
        }
        for name, body in targets.items():
            for sym in _BANNED_PRIMITIVES:
                self.assertEqual(
                    len(re.findall(rf"\b{re.escape(sym)}\b", body)),
                    0,
                    f"{name} must not introduce banned primitive {sym}",
                )


if __name__ == "__main__":
    unittest.main()
