"""Contract tests for checker const array OOB, diagnostic sorting, clause order, and enum exhaustiveness.

Verifies:
  1. Static compile-time rejection (E3003) of provably constant out-of-bounds
     indices into fixed-size `[T; N]` arrays (literal, immutable `let`,
     module `const`, negative index, and inferred array literals), while valid
     constant indices `0 <= idx < N` and runtime variable indices continue to pass.
  2. Multi-error diagnostics are deterministically sorted in ascending `(line, col)`
     order in both text and `--format=json` output.
  3. Direct E1006 diagnostic when `using(...)` appears after `where requires(...)`
     in a function signature.
  4. Exhaustive `match` without `_` on explicit-discriminant enums
     (`enum Dir { North = 0, East = 1, ... }`) passes without bogus E3005 arms,
     while genuinely missing variants still report only the real variant names.
"""

from __future__ import annotations

import json
import re
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class CheckerConstOobAndDiagnosticsTests(Stage1TestCase):
    work_prefix = "fermix_w5b_"

    def _check_text(self, name: str, src: str):
        path = self.write_file(f"{name}.fmx", src)
        return self.run_fmx("check", str(path), check=False)

    def _check_json(self, name: str, src: str):
        path = self.write_file(f"{name}.fmx", src)
        res = self.run_fmx("check", "--format=json", str(path), check=False)
        items = json.loads(res.stdout) if res.stdout.strip() else []
        return res, items

    # ------------------------------------------------------------------
    # 1. Static compile-time const array OOB
    # ------------------------------------------------------------------

    def test_const_oob_literal_index_rejected(self) -> None:
        src = (
            "fn main() -> i64 {\n"
            "    let arr: [i64; 4] = [1, 2, 3, 4];\n"
            "    let v: i64 = arr[4];\n"
            "    return v;\n"
            "}\n"
        )
        res, items = self._check_json("oob_lit", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        codes = [d["code"] for d in items]
        self.assertIn("E3003", codes, items)
        self.assertTrue(
            any("out of bounds" in d["message"] and "4" in d["message"] for d in items),
            items,
        )

    def test_const_oob_let_binding_index_rejected(self) -> None:
        src = (
            "fn main() -> i64 {\n"
            "    let arr: [i64; 4] = [1, 2, 3, 4];\n"
            "    let bad: usize = 5;\n"
            "    let v: i64 = arr[bad];\n"
            "    return v;\n"
            "}\n"
        )
        res, items = self._check_json("oob_let", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(
            any(d["code"] == "E3003" and "5" in d["message"] and "4" in d["message"] for d in items),
            items,
        )

    def test_const_oob_module_const_and_negative_index_rejected(self) -> None:
        src = (
            "const BAD: usize = 6;\n"
            "fn main() -> i64 {\n"
            "    let arr = [10, 20, 30];\n"
            "    let a: i64 = arr[BAD];\n"
            "    let b: i64 = arr[-1];\n"
            "    return a + b;\n"
            "}\n"
        )
        res, items = self._check_json("oob_const_neg", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        e3003 = [d for d in items if d["code"] == "E3003"]
        self.assertEqual(len(e3003), 2, items)

    def test_const_oob_valid_and_runtime_indices_accepted(self) -> None:
        src = (
            "fn pick(i: usize) -> i64 {\n"
            "    let arr: [i64; 4] = [1, 2, 3, 4];\n"
            "    let ok: usize = 3;\n"
            "    return arr[0] + arr[ok] + arr[i];\n"
            "}\n"
            "fn main() -> i64 {\n"
            "    return pick(2);\n"
            "}\n"
        )
        res = self._check_text("oob_valid", src)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    # ------------------------------------------------------------------
    # 2. Diagnostics sorted by ascending (line, col)
    # ------------------------------------------------------------------

    def test_multi_error_diagnostics_sorted_by_line_and_col(self) -> None:
        # Triggers errors from distinct checker passes whose pass order differs
        # from source line order (e.g. E1006 clause order, E3003 const OOB, E3005 enum match).
        src = (
            "enum Mode { A = 0, B = 1 }\n"
            "fn f(x: i64) -> i64 where requires(x > 0) using(Mem) {\n"
            "    return x;\n"
            "}\n"
            "fn g() -> i64 {\n"
            "    let arr: [i64; 2] = [1, 2];\n"
            "    let v: i64 = arr[3];\n"
            "    let m: Mode = Mode.A;\n"
            "    match m {\n"
            "        Mode.A => { return v; },\n"
            "    }\n"
            "}\n"
        )
        res_j, items = self._check_json("diag_sort", src)
        self.assertNotEqual(res_j.returncode, 0, res_j.stdout + res_j.stderr)
        self.assertGreaterEqual(len(items), 3, items)
        keys = [(d["line"], d["col"]) for d in items]
        self.assertEqual(keys, sorted(keys), f"JSON diagnostics not sorted: {items}")

        res_t = self._check_text("diag_sort", src)
        self.assertNotEqual(res_t.returncode, 0, res_t.stdout + res_t.stderr)
        text_lines = [int(m.group(1)) for m in re.finditer(r"^line (\d+): ", res_t.stdout, re.MULTILINE)]
        self.assertGreaterEqual(len(text_lines), 3, res_t.stdout)
        self.assertEqual(text_lines, sorted(text_lines), f"text diagnostics not sorted:\n{res_t.stdout}")

    # ------------------------------------------------------------------
    # 3. Direct clause-order diagnostic when `where` precedes `using(...)`
    # ------------------------------------------------------------------

    def test_where_before_using_emits_direct_e1006(self) -> None:
        src = (
            "struct Clock { ticks: i64 }\n"
            "fn f(x: i64) -> i64 where requires(x >= 0) using(c: Clock) {\n"
            "    return x + c.ticks;\n"
            "}\n"
        )
        res, items = self._check_json("where_before_using", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(
            any(
                d["code"] == "E1006"
                and "using(...)" in d["message"]
                and "where" in d["message"]
                for d in items
            ),
            items,
        )

    def test_using_before_where_accepted(self) -> None:
        src = (
            "struct Clock { ticks: i64 }\n"
            "fn f(x: i64) -> i64 using(c: Clock) where requires(x >= 0) {\n"
            "    return x + c.ticks;\n"
            "}\n"
        )
        _res, items = self._check_json("using_before_where", src)
        self.assertFalse(
            any(d["code"] == "E1006" and "before `where`" in d["message"] for d in items),
            items,
        )

    # ------------------------------------------------------------------
    # 4. Explicit-discriminant enum exhaustiveness (E3005)
    # ------------------------------------------------------------------

    def test_explicit_discriminant_enum_exhaustive_match_passes(self) -> None:
        src = (
            "enum Dir {\n"
            "    North = 0,\n"
            "    East = 1,\n"
            "    South = 2,\n"
            "    West = 3,\n"
            "}\n"
            "fn code(d: Dir) -> i64 {\n"
            "    match d {\n"
            "        Dir.North => { return 0; },\n"
            "        Dir.East => { return 1; },\n"
            "        Dir.South => { return 2; },\n"
            "        Dir.West => { return 3; },\n"
            "    }\n"
            "}\n"
            "fn main() -> i64 {\n"
            "    return code(Dir.East);\n"
            "}\n"
        )
        res = self._check_text("enum_disc_ok", src)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_explicit_discriminant_enum_missing_arm_reports_only_variant_name(self) -> None:
        src = (
            "enum Dir {\n"
            "    North = 0,\n"
            "    East = 1,\n"
            "    South = 2,\n"
            "    West = 3,\n"
            "}\n"
            "fn code(d: Dir) -> i64 {\n"
            "    match d {\n"
            "        Dir.North => { return 0; },\n"
            "        Dir.East => { return 1; },\n"
            "        Dir.South => { return 2; },\n"
            "    }\n"
            "}\n"
        )
        res, items = self._check_json("enum_disc_missing", src)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        e3005 = [d for d in items if d["code"] == "E3005"]
        self.assertEqual(len(e3005), 1, items)
        hint = e3005[0].get("hint") or ""
        self.assertIn("Dir.West", hint)
        self.assertNotIn("Dir.=", hint)
        self.assertNotIn("Dir.0", hint)
        self.assertNotIn("Dir.1", hint)


if __name__ == "__main__":
    unittest.main()
