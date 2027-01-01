"""Contract tests ensuring zero external raw accesses to FcoreV2 fn-header tables."""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"

PARALLEL_FN_HEADER_TABLES = (
    "fn_hdr_a",
    "fn_hdr_b",
    "fn_hdr_c",
    "fn_spans",
    "fn_where_spans",
    "fn_body_blks",
    "fn_body_expr_kind",
    "fn_sig_aux",
)

_RAW_TABLE_RE = re.compile(
    r"\.\s*(?:" + "|".join(re.escape(name) for name in PARALLEL_FN_HEADER_TABLES) + r")\b"
)

MIGRATED_CALLERS = (
    "checker.fmx",
    "checker_effects.fmx",
    "emit_async.fmx",
    "emit_lean.fmx",
)


def _strip_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def _extract_fn_body(text: str, fn_name: str) -> str:
    match = re.search(rf"^fn\s+{re.escape(fn_name)}\s*\(", text, re.MULTILINE | re.DOTALL)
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


class TestFc2FnHeaderCallers(unittest.TestCase):
    def test_zero_external_raw_fn_header_table_accesses(self) -> None:
        violations: list[str] = []
        for path in sorted(SRC_DIR.glob("*.fmx")):
            if path.name == "fcore_v2.fmx":
                continue
            code = _strip_comments(path.read_text(encoding="utf-8"))
            for match in _RAW_TABLE_RE.finditer(code):
                line_no = code.count("\n", 0, match.start()) + 1
                violations.append(f"{path.name}:{line_no}: {match.group(0)}")
        self.assertEqual(
            violations,
            [],
            "Found raw external accesses to FcoreV2 parallel fn-header tables: "
            + ", ".join(violations),
        )

    def test_migrated_callers_use_o1_fn_subviews(self) -> None:
        expected_calls = {
            "checker.fmx": "fc2_fn_sig_aux_view(",
            "checker_effects.fmx": "fc2_fn_span_view(",
            "emit_async.fmx": "fc2_fn_span_view(",
            "emit_lean.fmx": "fc2_fn_span_view(",
        }
        for filename, expected_call in expected_calls.items():
            code = _strip_comments((SRC_DIR / filename).read_text(encoding="utf-8"))
            self.assertIn(
                expected_call,
                code,
                f"{filename} must use {expected_call}",
            )
            self.assertNotIn("fc2_fn_header_view(", code)

    def test_checker_wrappers_preserve_fail_closed_zero_default(self) -> None:
        checker_text = (SRC_DIR / "checker.fmx").read_text(encoding="utf-8")
        for fn_name, field in (
            ("check_v2_fn_eff_mask", "sv.eff_mask"),
            ("check_v2_fn_abi_flags", "sv.abi_flags"),
        ):
            body = _extract_fn_body(checker_text, fn_name)
            self.assertTrue(body, f"Missing {fn_name} in checker.fmx")
            self.assertIn("fc2_fn_sig_aux_view(v2, fn_id_new(fi))", body)
            self.assertIn("if !sv.valid", body)
            self.assertIn("return 0;", body)
            self.assertIn(f"return {field};", body)


if __name__ == "__main__":
    unittest.main()
