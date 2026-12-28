"""Unit tests for scripts/verify-bootstrap.py seed-first CLI and binary size gate."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_bootstrap() -> ModuleType:
    script = ROOT / "scripts" / "verify-bootstrap.py"
    spec = importlib.util.spec_from_file_location("verify_bootstrap_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bootstrap = _load_verify_bootstrap()


class VerifyBootstrapTests(unittest.TestCase):
    def test_cli_flags_default_seed_first_and_optional_stage0(self) -> None:
        default_args = bootstrap.parse_args([])
        self.assertFalse(default_args.with_stage0)
        self.assertFalse(default_args.from_seed)

        compat_args = bootstrap.parse_args(["--from-seed", "--full"])
        self.assertTrue(compat_args.from_seed)
        self.assertTrue(compat_args.full)
        self.assertFalse(compat_args.with_stage0)

        stage0_args = bootstrap.parse_args(["--with-stage0"])
        self.assertTrue(stage0_args.with_stage0)

    def test_main_routes_default_and_from_seed_to_seed_bootstrap(self) -> None:
        with (
            mock.patch.object(bootstrap, "find_c_compiler", return_value="gcc"),
            mock.patch.object(bootstrap, "verify_from_seed", return_value=0) as seed_mock,
            mock.patch.object(bootstrap, "verify_with_stage0", return_value=0) as stage0_mock,
        ):
            self.assertEqual(bootstrap.main([]), 0)
            self.assertEqual(bootstrap.main(["--from-seed"]), 0)
            self.assertEqual(seed_mock.call_count, 2)
            stage0_mock.assert_not_called()

    def test_main_routes_with_stage0_to_legacy_stage0_bootstrap(self) -> None:
        with (
            mock.patch.object(bootstrap, "find_c_compiler", return_value="gcc"),
            mock.patch.object(bootstrap, "verify_from_seed", return_value=0) as seed_mock,
            mock.patch.object(bootstrap, "verify_with_stage0", return_value=0) as stage0_mock,
        ):
            self.assertEqual(bootstrap.main(["--with-stage0"]), 0)
            stage0_mock.assert_called_once()
            seed_mock.assert_not_called()

    def test_binary_size_limit_enforces_768_kib_budget(self) -> None:
        self.assertEqual(bootstrap.FERMIX1_SIZE_LIMIT_BYTES, 8 * 1024 * 1024)
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            ok_bin = work / "stage1_ok"
            ok_bin.write_bytes(b"\0" * 1024)
            big_bin = work / "stage1_big"
            big_bin.write_bytes(b"\0" * (bootstrap.FERMIX1_SIZE_LIMIT_BYTES + 1))

            with mock.patch.object(bootstrap.shutil, "which", return_value=None):
                self.assertEqual(bootstrap.check_binary_size(ok_bin, work), 0)
                self.assertEqual(bootstrap.check_binary_size(big_bin, work), 1)

    def test_stage1_build_flags_include_size_efficient_o2_flags(self) -> None:
        linux_flags = bootstrap.stage1_build_flags(platform="linux", os_name="posix")
        self.assertIn("-O2", linux_flags)
        self.assertNotIn("-Os", linux_flags)
        self.assertIn("-fno-asynchronous-unwind-tables", linux_flags)
        self.assertIn("-ffunction-sections", linux_flags)
        self.assertIn("-fdata-sections", linux_flags)
        self.assertIn("-Wl,--gc-sections", linux_flags)

        macos_flags = bootstrap.stage1_build_flags(platform="darwin", os_name="posix")
        self.assertIn("-fno-asynchronous-unwind-tables", macos_flags)
        self.assertIn("-Wl,-dead_strip", macos_flags)
        self.assertNotIn("-Wl,--gc-sections", macos_flags)

        win_flags = bootstrap.stage1_build_flags(platform="win32", os_name="nt")
        self.assertIn("-fno-asynchronous-unwind-tables", win_flags)
        self.assertIn("-ffunction-sections", win_flags)
        self.assertIn("-fdata-sections", win_flags)
        self.assertNotIn("-Wl,--gc-sections", win_flags)
        self.assertNotIn("-Wl,-dead_strip", win_flags)


    def test_decoupled_chain_short_circuits_when_stage2_already_fixed_point(self) -> None:
        compiled: list[str] = []

        def fake_compile(cc, c_src, std_c, std_inc, out_bin, root, **_kwargs):
            compiled.append(out_bin.name)
            out_bin.write_bytes(b"bin")

        def fake_run(cmd, cwd=None, check=False):
            Path(cmd[-1]).write_text("/* identical */\n", encoding="utf-8")
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            seed = work / "seed.c"
            seed.write_text("/* seed */\n", encoding="utf-8")
            src = work / "fermix1.fmx"
            src.write_text("fn main() -> i64 { 0 }\n", encoding="utf-8")
            with (
                mock.patch.object(bootstrap, "_compile_stage1_c", side_effect=fake_compile),
                mock.patch.object(bootstrap.subprocess, "run", side_effect=fake_run),
                mock.patch.object(bootstrap, "check_binary_size", return_value=0) as size_mock,
            ):
                res = bootstrap._run_decoupled_chain(work, src, seed, "gcc", "", work)
            self.assertIsNotNone(res)
            self.assertEqual(compiled, ["stage1_old", "stage2"])
            size_mock.assert_called_once()

    def test_decoupled_chain_runs_stage3_when_stage2_differs_from_stage3_c(self) -> None:
        compiled: list[str] = []
        outputs = ["/* stage2 */\n", "/* stage3 */\n", "/* stage3 */\n"]

        def fake_compile(cc, c_src, std_c, std_inc, out_bin, root, **_kwargs):
            compiled.append(out_bin.name)
            out_bin.write_bytes(b"bin")

        def fake_run(cmd, cwd=None, check=False):
            Path(cmd[-1]).write_text(outputs.pop(0), encoding="utf-8")
            return mock.Mock(returncode=0)

        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            seed = work / "seed.c"
            seed.write_text("/* seed */\n", encoding="utf-8")
            src = work / "fermix1.fmx"
            src.write_text("fn main() -> i64 { 0 }\n", encoding="utf-8")
            with (
                mock.patch.object(bootstrap, "_compile_stage1_c", side_effect=fake_compile),
                mock.patch.object(bootstrap.subprocess, "run", side_effect=fake_run),
                mock.patch.object(bootstrap, "check_binary_size", return_value=0) as size_mock,
            ):
                res = bootstrap._run_decoupled_chain(work, src, seed, "gcc", "", work)
            self.assertIsNotNone(res)
            self.assertEqual(compiled, ["stage1_old", "stage2", "stage3"])
            size_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
