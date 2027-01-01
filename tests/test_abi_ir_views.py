"""Contract tests for read-only, bounds-checked, fail-closed views in abi_ir.fmx."""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ABI_IR_PATH = REPO_ROOT / "bootstrap" / "stage1" / "src" / "abi_ir.fmx"

_RAW_READ_RE = re.compile(
    r"\bfmx_ast_(?:tag|a|b|c)\s*\(\s*[A-Za-z_][A-Za-z0-9_]*\.(?:decls|fns|fn_rets|params)\s*,"
)
_VIEW_FNS = ("abi_decl_view", "abi_fn_view", "abi_param_view")
_VIEW_STRUCTS = ("AbiDeclView", "AbiFnView", "AbiParamView")
_BANNED_PRIMITIVES = ("tok_is_kw", "skip_balanced", "tok_kind", "desugar_passes")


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


class TestAbiIrViews(unittest.TestCase):
    def test_view_structs_and_constructors_exist(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")
        for struct_name in _VIEW_STRUCTS:
            self.assertRegex(
                text,
                rf"\bpub\s+struct\s+{re.escape(struct_name)}\b",
                f"Missing view struct {struct_name} in abi_ir.fmx",
            )
        for fn_name in _VIEW_FNS:
            body = _extract_fn_body(text, fn_name)
            self.assertTrue(body, f"Missing view constructor {fn_name} in abi_ir.fmx")
            self.assertIn(
                "valid: false",
                body,
                f"{fn_name} must fail closed with valid: false on out-of-bounds index",
            )
            self.assertRegex(
                body,
                r"if\s+idx\s*<\s*0\s*\|\|\s*idx\s*>=\s*m\.n_(?:decls|fns|params)",
                f"{fn_name} must bounds-check idx against the table length",
            )

    def test_abi_fn_view_combines_fns_and_fn_rets(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")
        body = _extract_fn_body(text, "abi_fn_view")
        self.assertIn("m.fns", body)
        self.assertIn("m.fn_rets", body)

    def test_no_raw_reads_outside_view_constructors(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")
        stripped = text
        for fn_name in _VIEW_FNS:
            body = _extract_fn_body(stripped, fn_name)
            self.assertTrue(body, f"Could not extract body for {fn_name}")
            stripped = stripped.replace(body, "")

        hits = []
        for lineno, line in enumerate(stripped.splitlines(), start=1):
            if _RAW_READ_RE.search(line):
                hits.append(f"L{lineno}: {line.strip()}")
        self.assertEqual(
            hits,
            [],
            "Found raw fmx_ast_(tag|a|b|c) reads of decls/fns/fn_rets/params outside view constructors:\n"
            + "\n".join(hits),
        )

    def test_no_banned_raw_token_primitives(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")
        for sym in _BANNED_PRIMITIVES:
            self.assertEqual(
                len(re.findall(rf"\b{re.escape(sym)}\b", text)),
                0,
                f"abi_ir.fmx must not introduce raw token primitive {sym}",
            )


if __name__ == "__main__":
    unittest.main()
