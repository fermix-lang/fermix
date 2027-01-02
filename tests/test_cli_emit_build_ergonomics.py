"""Tests for CLI ergonomics of `fermix emit` and `fermix build`."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

from tests._stage1_harness import REPO_ROOT, Stage1TestCase, run_cmd

HELLO_FMX = """\
module cli_ergo_hello;

fn main() -> i32 {
    return 42;
}
"""

TEST_FMX = """\
module cli_ergo_test;

fn test_basic_arith() -> bool {
    return 2 + 2 == 4;
}
"""


def _run_in_cwd(
    args: list[str], cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    merged_env = dict(os.environ)
    if env:
        merged_env.update(env)
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=merged_env,
        capture_output=True,
        text=True,
        check=False,
    )


class TestCliEmitBuildErgonomics(Stage1TestCase):
    """Contract tests for emit -o, build default output, and --keep-c."""

    work_prefix = "fmx_cli_ergo_"
    need_stage1 = True

    def _stage1_env(self, tmp_dir: Path) -> dict[str, str]:
        return {
            "FERMIX_CACHE_DIR": str(tmp_dir / "cache"),
            "TMPDIR": str(tmp_dir / "tmp"),
        }

    def setUp(self) -> None:
        super().setUp()
        (self.work / "cache").mkdir(parents=True, exist_ok=True)
        (self.work / "tmp").mkdir(parents=True, exist_ok=True)
        self.src_dir = self.work / "src"
        self.src_dir.mkdir(parents=True, exist_ok=True)
        self.hello = self.src_dir / "hello_prog.fmx"
        self.hello.write_text(HELLO_FMX, encoding="utf-8")

    def test_emit_positional_and_dash_o_forms(self) -> None:
        out_pos = self.work / "pos.c"
        out_after = self.work / "after.c"
        out_before = self.work / "before.c"

        p_pos = run_cmd([str(self.stage1), "emit", str(self.hello), str(out_pos)])
        self.assertEqual(p_pos.returncode, 0, p_pos.stderr)
        self.assertTrue(out_pos.is_file())

        p_after = run_cmd([str(self.stage1), "emit", str(self.hello), "-o", str(out_after)])
        self.assertEqual(p_after.returncode, 0, p_after.stderr)
        self.assertTrue(out_after.is_file())

        p_before = run_cmd([str(self.stage1), "emit", "-o", str(out_before), str(self.hello)])
        self.assertEqual(p_before.returncode, 0, p_before.stderr)
        self.assertTrue(out_before.is_file())

        pos_text = out_pos.read_text(encoding="utf-8")
        self.assertEqual(pos_text, out_after.read_text(encoding="utf-8"))
        self.assertEqual(pos_text, out_before.read_text(encoding="utf-8"))

    def test_emit_dash_o_error_cases(self) -> None:
        p_missing_val = run_cmd([str(self.stage1), "emit", str(self.hello), "-o"])
        self.assertEqual(p_missing_val.returncode, 2)

        p_missing_in = run_cmd([str(self.stage1), "emit", "-o", str(self.work / "x.c")])
        self.assertEqual(p_missing_in.returncode, 2)

    def test_build_default_output_and_no_c_artifact(self) -> None:
        run_cwd = self.work / "build_default_cwd"
        run_cwd.mkdir(parents=True, exist_ok=True)
        env = self._stage1_env(self.work)

        proc = _run_in_cwd([str(self.stage1), "build", str(self.hello)], run_cwd, env)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)

        exe_name = "hello_prog.exe" if os.name == "nt" else "hello_prog"
        out_bin = run_cwd / exe_name
        self.assertTrue(out_bin.is_file(), f"expected default binary {out_bin}")

        # No intermediate .c file left in working directory or next to input.
        self.assertEqual(list(run_cwd.glob("*.c")), [])
        self.assertEqual(list(self.src_dir.glob("*.c")), [])

        run_bin = _run_in_cwd([str(out_bin)], run_cwd)
        self.assertEqual(run_bin.returncode, 42)

    def test_build_explicit_o_temp_c_vs_keep_c(self) -> None:
        run_cwd = self.work / "build_o_cwd"
        run_cwd.mkdir(parents=True, exist_ok=True)
        env = self._stage1_env(self.work)
        out_bin = run_cwd / ("custom_bin.exe" if os.name == "nt" else "custom_bin")
        out_c = Path(str(out_bin) + ".c")

        # Default build with -o must NOT leave <out_bin>.c behind.
        p_default = _run_in_cwd(
            [str(self.stage1), "build", str(self.hello), "-o", str(out_bin)],
            run_cwd,
            env,
        )
        self.assertEqual(p_default.returncode, 0, p_default.stderr + p_default.stdout)
        self.assertTrue(out_bin.is_file())
        self.assertFalse(out_c.exists(), f"unexpected intermediate C file: {out_c}")
        self.assertEqual(list(run_cwd.glob("*.c")), [])

        # Repeat build with --keep-c MUST write <out_bin>.c even on warm cache.
        p_keep = _run_in_cwd(
            [
                str(self.stage1),
                "build",
                str(self.hello),
                "-o",
                str(out_bin),
                "--keep-c",
            ],
            run_cwd,
            env,
        )
        self.assertEqual(p_keep.returncode, 0, p_keep.stderr + p_keep.stdout)
        self.assertTrue(out_bin.is_file())
        self.assertTrue(out_c.is_file(), f"expected kept C file: {out_c}")

    def test_build_keep_c_rejected_for_native_backend(self) -> None:
        out_bin = self.work / "native_out"
        proc = run_cmd(
            [
                str(self.stage1),
                "build",
                "--backend=experimental-native",
                "--keep-c",
                str(self.hello),
                "-o",
                str(out_bin),
            ]
        )
        self.assertEqual(proc.returncode, 2)

    def test_run_and_test_subcommands_still_work(self) -> None:
        env = self._stage1_env(self.work)
        run_cwd = self.work / "run_test_cwd"
        run_cwd.mkdir(parents=True, exist_ok=True)

        p_run = _run_in_cwd([str(self.stage1), "run", str(self.hello)], run_cwd, env)
        self.assertEqual(p_run.returncode, 42, p_run.stderr + p_run.stdout)
        self.assertEqual(list(run_cwd.glob("*.c")), [])

        test_file = self.src_dir / "suite.fmx"
        test_file.write_text(TEST_FMX, encoding="utf-8")
        p_test = _run_in_cwd([str(self.stage1), "test", str(test_file)], run_cwd, env)
        self.assertEqual(p_test.returncode, 0, p_test.stderr + p_test.stdout)
        self.assertEqual(list(run_cwd.glob("*.c")), [])


if __name__ == "__main__":
    unittest.main()
