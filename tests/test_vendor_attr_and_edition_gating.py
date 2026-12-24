"""Contract tests for @<vendor>.<attr>(...) namespaced attributes and edition gating SSOT."""

from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from tests._stage1_harness import MANIFEST_PATH, REPO_ROOT, Stage1TestCase, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import MANIFEST_PATH, REPO_ROOT, Stage1TestCase, run_cmd


def _run(stage1: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return run_cmd([str(stage1), *args])


def _load_manifest_module() -> Any:
    pkg_dir = REPO_ROOT / "tools" / "fermix-pkg"
    pkg_name = "_fermix_pkg_edition_ssot_test"
    if pkg_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            pkg_name,
            pkg_dir / "__init__.py",
            submodule_search_locations=[str(pkg_dir)],
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[pkg_name] = mod
        spec.loader.exec_module(mod)
    return importlib.import_module(f"{pkg_name}.manifest")


class VendorAttrAndEditionGatingTests(Stage1TestCase):
    work_prefix = "fermix_vendor_edition_"

    def test_capabilities_and_manifest_edition_ssot_parity(self) -> None:
        ssot = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        manifest_mod = _load_manifest_module()

        self.assertEqual(ssot["default_edition"], "2026")
        self.assertEqual(ssot["supported_editions"], ["2026"])
        self.assertEqual(manifest_mod.DEFAULT_EDITION, ssot["default_edition"])
        self.assertEqual(sorted(manifest_mod.SUPPORTED_EDITIONS), sorted(ssot["supported_editions"]))

        proc = _run(self.stage1, ["capabilities"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        caps = json.loads(proc.stdout)
        self.assertEqual(caps.get("editions"), ssot["supported_editions"])
        self.assertEqual(caps.get("default_edition"), ssot["default_edition"])
        self.assertIn("vendor_attr_ext", caps.get("features", []))
        self.assertIn("edition_gating", caps.get("features", []))

    def test_vendor_attr_allowed_by_default_and_stripped_across_c23_and_lean(self) -> None:
        src = (
            "module vendor_ok;\n"
            "\n"
            "@packed\n"
            "@acme.note(\"layout-meta\")\n"
            "pub struct Pair {\n"
            "    pub a: i32,\n"
            "    pub b: i32,\n"
            "}\n"
            "\n"
            "@packed.ignored\n"
            "pub struct NotPacked {\n"
            "    pub x: u8,\n"
            "    pub y: i32,\n"
            "}\n"
            "\n"
            "@acme.tag(\"demo\", 1)\n"
            "@no_recursion\n"
            "pub fn add_pair(p: Pair) -> i32 {\n"
            "    return p.a + p.b;\n"
            "}\n"
            "\n"
            "@acme.flag\n"
            "fn main() -> i32 {\n"
            "    let p: Pair = Pair.{ a: 2, b: 3 };\n"
            "    return add_pair(p) - 5;\n"
            "}\n"
        )
        src_path = self.write_file("vendor_ok.fmx", src)
        out_c = self.work / "vendor_ok.c"
        out_lean = self.work / "vendor_ok.lean"

        chk = _run(self.stage1, ["check", str(src_path)])
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        emit_c = _run(self.stage1, ["emit", str(src_path), str(out_c)])
        self.assertEqual(emit_c.returncode, 0, emit_c.stdout + emit_c.stderr)
        c_text = out_c.read_text(encoding="utf-8")
        self.assertNotIn("acme", c_text)
        self.assertNotIn("@packed.ignored", c_text)
        self.assertIn("typedef struct FMX_PACKED Pair", c_text)
        self.assertIn("typedef struct NotPacked", c_text)
        self.assertNotIn("FMX_PACKED NotPacked", c_text)

        emit_lean = _run(self.stage1, ["emit-lean", str(src_path), str(out_lean)])
        self.assertEqual(emit_lean.returncode, 0, emit_lean.stdout + emit_lean.stderr)
        lean_text = out_lean.read_text(encoding="utf-8")
        self.assertNotIn("acme", lean_text)

    def test_unknown_vendor_attr_rejected_under_deny_unknown_attr(self) -> None:
        src = (
            "module vendor_deny;\n"
            "@acme.note(\"strict\")\n"
            "fn main() -> i32 { return 0; }\n"
        )
        src_path = self.write_file("vendor_deny.fmx", src)

        chk_text = _run(self.stage1, ["check", "--deny-unknown-attr", str(src_path)])
        self.assertNotEqual(chk_text.returncode, 0)
        self.assertIn("E1015", chk_text.stdout + chk_text.stderr)

        chk_json = _run(self.stage1, ["check", "--format=json", "--deny-unknown-attr", str(src_path)])
        self.assertNotEqual(chk_json.returncode, 0)
        self.assertIn("E1015", chk_json.stderr)
        # stdout remains valid JSON
        json.loads(chk_json.stdout)

        emit_c = _run(
            self.stage1,
            ["emit", "--deny-unknown-attr", str(src_path), str(self.work / "deny.c")],
        )
        self.assertNotEqual(emit_c.returncode, 0)
        self.assertIn("E1015", emit_c.stderr)

        build_c = _run(
            self.stage1,
            ["build", "--emit-c", "--deny-unknown-attr", str(src_path), "-o", str(self.work / "deny_b.c")],
        )
        self.assertNotEqual(build_c.returncode, 0)
        self.assertIn("E1015", build_c.stderr)

    def test_security_sensitive_vendor_prefixes_always_fail_closed(self) -> None:
        for prefix in ("security", "unsafe", "raw", "abi", "core", "fermix", "crypto", "cap", "tcb", "kernel"):
            src = f"module sec_{prefix};\n@{prefix}.bypass\nfn main() -> i32 {{ return 0; }}\n"
            src_path = self.write_file(f"sec_{prefix}.fmx", src)
            chk = _run(self.stage1, ["check", str(src_path)])
            self.assertNotEqual(chk.returncode, 0, f"expected fail-closed for @{prefix}.bypass")
            self.assertIn("E1015", chk.stdout + chk.stderr)

    def test_double_colon_and_malformed_vendor_attr_fail_with_e1005(self) -> None:
        colon_src = self.write_file(
            "vendor_colon.fmx",
            "module vendor_colon;\n@acme::note\nfn main() -> i32 { return 0; }\n",
        )
        chk_colon = _run(self.stage1, ["check", str(colon_src)])
        self.assertNotEqual(chk_colon.returncode, 0)
        self.assertIn("E1005", chk_colon.stdout + chk_colon.stderr)

        dot_src = self.write_file(
            "vendor_dot_eof.fmx",
            "module vendor_dot_eof;\n@acme.\nfn main() -> i32 { return 0; }\n",
        )
        chk_dot = _run(self.stage1, ["check", str(dot_src)])
        self.assertNotEqual(chk_dot.returncode, 0)
        self.assertIn("E1005", chk_dot.stdout + chk_dot.stderr)

    def test_edition_cli_flag_accepts_2026_and_rejects_unknown(self) -> None:
        src_path = self.write_file("edition_ok.fmx", "module edition_ok;\nfn main() -> i32 { return 0; }\n")

        for sub_args in (
            ["check", "--edition=2026", str(src_path)],
            ["check", "--edition", "2026", str(src_path)],
            ["emit", "--edition=2026", str(src_path), str(self.work / "ed_ok.c")],
            ["build", "--emit-c", "--edition=2026", str(src_path), "-o", str(self.work / "ed_ok_b.c")],
        ):
            proc = _run(self.stage1, sub_args)
            self.assertEqual(proc.returncode, 0, f"{sub_args}: {proc.stdout}{proc.stderr}")

        for bad_args in (
            ["check", "--edition=2025", str(src_path)],
            ["check", "--edition", "2099", str(src_path)],
            ["emit", "--edition=legacy", str(src_path), str(self.work / "ed_bad.c")],
            ["build", "--emit-c", "--edition=2025", str(src_path), "-o", str(self.work / "ed_bad_b.c")],
        ):
            proc = _run(self.stage1, bad_args)
            self.assertEqual(proc.returncode, 2, f"{bad_args}: {proc.stdout}{proc.stderr}")
            self.assertIn("E1016", proc.stderr)
