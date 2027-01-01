"""Contract tests for Fc2FnHeaderView collapsing FcoreV2Module's 6 parallel fn-header tables."""

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FC2_PATH = REPO_ROOT / "bootstrap" / "stage1" / "src" / "fcore_v2.fmx"


def _extract_struct_body(text: str, name: str) -> str:
    match = re.search(rf"pub\s+struct\s+{re.escape(name)}\s*\{{([^}}]*)\}}", text)
    if not match:
        raise AssertionError(f"struct {name} not found in {FC2_PATH}")
    return match.group(1)


def _extract_fn_body(text: str, name: str) -> str:
    match = re.search(rf"fn\s+{re.escape(name)}\s*\([^)]*\)[^{{]*\{{", text)
    if not match:
        raise AssertionError(f"fn {name} not found in {FC2_PATH}")
    start = match.end() - 1
    depth = 0
    for idx in range(start, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    raise AssertionError(f"unterminated fn body for {name}")


class TestFcoreV2FnHeaderView(unittest.TestCase):
    def setUp(self) -> None:
        self.text = FC2_PATH.read_text(encoding="utf-8")

    def test_fn_header_view_struct_fields(self) -> None:
        body = _extract_struct_body(self.text, "Fc2FnHeaderView")
        required_fields = (
            "valid: bool",
            "fn_id: FnId",
            "name_pos: i64",
            "ret_type: TypeId",
            "param_start: i64",
            "param_count: i64",
            "err_type: TypeId",
            "eff_mask: i64",
            "abi_flags: i64",
            "lparen_pos: i64",
            "body_lb: i64",
            "body_end: i64",
            "span_flags: i64",
            "where_start: i64",
            "where_end: i64",
            "where_first: i64",
            "where_count: i64",
            "expr_body_kind: i64",
            "body_blk: i64",
            "hdr_id: i64",
            "hdr_after_params: i64",
            "hdr_flags: i64",
            "hdr_res_ok: i64",
            "hdr_res_err: i64",
            "hdr_ret_tuple_pos: i64",
            "hdr_body_pos: i64",
            "hdr_body_end: i64",
            "hdr_has_block_body: bool",
        )
        for field in required_fields:
            self.assertIn(field, body, f"Missing field '{field}' in Fc2FnHeaderView")

    def test_alignment_predicate_checks_all_parallel_tables(self) -> None:
        body = _extract_fn_body(self.text, "fc2_fn_tables_aligned")
        for token in (
            "m.n_fn_sigs",
            "m.n_fn_params",
            "m.n_fn_hdrs",
            "m.n_fn_body_blks",
            "m.n_where_clauses",
            "m.fn_sigs",
            "m.fn_sig_aux",
            "m.fn_params",
            "m.fn_spans",
            "m.fn_where_spans",
            "m.fn_body_expr_kind",
            "m.fn_hdr_a",
            "m.fn_hdr_b",
            "m.fn_hdr_c",
            "m.fn_body_blks",
        ):
            self.assertIn(token, body, f"fc2_fn_tables_aligned missing check for {token}")

    def test_fn_header_view_fails_closed_and_covers_all_arrays(self) -> None:
        body = _extract_fn_body(self.text, "fc2_fn_header_view")
        # Fail-closed guard: bounds check + alignment check + invalid sentinel return.
        self.assertIn("id.idx < 0 || id.idx >= m.n_fn_sigs", body)
        self.assertIn("!fc2_fn_tables_aligned(m)", body)
        self.assertIn("valid: false", body)
        self.assertIn("fn_id: fn_id_none()", body)
        self.assertIn("name_pos: -1", body)
        self.assertIn("valid: true", body)
        # Reads all 6 parallel function-header array groups.
        for arr in (
            "m.fn_sigs",
            "m.fn_sig_aux",
            "m.fn_spans",
            "m.fn_where_spans",
            "m.fn_body_expr_kind",
            "m.fn_hdr_a",
            "m.fn_hdr_b",
            "m.fn_hdr_c",
            "fc2_find_fn_hdr",
            "fc2_find_fn_body_blk",
        ):
            self.assertIn(arr, body, f"fc2_fn_header_view missing read from {arr}")


if __name__ == "__main__":
    unittest.main()
