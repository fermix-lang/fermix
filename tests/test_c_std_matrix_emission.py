"""Contract test: all runnable examples emit strict pedantic C23, C11, and C99."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = ROOT / "examples"
RUNTIME_DIR = ROOT / "runtime"
C_STANDARDS = ("c23", "c11", "c99")
EXCLUDED_EXAMPLES = frozenset({"safety_fail.fmx"})


def _find_fermix1() -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key)
        if val:
            return Path(val)
    found = shutil.which("fermix1")
    if found:
        return Path(found)
    raise RuntimeError("No fermix1 binary found; set FERMIX1_BIN or FERMIX_STAGE1_BIN")


def _find_cc() -> str:
    env_cc = os.environ.get("CC")
    if env_cc:
        return env_cc
    for candidate in ("gcc", "clang"):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("No C compiler found; set CC")


def _runnable_examples() -> list[Path]:
    return sorted(
        p for p in EXAMPLES_DIR.glob("*.fmx") if p.name not in EXCLUDED_EXAMPLES
    )


class TestCStdMatrixEmission(unittest.TestCase):
    """Verify strict -pedantic-errors -Wall -Wextra parity across C23, C11, and C99."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix1 = _find_fermix1()
        cls.cc = _find_cc()
        cls.examples = _runnable_examples()
        if not cls.examples:
            raise RuntimeError(f"No runnable examples found in {EXAMPLES_DIR}")

    def _check_standard(self, c_std: str) -> None:
        failures: list[str] = []
        with tempfile.TemporaryDirectory(prefix=f"fmx_cstd_{c_std}_") as tmp:
            tmp_dir = Path(tmp)
            for ex in self.examples:
                out_c = tmp_dir / f"{ex.stem}_{c_std}.c"
                emit_proc = subprocess.run(
                    [str(self.fermix1), "emit", f"--c-std={c_std}", str(ex), str(out_c)],
                    capture_output=True,
                    text=True,
                )
                if emit_proc.returncode != 0:
                    failures.append(f"[EMIT] {ex.name}: {emit_proc.stderr.strip()}")
                    continue
                cc_proc = subprocess.run(
                    [
                        self.cc,
                        "-pipe",
                        f"-std={c_std}",
                        "-pedantic-errors",
                        "-Wall",
                        "-Wextra",
                        "-fsyntax-only",
                        f"-I{RUNTIME_DIR}",
                        str(out_c),
                    ],
                    capture_output=True,
                    text=True,
                )
                if cc_proc.returncode != 0:
                    failures.append(f"[CC {c_std}] {ex.name}:\n{cc_proc.stderr.strip()}")
        self.assertEqual(
            failures,
            [],
            f"{len(failures)}/{len(self.examples)} examples failed under {c_std}:\n"
            + "\n---\n".join(failures),
        )

    def test_examples_c23_pedantic(self) -> None:
        self._check_standard("c23")

    def test_examples_c11_pedantic(self) -> None:
        self._check_standard("c11")

    def test_examples_c99_pedantic(self) -> None:
        self._check_standard("c99")


if __name__ == "__main__":
    unittest.main()
