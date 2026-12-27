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
KNOWN_DOTLESS_STRUCT_HINT_FILES: frozenset[str] = frozenset(
    {
        "bootstrap/stage1/src/checker_effects.fmx",
    }
)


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
fn id.[T](x: T) -> T {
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

    def test_missing_in_call_site_mode_emits_e1007_help_and_json_fix_id(self) -> None:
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
        self.assertIn("E1007", combined)
        self.assertIn("help: add explicit 'in' at call site: pass 'in a'", combined)
        self.assertNotIn("hint: help:", combined)

        js = _run_check(self.compiler, src, json_format=True)
        self.assertNotEqual(js.returncode, 0)
        diags = _parse_json_diags(js)
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["code"], "E1007")
        self.assertIn("pass 'in a'", diags[0]["hint"])
        self.assertEqual(diags[0]["fix_id"], "add_call_site_in")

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

fn id.[T](x: T) -> T {
    return x;
}

fn read_point(in p: Point) -> i64 {
    return p.x + p.y;
}

fn bump(inout x: i64) {
    x += 1;
}

fn main() -> i64 {
    var v: i64 = id.[i64](1);
    bump(inout v);
    var p: Point = Point.{ x: v, y: 2 };
    let sum: i64 = read_point(in p);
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


if __name__ == "__main__":
    unittest.main()
