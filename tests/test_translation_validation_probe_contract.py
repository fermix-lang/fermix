"""Contract tests for the fmx-tv --source capability probe in scripts/verify-translation-validation.py."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "verify-translation-validation.py"


def _load_tv_module() -> Any:
    spec = importlib.util.spec_from_file_location("verify_translation_validation_probe", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestSourceCrosscheckProbeContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_tv_module()

    def test_help_success_with_source_flag_returns_true(self) -> None:
        proc = subprocess.CompletedProcess(
            args=["lake", "exe", "fmx-tv", "--help"],
            returncode=0,
            stdout="Usage: fmx-tv --check <witness> [--source <file>] [--c-out <file>]\n",
            stderr="",
        )
        with mock.patch.object(self.mod.subprocess, "run", return_value=proc):
            self.assertTrue(
                self.mod.fmx_tv_supports_source_crosscheck(Path("lake"), Path("/tmp/formal"))
            )

    def test_help_success_without_source_flag_returns_false(self) -> None:
        proc = subprocess.CompletedProcess(
            args=["lake", "exe", "fmx-tv", "--help"],
            returncode=0,
            stdout="Usage: fmx-tv --check <witness>\n",
            stderr="",
        )
        with mock.patch.object(self.mod.subprocess, "run", return_value=proc):
            self.assertFalse(
                self.mod.fmx_tv_supports_source_crosscheck(Path("lake"), Path("/tmp/formal"))
            )

    def test_help_success_with_source_flag_on_stderr_returns_true(self) -> None:
        proc = subprocess.CompletedProcess(
            args=["lake", "exe", "fmx-tv", "--help"],
            returncode=0,
            stdout="",
            stderr="Options:\n  --source <path>  Source file for cross-check\n",
        )
        with mock.patch.object(self.mod.subprocess, "run", return_value=proc):
            self.assertTrue(
                self.mod.fmx_tv_supports_source_crosscheck(Path("lake"), Path("/tmp/formal"))
            )

    def test_help_missing_library_exit_raises_runtime_error(self) -> None:
        proc = subprocess.CompletedProcess(
            args=["lake", "exe", "fmx-tv", "--help"],
            returncode=127,
            stdout="",
            stderr="error while loading shared libraries: libmissing.so: cannot open shared object file",
        )
        with (
            mock.patch.object(self.mod.subprocess, "run", return_value=proc),
            self.assertRaises(RuntimeError) as ctx,
        ):
            self.mod.fmx_tv_supports_source_crosscheck(Path("lake"), Path("/tmp/formal"))
        msg = str(ctx.exception)
        self.assertIn("127", msg)
        self.assertIn("libmissing.so", msg)

    def test_help_nonzero_exit_with_empty_output_raises_runtime_error(self) -> None:
        proc = subprocess.CompletedProcess(
            args=["lake", "exe", "fmx-tv", "--help"],
            returncode=1,
            stdout="",
            stderr="",
        )
        with (
            mock.patch.object(self.mod.subprocess, "run", return_value=proc),
            self.assertRaises(RuntimeError) as ctx,
        ):
            self.mod.fmx_tv_supports_source_crosscheck(Path("lake"), Path("/tmp/formal"))
        self.assertIn("rc=1", str(ctx.exception))

    def test_help_nonzero_exit_even_when_source_mentioned_raises_runtime_error(self) -> None:
        proc = subprocess.CompletedProcess(
            args=["lake", "exe", "fmx-tv", "--help"],
            returncode=2,
            stdout="build failed near --source option",
            stderr="fatal: lake build error",
        )
        with (
            mock.patch.object(self.mod.subprocess, "run", return_value=proc),
            self.assertRaises(RuntimeError) as ctx,
        ):
            self.mod.fmx_tv_supports_source_crosscheck(Path("lake"), Path("/tmp/formal"))
        msg = str(ctx.exception)
        self.assertIn("rc=2", msg)
        self.assertIn("lake build error", msg)

    def test_help_nonzero_exit_truncates_long_diagnostics(self) -> None:
        long_out = "O" * 1000
        long_err = "E" * 1000
        proc = subprocess.CompletedProcess(
            args=["lake", "exe", "fmx-tv", "--help"],
            returncode=1,
            stdout=long_out,
            stderr=long_err,
        )
        with (
            mock.patch.object(self.mod.subprocess, "run", return_value=proc),
            self.assertRaises(RuntimeError) as ctx,
        ):
            self.mod.fmx_tv_supports_source_crosscheck(Path("lake"), Path("/tmp/formal"))
        msg = str(ctx.exception)
        self.assertLess(len(msg), 1000)


if __name__ == "__main__":
    unittest.main()
