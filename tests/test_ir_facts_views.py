import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IR_FACTS = ROOT / "bootstrap" / "stage1" / "src" / "ir_facts.fmx"


def _extract_block(src: str, pattern: str) -> str:
    m = re.search(pattern, src, re.DOTALL | re.MULTILINE)
    if not m:
        raise AssertionError(f"Could not find block matching: {pattern}")
    return m.group(0)


class TestIrFactsViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.src = IR_FACTS.read_text(encoding="utf-8")

    def test_view_structs_have_valid_bool_first(self) -> None:
        for name in (
            "FactEnvView",
            "FactWindowView",
            "FactConjView",
            "FactConstEvalView",
        ):
            block = _extract_block(
                self.src, rf"pub struct {name} \{{[^}}]*\}}"
            )
            lines = [
                ln.strip()
                for ln in block.splitlines()[1:-1]
                if ln.strip() and not ln.strip().startswith("//")
            ]
            self.assertGreater(len(lines), 1, f"{name} should have fields")
            self.assertEqual(
                lines[0],
                "pub valid: bool,",
                f"{name} must declare `pub valid: bool,` first",
            )

    def test_fact_env_view_fail_closed_sentinels(self) -> None:
        fn = _extract_block(
            self.src,
            r"pub fn fact_env_view\([^)]*\)\s*->\s*FactEnvView.*?^\}",
        )
        self.assertIn("if env < 0 || node_id < 0", fn)
        self.assertIn("valid: false,", fn)
        self.assertIn("name_pos: -1,", fn)
        self.assertIn("val: -1,", fn)
        self.assertIn("kind: -1,", fn)
        self.assertIn("next: -1,", fn)

    def test_fact_window_view_fail_closed_sentinels(self) -> None:
        fn = _extract_block(
            self.src,
            r"pub fn fact_window_view\([^)]*\)\s*->\s*FactWindowView.*?^\}",
        )
        self.assertIn("fact_env_view(env, node_id)", fn)
        self.assertIn("if !ev.valid || (ev.kind != 12 && ev.kind != 16) || ev.val < 0", fn)
        self.assertIn("valid: false,", fn)
        self.assertIn("pos_tok: -1,", fn)
        self.assertIn("target_tok: -1,", fn)
        self.assertIn("win_n: 0,", fn)
        self.assertIn("kind: -1,", fn)
        self.assertIn("next: -1,", fn)

    def test_fact_conj_view_fail_closed_sentinels(self) -> None:
        fn = _extract_block(
            self.src,
            r"pub fn fact_conj_view\([^)]*\)\s*->\s*FactConjView.*?^\}",
        )
        self.assertIn("if conj < 0 || node_id < 0", fn)
        self.assertIn("valid: false,", fn)
        self.assertIn("expr_id: -1,", fn)
        self.assertIn("next: -1,", fn)

    def test_fact_const_eval_view_fail_closed_sentinels(self) -> None:
        fn = _extract_block(
            self.src,
            r"pub fn fact_const_eval_view\([^)]*\)\s*->\s*FactConstEvalView.*?^\}",
        )
        self.assertIn("if scratch < 0 || node_id < 0", fn)
        self.assertIn("valid: false,", fn)
        self.assertIn("ok: 0,", fn)
        self.assertIn("val: 0,", fn)
        self.assertIn("end_pos: -1,", fn)

    def test_no_raw_fmx_ast_reads_outside_view_accessors(self) -> None:
        # Remove the four pub fn fact_*_view bodies and verify zero raw reads remain.
        stripped = re.sub(
            r"pub fn fact_(?:env|window|conj|const_eval)_view\([^)]*\).*?^\}",
            "",
            self.src,
            flags=re.DOTALL | re.MULTILINE,
        )
        raw_reads = re.findall(r"fmx_ast_(?:tag|a|b|c|get)\(", stripped)
        self.assertEqual(
            raw_reads,
            [],
            f"Unexpected raw fmx_ast read(s) outside view accessors: {raw_reads}",
        )

    def test_migrated_functions_use_views(self) -> None:
        env_callers = (
            "core_env_lookup_bitmask_max",
            "core_env_is_nonneg",
            "core_env_lookup_arr_bound",
            "core_env_lookup_interval_lo",
            "core_env_has_idx_lt_arr",
            "core_env_is_var_le_slice",
            "core_env_has_var_le_var",
            "core_env_lookup_window",
            "core_propagate_var_le_slice",
            "core_push_idx_lt_for_var",
            "core_push_window_for_limit_ir",
            "core_eval_index_interval_ir",
        )
        for name in env_callers:
            body = _extract_block(
                self.src, rf"fn {name}\(.*?^\}}"
            )
            self.assertIn("fact_env_view(", body, f"{name} should use fact_env_view")

        win_body = _extract_block(
            self.src, r"fn core_env_lookup_window\(.*?^\}"
        )
        self.assertIn("fact_window_view(", win_body)

        for name in (
            "core_collect_contract_slice_facts_ir",
            "core_collect_guard_facts_ir",
        ):
            body = _extract_block(self.src, rf"fn {name}\(.*?^\}}")
            self.assertIn("fact_conj_view(", body, f"{name} should use fact_conj_view")

        eval_body = _extract_block(
            self.src, r"fn core_eval_index_interval\(.*?^\}"
        )
        self.assertIn("fact_const_eval_view(", eval_body)


if __name__ == "__main__":
    unittest.main()
