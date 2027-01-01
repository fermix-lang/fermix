import pathlib
import re
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
IR_CLOSURES_PATH = REPO_ROOT / "bootstrap" / "stage1" / "src" / "ir_closures.fmx"


def _extract_fn_body(source: str, fn_name: str) -> str:
    match = re.search(
        rf"^(?:pub\s+)?fn\s+{re.escape(fn_name)}\s*\(.*?^\}}",
        source,
        re.MULTILINE | re.DOTALL,
    )
    if match is None:
        raise AssertionError(f"Function {fn_name} not found in ir_closures.fmx")
    return match.group(0)


class TestIrClosuresViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = IR_CLOSURES_PATH.read_text(encoding="utf-8")

    def test_view_structs_have_valid_bool_first(self) -> None:
        expected_structs = [
            "IrParamEntryView",
            "IrLocalEntryView",
            "IrDeclView",
            "IrConstEvalView",
        ]
        for struct_name in expected_structs:
            match = re.search(
                rf"pub struct {re.escape(struct_name)}\s*\{{\s*pub valid: bool,",
                self.source,
                re.DOTALL,
            )
            self.assertIsNotNone(
                match,
                f"{struct_name} must be pub struct with `pub valid: bool` as first field",
            )

    def test_view_accessors_fail_closed_with_sentinels(self) -> None:
        param_body = _extract_fn_body(self.source, "ir_param_entry_view")
        self.assertIn("if arena < 0 || idx < 0 || idx >= count", param_body)
        self.assertIn("valid: false", param_body)
        self.assertIn("flags: 0", param_body)
        self.assertIn("name_pos: -1", param_body)
        self.assertIn("type_pos: -1", param_body)
        self.assertIn("end_pos: -1", param_body)

        local_body = _extract_fn_body(self.source, "ir_local_entry_view")
        self.assertIn("if arena < 0 || idx < 0 || idx >= count", local_body)
        self.assertIn("valid: false", local_body)
        self.assertIn("flag: 0", local_body)
        self.assertIn("name_pos: -1", local_body)
        self.assertIn("type_pos: -1", local_body)

        decl_body = _extract_fn_body(self.source, "ir_decl_view")
        self.assertIn("if v2.decls < 0 || idx < 0 || idx >= v2.n_decls", decl_body)
        self.assertIn("valid: false", decl_body)
        self.assertIn("kind: -1", decl_body)
        self.assertIn("pos_a: -1", decl_body)
        self.assertIn("name_pos: -1", decl_body)
        self.assertIn("flags: 0", decl_body)

        const_body = _extract_fn_body(self.source, "ir_const_eval_view")
        self.assertIn("if arena < 0 || idx < 0", const_body)
        self.assertIn("valid: false", const_body)
        self.assertIn("ok_flag: 0", const_body)
        self.assertIn("val: 0", const_body)
        self.assertIn("end_pos: -1", const_body)

    def test_migrated_functions_have_no_raw_fmx_ast_reads(self) -> None:
        raw_read_re = re.compile(r"\bfmx_ast_(?:tag|a|b|c|get)\s*\(")
        migrated_fns = [
            "core_fn_type_param_at",
            "core_collect_closures_in_expr",
            "core_collect_closures_in_block",
            "core_collect_module_closures_v2",
            "core_v2_is_declared_struct",
            "core_validate_module_exprs",
            "core_validate_expr_span",
        ]
        for fn_name in migrated_fns:
            body = _extract_fn_body(self.source, fn_name)
            matches = raw_read_re.findall(body)
            self.assertEqual(
                matches,
                [],
                f"{fn_name} still contains raw fmx_ast_ reads: {matches}",
            )

    def test_migrated_functions_use_views(self) -> None:
        self.assertIn("ir_param_entry_view(", _extract_fn_body(self.source, "core_fn_type_param_at"))
        expr_body = _extract_fn_body(self.source, "core_collect_closures_in_expr")
        self.assertIn("ir_param_entry_view(", expr_body)
        self.assertIn("ir_local_entry_view(", expr_body)
        self.assertIn("ir_local_entry_view(", _extract_fn_body(self.source, "core_collect_closures_in_block"))
        self.assertIn("ir_param_entry_view(", _extract_fn_body(self.source, "core_collect_module_closures_v2"))
        self.assertIn("ir_decl_view(", _extract_fn_body(self.source, "core_v2_is_declared_struct"))
        validate_body = _extract_fn_body(self.source, "core_validate_module_exprs")
        self.assertIn("ir_param_entry_view(", validate_body)
        self.assertIn("ir_const_eval_view(", validate_body)
        self.assertIn("ir_param_entry_view(", _extract_fn_body(self.source, "core_validate_expr_span"))


if __name__ == "__main__":
    unittest.main()
