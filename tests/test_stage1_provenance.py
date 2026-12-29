#!/usr/bin/env python3
"""End-to-end tests for Stage-1 opt-in `--with-provenance` headers."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import REPO_ROOT as ROOT, Stage1TestCase, find_cc, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import REPO_ROOT as ROOT, Stage1TestCase, find_cc, run_cmd

ABI_DIFF = ROOT / "scripts" / "abi_diff.py"
CC = find_cc()


class TestStage1Provenance(Stage1TestCase):
    work_prefix = "fmx_provenance_"
    sample_fmx: Path
    sample_sha256: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.sample_fmx = cls.work / "prov_sample.fmx"
        cls.sample_fmx.write_text(
            """\
module prov_sample;

pub frozen struct Pair {
    pub a: i64,
    pub b: i64,
}

pub fn sum_pair(p: Pair) -> i64 {
    return p.a + p.b;
}

fn main() -> i32 {
    let p: Pair = Pair.{ a: 20, b: 22 };
    if sum_pair(p) == 42 {
        return 0;
    }
    return 1;
}
""",
            encoding="utf-8",
        )
        cls.sample_sha256 = hashlib.sha256(cls.sample_fmx.read_bytes()).hexdigest()

    def _run_fmx(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.run_fmx(*args, check=True)

    def _run_abi_diff(self, *args: str) -> subprocess.CompletedProcess[str]:
        return run_cmd([sys.executable, str(ABI_DIFF), *args])

    def test_default_outputs_omit_provenance(self) -> None:
        out_c = self.work / "default.c"
        out_lib = self.work / "default_lib"
        out_h = self.work / "default.h"
        out_rs = self.work / "default.rs"

        self._run_fmx("emit", str(self.sample_fmx), str(out_c))
        self._run_fmx("emit", "--lib", str(self.sample_fmx), str(out_lib))
        self._run_fmx("export-h", str(self.sample_fmx), "-o", str(out_h))
        self._run_fmx("bindgen-rust", str(self.sample_fmx), "-o", str(out_rs))

        for path in [out_c, Path(f"{out_lib}.h"), Path(f"{out_lib}.c"), out_h, out_rs]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("fermix-provenance:", text, f"unexpected provenance in {path.name}")

    def test_with_provenance_exact_headers_all_commands(self) -> None:
        # 1. emit (default hosted + freestanding + library)
        for profile, extra in [
            ("hosted", []),
            ("freestanding", ["--profile=freestanding"]),
            ("library", ["--profile=library"]),
            ("audit", ["--profile=audit"]),
        ]:
            out_c = self.work / f"prov_{profile}.c"
            self._run_fmx("emit", "--with-provenance", *extra, str(self.sample_fmx), str(out_c))
            first_line = out_c.read_text(encoding="utf-8").splitlines()[0]
            expected = (
                f"/* fermix-provenance: source_sha256={self.sample_sha256} "
                f"abi=1.0.0 profile={profile} compiler=fermix-2026.12.29-abi1 */"
            )
            self.assertEqual(first_line, expected)

        # 2. emit --lib
        lib_prefix = self.work / "prov_lib"
        self._run_fmx("emit", "--lib", "--profile=library", "--with-provenance", str(self.sample_fmx), str(lib_prefix))
        expected_lib = (
            f"/* fermix-provenance: source_sha256={self.sample_sha256} "
            "abi=1.0.0 profile=library compiler=fermix-2026.12.29-abi1 */"
        )
        self.assertEqual(Path(f"{lib_prefix}.h").read_text(encoding="utf-8").splitlines()[0], expected_lib)
        self.assertEqual(Path(f"{lib_prefix}.c").read_text(encoding="utf-8").splitlines()[0], expected_lib)

        # 3. export-h
        for profile, extra in [
            ("hosted", []),
            ("freestanding", ["--profile=freestanding"]),
            ("library", ["--profile=library"]),
        ]:
            out_h = self.work / f"prov_{profile}.h"
            self._run_fmx("export-h", "--with-provenance", *extra, str(self.sample_fmx), "-o", str(out_h))
            first_line = out_h.read_text(encoding="utf-8").splitlines()[0]
            expected = (
                f"/* fermix-provenance: source_sha256={self.sample_sha256} "
                f"abi=1.0.0 profile={profile} compiler=fermix-2026.12.29-abi1 */"
            )
            self.assertEqual(first_line, expected)

        # 4. bindgen-rust
        out_rs = self.work / "prov.rs"
        self._run_fmx("bindgen-rust", "--with-provenance", str(self.sample_fmx), "-o", str(out_rs))
        first_line = out_rs.read_text(encoding="utf-8").splitlines()[0]
        expected_rs = (
            f"// fermix-provenance: source_sha256={self.sample_sha256} "
            "abi=1.0.0 profile=hosted compiler=fermix-2026.12.29-abi1"
        )
        self.assertEqual(first_line, expected_rs)

    def test_sha256_padding_boundaries(self) -> None:
        for length in [0, 55, 56, 63, 64, 127, 128]:
            src = self.work / f"pad_{length}.fmx"
            body = ("// " + "x" * max(0, length - 3))[:length]
            src.write_text(body, encoding="utf-8")
            self.assertEqual(len(src.read_bytes()), length)
            expected_sha = hashlib.sha256(src.read_bytes()).hexdigest()

            out_h = self.work / f"pad_{length}.h"
            self._run_fmx("export-h", "--with-provenance", str(src), "-o", str(out_h))
            first_line = out_h.read_text(encoding="utf-8").splitlines()[0]
            self.assertIn(f"source_sha256={expected_sha}", first_line)

    def test_with_provenance_compiles_cleanly_c23_werror(self) -> None:
        # Standalone emit C output compiles and executes cleanly
        out_c = self.work / "compile_prov.c"
        out_bin = self.work / "compile_prov_bin"
        self._run_fmx("emit", "--with-provenance", str(self.sample_fmx), str(out_c))
        subprocess.run(
            [CC, "-std=c23", "-O2", "-fwrapv", "-Wall", "-Wextra", "-Werror", str(out_c), "-o", str(out_bin)],
            check=True,
        )
        run_proc = subprocess.run([str(out_bin)], check=False)
        self.assertEqual(run_proc.returncode, 0)

        # export-h output compiles cleanly when included from a C23 translation unit
        out_h = self.work / "compile_prov.h"
        self._run_fmx("export-h", "--with-provenance", str(self.sample_fmx), "-o", str(out_h))
        driver = self.work / "include_driver.c"
        driver.write_text('#include "compile_prov.h"\nint main(void) { return 0; }\n', encoding="utf-8")
        driver_obj = self.work / "include_driver.o"
        subprocess.run(
            [CC, "-std=c23", "-Wall", "-Wextra", "-Werror", "-c", f"-I{self.work}", str(driver), "-o", str(driver_obj)],
            check=True,
        )

    def test_abi_diff_default_vs_strict_provenance(self) -> None:
        pairs = [
            (
                "emit",
                ["emit", str(self.sample_fmx), str(self.work / "diff_emit_plain.c")],
                ["emit", "--with-provenance", str(self.sample_fmx), str(self.work / "diff_emit_prov.c")],
                self.work / "diff_emit_plain.c",
                self.work / "diff_emit_prov.c",
            ),
            (
                "export-h",
                ["export-h", str(self.sample_fmx), "-o", str(self.work / "diff_h_plain.h")],
                ["export-h", "--with-provenance", str(self.sample_fmx), "-o", str(self.work / "diff_h_prov.h")],
                self.work / "diff_h_plain.h",
                self.work / "diff_h_prov.h",
            ),
            (
                "bindgen-rust",
                ["bindgen-rust", str(self.sample_fmx), "-o", str(self.work / "diff_rs_plain.rs")],
                ["bindgen-rust", "--with-provenance", str(self.sample_fmx), "-o", str(self.work / "diff_rs_prov.rs")],
                self.work / "diff_rs_plain.rs",
                self.work / "diff_rs_prov.rs",
            ),
        ]

        for label, plain_cmd, prov_cmd, plain_path, prov_path in pairs:
            self._run_fmx(*plain_cmd)
            self._run_fmx(*prov_cmd)

            # Default abi_diff ignores provenance headers -> exit 0
            default_diff = self._run_abi_diff(str(plain_path), str(prov_path))
            self.assertEqual(
                default_diff.returncode,
                0,
                f"{label} default abi_diff failed:\n{default_diff.stdout}{default_diff.stderr}",
            )
            self.assertEqual(default_diff.stdout, "")

            # --strict-provenance flags the provenance header -> exit 1
            strict_diff = self._run_abi_diff(str(plain_path), str(prov_path), "--strict-provenance")
            self.assertEqual(strict_diff.returncode, 1, f"{label} --strict-provenance should exit 1")
            self.assertIn("fermix-provenance:", strict_diff.stdout)


if __name__ == "__main__":
    unittest.main()
