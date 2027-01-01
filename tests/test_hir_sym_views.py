"""Contract test verifying read-only, bounds-checked, fail-closed `HirSymView`
in `bootstrap/stage1/src/hir_cfg.fmx` and migration of all direct `g.syms` /
`g.sym_meta` reads in `emit_tv.fmx` and `flatten_audit.fmx`.
"""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"
HIR_CFG_PATH = SRC_DIR / "hir_cfg.fmx"
EMIT_TV_PATH = SRC_DIR / "emit_tv.fmx"
FLATTEN_AUDIT_PATH = SRC_DIR / "flatten_audit.fmx"

_RAW_SYM_ARENA_RE = re.compile(
    r"\bfmx_ast_(?:tag|a|b|c)\s*\(\s*g\.(?:syms|sym_meta)\s*,"
)


def _strip_line_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def _extract_fn_body(text: str, fn_name: str) -> str:
    m = re.search(rf"\b(?:pub\s+)?fn\s+{re.escape(fn_name)}\s*\(", text)
    if not m:
        return ""
    brace = text.find("{", m.end())
    if brace < 0:
        return ""
    depth = 0
    for i in range(brace, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[brace : i + 1]
    return ""


class TestHirSymViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.hir_cfg = _strip_line_comments(HIR_CFG_PATH.read_text(encoding="utf-8"))
        cls.emit_tv = _strip_line_comments(EMIT_TV_PATH.read_text(encoding="utf-8"))
        cls.flatten_audit = _strip_line_comments(FLATTEN_AUDIT_PATH.read_text(encoding="utf-8"))

    def test_sym_view_struct_and_fields_exist(self) -> None:
        fields = (
            "valid",
            "name_tok",
            "ty_kind",
            "ty_tok",
            "flags",
            "scope_depth",
            "buf_len",
            "buf_slot",
            "decl_tok",
        )
        m = re.search(r"\bpub\s+struct\s+HirSymView\s*\{([^}]*)\}", self.hir_cfg, re.DOTALL)
        self.assertIsNotNone(m, "Missing pub struct HirSymView in hir_cfg.fmx")
        body = m.group(1)
        for field in fields:
            self.assertRegex(
                body,
                re.compile(rf"\bpub\s+{re.escape(field)}\s*:"),
                f"Missing field {field} in struct HirSymView",
            )

    def test_sym_view_function_is_bounds_checked_and_fail_closed(self) -> None:
        self.assertRegex(
            self.hir_cfg,
            re.compile(
                r"\bpub\s+fn\s+hir_sym_view\s*\(\s*g\s*:\s*HirCfg\s*,\s*idx\s*:\s*i64\s*\)\s*->\s*HirSymView"
            ),
            "Missing signature for hir_sym_view in hir_cfg.fmx",
        )
        body = _extract_fn_body(self.hir_cfg, "hir_sym_view")
        self.assertTrue(body, "Could not extract body for hir_sym_view")
        self.assertIn("idx < 0 || idx >= g.n_syms", body)
        self.assertIn("valid: false", body)
        self.assertIn("valid: true", body)
        for field in ("name_tok", "ty_kind", "ty_tok", "scope_depth", "buf_len", "buf_slot", "decl_tok"):
            self.assertIn(f"{field}: -1", body)
        self.assertIn("flags: 0", body)

    def test_emit_tv_has_zero_raw_sym_arena_reads(self) -> None:
        hits = _RAW_SYM_ARENA_RE.findall(self.emit_tv)
        self.assertEqual(
            hits,
            [],
            f"Raw fmx_ast_* reads on g.syms/g.sym_meta remain in emit_tv.fmx: {hits}",
        )
        self.assertIn("hir_sym_view(", self.emit_tv)

    def test_flatten_audit_has_zero_raw_sym_arena_reads(self) -> None:
        hits = _RAW_SYM_ARENA_RE.findall(self.flatten_audit)
        self.assertEqual(
            hits,
            [],
            f"Raw fmx_ast_* reads on g.syms/g.sym_meta remain in flatten_audit.fmx: {hits}",
        )
        self.assertIn("hir_sym_view(", self.flatten_audit)

    def test_no_raw_token_scan_primitives_introduced(self) -> None:
        for name, text in (
            ("hir_cfg.fmx", self.hir_cfg),
            ("emit_tv.fmx", self.emit_tv),
            ("flatten_audit.fmx", self.flatten_audit),
        ):
            for banned in ("tok_is_kw", "skip_balanced", "tok_kind", "desugar_passes"):
                self.assertEqual(
                    len(re.findall(rf"\b{re.escape(banned)}\b", text)),
                    0,
                    f"Banned raw token-scan primitive `{banned}` found in {name}",
                )


if __name__ == "__main__":
    unittest.main()
