"""Monotonic ratchet guards for the F-Core v2 Non-Bypass Invariant (#447).

These tests prevent regression while `emit_c23*.fmx` and `emit_lean.fmx` are
migrated off raw `toks` streams and while F-Core v1 (`core_ir.fmx` and
`lower_core*.fmx`) is retired onto the single `FcoreV2Module -> HirCfg` track.

Reductions are always allowed; when a migration PR lowers a count, tighten
the corresponding ceiling in this file in the same PR.
"""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"

_TOKS_WORD_RE = re.compile(r"\btoks\b")
_V1_SYMBOL_RE = re.compile(
    r"\b("
    r"core_ir"
    r"|lower_core"
    r"|lower_core_closures"
    r"|lower_core_const"
    r"|lower_core_facts"
    r"|lower_core_intervals"
    r"|CoreModule"
    r"|core_lower_module"
    r"|core_optimize_module"
    r"|core_ir_dump"
    r")\b"
)

# Baseline `\btoks\b` ceilings tightened post-#452/#454/#457.
# Target for all entries is 0.
RAW_TOKS_CEILINGS: dict[str, int] = {
    "emit_c23.fmx": 0,
    "emit_c23_stmt.fmx": 0,
    "emit_c23_types.fmx": 0,
    "emit_c23_bounds.fmx": 0,
    "emit_lean.fmx": 0,
}

# Monotonic `\btoks\b` ceilings for secondary emitters (Expr IR Wave 1A).
# Waves 2-4 drain all entries to 0; no PR may regress them upward.
SECONDARY_EMITTER_TOKS_CEILINGS: dict[str, int] = {
    "emit_async.fmx": 0,
    "emit_expr_infer.fmx": 0,
    "emit_expr_contracts.fmx": 0,
    "emit_expr.fmx": 0,
    "emit_expr_types.fmx": 0,
    "emit_expr_calls.fmx": 0,
    "emit_tv.fmx": 0,
}

# Non-C23 emitter `*TokView` ceilings (permanently 0 once LeanTokView/TvTokView are retired).
TOKVIEW_CEILINGS: dict[str, tuple[str, int]] = {
    "emit_lean.fmx": ("LeanTokView", 0),
    "emit_tv.fmx": ("TvTokView", 0),
}
_ANY_TOKVIEW_RE = re.compile(r"\b\w*TokView\b")

# Downstream Stage-1 `raw_toks` ceilings (prevents new raw-token re-lex bypasses).
_RAW_TOKS_WORD_RE = re.compile(r"\braw_toks\b")
DOWNSTREAM_RAW_TOKS_CEILINGS: dict[str, int] = {
    "abi_ir.fmx": 18,
}

# Non-v1 modules in bootstrap/stage1/src/ allowed to reference F-Core v1.
# Permanently empty after F-Core v1 retirement (#447).
ALLOWED_FCORE_V1_CALLERS: frozenset[str] = frozenset()

RETIRED_FCORE_V1_FILES: tuple[str, ...] = (
    "core_ir.fmx",
    "lower_core.fmx",
    "lower_core_closures.fmx",
    "lower_core_const.fmx",
    "lower_core_facts.fmx",
    "lower_core_intervals.fmx",
)


def _count_toks(filename: str) -> int:
    text = (SRC_DIR / filename).read_text(encoding="utf-8")
    return len(_TOKS_WORD_RE.findall(text))


class TestIrNonBypassRatchet(unittest.TestCase):
    def test_emitter_raw_toks_do_not_increase(self) -> None:
        total = 0
        for filename, ceiling in RAW_TOKS_CEILINGS.items():
            path = SRC_DIR / filename
            self.assertTrue(path.is_file(), f"Missing emitter file: {path}")
            count = _count_toks(filename)
            total += count
            self.assertLessEqual(
                count,
                ceiling,
                (
                    f"Raw `toks` bypass increased in {filename}: "
                    f"{count} > ceiling {ceiling}. "
                    "Route new logic through FcoreV2Module instead of scanning raw tokens (#447)."
                ),
            )
        self.assertLessEqual(
            total,
            sum(RAW_TOKS_CEILINGS.values()),
            "Total raw `toks` references across primary emitters exceeded baseline.",
        )

    def test_secondary_emitter_raw_toks_do_not_increase(self) -> None:
        total = 0
        for filename, ceiling in SECONDARY_EMITTER_TOKS_CEILINGS.items():
            path = SRC_DIR / filename
            self.assertTrue(path.is_file(), f"Missing secondary emitter file: {path}")
            count = _count_toks(filename)
            total += count
            self.assertLessEqual(
                count,
                ceiling,
                (
                    f"Raw `toks` bypass increased in secondary emitter {filename}: "
                    f"{count} > ceiling {ceiling}. "
                    "Route new expression logic through FcoreV2Module Table 3 (FC2_EXPR_*)."
                ),
            )
        self.assertLessEqual(
            total,
            sum(SECONDARY_EMITTER_TOKS_CEILINGS.values()),
            "Total raw `toks` references across secondary emitters exceeded Wave 1A baseline.",
        )

    def test_emit_c23_no_fcore_v1_core_module_regression(self) -> None:
        for filename in (
            "emit_c23.fmx",
            "emit_c23_stmt.fmx",
            "emit_c23_types.fmx",
            "emit_c23_bounds.fmx",
        ):
            text = (SRC_DIR / filename).read_text(encoding="utf-8")
            self.assertNotIn(
                "CoreModule",
                text,
                f"{filename} must not reintroduce F-Core v1 CoreModule (#447).",
            )
            self.assertNotIn(
                "core_lower_module(",
                text,
                f"{filename} must not reintroduce F-Core v1 core_lower_module() (#447).",
            )

    def test_no_new_fcore_v1_callers(self) -> None:
        actual_callers: set[str] = set()
        for path in sorted(SRC_DIR.glob("*.fmx")):
            if path.name.startswith(("core_ir", "lower_core")):
                continue
            text = path.read_text(encoding="utf-8")
            if _V1_SYMBOL_RE.search(text):
                actual_callers.add(path.name)

        unexpected = sorted(actual_callers - ALLOWED_FCORE_V1_CALLERS)
        self.assertEqual(
            unexpected,
            [],
            (
                f"New F-Core v1 caller(s) introduced: {unexpected}. "
                "Use FcoreV2Module / HirCfg instead of core_ir / lower_core (#447)."
            ),
        )

    def test_retired_fcore_v1_files_do_not_exist(self) -> None:
        present = [
            filename
            for filename in RETIRED_FCORE_V1_FILES
            if (SRC_DIR / filename).exists()
        ]
        self.assertEqual(
            present,
            [],
            (
                f"Retired F-Core v1 file(s) resurrected: {present}. "
                "Keep the compiler on the single FcoreV2Module -> HirCfg track (#447)."
            ),
        )

    def test_zero_tokview_in_stage1_src(self) -> None:
        for filename, (symbol, ceiling) in TOKVIEW_CEILINGS.items():
            path = SRC_DIR / filename
            self.assertTrue(path.is_file(), f"Missing emitter file: {path}")
            text = path.read_text(encoding="utf-8")
            count = len(re.findall(rf"\b{re.escape(symbol)}\b", text))
            self.assertLessEqual(
                count,
                ceiling,
                f"`{symbol}` regressed in {filename}: {count} > ceiling {ceiling}.",
            )
        remaining: dict[str, int] = {}
        for path in sorted(SRC_DIR.glob("*.fmx")):
            hits = _ANY_TOKVIEW_RE.findall(path.read_text(encoding="utf-8"))
            if hits:
                remaining[path.name] = len(hits)
        self.assertEqual(
            remaining,
            {},
            f"Unexpected `*TokView` reference(s) remain in bootstrap/stage1/src/: {remaining}",
        )


    def test_downstream_raw_toks_do_not_increase(self) -> None:
        for filename, ceiling in DOWNSTREAM_RAW_TOKS_CEILINGS.items():
            path = SRC_DIR / filename
            self.assertTrue(path.is_file(), f"Missing downstream Stage-1 file: {path}")
            count = len(_RAW_TOKS_WORD_RE.findall(path.read_text(encoding="utf-8")))
            self.assertLessEqual(
                count,
                ceiling,
                (
                    f"Raw `raw_toks` bypass increased in {filename}: "
                    f"{count} > ceiling {ceiling}. "
                    "Route new analysis/lowering through FcoreV2Module instead of re-lexing raw tokens (#447)."
                ),
            )


if __name__ == "__main__":
    unittest.main()
