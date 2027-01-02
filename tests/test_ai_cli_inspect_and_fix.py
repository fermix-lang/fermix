"""Contract tests for `fermix inspect`, `fermix test --filter/--format=json`, and `fermix check --fix`."""

from __future__ import annotations

import json
import unittest

from tests._stage1_harness import REPO_ROOT, Stage1TestCase, run_cmd

SYNTHETIC_API_FMX = """\
module synth_api;

pub struct Point {
    pub x: i64,
    pub y: i64,
}

pub enum Mode {
    Idle,
    Active(i64),
}

pub interface Drawable {
    fn draw(self) -> i64;
}

pub fn compute(p: Point, scale: i64) -> i64
    using (IO)
    where requires(scale > 0)
{
    return (p.x + p.y) * scale;
}

fn helper(v: i64) -> i64 {
    return v + 1;
}
"""

FILTER_TEST_FMX = """\
module filter_suite;

fn test_alpha_ok() -> bool {
    return 1 + 1 == 2;
}

fn test_beta_ok() -> bool {
    return 2 * 3 == 6;
}

fn test_alpha_fail() -> bool {
    return 1 == 2;
}
"""

FIXABLE_FMX = """\
module fix_target;

fn main() -> i32 using (IO) {
    // print("comment should stay")
    let msg: str = "println!(string should stay)";
    print("hello ");
    println!("world");
    let x: i64 = 1;
    if x != NULL {
        return 0;
    }
    return 0;
}
"""


class TestAiCliInspectAndFix(Stage1TestCase):
    """Verify machine-readable inspect/test JSON outputs and check --fix."""

    work_prefix = "fmx_ai_cli_"
    need_stage1 = True

    def test_inspect_json_hello_example(self) -> None:
        hello_path = REPO_ROOT / "examples" / "hello.fmx"
        proc = run_cmd([str(self.stage1), "inspect", "--format=json", str(hello_path)])
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        data = json.loads(proc.stdout)
        self.assertEqual(data["file"], str(hello_path))
        fn_map = {fn["name"]: fn for fn in data["functions"]}
        self.assertIn("dot_scaled", fn_map)
        self.assertIn("main", fn_map)
        self.assertIn("where requires(scale > 0)", fn_map["dot_scaled"]["where"])
        self.assertIn("using (IO)", fn_map["main"]["using"])
        struct_map = {s["name"]: s for s in data["structs"]}
        self.assertIn("Vec2", struct_map)
        self.assertTrue(len(struct_map["Vec2"]["fields"]) >= 2)
        self.assertIsInstance(data["enums"], list)
        self.assertIsInstance(data["interfaces"], list)

    def test_inspect_json_synthetic_module(self) -> None:
        mod_path = self.work / "synth_api.fmx"
        mod_path.write_text(SYNTHETIC_API_FMX, encoding="utf-8")
        proc = run_cmd([str(self.stage1), "inspect", str(mod_path), "--format=json"])
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        data = json.loads(proc.stdout)
        self.assertEqual(data["file"], str(mod_path))

        fn_map = {fn["name"]: fn for fn in data["functions"]}
        self.assertTrue(fn_map["compute"]["pub"])
        self.assertIn("using (IO)", fn_map["compute"]["using"])
        self.assertIn("where requires(scale > 0)", fn_map["compute"]["where"])
        self.assertFalse(fn_map["helper"]["pub"])

        struct_map = {s["name"]: s for s in data["structs"]}
        self.assertIn("Point", struct_map)
        self.assertTrue(struct_map["Point"]["pub"])
        self.assertEqual(len(struct_map["Point"]["fields"]), 2)

        enum_map = {e["name"]: e for e in data["enums"]}
        self.assertIn("Mode", enum_map)
        self.assertTrue(enum_map["Mode"]["pub"])
        self.assertEqual(enum_map["Mode"]["variants"], ["Idle", "Active"])

        iface_map = {i["name"]: i for i in data["interfaces"]}
        self.assertIn("Drawable", iface_map)
        self.assertTrue(iface_map["Drawable"]["pub"])

    def test_inspect_text_default(self) -> None:
        mod_path = self.work / "synth_api.fmx"
        mod_path.write_text(SYNTHETIC_API_FMX, encoding="utf-8")
        proc = run_cmd([str(self.stage1), "inspect", str(mod_path)])
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("fn compute", proc.stdout)
        self.assertIn("struct Point", proc.stdout)
        self.assertIn("enum Mode", proc.stdout)
        self.assertIn("interface Drawable", proc.stdout)

    def test_test_filter_and_json_output(self) -> None:
        test_path = self.work / "filter_suite.fmx"
        test_path.write_text(FILTER_TEST_FMX, encoding="utf-8")

        # Filter matching a single passing test
        p_pass = run_cmd(
            [str(self.stage1), "test", str(test_path), "--filter", "beta", "--format=json"]
        )
        self.assertEqual(p_pass.returncode, 0, p_pass.stderr + p_pass.stdout)
        d_pass = json.loads(p_pass.stdout)
        self.assertEqual(d_pass["total"], 1)
        self.assertEqual(d_pass["passed"], 1)
        self.assertEqual(d_pass["failed"], 0)
        self.assertEqual(d_pass["tests"][0]["name"], "test_beta_ok")
        self.assertEqual(d_pass["tests"][0]["status"], "pass")
        self.assertEqual(d_pass["tests"][0]["exit_code"], 0)

        # Filter matching one passing and one failing test
        p_mixed = run_cmd(
            [str(self.stage1), "test", str(test_path), "--filter=alpha", "--format", "json"]
        )
        self.assertNotEqual(p_mixed.returncode, 0)
        d_mixed = json.loads(p_mixed.stdout)
        self.assertEqual(d_mixed["total"], 2)
        self.assertEqual(d_mixed["passed"], 1)
        self.assertEqual(d_mixed["failed"], 1)
        statuses = {t["name"]: t["status"] for t in d_mixed["tests"]}
        self.assertEqual(statuses["test_alpha_ok"], "pass")
        self.assertEqual(statuses["test_alpha_fail"], "fail")

    def test_check_fix_in_place(self) -> None:
        target = self.work / "fix_target.fmx"
        target.write_text(FIXABLE_FMX, encoding="utf-8")

        p_fix = run_cmd([str(self.stage1), "check", "--fix", str(target)])
        self.assertEqual(p_fix.returncode, 0, p_fix.stderr + p_fix.stdout)
        fixed = target.read_text(encoding="utf-8")

        # Comments and strings preserved
        self.assertIn('// print("comment should stay")', fixed)
        self.assertIn('"println!(string should stay)"', fixed)

        # Mechanical fixes applied
        self.assertIn('@print("hello ");', fixed)
        self.assertIn('@println("world");', fixed)
        self.assertIn("if x != null {", fixed)

        # Fixed file still passes check
        p_chk = run_cmd([str(self.stage1), "check", str(target)])
        self.assertEqual(p_chk.returncode, 0, p_chk.stderr + p_chk.stdout)


if __name__ == "__main__":
    unittest.main()
