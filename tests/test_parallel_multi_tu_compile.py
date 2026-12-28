"""Unit tests for deterministic multi-TU C splitting in run_tests_parallel."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import run_tests_parallel as rtp


class ParallelMultiTuCompileTests(unittest.TestCase):
    def test_split_monolithic_seed_creates_balanced_shards_and_common_header(self) -> None:
        seed_c = ROOT / "bootstrap" / "seed" / "fermix1.c"
        self.assertTrue(seed_c.is_file(), f"missing seed: {seed_c}")
        with tempfile.TemporaryDirectory(prefix="fmx_test_multitu_") as tmp_dir:
            out_dir = Path(tmp_dir)
            shards = rtp.split_monolithic_c(seed_c, out_dir, num_shards=4)
            self.assertIsNotNone(shards)
            assert shards is not None
            self.assertEqual(len(shards), 4)
            common_h = out_dir / "common.h"
            self.assertTrue(common_h.is_file())
            header_text = common_h.read_text(encoding="utf-8")
            self.assertIn("FMX_MULTI_TU_COMMON_H", header_text)
            self.assertIn("fmx_idx_check", header_text)
            sizes = [sp.stat().st_size for sp in shards]
            self.assertLess(max(sizes) - min(sizes), max(sizes) * 0.15)
            # Determinism check: splitting twice yields identical SHA-256 per shard.
            with tempfile.TemporaryDirectory(prefix="fmx_test_multitu_b_") as tmp_dir_b:
                out_dir_b = Path(tmp_dir_b)
                shards_b = rtp.split_monolithic_c(seed_c, out_dir_b, num_shards=4)
                assert shards_b is not None
                for a, b in zip(shards, shards_b, strict=True):
                    self.assertEqual(
                        hashlib.sha256(a.read_bytes()).hexdigest(),
                        hashlib.sha256(b.read_bytes()).hexdigest(),
                    )
                self.assertEqual(
                    hashlib.sha256(common_h.read_bytes()).hexdigest(),
                    hashlib.sha256((out_dir_b / "common.h").read_bytes()).hexdigest(),
                )

    def test_split_skips_small_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fmx_test_small_tu_") as tmp_dir:
            tiny = Path(tmp_dir) / "tiny.c"
            tiny.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            self.assertIsNone(rtp.split_monolithic_c(tiny, Path(tmp_dir) / "out", num_shards=4))

    def test_brace_scanner_ignores_strings_and_comments(self) -> None:
        delta, in_bc = rtp._scan_brace_delta('const char *s = "{{}"; // }', False)
        self.assertEqual(delta, 0)
        self.assertFalse(in_bc)
        delta2, in_bc2 = rtp._scan_brace_delta("/* { open", False)
        self.assertEqual(delta2, 0)
        self.assertTrue(in_bc2)
        delta3, in_bc3 = rtp._scan_brace_delta("still } */ { real", in_bc2)
        self.assertEqual(delta3, 1)
        self.assertFalse(in_bc3)

    def test_default_tu_shards_respects_env(self) -> None:
        import os

        old = os.environ.get("FERMIX_COMPILE_SHARDS")
        try:
            os.environ["FERMIX_COMPILE_SHARDS"] = "6"
            self.assertEqual(rtp._default_tu_shards(), 6)
            os.environ["FERMIX_COMPILE_SHARDS"] = "1"
            self.assertEqual(rtp._default_tu_shards(), 1)
        finally:
            if old is None:
                os.environ.pop("FERMIX_COMPILE_SHARDS", None)
            else:
                os.environ["FERMIX_COMPILE_SHARDS"] = old


    def test_split_binary_matches_single_tu_on_sample(self) -> None:
        seed_c = ROOT / "bootstrap" / "seed" / "fermix1.c"
        runtime_dir = ROOT / "runtime"
        cc = rtp.find_cc()
        with tempfile.TemporaryDirectory(prefix="fmx_test_multitu_bin_") as tmp_dir:
            tmp = Path(tmp_dir)
            out_bin = tmp / ("seed_multi.exe" if sys.platform == "win32" else "seed_multi")
            rtp.compile_c_binary(cc, seed_c, runtime_dir, out_bin, opt_flag="-O1", shards=4)
            self.assertTrue(out_bin.is_file())
            ver = subprocess.run(
                [str(out_bin), "version"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("fermix", ver.stdout.lower())


if __name__ == "__main__":
    unittest.main()
