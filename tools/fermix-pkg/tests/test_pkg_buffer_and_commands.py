"""Contract tests for fermix-pkg lifted buffer cap (>256 KiB) and build/test subcommands."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = TOOL_DIR.parent.parent
CLI_PY = TOOL_DIR / "fermix_pkg.py"

_build_spec = importlib.util.spec_from_file_location("fermix_pkg_build_cap", TOOL_DIR / "build.py")
assert _build_spec and _build_spec.loader
_build_mod = importlib.util.module_from_spec(_build_spec)
_build_spec.loader.exec_module(_build_mod)

RFC8032_VEC1_SEED = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
RFC8032_VEC1_PUB = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"


class TestPkgBufferCapAndCommands(unittest.TestCase):
    """Verify >256 KiB archive handling and build/test CLI subcommands."""

    _tmp_dir: tempfile.TemporaryDirectory[str]
    _bin_path: Path
    _fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_dir = tempfile.TemporaryDirectory(prefix="test_pkg_buf_cmd_")
        cls._fermix1 = _build_mod.find_fermix1(None, seed_dir=Path(cls._tmp_dir.name))
        cc = _build_mod.find_cc(None)
        cls._bin_path = Path(cls._tmp_dir.name) / "fermix-pkg-asan"
        _build_mod.build_fermix_pkg(
            output=cls._bin_path,
            fermix1=cls._fermix1,
            cc=cc,
            sanitize=True,
            check_freestanding=False,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_dir.cleanup()

    def _run_bin(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self._bin_path), *args],
            text=True,
            errors="replace",
            capture_output=True,
            timeout=60,
            check=False,
        )

    def _run_py(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI_PY), *args],
            text=True,
            errors="replace",
            capture_output=True,
            timeout=60,
            check=False,
        )

    def test_pure_fermix_pkg_handles_payload_above_256kib(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_large_payload_") as td:
            wd = Path(td)
            hdr = wd / "public.h"
            obj = wd / "large_x86.o"
            pkg = wd / "large.fmxlib"
            sig_pkg = wd / "large.signed.fmxlib"
            extracted = wd / "extracted.o"

            hdr.write_text("/* large archive header */\nint large_add(int a, int b);\n", encoding="utf-8")
            # 320 KiB + 8 bytes: strictly larger than the former 262144-byte cap.
            payload = b"\x7fELF\x02\x01\x01\x00" + (b"FERMIX-LARGE-OBJ" * 20480)
            self.assertGreater(len(payload), 262144)
            obj.write_bytes(payload)

            r_pack = self._run_bin(
                "pack",
                "--name", "large-pkg",
                "--version", "0.2.0",
                "--abi-version", "FMX1",
                "--header", str(hdr),
                "--obj", f"x86_64-linux-gnu={obj}",
                "-o", str(pkg),
            )
            self.assertEqual(r_pack.returncode, 0, msg=r_pack.stderr)

            r_inspect = self._run_bin("inspect", str(pkg))
            self.assertEqual(r_inspect.returncode, 0, msg=r_inspect.stderr)
            self.assertIn("entries=3", r_inspect.stdout)

            r_verify = self._run_bin(
                "verify", str(pkg), "--target", "x86_64-linux-gnu", "--abi-version", "FMX1"
            )
            self.assertEqual(r_verify.returncode, 0, msg=r_verify.stderr)

            r_extract = self._run_bin(
                "extract-obj", str(pkg), "--target", "x86_64-linux-gnu", "-o", str(extracted)
            )
            self.assertEqual(r_extract.returncode, 0, msg=r_extract.stderr)
            self.assertEqual(extracted.read_bytes(), payload)

            r_sign = self._run_bin(
                "sign", str(pkg), "--seed-hex", RFC8032_VEC1_SEED, "-o", str(sig_pkg)
            )
            self.assertEqual(r_sign.returncode, 0, msg=r_sign.stderr)

            r_vsig = self._run_bin(
                "verify-sig",
                str(sig_pkg),
                "--pubkey-hex", RFC8032_VEC1_PUB,
                "--target", "x86_64-linux-gnu",
                "--abi-version", "FMX1",
            )
            self.assertEqual(r_vsig.returncode, 0, msg=r_vsig.stderr)
            self.assertIn("verified OK", r_vsig.stdout)

    def test_cli_build_and_test_subcommands(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_pkg_cmd_") as td:
            pkg_dir = Path(td)
            (pkg_dir / "src").mkdir()
            (pkg_dir / "tests").mkdir()
            (pkg_dir / "fermix.toml").write_text(
                '[package]\nname = "hello_pkg"\nversion = "0.1.0"\nabi_version = "1.0"\n',
                encoding="utf-8",
            )
            (pkg_dir / "src" / "main.fmx").write_text(
                "fn add(a: i64, b: i64) -> i64 => a + b;\n"
                "fn main() -> i32 {\n"
                "    if add(2, 3) == 5 { return 0; }\n"
                "    return 1;\n"
                "}\n",
                encoding="utf-8",
            )
            (pkg_dir / "tests" / "test_math.fmx").write_text(
                "fn mul(a: i64, b: i64) -> i64 => a * b;\n"
                "fn main() -> i32 {\n"
                "    if mul(3, 4) == 12 { return 0; }\n"
                "    return 1;\n"
                "}\n",
                encoding="utf-8",
            )

            out_bin = pkg_dir / "build" / "hello_pkg"
            r_build = self._run_py(
                "build", str(pkg_dir), "--fermix", str(self._fermix1), "-o", str(out_bin)
            )
            self.assertEqual(r_build.returncode, 0, msg=r_build.stdout + r_build.stderr)
            self.assertTrue(out_bin.is_file())

            r_exec = subprocess.run([str(out_bin)], check=False, timeout=15)
            self.assertEqual(r_exec.returncode, 0)

            r_test = self._run_py("test", str(pkg_dir), "--fermix", str(self._fermix1))
            self.assertEqual(r_test.returncode, 0, msg=r_test.stdout + r_test.stderr)
            self.assertIn("1/1 passed", r_test.stdout)

            # Explicit missing entry must fail closed.
            r_bad = self._run_py(
                "build", str(pkg_dir), "--entry", "missing.fmx", "--fermix", str(self._fermix1)
            )
            self.assertNotEqual(r_bad.returncode, 0)
            self.assertIn("entry file not found", r_bad.stderr)


if __name__ == "__main__":
    unittest.main()
