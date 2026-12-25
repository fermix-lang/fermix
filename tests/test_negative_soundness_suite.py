"""Mandatory-entry wrapper for the unified Stage-1 Negative Soundness Suite.

Builds the current pure-Fermix Stage-1 compiler from `bootstrap/stage1/fermix1.fmx`
using the frozen C23 seed, then runs the shared `negative_soundness` suite which
asserts raw(Mem) bypasses, CLI build/emit checker unification, and HIR CFG limit
overflows are all explicitly rejected across `check`, `emit`, and `build`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_ENTRY = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"

_SUITES_DIR = ROOT / "bootstrap" / "stage1" / "tests"
if str(_SUITES_DIR) not in sys.path:
    sys.path.insert(0, str(_SUITES_DIR))

from suites.negative_soundness import verify_negative_soundness_suite  # noqa: E402


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found on PATH (set CC or install gcc/clang)")


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _compile_c(cc: str, c_src: Path, out_bin: Path) -> None:
    common = [
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        str(c_src),
        str(RUNTIME_C),
        f"-I{RUNTIME_DIR}",
        *([] if os.name == "nt" else ["-pthread"]),
        "-o",
        str(out_bin),
    ]
    last_err = ""
    for std in ("c23", "c2x"):
        proc = _run([cc, f"-std={std}", *common])
        if proc.returncode == 0 and out_bin.is_file():
            return
        last_err = (proc.stderr or proc.stdout).strip()
    raise RuntimeError(f"Failed to compile {c_src.name} with {cc}: {last_err[:500]}")


def _build_current_stage1(work: Path, cc: str) -> Path:
    exe = ".exe" if os.name == "nt" else ""
    seed_bin = work / f"stage1_seed{exe}"
    _compile_c(cc, SEED_C, seed_bin)

    stage2_c = work / "stage2.c"
    proc = _run([str(seed_bin), "emit", str(STAGE1_ENTRY), str(stage2_c)])
    if proc.returncode != 0 or not stage2_c.is_file():
        raise RuntimeError(
            f"Seed failed to emit current Stage-1 sources (rc={proc.returncode}):\n"
            f"{proc.stdout}\n{proc.stderr}"
        )

    stage2_bin = work / f"stage1_current{exe}"
    _compile_c(cc, stage2_c, stage2_bin)
    return stage2_bin


def _resolve_env_stage1() -> Path | None:
    raw = os.environ.get("FERMIX1_BIN")
    if not raw:
        return None
    cand = Path(raw)
    if cand.is_file() and os.access(cand, os.X_OK):
        return cand
    return None


class NegativeSoundnessSuiteTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fermix_negative_soundness_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()
        env_bin = _resolve_env_stage1()
        if env_bin is not None:
            cls.stage1 = env_bin
        else:
            if not SEED_C.is_file():
                raise RuntimeError(f"Missing Stage-1 seed source: {SEED_C}")
            cls.stage1 = _build_current_stage1(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def test_negative_soundness_suite(self) -> None:
        exe_suffix = ".exe" if os.name == "nt" else ""
        verify_negative_soundness_suite(
            self.stage1,
            ROOT,
            self.work,
            os.environ.copy(),
            self.cc,
            exe_suffix,
        )


if __name__ == "__main__":
    unittest.main()
