"""Contract tests for #549 Addendum: OOD Fix-It Diagnostics for Humans & AI.

Verifies that the top out-of-distribution syntax and call-site mode mistakes
emit both their preserved error code (`E1005` / `E1007`), clean one-line
`help:` fix-it guidance (without redundant `hint: help:` prefixes), and
structured `--format=json` diagnostics (`fix_id`), while canonical LL(2) Fermix
syntax and comparison expressions continue to pass cleanly.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_JSON_KEYS = {
    "file",
    "severity",
    "line",
    "col",
    "end_col",
    "code",
    "function",
    "message",
    "hint",
    "fix_id",
}

# Strict monotonic ratchet: remove entries once fixed; NEVER add new ones.
KNOWN_DOTLESS_STRUCT_HINT_FILES: frozenset[str] = frozenset()


def _find_stage1_bin() -> str:
    for env_var in ("FERMIX_STAGE1_BIN", "FERMIX1_BIN"):
        val = os.environ.get(env_var)
        if val and Path(val).is_file():
            return val
    default_bin = Path("/home/spark/tools/bin/fermix1")
    if default_bin.is_file():
        return str(default_bin)
    raise RuntimeError(
        "Stage-1 compiler binary not found; set FERMIX_STAGE1_BIN or FERMIX1_BIN"
    )


def _run_check(
    compiler: str, source: str, *, json_format: bool = False
) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="fmx_ood_fixit_") as td:
        src_path = Path(td) / "case.fmx"
        src_path.write_text(source, encoding="utf-8")
        cmd = [compiler, "check"]
        if json_format:
            cmd.append("--format=json")
        cmd.append(str(src_path))
        return subprocess.run(
            cmd,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )


def _parse_json_diags(proc: subprocess.CompletedProcess[str]) -> list[dict]:
    payload = proc.stdout.strip()
    if not payload:
        payload = proc.stderr.strip()
    data = json.loads(payload)
    assert isinstance(data, list)
    for entry in data:
        assert REQUIRED_JSON_KEYS.issubset(entry.keys())
    return data


class TestOodFixitDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        self.compiler = _find_stage1_bin()

    def test_turbofish_emits_e1005_help_and_json_fix_id(self) -> None:
        src = """\
fn id[T](x: T) -> T {
    return x;
}

fn main() -> i64 {
    return id::<i64>(42);
}
"""
        human = _run_check(self.compiler, src)
        combined = human.stdout + human.stderr
        self.assertNotEqual(human.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1005", combined)
        self.assertIn("help:", combined)
        self.assertNotIn("hint: help:", combined)
        self.assertIn("foo.[T](...)", combined)

        js = _run_check(self.compiler, src, json_format=True)
        self.assertNotEqual(js.returncode, 0)
        diags = _parse_json_diags(js)
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["code"], "E1005")
        self.assertIn("foo.[T](...)", diags[0]["hint"])
        self.assertEqual(diags[0]["fix_id"], "use_dot_bracket_generics")

    def test_dotless_struct_literal_emits_e1005_help_and_json_fix_id(self) -> None:
        src = """\
struct Point {
    x: i64,
    y: i64,
}

fn main() -> i64 {
    let p: Point = Point { x: 1, y: 2 };
    return p.x;
}
"""
        human = _run_check(self.compiler, src)
        combined = human.stdout + human.stderr
        self.assertNotEqual(human.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1005", combined)
        self.assertIn("help:", combined)
        self.assertNotIn("hint: help:", combined)
        self.assertIn("Type.{ field: val }", combined)

        js = _run_check(self.compiler, src, json_format=True)
        self.assertNotEqual(js.returncode, 0)
        diags = _parse_json_diags(js)
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["code"], "E1005")
        self.assertIn("Type.{ field: val }", diags[0]["hint"])
        self.assertEqual(diags[0]["fix_id"], "use_dot_struct_literal")

    def test_deprecated_in_param_mode_emits_e1005_help(self) -> None:
        src = """\
fn take_in(in x: i64) -> i64 {
    return x;
}

fn main() -> i64 {
    let a: i64 = 1;
    return take_in(a);
}
"""
        human = _run_check(self.compiler, src)
        combined = human.stdout + human.stderr
        self.assertNotEqual(human.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1005", combined)
        self.assertIn("deprecated `in` parameter mode has been removed", combined)
        self.assertNotIn("hint: help:", combined)

        js = _run_check(self.compiler, src, json_format=True)
        self.assertNotEqual(js.returncode, 0)
        diags = _parse_json_diags(js)
        self.assertTrue(any(d["code"] == "E1005" for d in diags), diags)

    def test_missing_inout_call_site_mode_emits_e1007_help_and_json_fix_id(self) -> None:
        src = """\
fn inc(inout x: i64) {
    x += 1;
}

fn main() -> i64 {
    var a: i64 = 1;
    inc(a);
    return a;
}
"""
        human = _run_check(self.compiler, src)
        combined = human.stdout + human.stderr
        self.assertNotEqual(human.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1007", combined)
        self.assertIn("help: add explicit 'inout' at call site: pass 'inout a'", combined)
        self.assertNotIn("hint: help:", combined)

        js = _run_check(self.compiler, src, json_format=True)
        self.assertNotEqual(js.returncode, 0)
        diags = _parse_json_diags(js)
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["code"], "E1007")
        self.assertIn("pass 'inout a'", diags[0]["hint"])
        self.assertEqual(diags[0]["fix_id"], "add_call_site_inout")

    def test_missing_method_inout_and_sink_modes_emit_e1007_help_and_json_fix_id(self) -> None:
        src = """\
struct Box {
    v: i64,
}

impl Box {
    fn bump(inout self) { self.v += 1; }
    fn consume(sink self) -> i64 { return self.v; }
}

fn main() -> i64 {
    var b: Box = Box.{ v: 1 };
    b.bump();
    return b.consume();
}
"""
        human = _run_check(self.compiler, src)
        combined = human.stdout + human.stderr
        self.assertNotEqual(human.returncode, 0, f"expected failure, got:\n{combined}")
        self.assertIn("E1007", combined)
        self.assertIn("help: add explicit 'inout' at call site: write `b.inout.bump(...)`", combined)
        self.assertIn("help: add explicit 'sink' at call site: write `b.sink.consume(...)`", combined)
        self.assertNotIn("hint: help:", combined)

        js = _run_check(self.compiler, src, json_format=True)
        self.assertNotEqual(js.returncode, 0)
        diags = _parse_json_diags(js)
        self.assertEqual(len(diags), 2)
        self.assertEqual(diags[0]["code"], "E1007")
        self.assertEqual(diags[0]["fix_id"], "add_method_receiver_inout")
        self.assertIn("b.inout.bump(...)", diags[0]["hint"])
        self.assertEqual(diags[1]["code"], "E1007")
        self.assertEqual(diags[1]["fix_id"], "add_method_receiver_sink")
        self.assertIn("b.sink.consume(...)", diags[1]["hint"])

    def test_valid_ll2_and_call_site_modes_compile_cleanly(self) -> None:
        src = """\
struct Point {
    x: i64,
    y: i64,
}

impl Point {
    fn shift(inout self, dx: i64) {
        self.x += dx;
    }

    fn take_x(sink self) -> i64 {
        return self.x;
    }
}

fn id[T](x: T) -> T {
    return x;
}

fn read_point(p: Point) -> i64 {
    return p.x + p.y;
}

fn bump(inout x: i64) {
    x += 1;
}

fn main() -> i64 {
    var v: i64 = id.[i64](1);
    bump(inout v);
    var p: Point = Point.{ x: v, y: 2 };
    let sum: i64 = read_point(p);
    if v < sum {
        p.inout.shift(1);
    }
    return p.sink.take_x();
}
"""
        proc = _run_check(self.compiler, src)
        combined = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, f"expected success, got:\n{combined}")

    def test_no_diagnostic_suggests_dotless_struct_literal_ratchet(self) -> None:
        self.assertLessEqual(
            len(KNOWN_DOTLESS_STRUCT_HINT_FILES),
            1,
            "KNOWN_DOTLESS_STRUCT_HINT_FILES ratchet may only shrink, never grow",
        )
        src_dir = ROOT / "bootstrap" / "stage1" / "src"
        offenders: set[str] = set()
        for fmx_path in sorted(src_dir.glob("*.fmx")):
            text = fmx_path.read_text(encoding="utf-8")
            if "write `Type { field: value }`" in text:
                offenders.add(fmx_path.relative_to(ROOT).as_posix())
        self.assertEqual(
            offenders,
            set(KNOWN_DOTLESS_STRUCT_HINT_FILES),
            f"Dotless struct-literal hint ratchet mismatch (actual={sorted(offenders)}, "
            f"allowlist={sorted(KNOWN_DOTLESS_STRUCT_HINT_FILES)}). "
            "Remove fixed entries from KNOWN_DOTLESS_STRUCT_HINT_FILES; never add new ones.",
        )


    def test_expanded_single_spelling_e1005_fix_ids(self) -> None:
        cases = [
            (
                "legacy_colon_colon",
                """\
mod Foo {
    pub fn bar() -> i64 { return 1; }
}
fn main() -> i64 {
    return Foo::bar();
}
""",
                "E1005",
                "use_dot_separator",
            ),
            (
                "rust_ptr_mut",
                """\
fn take(p: *mut i64) -> i64 {
    return 0;
}
fn main() -> i64 {
    return 0;
}
""",
                "E1005",
                "use_star_var_pointer",
            ),
            (
                "go_slice_type",
                """\
fn take(s: []i64) -> i64 {
    return 0;
}
fn main() -> i64 {
    return 0;
}
""",
                "E1005",
                "use_slice_bracket_type",
            ),
            (
                "bare_void",
                """\
fn f() -> void {
    return;
}
fn main() -> i64 {
    f();
    return 0;
}
""",
                "E1005",
                "replace_void_with_unit",
            ),
        ]
        for label, src, expected_code, expected_fix_id in cases:
            with self.subTest(case=label):
                js = _run_check(self.compiler, src, json_format=True)
                self.assertNotEqual(js.returncode, 0, js.stdout + js.stderr)
                diags = _parse_json_diags(js)
                matched = [
                    d
                    for d in diags
                    if d["code"] == expected_code and d["fix_id"] == expected_fix_id
                ]
                self.assertTrue(
                    matched,
                    f"expected ({expected_code}, {expected_fix_id}), got: {diags}",
                )

    def test_expanded_checker_type_and_cap_fix_ids_and_hints(self) -> None:
        cases = [
            (
                "int_literal_out_of_range",
                """\
fn main() -> i64 {
    let x: u8 = 300;
    return x as i64;
}
""",
                "E1006",
                "fit_int_literal_to_type",
                "target range",
            ),
            (
                "implicit_narrowing",
                """\
fn take_u8(x: u8) -> i64 {
    return x as i64;
}
fn main() -> i64 {
    let big: i64 = 10;
    return take_u8(big);
}
""",
                "E1006",
                "add_explicit_as_cast",
                "explicit cast",
            ),
            (
                "immutable_let_assign",
                """\
fn main() -> i64 {
    let x: i64 = 1;
    x = 2;
    return x;
}
""",
                "E1008",
                "declare_var_for_mutation",
                "",
            ),
            (
                "unscoped_raw",
                """\
fn main() -> i64 {
    raw {
        let x: i64 = 1;
    }
    return 0;
}
""",
                "E2006",
                "scope_raw_with_capability",
                "",
            ),
            (
                "await_outside_async",
                """\
async fn work() -> i64 {
    return 1;
}
fn main() -> i64 {
    return work().await;
}
""",
                "E5006",
                "mark_fn_async",
                "",
            ),
        ]
        for label, src, expected_code, expected_fix_id, hint_substr in cases:
            with self.subTest(case=label):
                js = _run_check(self.compiler, src, json_format=True)
                self.assertNotEqual(js.returncode, 0, js.stdout + js.stderr)
                diags = _parse_json_diags(js)
                matched = [
                    d
                    for d in diags
                    if d["code"] == expected_code and d["fix_id"] == expected_fix_id
                ]
                self.assertTrue(
                    matched,
                    f"expected ({expected_code}, {expected_fix_id}), got: {diags}",
                )
                if hint_substr:
                    self.assertIn(
                        hint_substr,
                        matched[0]["hint"],
                        f"expected hint containing {hint_substr!r}, got: {matched[0]}",
                    )

    def test_expanded_capability_hints_non_empty(self) -> None:
        # Missing capability on extern/FFI call
        src_missing_cap = """\
extern "C" fn puts(s: str) -> i64;
fn main() -> i64 {
    return puts("hi");
}
"""
        js = _run_check(self.compiler, src_missing_cap, json_format=True)
        self.assertNotEqual(js.returncode, 0, js.stdout + js.stderr)
        diags = _parse_json_diags(js)
        cap_diags = [d for d in diags if d["code"] in ("E2001", "E2004", "E2007")]
        self.assertTrue(cap_diags, f"expected capability diag, got: {diags}")
        self.assertEqual(cap_diags[0]["fix_id"], "add_missing_capability")
        self.assertTrue(cap_diags[0]["hint"], f"expected non-empty hint: {cap_diags[0]}")

        # Unused named capability -> E2008
        src_unused_cap = """\
fn helper() -> i64 using (FFI) {
    return 1;
}
fn main() -> i64 {
    return 0;
}
"""
        js2 = _run_check(self.compiler, src_unused_cap, json_format=True)
        diags2 = _parse_json_diags(js2) if (js2.stdout.strip() or js2.stderr.strip()) else []
        unused = [d for d in diags2 if d["code"] == "E2008"]
        if unused:
            self.assertEqual(unused[0]["fix_id"], "remove_unused_capability")
            self.assertTrue(unused[0]["hint"], f"expected non-empty hint: {unused[0]}")


if __name__ == "__main__":
    unittest.main()
