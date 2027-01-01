"""Contract test verifying read-only, bounds-checked, fail-closed `HirCfg` views
in `bootstrap/stage1/src/hir_cfg.fmx` and migration of CFG consumers in
`bootstrap/stage1/src/checker_v2.fmx`.
"""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"
HIR_CFG_PATH = SRC_DIR / "hir_cfg.fmx"
CHECKER_V2_PATH = SRC_DIR / "checker_v2.fmx"

_RAW_CHECKER_CFG_RE = re.compile(
    r"\bfmx_ast_(?:tag|a|b|c)\s*\(\s*g\.(?:stmts|bb_seals|stmt_extra|edges)\s*,"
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


class TestHirCfgViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.hir_cfg = _strip_line_comments(HIR_CFG_PATH.read_text(encoding="utf-8"))
        cls.checker_v2 = _strip_line_comments(CHECKER_V2_PATH.read_text(encoding="utf-8"))

    def test_view_structs_and_fields_exist(self) -> None:
        expected_structs = {
            "HirStmtView": ("valid", "kind", "a", "b", "c", "extra"),
            "HirBbSealView": ("valid", "tag", "a", "b", "c"),
            "HirEdgeView": ("valid", "tag", "a", "b", "c"),
        }
        for name, fields in expected_structs.items():
            m = re.search(
                rf"\bpub\s+struct\s+{re.escape(name)}\s*\{{([^}}]*)\}}",
                self.hir_cfg,
                re.S,
            )
            self.assertIsNotNone(m, f"Missing pub struct {name} in hir_cfg.fmx")
            body = m.group(1)
            for field in fields:
                self.assertRegex(
                    body,
                    re.compile(rf"\bpub\s+{re.escape(field)}\s*:"),
                    f"Missing field {field} in struct {name}",
                )

    def test_view_functions_are_bounds_checked_and_fail_closed(self) -> None:
        specs = (
            ("hir_stmt_view", "HirStmtView", "g.n_stmts"),
            ("hir_bb_seal_view", "HirBbSealView", "g.n_seals"),
            ("hir_edge_view", "HirEdgeView", "g.n_edges"),
        )
        for fn_name, ret_type, bound_expr in specs:
            self.assertRegex(
                self.hir_cfg,
                re.compile(
                    rf"\bpub\s+fn\s+{re.escape(fn_name)}\s*\(\s*g\s*:\s*HirCfg\s*,\s*idx\s*:\s*i64\s*\)\s*->\s*{re.escape(ret_type)}"
                ),
                f"Missing signature for {fn_name} in hir_cfg.fmx",
            )
            body = _extract_fn_body(self.hir_cfg, fn_name)
            self.assertTrue(body, f"Could not extract body for {fn_name}")
            self.assertIn(f"idx < 0 || idx >= {bound_expr}", body)
            self.assertIn("valid: false", body)
            self.assertIn("valid: true", body)

    def test_checker_v2_has_zero_raw_hir_cfg_arena_reads(self) -> None:
        hits = _RAW_CHECKER_CFG_RE.findall(self.checker_v2)
        self.assertEqual(
            hits,
            [],
            f"Raw fmx_ast_* reads on HirCfg arenas remain in checker_v2.fmx: {hits}",
        )

    def test_checker_v2_uses_hir_views(self) -> None:
        self.assertIn("hir_stmt_view(", self.checker_v2)
        self.assertIn("hir_bb_seal_view(", self.checker_v2)

    def test_hir_cfg_query_helpers_use_views(self) -> None:
        for fn_name, expected_call in (
            ("hir_cfg_stmt_kind", "hir_stmt_view("),
            ("hir_cfg_stmt_extra0", "hir_stmt_view("),
            ("hir_cfg_seal_bb", "hir_bb_seal_view("),
            ("hir_cfg_edge_kind", "hir_edge_view("),
            ("hir_cfg_block_term_kind", "hir_bb_seal_view("),
            ("hir_cfg_fn_has_loop", "hir_edge_view("),
            ("hir_cfg_fn_has_return", "hir_stmt_view("),
            ("hir_cfg_fn_mutates_sym", "hir_stmt_view("),
            ("hir_cfg_fn_calls_sym", "hir_stmt_view("),
        ):
            body = _extract_fn_body(self.hir_cfg, fn_name)
            self.assertIn(
                expected_call,
                body,
                f"Expected {fn_name} in hir_cfg.fmx to route through {expected_call}",
            )

    def test_no_raw_token_scan_primitives_introduced(self) -> None:
        for banned in ("tok_is_kw", "skip_balanced", "tok_kind", "desugar_passes"):
            self.assertEqual(
                len(re.findall(rf"\b{re.escape(banned)}\b", self.hir_cfg)),
                0,
                f"Banned raw token-scan primitive `{banned}` found in hir_cfg.fmx",
            )


if __name__ == "__main__":
    unittest.main()
