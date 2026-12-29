"""Contract tests for split Fermix tools and the fermix-full bundle."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

TOOL_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = TOOL_DIR.parent.parent


def _load_build_module():
    spec = importlib.util.spec_from_file_location("fermix_full_build", TOOL_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = _load_build_module()


def frame(message: dict[str, Any]) -> bytes:
    body = json.dumps(message).encode("utf-8")
    return b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body


def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
        **kwargs,
    )


class FermixFullPackagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_full_test_")
        cls.work = Path(cls._tmp.name)
        cls.build_dir = cls.work / "bin"
        cls.artifacts = build.build_all(cls.build_dir)
        cls.isolated_dir = cls.work / "isolated"
        cls.isolated_dir.mkdir()
        suffix = build._exe_suffix()
        cls.full_bin = cls.isolated_dir / f"fermix-full{suffix}"
        shutil.copy2(cls.artifacts["fermix-full"], cls.full_bin)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_dual_track_artifacts_and_size_budgets(self) -> None:
        expected = {"fermix", "fermix-fmt", "fermix-lsp", "fermix-native", "fermix-full"}
        self.assertEqual(set(self.artifacts), expected)
        for name, path in self.artifacts.items():
            self.assertTrue(path.is_file(), f"missing artifact {name}")
            self.assertGreater(path.stat().st_size, 0)

        sizes = build.verify_size_budgets(self.artifacts)
        self.assertLessEqual(sizes["fermix"], build.CORE_SIZE_LIMIT_BYTES)
        self.assertLessEqual(sizes["fermix-full"], build.FULL_SIZE_LIMIT_BYTES)

        core_ver = run([str(self.artifacts["fermix"]), "version"])
        self.assertEqual(core_ver.returncode, 0, core_ver.stderr)
        self.assertRegex(core_ver.stdout, r"fermix \d{4}\.\d{2}\.\d{2}-abi\d+")

    def test_standalone_siblings_run_independently(self) -> None:
        fmt_ver = run([str(self.artifacts["fermix-fmt"]), "--version"])
        self.assertEqual(fmt_ver.returncode, 0, fmt_ver.stderr)
        self.assertIn("fermix-fmt", fmt_ver.stdout)

        lsp_ver = run([str(self.artifacts["fermix-lsp"]), "--version"])
        self.assertEqual(lsp_ver.returncode, 0, lsp_ver.stderr)
        self.assertIn("fermix-lsp", lsp_ver.stdout)

        native_help = run([str(self.artifacts["fermix-native"]), "--help"])
        self.assertEqual(native_help.returncode, 0, native_help.stderr)
        self.assertIn("fermix-native", native_help.stdout)

    def test_full_bundle_help_lists_unified_dispatchers(self) -> None:
        help_proc = run([str(self.full_bin), "--help"])
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        for token in ("check", "emit", "fmt", "lsp", "native"):
            self.assertIn(token, help_proc.stdout)
        self.assertIn("fermix-full", help_proc.stdout)

        missing = run([str(self.full_bin)])
        self.assertEqual(missing.returncode, 2)

    def test_full_bundle_dispatches_check_and_emit(self) -> None:
        check = run([str(self.full_bin), "check", "examples/hello.fmx"])
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

        with tempfile.TemporaryDirectory(prefix="fermix_full_emit_") as tmp:
            work = Path(tmp)
            source = work / "sample.fmx"
            source.write_text(
                'module sample;\n'
                'fn main() -> i32 using (IO) {\n'
                '    @print_kv("ok", 7);\n'
                '    return 0;\n'
                '}\n',
                encoding="utf-8",
            )
            out_c = work / "sample.c"
            emit = run([str(self.full_bin), "emit", str(source), str(out_c)])
            self.assertEqual(emit.returncode, 0, emit.stdout + emit.stderr)
            c_source = out_c.read_text(encoding="utf-8")
            self.assertIn("int main(", c_source)
            self.assertIn("#include", c_source)

    def test_full_bundle_dispatches_fmt(self) -> None:
        source = "module demo;\nfn main()->i32{let x:i64=1;return x;}\n"
        fmt = run([str(self.full_bin), "fmt"], input=source)
        self.assertEqual(fmt.returncode, 0, fmt.stderr)
        self.assertIn("fn main() -> i32 {\n", fmt.stdout)
        self.assertIn("    let x: i64 = 1;\n", fmt.stdout)

        check = run([str(self.full_bin), "fmt", "--check"], input=fmt.stdout)
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_full_bundle_dispatches_lsp(self) -> None:
        ver = run([str(self.full_bin), "lsp", "--version"])
        self.assertEqual(ver.returncode, 0, ver.stderr)
        self.assertIn("fermix-lsp", ver.stdout)

        stream = (
            frame(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"processId": None, "capabilities": {}},
                }
            )
            + frame({"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": None})
            + frame({"jsonrpc": "2.0", "method": "exit", "params": None})
        )
        lsp = subprocess.run(
            [str(self.full_bin), "lsp", "--stdio"],
            cwd=REPO_ROOT,
            input=stream,
            capture_output=True,
            check=False,
            timeout=20,
        )
        self.assertEqual(lsp.returncode, 0, lsp.stderr.decode("utf-8", "replace"))
        self.assertIn(b'"capabilities"', lsp.stdout)
        self.assertIn(b'"definitionProvider":true', lsp.stdout)

    def test_full_bundle_dispatches_native_end_to_end(self) -> None:
        help_proc = run([str(self.full_bin), "native", "--help"])
        self.assertEqual(help_proc.returncode, 0, help_proc.stderr)
        self.assertIn("fermix-native", help_proc.stdout)

        fixture = REPO_ROOT / "backends" / "native" / "tests" / "fixtures" / "test_fib_multi.fmx"
        with tempfile.TemporaryDirectory(prefix="fermix_full_native_") as tmp:
            work = Path(tmp)
            fcore = work / "fib.fcore2"
            emit = run([str(self.full_bin), "emit-fcore-v2", str(fixture), str(fcore)])
            self.assertEqual(emit.returncode, 0, emit.stdout + emit.stderr)

            out_elf = work / "fib.elf"
            compiled = run(
                [str(self.full_bin), "native", "--O2", str(fcore), "-o", str(out_elf)]
            )
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            self.assertTrue(out_elf.is_file())

            executed = run([str(out_elf)])
            self.assertEqual(executed.returncode, 46, executed.stdout + executed.stderr)


if __name__ == "__main__":
    unittest.main()
