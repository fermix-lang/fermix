"""Unit tests for Stage-1 seed binary caching and tiered optimization levels."""

from __future__ import annotations

import importlib.util
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_verify_bootstrap() -> ModuleType:
    script = ROOT / "scripts" / "verify-bootstrap.py"
    spec = importlib.util.spec_from_file_location("verify_bootstrap_seed_cache", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bootstrap = _load_verify_bootstrap()


def _write_stub_compiler(directory: Path, name: str = "stub_gcc") -> tuple[Path, Path]:
    """Create a tiny Python stub compiler that logs invocations and writes a fake binary."""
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
Path(args[out_idx]).write_bytes(b"FAKE_SEED_BINARY_" + " ".join(args).encode("utf-8"))
""",
        encoding="utf-8",
    )
    stub_path.chmod(stub_path.stat().st_mode | stat.S_IXUSR)
    return stub_path, log_path


class BootstrapSeedCacheTests(unittest.TestCase):
    def test_cache_key_determinism_and_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            seed_c = work / "fermix1.c"
            std_c = work / "fermix_std.c"
            std_h = work / "fermix_std.h"
            seed_c.write_text("int seed(void) { return 0; }\n", encoding="utf-8")
            std_c.write_text("int std_fn(void) { return 1; }\n", encoding="utf-8")
            std_h.write_text("#define FMX_STD 1\n", encoding="utf-8")

            flags_o2 = bootstrap.stage1_build_flags(platform="linux", os_name="posix", opt_level="O2")
            flags_o1 = bootstrap.stage1_build_flags(platform="linux", os_name="posix", opt_level="O1")

            k1 = bootstrap.compute_seed_cache_key(
                seed_c, std_c, std_h, "gcc 16.0", flags_o2, system="Linux", machine="x86_64"
            )
            k2 = bootstrap.compute_seed_cache_key(
                seed_c, std_c, std_h, "gcc 16.0", flags_o2, system="Linux", machine="x86_64"
            )
            self.assertEqual(k1, k2)
            self.assertEqual(len(k1), 64)

            # Invalidate on opt-level/flags change
            k_flags = bootstrap.compute_seed_cache_key(
                seed_c, std_c, std_h, "gcc 16.0", flags_o1, system="Linux", machine="x86_64"
            )
            self.assertNotEqual(k1, k_flags)

            # Invalidate on compiler version change
            k_cc = bootstrap.compute_seed_cache_key(
                seed_c, std_c, std_h, "gcc 16.1", flags_o2, system="Linux", machine="x86_64"
            )
            self.assertNotEqual(k1, k_cc)

            # Invalidate on platform/arch change
            k_arch = bootstrap.compute_seed_cache_key(
                seed_c, std_c, std_h, "gcc 16.0", flags_o2, system="Linux", machine="aarch64"
            )
            self.assertNotEqual(k1, k_arch)

            # Invalidate on seed source change
            seed_c.write_text("int seed(void) { return 42; }\n", encoding="utf-8")
            k_seed = bootstrap.compute_seed_cache_key(
                seed_c, std_c, std_h, "gcc 16.0", flags_o2, system="Linux", machine="x86_64"
            )
            self.assertNotEqual(k1, k_seed)
            seed_c.write_text("int seed(void) { return 0; }\n", encoding="utf-8")

            # Invalidate on runtime .c change
            std_c.write_text("int std_fn(void) { return 2; }\n", encoding="utf-8")
            k_stdc = bootstrap.compute_seed_cache_key(
                seed_c, std_c, std_h, "gcc 16.0", flags_o2, system="Linux", machine="x86_64"
            )
            self.assertNotEqual(k1, k_stdc)
            std_c.write_text("int std_fn(void) { return 1; }\n", encoding="utf-8")

            # Invalidate on runtime .h change
            std_h.write_text("#define FMX_STD 2\n", encoding="utf-8")
            k_stdh = bootstrap.compute_seed_cache_key(
                seed_c, std_c, std_h, "gcc 16.0", flags_o2, system="Linux", machine="x86_64"
            )
            self.assertNotEqual(k1, k_stdh)

    def test_opt_level_auto_resolution_and_flags(self) -> None:
        self.assertEqual(bootstrap.resolve_opt_level("auto", decoupled=True, refresh_seed=False), "O1")
        self.assertEqual(bootstrap.resolve_opt_level("auto", decoupled=False, refresh_seed=False), "O2")
        self.assertEqual(bootstrap.resolve_opt_level("auto", decoupled=False, refresh_seed=True), "O2")
        self.assertEqual(bootstrap.resolve_opt_level("O0", decoupled=True, refresh_seed=False), "O0")
        self.assertEqual(bootstrap.resolve_opt_level("O2", decoupled=True, refresh_seed=False), "O2")

        o1_flags = bootstrap.stage1_build_flags(platform="linux", os_name="posix", opt_level="O1", cc="gcc")
        self.assertIn("-O1", o1_flags)
        self.assertNotIn("-O2", o1_flags)
        self.assertIn("-pipe", o1_flags)
        self.assertIn("-Wall", o1_flags)
        self.assertIn("-Wextra", o1_flags)
        self.assertIn("-Werror", o1_flags)

        o2_flags = bootstrap.stage1_build_flags(platform="linux", os_name="posix", opt_level="O2", cc="clang")
        self.assertIn("-O2", o2_flags)
        self.assertIn("-pipe", o2_flags)
        self.assertIn("-Werror", o2_flags)

        default_args = bootstrap.parse_args([])
        self.assertEqual(default_args.opt_level, "auto")
        self.assertFalse(default_args.no_cache)

        explicit_args = bootstrap.parse_args(["--decoupled", "--opt-level", "O2", "--no-cache"])
        self.assertTrue(explicit_args.decoupled)
        self.assertEqual(explicit_args.opt_level, "O2")
        self.assertTrue(explicit_args.no_cache)

    def test_default_seed_cache_dir_env_precedence(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"FERMIX_SEED_CACHE_DIR": "/tmp/custom-fermix-seed", "XDG_CACHE_HOME": "/tmp/xdg"},
            clear=False,
        ):
            self.assertEqual(bootstrap.default_seed_cache_dir(), Path("/tmp/custom-fermix-seed"))

        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/tmp/xdg"}, clear=False):
            os.environ.pop("FERMIX_SEED_CACHE_DIR", None)
            self.assertEqual(bootstrap.default_seed_cache_dir(), Path("/tmp/xdg/fermix/seed"))

    def test_seed_cache_miss_then_hit_and_no_cache_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            cache_dir = work / "seed_cache"
            runtime_dir = work / "runtime"
            runtime_dir.mkdir()
            seed_c = work / "fermix1.c"
            std_c = runtime_dir / "fermix_std.c"
            std_h = runtime_dir / "fermix_std.h"
            seed_c.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            std_c.write_text("int fmx_std(void) { return 0; }\n", encoding="utf-8")
            std_h.write_text("#pragma once\n", encoding="utf-8")

            stub_cc, log_path = _write_stub_compiler(work)
            out1 = work / "stage1_seed_1"
            out2 = work / "stage1_seed_2"
            out3 = work / "stage1_seed_3"

            # First run: miss -> compiles and populates cache atomically
            hit1 = bootstrap._compile_seed_with_cache(
                str(stub_cc),
                seed_c,
                std_c,
                runtime_dir,
                out1,
                work,
                opt_level="O1",
                use_cache=True,
                cache_dir=cache_dir,
            )
            self.assertFalse(hit1)
            self.assertTrue(out1.is_file())
            self.assertEqual(len(log_path.read_text(encoding="utf-8").splitlines()), 1)
            cached_files = list(cache_dir.glob("stage1_seed_*"))
            self.assertEqual(len(cached_files), 1)
            self.assertIn("-O1", log_path.read_text(encoding="utf-8"))
            self.assertIn("-pipe", log_path.read_text(encoding="utf-8"))

            # Second run: hit -> skips compiler invocation
            hit2 = bootstrap._compile_seed_with_cache(
                str(stub_cc),
                seed_c,
                std_c,
                runtime_dir,
                out2,
                work,
                opt_level="O1",
                use_cache=True,
                cache_dir=cache_dir,
            )
            self.assertTrue(hit2)
            self.assertEqual(out2.read_bytes(), out1.read_bytes())
            self.assertEqual(len(log_path.read_text(encoding="utf-8").splitlines()), 1)

            # Third run with --no-cache equivalent: bypasses cache and recompiles
            hit3 = bootstrap._compile_seed_with_cache(
                str(stub_cc),
                seed_c,
                std_c,
                runtime_dir,
                out3,
                work,
                opt_level="O1",
                use_cache=False,
                cache_dir=cache_dir,
            )
            self.assertFalse(hit3)
            self.assertEqual(len(log_path.read_text(encoding="utf-8").splitlines()), 2)

            # Different opt-level invalidates cache entry
            out4 = work / "stage1_seed_4"
            hit4 = bootstrap._compile_seed_with_cache(
                str(stub_cc),
                seed_c,
                std_c,
                runtime_dir,
                out4,
                work,
                opt_level="O2",
                use_cache=True,
                cache_dir=cache_dir,
            )
            self.assertFalse(hit4)
            self.assertEqual(len(log_path.read_text(encoding="utf-8").splitlines()), 3)
            self.assertEqual(len(list(cache_dir.glob("stage1_seed_*"))), 2)


if __name__ == "__main__":
    unittest.main()
