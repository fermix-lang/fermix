"""Contract tests verifying checker passes use FcoreV2Module read-only views."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "bootstrap" / "stage1" / "src"

CHECKER_FILES = (
    "checker.fmx",
    "checker_effects.fmx",
    "checker_lowlevel.fmx",
    "checker_caps.fmx",
)

_RAW_FN_SIGS_OR_TYPES_RE = re.compile(
    r"fmx_ast_(?:tag|a|b|c)\s*\(\s*(?:v2|m|em)\.(?:fn_sigs|types)\b"
)


def _strip_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def _find_fermix1() -> str:
    candidates = [
        os.environ.get("FERMIX1"),
        shutil.which("fermix1"),
        str(Path.home() / "tools" / "bin" / "fermix1"),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return ""


def _find_c23_gcc() -> str:
    candidates = [
        os.environ.get("CC"),
        str(Path.home() / "tools" / "gcc16" / "bin" / "gcc"),
        shutil.which("gcc-16"),
        shutil.which("gcc-15"),
        shutil.which("gcc"),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return ""


class TestCheckerIrViews(unittest.TestCase):
    def test_zero_raw_fn_sigs_and_types_table_reads(self) -> None:
        for filename in CHECKER_FILES:
            code = _strip_comments((SRC_DIR / filename).read_text(encoding="utf-8"))
            hits = _RAW_FN_SIGS_OR_TYPES_RE.findall(code)
            self.assertEqual(
                hits,
                [],
                f"{filename} must not perform raw fn_sigs/types table reads: {hits}",
            )

    def test_checker_files_use_fcore_v2_views(self) -> None:
        checker = _strip_comments((SRC_DIR / "checker.fmx").read_text(encoding="utf-8"))
        self.assertIn("Fc2FnView", checker)
        self.assertIn("fc2_fn_view(", checker)
        self.assertIn("fc2_fn_ret_type_id(", checker)
        self.assertIn("fc2_fn_param_type(", checker)
        self.assertIn("fc2_fn_param_mode(", checker)

        effects = _strip_comments((SRC_DIR / "checker_effects.fmx").read_text(encoding="utf-8"))
        self.assertIn("Fc2TypeView", effects)
        self.assertIn("fc2_type_view(", effects)
        self.assertIn("fc2_fn_view(", effects)

        lowlevel = _strip_comments((SRC_DIR / "checker_lowlevel.fmx").read_text(encoding="utf-8"))
        self.assertIn("Fc2TypeView", lowlevel)
        self.assertIn("fc2_type_view(", lowlevel)
        self.assertIn("fc2_fn_view(", lowlevel)

        caps = _strip_comments((SRC_DIR / "checker_caps.fmx").read_text(encoding="utf-8"))
        self.assertIn("Fc2TypeView", caps)
        self.assertIn("fc2_type_view(", caps)

    def test_stage1_check_sample_module_via_views(self) -> None:
        fermix1 = _find_fermix1()
        gcc = _find_c23_gcc()
        if not fermix1 or not gcc:
            self.skipTest("fermix1 or gcc not available for end-to-end Stage-1 build")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            stage1_entry = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
            stage1_bin = tmp_dir / "stage1_bin"
            stage1_c = tmp_dir / "stage1_bin.c"
            sample = tmp_dir / "sample.fmx"
            sample.write_text(
                "module sample;\n"
                "frozen struct Pair { a: i64, b: i64 }\n"
                "fn add_pair(p: Pair) -> i64 where static requires(true) { return p.a + p.b; }\n"
                "fn main() -> i64 { return add_pair(Pair.{ a: 2, b: 3 }); }\n",
                encoding="utf-8",
            )

            build_c = subprocess.run(
                [fermix1, "build", str(stage1_entry), "-o", str(stage1_bin)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertTrue(
                stage1_c.is_file(),
                f"Expected emitted C file {stage1_c}; stdout={build_c.stdout} stderr={build_c.stderr}",
            )

            compile_bin = subprocess.run(
                [
                    gcc,
                    "-pipe",
                    "-std=c23",
                    "-O1",
                    "-I",
                    str(REPO_ROOT / "runtime"),
                    str(stage1_c),
                    str(REPO_ROOT / "runtime" / "fermix_std.c"),
                    "-lm",
                    "-lpthread",
                    "-o",
                    str(stage1_bin),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(compile_bin.returncode, 0, compile_bin.stderr + compile_bin.stdout)

            chk = subprocess.run(
                [str(stage1_bin), "check", str(sample)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(chk.returncode, 0, chk.stderr + chk.stdout)


if __name__ == "__main__":
    unittest.main()
