"""Unit tests for #559 C toolchain onboarding friction fixes.

Covers:
1. Automatic `-std=c23` -> `-std=c2x` fallback detection in:
   - `scripts/verify-bootstrap.py` (`detect_c23_std_flag` / `stage1_build_flags`)
   - `scripts/verify_examples.py` (`detect_c23_std_flag` / `_stage1_build_flags`)
   - `bootstrap/stage1/src/cli.fmx` (`resolve_c23_std_flag`)
2. GCC 14+/15+ and Clang 18+ selecting `-std=c23`, and GCC 13 (or pre-C23
   system `/usr/bin/gcc`) falling back to `-std=c2x`.
3. `scripts/verify-abi-v1-rc.py` C89 `-pedantic` probe handling system
   `stdint.h` `-Wlong-long` diagnostics cleanly without weakening checks
   for non-`stdint.h` errors.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
CLI_FMX = ROOT / "bootstrap" / "stage1" / "src" / "cli.fmx"
VERIFY_ABI_SCRIPT = ROOT / "scripts" / "verify-abi-v1-rc.py"


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify_bootstrap = _load_module("verify_bootstrap_c_fallback", ROOT / "scripts" / "verify-bootstrap.py")
verify_examples = _load_module("verify_examples_c_fallback", ROOT / "scripts" / "verify_examples.py")


class TestCToolchainFallback(unittest.TestCase):
    def test_gcc14_plus_and_clang18_plus_select_c23(self) -> None:
        for mod in (verify_bootstrap, verify_examples):
            with self.subTest(module=mod.__name__):
                with mock.patch.object(
                    mod.subprocess,
                    "run",
                    return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
                ) as run_mock:
                    self.assertEqual(mod.detect_c23_std_flag("gcc-15"), "-std=c23")
                    self.assertEqual(mod.detect_c23_std_flag("clang-18"), "-std=c23")
                    self.assertEqual(run_mock.call_count, 2)
                    self.assertIn("-std=c23", run_mock.call_args_list[0].args[0])
                    self.assertIn("-std=c23", run_mock.call_args_list[1].args[0])

    def test_gcc13_falls_back_to_c2x(self) -> None:
        def fake_gcc13(argv: list[str], **_kwargs: object) -> SimpleNamespace:
            if "-std=c23" in argv:
                return SimpleNamespace(
                    returncode=1,
                    stdout="",
                    stderr="gcc: error: unrecognized command-line option '-std=c23'; did you mean '-std=c2x'?",
                )
            if "-std=c2x" in argv:
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr="unexpected")

        for mod in (verify_bootstrap, verify_examples):
            with self.subTest(module=mod.__name__):
                with mock.patch.object(mod.subprocess, "run", side_effect=fake_gcc13):
                    self.assertEqual(mod.detect_c23_std_flag("gcc-13"), "-std=c2x")

        with mock.patch.object(verify_bootstrap.subprocess, "run", side_effect=fake_gcc13):
            flags = verify_bootstrap.stage1_build_flags(cc="gcc-13")
            self.assertIn("-std=c2x", flags)
            self.assertNotIn("-std=c23", flags)

    def test_neither_c23_nor_c2x_raises_clear_error(self) -> None:
        for mod in (verify_bootstrap, verify_examples):
            with self.subTest(module=mod.__name__):
                with mock.patch.object(
                    mod.subprocess,
                    "run",
                    return_value=SimpleNamespace(returncode=1, stdout="", stderr="error"),
                ):
                    with self.assertRaises(RuntimeError):
                        mod.detect_c23_std_flag("old-cc")

    def test_live_system_gcc_and_clang_detection(self) -> None:
        sys_gcc = shutil.which("gcc")
        if sys_gcc:
            flag = verify_bootstrap.detect_c23_std_flag(sys_gcc)
            self.assertIn(flag, ("-std=c23", "-std=c2x"))
            probe = subprocess.run(
                [sys_gcc, flag, "-x", "c", "-fsyntax-only", "-"],
                input="int main(void) { return 0; }\n",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(probe.returncode, 0, msg=probe.stderr)

        sys_clang = shutil.which("clang")
        if sys_clang:
            cflag = verify_bootstrap.detect_c23_std_flag(sys_clang)
            self.assertIn(cflag, ("-std=c23", "-std=c2x"))
            c89_probe = subprocess.run(
                [
                    sys_clang,
                    "-std=c89",
                    "-pedantic",
                    "-ffreestanding",
                    "-fno-builtin",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-x",
                    "c",
                    "-fsyntax-only",
                    "-",
                ],
                input="#include <stdint.h>\nint f(uint32_t x) { return (int)x; }\n",
                capture_output=True,
                text=True,
                check=False,
            )
            if c89_probe.returncode != 0 and "stdint.h" in c89_probe.stderr and "-Wlong-long" in c89_probe.stderr:
                retry = subprocess.run(
                    [
                        sys_clang,
                        "-std=c89",
                        "-pedantic",
                        "-ffreestanding",
                        "-fno-builtin",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        "-Wno-long-long",
                        "-x",
                        "c",
                        "-fsyntax-only",
                        "-",
                    ],
                    input="#include <stdint.h>\nint f(uint32_t x) { return (int)x; }\n",
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(retry.returncode, 0, msg=retry.stderr)
            else:
                self.assertEqual(c89_probe.returncode, 0, msg=c89_probe.stderr)

    def test_cli_fmx_uses_resolve_c23_std_flag(self) -> None:
        cli_src = CLI_FMX.read_text(encoding="utf-8")
        self.assertIn("fn resolve_c23_std_flag(cc: str) -> str using (FFI)", cli_src)
        self.assertIn('return "-std=c23";', cli_src)
        self.assertIn('return "-std=c2x";', cli_src)
        self.assertIn("fn resolve_c_std_compiler_flag(cc: str, c_std: i64) -> str using (FFI)", cli_src)
        self.assertIn('return "-std=c11";', cli_src)
        self.assertIn("let c_std_flag: str = resolve_c_std_compiler_flag(cc, c_std);", cli_src)
        self.assertIn("let c_std_flag: str = resolve_c23_std_flag(cc);", cli_src)
        self.assertNotIn('"-std=c23 -O2 -fwrapv -Wall -Wextra -Werror"', cli_src)

    def test_verify_abi_v1_rc_narrow_stdint_long_long_retry(self) -> None:
        src = VERIFY_ABI_SCRIPT.read_text(encoding="utf-8")
        self.assertIn('"stdint.h" in c89_proc.stderr', src)
        self.assertIn('"-Wlong-long" in c89_proc.stderr', src)
        self.assertIn('"-Wno-long-long"', src)


if __name__ == "__main__":
    unittest.main()
