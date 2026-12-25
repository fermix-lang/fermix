"""Contract tests ensuring abi_ir.fmx resolves module names hermetically from ctx."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ABI_IR_PATH = ROOT / "bootstrap" / "stage1" / "src" / "abi_ir.fmx"
DEFAULT_TEST_COMPILER = Path("/tmp/wt_p1_abi_hermetic/fermix_test")


def _find_compiler() -> Path | None:
    env_bin = os.environ.get("FERMIX_TEST_COMPILER") or os.environ.get("FERMIX_COMPILER")
    if env_bin:
        candidate = Path(env_bin)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    if DEFAULT_TEST_COMPILER.is_file() and os.access(DEFAULT_TEST_COMPILER, os.X_OK):
        return DEFAULT_TEST_COMPILER
    return None


class AbiModuleNameHermeticTests(unittest.TestCase):
    def test_abi_ir_has_no_disk_reread_or_relex(self) -> None:
        text = ABI_IR_PATH.read_text(encoding="utf-8")
        file_read_matches = re.findall(r"\bfmx_file_read\b", text)
        lex_source_matches = re.findall(r"\blex_source\b", text)
        self.assertEqual(
            file_read_matches,
            [],
            f"abi_ir.fmx must not call fmx_file_read (found {len(file_read_matches)})",
        )
        self.assertEqual(
            lex_source_matches,
            [],
            f"abi_ir.fmx must not call lex_source (found {len(lex_source_matches)})",
        )

    def test_export_module_multi_file_vwt_prefix_export_h_and_lib(self) -> None:
        compiler = _find_compiler()
        if compiler is None:
            self.skipTest("No compiled Stage-1 test compiler found (set FERMIX_TEST_COMPILER)")

        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "helper.fmx").write_text(
                "module helper;\npub fn helper_add(x: i64) -> i64 { return x + 1; }\n",
                encoding="utf-8",
            )
            entry = work / "entry_mod.fmx"
            entry.write_text(
                "export module Acme.Widget;\n"
                "import helper;\n"
                "\n"
                "resilient struct Account {\n"
                "    pub balance: i64,\n"
                "    internal_flags: u32,\n"
                "}\n"
                "\n"
                'export "C" fn widget_calc(x: i64) -> i64 {\n'
                "    return helper_add(x);\n"
                "}\n",
                encoding="utf-8",
            )
            header_out = work / "entry_mod.h"
            res_h = subprocess.run(
                [str(compiler), "export-h", "--profile=library", str(entry), "-o", str(header_out)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_h.returncode, 0, res_h.stdout + res_h.stderr)
            header_text = header_out.read_text(encoding="utf-8")
            self.assertIn("FMX_EXPORT extern const fermix_vwt_t fmx_vwt_Acme_Widget_Account;", header_text)
            self.assertIn("FMX_EXPORT const fermix_vwt_t *fmx_get_vwt_Acme_Widget_Account(void);", header_text)
            self.assertNotIn("fmx_vwt_entry_mod_Account", header_text)

            lib_c_out = work / "entry_mod_lib.c"
            res_lib = subprocess.run(
                [str(compiler), "emit", "--profile=library", str(entry), str(lib_c_out)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_lib.returncode, 0, res_lib.stdout + res_lib.stderr)
            lib_c_text = lib_c_out.read_text(encoding="utf-8")
            self.assertIn("fmx_vwt_Acme_Widget_Account", lib_c_text)
            self.assertIn("fmx_get_vwt_Acme_Widget_Account", lib_c_text)
            self.assertNotIn("fmx_vwt_entry_mod_Account", lib_c_text)

    def test_missing_module_declaration_falls_back_to_basename(self) -> None:
        compiler = _find_compiler()
        if compiler is None:
            self.skipTest("No compiled Stage-1 test compiler found (set FERMIX_TEST_COMPILER)")

        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            entry = work / "fallback_name.fmx"
            entry.write_text(
                "resilient struct Widget {\n"
                "    pub value: i64,\n"
                "    secret: u32,\n"
                "}\n"
                "\n"
                'export "C" fn widget_get(w: Widget) -> i64 {\n'
                "    return w.value;\n"
                "}\n",
                encoding="utf-8",
            )
            header_out = work / "fallback_name.h"
            res = subprocess.run(
                [str(compiler), "export-h", "--profile=library", str(entry), "-o", str(header_out)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            header_text = header_out.read_text(encoding="utf-8")
            self.assertIn("FMX_EXPORT extern const fermix_vwt_t fmx_vwt_fallback_name_Widget;", header_text)
            self.assertIn("FMX_EXPORT const fermix_vwt_t *fmx_get_vwt_fallback_name_Widget(void);", header_text)


if __name__ == "__main__":
    unittest.main()
