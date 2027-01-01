"""Unit tests for Stage-1 shell execution hygiene and README size budget governance gates."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_governance() -> ModuleType:
    script = ROOT / "scripts" / "verify-governance.py"
    spec = importlib.util.spec_from_file_location("verify_governance_shell_exec", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gov = _load_verify_governance()


class Stage1ShellExecHygieneTests(unittest.TestCase):
    def test_repo_passes_shell_exec_hygiene_ratchet(self) -> None:
        self.assertEqual(gov.check_stage1_shell_exec_hygiene(ROOT), [])

    def test_rejects_new_unquoted_shell_interpolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "tool.fmx").write_text(
                "fn run_tool(p: i64) -> i32 {\n"
                "    let cmd: i64 = fmx_str_new();\n"
                '    fmx_str_push_cstr(cmd, "rm -f \'");\n'
                "    fmx_str_push_handle(cmd, p);\n"
                '    fmx_str_push_cstr(cmd, "\'");\n'
                "    return fermix_os_exec(fmx_str_as_cstr(cmd));\n"
                "}\n",
                encoding="utf-8",
            )
            errors = gov.check_stage1_shell_exec_hygiene(root)
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("tool.fmx:3", errors[0])
            self.assertIn("shell_push_quoted_handle", errors[0])

    def test_rejects_shell_interpolation_via_from_cstr_and_var_assign(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "helper.fmx").write_text(
                "fn run_helper() -> i32 {\n"
                '    let a: i64 = fmx_str_from_cstr("d=\'");\n'
                '    fmx_str_push_cstr(a, "cp \'");\n'
                '    // fmx_str_push_cstr(a, "rm -f \'");\n'
                "    return fermix_os_exec(fmx_str_as_cstr(a));\n"
                "}\n",
                encoding="utf-8",
            )
            errors = gov.check_stage1_shell_exec_hygiene(root)
            self.assertEqual(len(errors), 2, errors)
            self.assertIn("helper.fmx:2", errors[0])
            self.assertIn("helper.fmx:3", errors[1])

    def test_allowlist_is_empty_and_rejects_formerly_allowlisted_lines(self) -> None:
        self.assertEqual(gov.LEGACY_SHELL_EXEC_ALLOWLIST, {})
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "cache.fmx").write_text(
                'fmx_str_push_cstr(cmd, "d=\'");\nfermix_os_exec(cmd);\n',
                encoding="utf-8",
            )
            (src_dir / "cli.fmx").write_text(
                'fmx_str_push_cstr(rm_cmd, "rm -f \'");\nfermix_os_exec(rm_cmd);\n',
                encoding="utf-8",
            )
            errors = gov.check_stage1_shell_exec_hygiene(root)
            self.assertEqual(len(errors), 2, errors)
            self.assertIn("cache.fmx:1", errors[0])
            self.assertIn("cli.fmx:1", errors[1])

    def test_accepts_quoted_helper_calls(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "bootstrap" / "stage1" / "src"
            src_dir.mkdir(parents=True)
            (src_dir / "safe.fmx").write_text(
                "fn clean(p: i64) -> i32 {\n"
                '    let cmd: i64 = fmx_str_from_cstr("rm -f ");\n'
                "    shell_push_quoted_handle(cmd, p);\n"
                "    return fermix_os_exec(fmx_str_as_cstr(cmd));\n"
                "}\n",
                encoding="utf-8",
            )
            self.assertEqual(gov.check_stage1_shell_exec_hygiene(root), [])


class ReadmeBinarySizeBudgetSyncTests(unittest.TestCase):
    def test_repo_readmes_and_budget_doc_pass(self) -> None:
        self.assertEqual(gov.check_binary_size_budget_doc(ROOT), [])

    def test_rejects_stale_size_claims_in_both_readmes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "docs" / "BINARY_SIZE_BUDGET.md").write_text(
                "FERMIX1_SIZE_LIMIT_BYTES\n",
                encoding="utf-8",
            )
            (root / "README.md").write_text(
                "- **Under 1 MB self-hosted compiler**: compact.\n",
                encoding="utf-8",
            )
            (root / "README.zh-CN.md").write_text(
                "- **不到 1 MB 的编译器** (`<= 1 MiB`, `<= 2 MiB`).\n",
                encoding="utf-8",
            )
            errors = gov.check_binary_size_budget_doc(root)
            self.assertTrue(any("README.md:1" in e for e in errors), errors)
            self.assertTrue(any("README.zh-CN.md:1" in e and "不到 1 MB" in e for e in errors))
            self.assertTrue(any("README.zh-CN.md:1" in e and "<= 1 MiB" in e for e in errors))
            self.assertTrue(any("README.zh-CN.md:1" in e and "<= 2 MiB" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
