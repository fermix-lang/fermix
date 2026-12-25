"""Portability tests for exported Fermix C ABI headers:
1. MSVC ATOMIC_POINTER_LOCK_FREE == 1 compatibility under _MSC_VER while
   preserving strict ATOMIC_POINTER_LOCK_FREE == 2 on non-MSVC targets.
2. FMX_MAYBE_UNUSED hygiene on generated static PWT helpers so Clang and GCC
   compile headers with -Wall -Wextra -Werror without -Wunused-function errors.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
SAMPLE_ABI_SRC = ROOT / "bootstrap" / "stage1" / "tests" / "test_abi_v1_rc_contracts.fmx"
PWT_IFACE_SRC = ROOT / "examples" / "resilient_abi_upgrade" / "meter_pwt_v1_1.fmx"
CC = os.environ.get("CC", "gcc")


def _resolve_stage1(work: Path) -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        env_bin = os.environ.get(env_key)
        if env_bin and Path(env_bin).is_file():
            return Path(env_bin)

    seed_bin = work / "seed_fermix1"
    subprocess.run(
        [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(seed_bin)],
        cwd=ROOT,
        check=True,
    )
    return seed_bin


def _find_clang() -> str | None:
    return shutil.which("clang")


class TestAbiHeaderPortability(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_abi_hdr_")
        cls.work = Path(cls._tmpdir.name)
        cls.fermix = _resolve_stage1(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_msvc_atomic_pointer_lock_free_header_compile(self) -> None:
        hdr = self.work / "abi_contracts.h"
        res = subprocess.run(
            [str(self.fermix), "export-h", str(SAMPLE_ABI_SRC), "-o", str(hdr)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        hdr_text = hdr.read_text(encoding="utf-8")

        self.assertIn("#if defined(_MSC_VER)", hdr_text)
        self.assertIn("_Static_assert(ATOMIC_POINTER_LOCK_FREE >= 1,", hdr_text)
        self.assertIn("_Static_assert(ATOMIC_POINTER_LOCK_FREE == 2,", hdr_text)

        fake_inc = self.work / "fake_msvc_inc"
        fake_inc.mkdir(exist_ok=True)
        (fake_inc / "stdatomic.h").write_text(
            "#ifndef FMX_FAKE_STDATOMIC_H\n"
            "#define FMX_FAKE_STDATOMIC_H\n"
            "#define ATOMIC_POINTER_LOCK_FREE 1\n"
            "#endif\n",
            encoding="utf-8",
        )
        tu = self.work / "msvc_check.c"
        tu.write_text('#include "abi_contracts.h"\nint main(void) { return 0; }\n', encoding="utf-8")

        ok = subprocess.run(
            [
                CC,
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-D_MSC_VER=1939",
                f"-I{fake_inc}",
                f"-I{self.work}",
                "-c",
                str(tu),
                "-o",
                str(self.work / "msvc_check_ok.o"),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(ok.returncode, 0, msg=f"MSVC simulation failed:\n{ok.stderr}")

        strict = subprocess.run(
            [
                CC,
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{fake_inc}",
                f"-I{self.work}",
                "-c",
                str(tu),
                "-o",
                str(self.work / "msvc_check_fail.o"),
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(
            strict.returncode,
            0,
            msg="Non-MSVC target must reject ATOMIC_POINTER_LOCK_FREE == 1",
        )

    def test_unused_pwt_helpers_compile_clean_with_werror(self) -> None:
        hdr = self.work / "meter.h"

        res = subprocess.run(
            [str(self.fermix), "export-h", "--profile=freestanding", str(PWT_IFACE_SRC), "-o", str(hdr)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        hdr_text = hdr.read_text(encoding="utf-8")

        self.assertIn("#ifndef FMX_MAYBE_UNUSED", hdr_text)
        self.assertIn("[[maybe_unused]]", hdr_text)
        self.assertIn("__attribute__((unused))", hdr_text)
        self.assertIn("FMX_MAYBE_UNUSED static FMX_INLINE int fmx_pwt_header_is_valid(", hdr_text)
        self.assertIn("FMX_MAYBE_UNUSED static FMX_INLINE int fmx_pwt_validate_", hdr_text)
        self.assertIn("FMX_MAYBE_UNUSED static FMX_INLINE const FmxPwtHeader *fmx_pwt_bind_", hdr_text)
        self.assertRegex(hdr_text, re.compile(r"FMX_MAYBE_UNUSED static FMX_INLINE .+ fmx_pwt_default_"))
        self.assertRegex(hdr_text, re.compile(r"FMX_MAYBE_UNUSED static FMX_INLINE .+ fmx_pwt_call_"))

        tu = self.work / "unused_pwt.c"
        tu.write_text('#include "meter.h"\nint main(void) { return 0; }\n', encoding="utf-8")

        compilers = [(CC, "-std=c23"), (CC, "-std=c11")]
        clang = _find_clang()
        if clang is not None:
            compilers.append((clang, "-std=c11"))
            compilers.append((clang, "-std=c2x"))

        for cc_bin, std_flag in compilers:
            with self.subTest(compiler=cc_bin, std=std_flag):
                out_obj = self.work / f"pwt_{Path(cc_bin).name}_{std_flag.strip('-')}.o"
                comp = subprocess.run(
                    [
                        cc_bin,
                        std_flag,
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        f"-I{self.work}",
                        "-c",
                        str(tu),
                        "-o",
                        str(out_obj),
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    comp.returncode,
                    0,
                    msg=f"{cc_bin} {std_flag} failed:\n{comp.stderr}",
                )
                self.assertNotIn("unused-function", comp.stderr)


if __name__ == "__main__":
    unittest.main()
