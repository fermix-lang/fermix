"""Contract tests verifying emit, IR-helper, and CLI consumers use FcoreV2Module read-only views."""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"

TARGET_FILES: dict[str, tuple[str, ...]] = {
    "emit_async.fmx": ("fc2_fn_view(", "fc2_expr_view("),
    "emit_tv.fmx": ("fc2_fn_view(", "fc2_type_view(", "fc2_expr_view("),
    "emit_expr.fmx": ("fc2_type_view(",),
    "ir_closures.fmx": ("fc2_type_view(",),
    "ir_const.fmx": ("fc2_type_view(",),
    "cli.fmx": ("fc2_fn_view(", "fc2_type_view("),
}

_RAW_TABLE_RE = re.compile(
    r"fmx_ast_(?:tag|a|b|c)\s*\(\s*(?:v2|m)\.(?:fn_sigs|types|exprs)\b"
)


def _strip_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


class TestEmitCliIrViews(unittest.TestCase):
    def test_zero_raw_fn_sigs_types_exprs_accesses(self) -> None:
        for filename in TARGET_FILES:
            path = SRC_DIR / filename
            self.assertTrue(path.is_file(), f"Missing target file: {path}")
            code = _strip_comments(path.read_text(encoding="utf-8"))
            hits = _RAW_TABLE_RE.findall(code)
            self.assertEqual(
                hits,
                [],
                f"{filename} must not access raw fn_sigs/types/exprs tables: {hits}",
            )

    def test_consumers_use_fcore_v2_read_only_views(self) -> None:
        for filename, required_views in TARGET_FILES.items():
            code = _strip_comments((SRC_DIR / filename).read_text(encoding="utf-8"))
            for view_call in required_views:
                self.assertIn(
                    view_call,
                    code,
                    f"{filename} must use {view_call}",
                )


if __name__ == "__main__":
    unittest.main()
