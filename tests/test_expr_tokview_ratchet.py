"""Monotonic ExprTokView ratchet gate for Stage-1 expression emitter modules.

Prevents `bootstrap/stage1/src/emit_expr*.fmx` modules from regressing back to
`ExprTokView` scanning or raw `toks` buffer references while Thin C23 Backend
slices (#504) migrate expression lowering off `ExprTokView`.
"""

from __future__ import annotations

import re
import unittest

try:
    from tests._stage1_harness import REPO_ROOT
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT

SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"

# Exact baseline counts of `ExprTokView` references per expression emitter module.
# Future Thin C23 Backend PRs (#504) may only lower these ceilings toward 0.
EXPR_TOKVIEW_CEILINGS: dict[str, int] = {
    "emit_expr.fmx": 49,
    "emit_expr_calls.fmx": 40,
    "emit_expr_contracts.fmx": 5,
    "emit_expr_infer.fmx": 7,
    "emit_expr_types.fmx": 46,
}

_EXPR_TOKVIEW_RE = re.compile(r"\bExprTokView\b")
_TOKS_WORD_RE = re.compile(r"\btoks\b")


def _count_pattern(filename: str, pattern: re.Pattern[str]) -> int:
    text = (SRC_DIR / filename).read_text(encoding="utf-8")
    return len(pattern.findall(text))


class TestExprTokViewRatchet(unittest.TestCase):
    def test_expr_tokview_counts_do_not_increase(self) -> None:
        total = 0
        total_ceiling = 0
        for filename, ceiling in EXPR_TOKVIEW_CEILINGS.items():
            path = SRC_DIR / filename
            self.assertTrue(path.is_file(), f"Missing emitter file: {path}")
            count = _count_pattern(filename, _EXPR_TOKVIEW_RE)
            total += count
            total_ceiling += ceiling
            self.assertLessEqual(
                count,
                ceiling,
                (
                    f"`ExprTokView` count increased in {filename}: "
                    f"{count} > ceiling {ceiling}. "
                    "Migrate expression helpers off ExprTokView (#504)."
                ),
            )
        self.assertLessEqual(total, total_ceiling)

    def test_expr_modules_have_zero_raw_toks(self) -> None:
        for filename in EXPR_TOKVIEW_CEILINGS:
            count = _count_pattern(filename, _TOKS_WORD_RE)
            self.assertEqual(
                count,
                0,
                f"Raw `toks` reference regressed in {filename}: {count} != 0",
            )


if __name__ == "__main__":
    unittest.main()
