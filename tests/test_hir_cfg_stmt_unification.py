"""Contract test verifying canonical statement/terminator unification between
`bootstrap/stage1/src/hir_cfg.fmx` and `bootstrap/stage1/src/fcore_v2_stmt.fmx`.
"""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"
HIR_CFG_PATH = SRC_DIR / "hir_cfg.fmx"
FC2_STMT_PATH = SRC_DIR / "fcore_v2_stmt.fmx"


def _strip_line_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


class TestHirCfgStmtUnification(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.hir_cfg_raw = HIR_CFG_PATH.read_text(encoding="utf-8")
        cls.fc2_stmt_raw = FC2_STMT_PATH.read_text(encoding="utf-8")
        cls.hir_cfg = _strip_line_comments(cls.hir_cfg_raw)
        cls.fc2_stmt = _strip_line_comments(cls.fc2_stmt_raw)

    def test_acyclic_import_hir_cfg_to_fcore_v2_stmt(self) -> None:
        self.assertRegex(self.hir_cfg, re.compile(r"^\s*import\s+fcore_v2_stmt\s*;", re.M))
        self.assertNotRegex(self.fc2_stmt, re.compile(r"^\s*import\s+hir_cfg\s*;", re.M))

    def test_fcore_v2_stmt_defines_canonical_predicates_and_bridges(self) -> None:
        required_fns = (
            "fc2_stmt_kind_is_control_flow",
            "fc2_stmt_kind_is_terminator",
            "fc2_stmt_kind_is_comptime",
            "fc2_stmt_kind_is_binding",
            "fc2_stmt_kind_is_block_like",
            "fc2_stmt_is_terminator",
            "fc2_stmt_from_hir_kind",
            "fc2_stmt_to_hir_kind",
            "fc2_stmt_from_cfg_term",
            "fc2_cfg_term_is_stmt_terminator",
        )
        for fn_name in required_fns:
            self.assertRegex(
                self.fc2_stmt,
                re.compile(rf"\bfn\s+{re.escape(fn_name)}\s*\("),
                f"Missing canonical helper {fn_name} in fcore_v2_stmt.fmx",
            )

    def test_hir_cfg_exposes_and_uses_fc2_stmt_bridges(self) -> None:
        required_calls = (
            "hir_stmt_to_fc2_kind",
            "hir_stmt_is_binding",
            "hir_stmt_is_control_flow",
            "hir_stmt_is_terminator",
            "cfg_term_to_fc2_kind",
        )
        for fn_name in required_calls:
            self.assertRegex(
                self.hir_cfg,
                re.compile(rf"\bpub\s+fn\s+{re.escape(fn_name)}\s*\("),
                f"Missing bridge wrapper {fn_name} in hir_cfg.fmx",
            )

        for canon_tag in (
            "FC2_STMT_IF",
            "FC2_STMT_MATCH_STMT",
            "FC2_STMT_RETURN",
            "FC2_STMT_BREAK",
            "FC2_STMT_CONTINUE",
        ):
            self.assertIn(
                canon_tag,
                self.hir_cfg,
                f"hir_cfg.fmx should consume canonical tag {canon_tag}",
            )

    def test_hir_cfg_preserves_zero_raw_token_scans(self) -> None:
        for banned in ("tok_is_kw", "skip_balanced", "tok_kind"):
            count = len(re.findall(rf"\b{re.escape(banned)}\b", self.hir_cfg))
            self.assertEqual(
                count,
                0,
                f"Raw token scan regression in hir_cfg.fmx: {banned} count={count}",
            )

    def test_bridge_mappings_cover_all_hir_stmt_and_cfg_term_values(self) -> None:
        expected_hir_map = {
            "1": "FC2_STMT_LET",
            "2": "FC2_STMT_ASSIGN",
            "3": "FC2_STMT_EXPR",
            "4": "FC2_STMT_EXPR",
            "5": "FC2_STMT_EXPR",
            "6": "FC2_STMT_IF",
            "7": "FC2_STMT_RETURN",
        }
        for k, target in expected_hir_map.items():
            self.assertRegex(
                self.fc2_stmt,
                re.compile(rf"if\s+hir_kind\s*==\s*{k}\s*\{{\s*return\s+{target}\s*;\s*\}}"),
            )

        expected_term_map = {
            "2": "FC2_STMT_IF",
            "3": "FC2_STMT_MATCH_STMT",
            "4": "FC2_STMT_RETURN",
            "5": "FC2_STMT_BREAK",
            "6": "FC2_STMT_CONTINUE",
        }
        for k, target in expected_term_map.items():
            self.assertRegex(
                self.fc2_stmt,
                re.compile(rf"if\s+term_kind\s*==\s*{k}\s*\{{\s*return\s+{target}\s*;\s*\}}"),
            )


if __name__ == "__main__":
    unittest.main()
