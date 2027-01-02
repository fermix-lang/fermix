"""Contract tests for O(1) sealed fn-table sub-views and sidecars replacing Fc2FnHeaderView."""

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


def _extract_struct_fields(body: str) -> list[str]:
    fields: list[str] = []
    for line in body.splitlines():
        clean = line.split("//", 1)[0].strip()
        if clean.startswith("pub "):
            fields.append(clean.rstrip(","))
    return fields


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

    def test_fat_fn_header_view_removed(self) -> None:
        self.assertNotIn("struct Fc2FnHeaderView", self.text)
        self.assertNotIn("fn fc2_fn_header_view(", self.text)

    def test_tiny_subview_structs_at_most_four_fields(self) -> None:
        span_fields = _extract_struct_fields(_extract_struct_body(self.text, "Fc2FnSpanView"))
        self.assertLessEqual(len(span_fields), 4)
        self.assertEqual(
            span_fields,
            [
                "pub valid: bool",
                "pub lparen_pos: TokIdx",
                "pub body_lb: TokIdx",
                "pub body_end: TokIdx",
            ],
        )
        aux_fields = _extract_struct_fields(_extract_struct_body(self.text, "Fc2FnSigAuxView"))
        self.assertLessEqual(len(aux_fields), 4)
        self.assertEqual(
            aux_fields,
            [
                "pub valid: bool",
                "pub err_type: TypeId",
                "pub eff_mask: IrBitmask",
                "pub abi_flags: IrBitmask",
            ],
        )

    def test_module_has_sealed_flag_and_dense_sidecars(self) -> None:
        mod_body = _extract_struct_body(self.text, "FcoreV2Module")
        self.assertIn("pub fn_to_hdr: IrTableHandle", mod_body)
        self.assertIn("pub fn_to_body_blk: IrTableHandle", mod_body)
        self.assertIn("pub fn_tables_sealed: bool", mod_body)

        new_body = _extract_fn_body(self.text, "fc2_module_new")
        self.assertIn("fn_to_hdr: fmx_ast_new()", new_body)
        self.assertIn("fn_to_body_blk: fmx_ast_new()", new_body)
        self.assertIn("fn_tables_sealed: false", new_body)

        free_body = _extract_fn_body(self.text, "fc2_module_free")
        self.assertIn("fmx_ast_free(m.fn_to_hdr)", free_body)
        self.assertIn("fmx_ast_free(m.fn_to_body_blk)", free_body)

        build_body = _extract_fn_body(self.text, "fcore_v2_build")
        self.assertIn("fmx_ast_push(m.fn_to_hdr,", build_body)
        self.assertIn("fmx_ast_push(m.fn_to_body_blk,", build_body)
        self.assertIn("m.fn_tables_sealed = fc2_fn_tables_aligned(m);", build_body)

    def test_alignment_predicate_rejects_zero_handles_and_overflow(self) -> None:
        body = _extract_fn_body(self.text, "fc2_fn_tables_aligned")
        for handle in (
            "m.fn_sigs <= 0",
            "m.fn_sig_aux <= 0",
            "m.fn_params <= 0",
            "m.fn_spans <= 0",
            "m.fn_where_spans <= 0",
            "m.fn_body_expr_kind <= 0",
            "m.fn_body_blks <= 0",
            "m.fn_hdr_a <= 0",
            "m.fn_hdr_b <= 0",
            "m.fn_hdr_c <= 0",
            "m.fn_to_hdr <= 0",
            "m.fn_to_body_blk <= 0",
        ):
            self.assertIn(handle, body, f"Missing <= 0 handle check: {handle}")
        self.assertNotIn("pstart + pcount", body)
        self.assertNotIn("wfirst + wcount", body)
        self.assertIn("pstart > m.n_fn_params || pcount > m.n_fn_params - pstart", body)
        self.assertIn("wfirst > m.n_where_clauses || wcount > m.n_where_clauses - wfirst", body)

    def test_o1_subviews_and_sidecar_getters_check_sealed_not_loop(self) -> None:
        span_body = _extract_fn_body(self.text, "fc2_fn_span_view")
        self.assertIn("!m.fn_tables_sealed || id.idx < 0 || id.idx >= m.n_fn_sigs", span_body)
        self.assertNotIn("fc2_fn_tables_aligned", span_body)
        self.assertIn("lparen_pos: -1", span_body)
        self.assertIn("body_lb: -1", span_body)
        self.assertIn("body_end: -1", span_body)

        aux_body = _extract_fn_body(self.text, "fc2_fn_sig_aux_view")
        self.assertIn("!m.fn_tables_sealed || id.idx < 0 || id.idx >= m.n_fn_sigs", aux_body)
        self.assertNotIn("fc2_fn_tables_aligned", aux_body)
        self.assertIn("eff_mask: 0", aux_body)
        self.assertIn("abi_flags: 0", aux_body)
        self.assertIn("err_type: type_id_none()", aux_body)

        for getter, arena in (("fc2_fn_to_hdr", "m.fn_to_hdr"), ("fc2_fn_to_body_blk", "m.fn_to_body_blk")):
            gbody = _extract_fn_body(self.text, getter)
            self.assertIn("!m.fn_tables_sealed || id.idx < 0 || id.idx >= m.n_fn_sigs", gbody)
            self.assertIn("return -1;", gbody)
            self.assertIn(arena, gbody)


if __name__ == "__main__":
    unittest.main()
