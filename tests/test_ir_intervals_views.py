import pathlib
import re
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
IR_INTERVALS = REPO_ROOT / "bootstrap" / "stage1" / "src" / "ir_intervals.fmx"
EMIT_C23_STMT = REPO_ROOT / "bootstrap" / "stage1" / "src" / "emit_c23_stmt.fmx"
FLATTEN_AUDIT = REPO_ROOT / "bootstrap" / "stage1" / "src" / "flatten_audit.fmx"


class TestIrIntervalsViews(unittest.TestCase):
    def setUp(self):
        self.src = IR_INTERVALS.read_text(encoding="utf-8")

    def test_view_structs_have_valid_bool_first(self):
        expected_structs = {
            "IrMatchView": ["pub valid: bool", "pub lbrace_pos: i64", "pub match_kind: i64"],
            "IrIntervalEnvView": [
                "pub valid: bool",
                "pub name_pos: i64",
                "pub lo: i64",
                "pub hi: i64",
                "pub flags: i64",
            ],
            "IrIntervalView": [
                "pub valid: bool",
                "pub guard_kind: i64",
                "pub func_idx: i64",
                "pub extra_idx: i64",
                "pub scope_tok: i64",
            ],
            "IrContractView": [
                "pub valid: bool",
                "pub kind: i64",
                "pub func_idx: i64",
                "pub extra_idx: i64",
                "pub cond_tok: i64",
            ],
            "IrExtraView": [
                "pub valid: bool",
                "pub tag: i64",
                "pub a: i64",
                "pub b: i64",
                "pub c: i64",
            ],
            "IrFnView": ["pub valid: bool", "pub name_pos: i64"],
        }
        for name, fields in expected_structs.items():
            m = re.search(rf"pub struct {name}\s*\{{(.*?)\}}", self.src, re.DOTALL)
            self.assertIsNotNone(m, f"Missing struct {name}")
            body = m.group(1)
            for field in fields:
                self.assertIn(field, body, f"Missing field '{field}' in {name}")
            self.assertTrue(
                body.strip().startswith("pub valid: bool"),
                f"{name} must declare `pub valid: bool` first",
            )

    def test_view_accessors_fail_closed_oob_sentinels(self):
        accessors = [
            (
                "ir_match_view",
                "matches < 0 || idx < 0 || idx >= n_matches",
                ["valid: false", "lbrace_pos: -1", "match_kind: -1"],
            ),
            (
                "ir_interval_env_view",
                "iv < 0 || idx < 0 || idx >= n_iv",
                ["valid: false", "name_pos: -1", "lo: -1", "hi: -1", "flags: 0"],
            ),
            (
                "ir_interval_view",
                "itab.intervals < 0 || idx < 0 || idx >= itab.n_intervals",
                ["valid: false", "guard_kind: -1", "func_idx: -1", "extra_idx: -1", "scope_tok: -1"],
            ),
            (
                "ir_contract_view",
                "itab.contracts < 0 || idx < 0 || idx >= itab.n_contracts",
                ["valid: false", "kind: -1", "func_idx: -1", "extra_idx: -1", "cond_tok: -1"],
            ),
            (
                "ir_extra_view",
                "itab.extras < 0 || idx < 0 || idx >= itab.n_extras",
                ["valid: false", "tag: -1", "a: -1", "b: -1", "c: -1"],
            ),
            (
                "ir_fn_view",
                "itab.fns < 0 || idx < 0 || idx >= itab.n_fns",
                ["valid: false", "name_pos: -1"],
            ),
        ]
        for fn_name, guard, sentinels in accessors:
            m = re.search(rf"pub fn {fn_name}\(.*?\)\s*->\s*\w+\s+using\s*\(FFI\)\s*\{{(.*?)\n\}}", self.src, re.DOTALL)
            self.assertIsNotNone(m, f"Missing accessor {fn_name}")
            body = m.group(1)
            self.assertIn(guard, body, f"Missing bounds guard in {fn_name}")
            for s in sentinels:
                self.assertIn(s, body, f"Missing OOB sentinel '{s}' in {fn_name}")

    def test_migrated_callers_use_views_no_raw_reads(self):
        # Strip the view accessor definitions before checking for raw fmx_ast reads
        stripped = self.src
        for fn_name in [
            "ir_match_view",
            "ir_interval_env_view",
            "ir_interval_view",
            "ir_contract_view",
            "ir_extra_view",
            "ir_fn_view",
        ]:
            stripped = re.sub(
                rf"pub fn {fn_name}\(.*?\)\s*->\s*\w+\s+using\s*\(FFI\)\s*\{{.*?\n\}}",
                "",
                stripped,
                flags=re.DOTALL,
            )

        raw_pattern = re.compile(
            r"fmx_ast_(?:tag|a|b|c)\(\s*(?:matches|iv|itab\.(?:matches|intervals|contracts|extras|fns))\s*,"
        )
        matches = raw_pattern.findall(stripped)
        self.assertEqual(matches, [], f"Found raw fmx_ast reads outside view accessors: {matches}")

        # Verify migrated callers reference the new views
        self.assertIn("ir_match_view(matches, n_matches, i)", self.src)
        self.assertIn("ir_interval_env_view(iv, n_iv, i)", self.src)
        self.assertIn("ir_interval_env_view(iv, n_iv, idx)", self.src)
        self.assertIn("ir_interval_env_view(iv, n_iv, ia)", self.src)
        self.assertIn("ir_interval_env_view(iv, n_iv, ib)", self.src)
        self.assertIn("ir_fn_view(itab, fi)", self.src)

    def test_external_callers_have_no_raw_itab_reads(self):
        raw_pattern = re.compile(
            r"fmx_ast_(?:tag|a|b|c)\(\s*(?:matches|intervals|contracts|extras|fns|itab\.\w+)\s*,"
        )
        for path in (EMIT_C23_STMT, FLATTEN_AUDIT):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(
                raw_pattern.findall(text),
                [],
                f"Unexpected raw fmx_ast table read in {path.name}",
            )


if __name__ == "__main__":
    unittest.main()
