"""End-to-end Stage-1 DX tests: capabilities manifest, explain-abi, and JSON diagnostic fix_id."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path
from typing import Any

try:
    from tests._stage1_harness import MANIFEST_PATH, Stage1TestCase, expected_stage1_versions, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import MANIFEST_PATH, Stage1TestCase, expected_stage1_versions, run_cmd

RESILIENT_FIXTURE = "examples/resilient_export.fmx"


def _run(stage1: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return run_cmd([str(stage1), *args])


def _json_obj(raw: str, label: str) -> dict[str, Any]:
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise TypeError(f"{label} must decode to a JSON object")
    return parsed


class Stage1DxCapabilitiesTests(Stage1TestCase):
    work_prefix = "fermix_dx_caps_"

    def test_capabilities_manifest_and_version_json(self) -> None:
        manifest = _json_obj(MANIFEST_PATH.read_text(encoding="utf-8"), "manifest")

        proc = _run(self.stage1, ["capabilities"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        caps = _json_obj(proc.stdout, "capabilities")
        self.assertEqual(caps.get("schema"), "fmx-capabilities-v1")
        self.assertEqual(caps.get("compiler"), "fermix")
        exp_ver, exp_abi = expected_stage1_versions(manifest)
        self.assertEqual(caps.get("version"), exp_ver)
        self.assertEqual(caps.get("abi"), exp_abi)
        self.assertEqual(caps.get("abi_protocol"), manifest["abi_protocol"])

        commands = caps.get("commands")
        self.assertIsInstance(commands, list)
        for cmd in (
            "check",
            "emit",
            "build",
            "run",
            "test",
            "export-h",
            "explain-abi",
            "import-h",
            "bindgen-rust",
            "emit-fmxi",
            "emit-core",
            "emit-fcore-v2",
            "capabilities",
            "version",
        ):
            self.assertIn(cmd, commands)

        profiles = caps.get("profiles")
        self.assertIsInstance(profiles, list)
        for prof in ("hosted", "freestanding", "audit", "verify", "library", "kernel"):
            self.assertIn(prof, profiles)

        c_stds = caps.get("c_standards")
        self.assertEqual(c_stds, ["c23", "c11", "c99", "c89"])

        features = caps.get("features")
        self.assertIsInstance(features, list)
        for feat in (
            "dyn_interface",
            "escaping_closures",
            "async_await",
            "library_trap_hook",
            "json_diagnostics",
            "diagnostic_fix_ids",
            "sarif_diagnostics",
            "explain_abi",
        ):
            self.assertIn(feat, features)

        proc_fmt = _run(self.stage1, ["capabilities", "--format=json"])
        self.assertEqual(proc_fmt.returncode, 0, proc_fmt.stderr)
        self.assertEqual(proc_fmt.stdout, proc.stdout)

        ver = _run(self.stage1, ["version", "--format=json"])
        self.assertEqual(ver.returncode, 0, ver.stderr)
        ver_obj = _json_obj(ver.stdout, "version --format=json")
        self.assertEqual(ver_obj.get("compiler"), "fermix")
        self.assertEqual(ver_obj.get("abi"), exp_abi)

    def test_explain_abi_and_export_h_explain_abi_parity(self) -> None:
        standalone = _run(self.stage1, ["explain-abi", RESILIENT_FIXTURE])
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        report = standalone.stdout

        self.assertIn("Fermix ABI Boundary Report", report)
        self.assertIn("Module: resilient_export", report)
        self.assertIn("struct Money: frozen (C layout, 2 fields)", report)
        self.assertIn("field cents: i64 -> C: int64_t", report)
        self.assertIn("field currency_code: u32 -> C: uint32_t", report)
        self.assertIn("struct Account: resilient (opaque C handle", report)
        self.assertIn("fmx_vwt_resilient_export_Account", report)
        self.assertIn("C signature: Money money_add(Money a, Money b);", report)
        self.assertIn(
            "C signature: int64_t account_deposit(Account * FMX_RESTRICT acc, Money amount);",
            report,
        )
        self.assertIn("param acc: Account [mode: inout (mutable borrow)]", report)
        self.assertIn("using: none (pure)", report)

        via_export_h = _run(self.stage1, ["export-h", "--explain-abi", RESILIENT_FIXTURE])
        self.assertEqual(via_export_h.returncode, 0, via_export_h.stderr)
        self.assertEqual(via_export_h.stdout, report)

    def test_explain_abi_modes_and_using_capabilities(self) -> None:
        src = self.work / "abi_modes.fmx"
        src.write_text(
            "module abi_modes;\n"
            "frozen struct Vec2 {\n"
            "    pub x: f64,\n"
            "    pub y: f64,\n"
            "}\n"
            'export "C" fn update_vec(inout dst: Vec2, @byref src: Vec2, sink tag: i64) -> i64 using (FFI, Mem) {\n'
            "    dst.x = src.x;\n"
            "    return tag;\n"
            "}\n",
            encoding="utf-8",
        )
        out_txt = self.work / "abi_modes_report.txt"
        proc = _run(self.stage1, ["explain-abi", str(src), "-o", str(out_txt)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = out_txt.read_text(encoding="utf-8")
        self.assertIn("struct Vec2: frozen (C layout, 2 fields)", text)
        self.assertIn("using: FFI, Mem", text)
        self.assertIn("param dst: Vec2 [mode: inout (mutable borrow)]", text)
        self.assertIn("param src: Vec2 [mode: @byref (read-only borrow)]", text)
        self.assertIn("param tag: i64 [mode: sink (move/consume)]", text)

    def test_check_json_deterministic_fix_ids(self) -> None:
        cases = [
            (
                "let_mut.fmx",
                "module m_let_mut;\nfn main() -> i32 { let mut x: i64 = 1; return 0; }\n",
                "E1005",
                "replace_let_mut_with_var",
            ),
            (
                "dotless_struct.fmx",
                "module m_dotless;\nstruct Pt { x: i64 }\nfn f() -> Pt { return Pt { x: 1 }; }\nfn main() -> i32 { return 0; }\n",
                "E1005",
                "use_dot_struct_literal",
            ),
            (
                "unused_cap.fmx",
                "module m_unused;\nfn helper() -> i64 using (FFI) { return 42; }\nfn main() -> i32 { return 0; }\n",
                "E2008",
                "remove_unused_capability",
            ),
            (
                "missing_cap.fmx",
                "module m_missing;\nfn helper() -> i64 { raw(Mem) { return 1; } }\nfn main() -> i32 { return 0; }\n",
                "E2007",
                "add_missing_capability",
            ),
            (
                "implicit_narrowing.fmx",
                "module m_narrow;\nfn main() -> i32 { let x: i64 = 1; return x; }\n",
                "E1006",
                "add_explicit_as_cast",
            ),
            (
                "fallback_none.fmx",
                "module m_fallback;\nfn main() -> i32 { let x: i64 = if true { 1 } else { true }; return 0; }\n",
                "E1006",
                "none",
            ),
        ]

        for filename, code, expected_code, expected_fix_id in cases:
            with self.subTest(case=filename):
                path = self.work / filename
                path.write_text(code, encoding="utf-8")
                proc = _run(self.stage1, ["check", "--format=json", str(path)])
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
                diags = json.loads(proc.stdout)
                self.assertIsInstance(diags, list)
                self.assertGreaterEqual(len(diags), 1)
                matched = [
                    d for d in diags
                    if d.get("code") == expected_code and d.get("fix_id") == expected_fix_id
                ]
                self.assertTrue(
                    matched,
                    f"Expected code={expected_code} fix_id={expected_fix_id}, got: {diags}",
                )
                for d in diags:
                    self.assertIn("hint", d)
                    self.assertIn("fix_id", d)
                    self.assertIsInstance(d["fix_id"], str)

    def test_check_format_sarif_matches_adapter_and_validates_schema(self) -> None:
        import sys

        try:
            from scripts.diag_to_sarif import diagnostics_to_sarif
            from tests.test_sarif_adapter import _assert_valid_sarif_2_1_0
        except ModuleNotFoundError:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from scripts.diag_to_sarif import diagnostics_to_sarif
            from tests.test_sarif_adapter import _assert_valid_sarif_2_1_0

        # 1. Clean module produces empty valid SARIF 2.1.0 with exit code 0.
        good = self.write_file("sarif_good.fmx", "module sarif_good;\nfn main() -> i32 { return 0; }\n")
        good_proc = _run(self.stage1, ["check", "--format=sarif", str(good)])
        self.assertEqual(good_proc.returncode, 0, good_proc.stderr)
        good_sarif = json.loads(good_proc.stdout)
        _assert_valid_sarif_2_1_0(self, good_sarif)
        self.assertEqual(good_sarif["runs"][0]["tool"]["driver"]["rules"], [])
        self.assertEqual(good_sarif["runs"][0]["results"], [])

        # 2. Diagnostics emitted via --format=sarif match standalone adapter over --format=json.
        bad = self.write_file(
            "sarif_bad.fmx",
            "module sarif_bad;\n"
            "fn helper() -> i64 using (FFI) { return 42; }\n"
            "fn main() -> i32 { let x: i64 = true; return x; }\n",
        )
        json_proc = _run(self.stage1, ["check", "--format=json", str(bad)])
        self.assertEqual(json_proc.returncode, 1, json_proc.stderr)
        expected_sarif = diagnostics_to_sarif(json.loads(json_proc.stdout))

        for fmt_args in (["--format=sarif"], ["--format", "sarif"]):
            with self.subTest(args=fmt_args):
                sarif_proc = _run(self.stage1, ["check", *fmt_args, str(bad)])
                self.assertEqual(sarif_proc.returncode, 1, sarif_proc.stderr)
                actual_sarif = json.loads(sarif_proc.stdout)
                _assert_valid_sarif_2_1_0(self, actual_sarif)
                self.assertEqual(actual_sarif, expected_sarif)

        # 3. File output path emits trailing newline and valid SARIF 2.1.0.
        out_sarif = self.work / "out.sarif.json"
        file_proc = _run(self.stage1, ["check", "--format=sarif", str(bad), str(out_sarif)])
        self.assertEqual(file_proc.returncode, 1, file_proc.stderr)
        raw_file = out_sarif.read_text(encoding="utf-8")
        self.assertTrue(raw_file.endswith("\n"))
        self.assertEqual(json.loads(raw_file), expected_sarif)

        # 4. --deny-unknown-attr keeps stdout valid SARIF 2.1.0 while reporting E1015 on stderr.
        vendor_bad = self.write_file(
            "sarif_vendor_deny.fmx",
            "module sarif_vendor_deny;\n@acme.note(\"strict\")\nfn main() -> i32 { return 0; }\n",
        )
        deny_proc = _run(self.stage1, ["check", "--format=sarif", "--deny-unknown-attr", str(vendor_bad)])
        self.assertNotEqual(deny_proc.returncode, 0)
        self.assertIn("E1015", deny_proc.stderr)
        deny_sarif = json.loads(deny_proc.stdout)
        _assert_valid_sarif_2_1_0(self, deny_sarif)


if __name__ == "__main__":
    unittest.main()
