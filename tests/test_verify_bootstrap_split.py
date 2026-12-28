#!/usr/bin/env python3
"""Behavior tests for parallel multi-TU compilation and caching in verify-bootstrap."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_bootstrap() -> ModuleType:
    script = ROOT / "scripts" / "verify-bootstrap.py"
    spec = importlib.util.spec_from_file_location("verify_bootstrap_split", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bootstrap = _load_verify_bootstrap()


def _write_stub_compiler(directory: Path, name: str = "stub_gcc") -> tuple[Path, Path]:
    log_path = directory / f"{name}.log"
    stub_path = directory / name
    stub_path.write_text(
        f"""#!/usr/bin/env python3
import sys
from pathlib import Path

args = sys.argv[1:]
if "--version" in args:
    print("stub-gcc 16.0.0")
    raise SystemExit(0)
if "-fsyntax-only" in args:
    raise SystemExit(0)
with open({str(log_path)!r}, "a", encoding="utf-8") as fh:
    fh.write(" ".join(args) + "\\n")
out_idx = args.index("-o") + 1
Path(args[out_idx]).write_bytes(b"FAKE_BINARY_" + " ".join(args).encode("utf-8"))
""",
        encoding="utf-8",
    )
    stub_path.chmod(stub_path.stat().st_mode | stat.S_IXUSR)
    return stub_path, log_path


def _make_split_friendly_source(function_count: int = 40, padding_chars: int = 15000) -> str:
    pad = "x" * padding_chars
    lines = ["#include <string.h>", ""]
    for idx in range(function_count):
        lines.extend(
            [
                f"static int f{idx:02d}(int x) {{",
                f"    /* {pad} */",
                f"    return x + {idx};",
                "}",
                "",
            ]
        )
    terms = " + ".join(f"f{idx:02d}(1)" for idx in range(function_count))
    expected = sum(1 + idx for idx in range(function_count))
    lines.extend(
        [
            "int main(void) {",
            f"    int sum = {terms};",
            f"    return (sum == {expected}) ? 42 : 1;",
            "}",
            "",
        ]
    )
    return "\n".join(lines)


class VerifyBootstrapSplitTests(unittest.TestCase):
    def test_cached_seed_opt_level_resolution_and_flags(self) -> None:
        self.assertEqual(bootstrap.resolve_cached_seed_opt_level("auto", "O1"), "O2")
        self.assertEqual(bootstrap.resolve_cached_seed_opt_level("auto", "O2"), "O2")
        self.assertEqual(bootstrap.resolve_cached_seed_opt_level("O0", "O0"), "O0")
        self.assertEqual(bootstrap.resolve_cached_seed_opt_level("O1", "O1"), "O1")
        self.assertEqual(bootstrap.resolve_cached_seed_opt_level("O2", "O2"), "O2")

        default_args = bootstrap.parse_args([])
        self.assertFalse(default_args.no_split)
        self.assertEqual(default_args.split_tus, 0)
        self.assertEqual(default_args.jobs, 0)

        split_args = bootstrap.parse_args(["--decoupled", "--no-split", "--split-tus", "4", "--jobs", "2"])
        self.assertTrue(split_args.decoupled)
        self.assertTrue(split_args.no_split)
        self.assertEqual(split_args.split_tus, 4)
        self.assertEqual(split_args.jobs, 2)

        with tempfile.TemporaryDirectory(prefix="fmx_cache_opt_") as td:
            work = Path(td)
            seed_c = work / "fermix1.c"
            std_c = work / "fermix_std.c"
            std_h = work / "fermix_std.h"
            seed_c.write_text("int seed(void) { return 0; }\n", encoding="utf-8")
            std_c.write_text("int std_fn(void) { return 1; }\n", encoding="utf-8")
            std_h.write_text("#define FMX_STD 1\n", encoding="utf-8")
            stub, log_path = _write_stub_compiler(work)
            out_bin = work / "seed_bin"
            cache_dir = work / "cache"
            hit = bootstrap._compile_seed_with_cache(
                str(stub),
                seed_c,
                std_c,
                work,
                out_bin,
                ROOT,
                use_cache=True,
                cache_dir=cache_dir,
            )
            self.assertFalse(hit)
            log = log_path.read_text(encoding="utf-8")
            self.assertIn("-O2", log)
            self.assertIn("fermix1.c", log)
            hit2 = bootstrap._compile_seed_with_cache(
                str(stub),
                seed_c,
                std_c,
                work,
                out_bin,
                ROOT,
                use_cache=True,
                cache_dir=cache_dir,
            )
            self.assertTrue(hit2)

    def test_no_split_fallback_prints_notice_and_compiles_single_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_no_split_") as td:
            work = Path(td)
            c_src = work / "small.c"
            c_src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            std_c = work / "fermix_std.c"
            std_c.write_text("int fmx_std_dummy(void) { return 0; }\n", encoding="utf-8")
            (work / "fermix_std.h").write_text("#define FMX_STD 1\n", encoding="utf-8")
            stub, log_path = _write_stub_compiler(work)
            out_bin = work / "out_bin"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                bootstrap._compile_stage1_c_with_split(
                    str(stub),
                    c_src,
                    std_c,
                    work,
                    out_bin,
                    ROOT,
                    opt_level="O2",
                    no_split=True,
                )
            self.assertIn("SPLIT COMPILE DISABLED (--no-split)", stdout.getvalue())
            self.assertIn("single translation unit", stdout.getvalue())
            log_lines = log_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(log_lines), 1)
            self.assertTrue(out_bin.is_file())

    def test_unsplittable_source_falls_back_with_notice(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_split_fallback_") as td:
            work = Path(td)
            c_src = work / "tiny.c"
            c_src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            std_c = work / "fermix_std.c"
            std_c.write_text("int fmx_std_dummy(void) { return 0; }\n", encoding="utf-8")
            (work / "fermix_std.h").write_text("#define FMX_STD 1\n", encoding="utf-8")
            stub, log_path = _write_stub_compiler(work)
            out_bin = work / "out_bin"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                bootstrap._compile_stage1_c_with_split(
                    str(stub),
                    c_src,
                    std_c,
                    work,
                    out_bin,
                    ROOT,
                    opt_level="O2",
                    split_tus=4,
                    jobs=2,
                )
            self.assertIn("SPLIT COMPILE UNAVAILABLE", stdout.getvalue())
            self.assertIn("falling back to single-file compile", stdout.getvalue())
            log_lines = log_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(log_lines), 1)
            self.assertTrue(out_bin.is_file())

    def test_split_and_single_compile_produce_same_program_output(self) -> None:
        cc = os.environ.get("CC") or bootstrap.find_c_compiler()
        with tempfile.TemporaryDirectory(prefix="fmx_split_parity_") as td:
            work = Path(td)
            c_src = work / "monolithic.c"
            c_src.write_text(_make_split_friendly_source(), encoding="utf-8")
            std_c = work / "fermix_std.c"
            std_c.write_text("int fmx_std_dummy(void) { return 0; }\n", encoding="utf-8")
            (work / "fermix_std.h").write_text("#define FMX_STD 1\n", encoding="utf-8")
            split_bin = work / "split_bin"
            single_bin = work / "single_bin"

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                bootstrap._compile_stage1_c_with_split(
                    cc,
                    c_src,
                    std_c,
                    work,
                    split_bin,
                    ROOT,
                    opt_level="O0",
                    split_tus=3,
                    jobs=2,
                )
            self.assertIn("SPLIT COMPILE OK", stdout.getvalue())

            bootstrap._compile_stage1_c_with_split(
                cc,
                c_src,
                std_c,
                work,
                single_bin,
                ROOT,
                opt_level="O0",
                no_split=True,
            )

            split_run = subprocess.run([str(split_bin)], capture_output=True, text=True, check=False)
            single_run = subprocess.run([str(single_bin)], capture_output=True, text=True, check=False)
            self.assertEqual(split_run.returncode, 42, split_run.stderr)
            self.assertEqual(single_run.returncode, 42, single_run.stderr)
            self.assertEqual(split_run.stdout, single_run.stdout)
            self.assertEqual(split_run.stderr, single_run.stderr)


if __name__ == "__main__":
    unittest.main()
