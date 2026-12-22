"""End-to-end tests for Stage-1 `--profile=library` and `--trap=hook`."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase, find_cc
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, find_cc

CC = find_cc()


class TestStage1LibraryTrapHook(Stage1TestCase):
    work_prefix = "fmx_trap_hook_"
    sample_fmx: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.sample_fmx = cls.work / "lib_sample.fmx"
        cls.sample_fmx.write_text(
            """\
pub fn get_elem(arr: [i64; 3], idx: i64) -> i64 {
    return arr[idx];
}

pub fn check_pos(x: i64) -> i64 {
    @assert(x > 0, "must be positive");
    return x;
}
""",
            encoding="utf-8",
        )

    def _emit(self, flags: list[str], out_name: str) -> Path:
        out_c = self.work / out_name
        self.run_fmx("emit", *flags, str(self.sample_fmx), str(out_c), check=True)
        return out_c

    def test_emitted_c_is_zero_stdio_and_flags_match(self) -> None:
        c_profile = self._emit(["--profile=library"], "lib_profile.c").read_text(encoding="utf-8")
        c_hook = self._emit(["--trap=hook"], "lib_hook.c").read_text(encoding="utf-8")
        self.assertEqual(c_profile, c_hook)

        for banned in (
            "#include <stdio.h>",
            "#include <stdlib.h>",
            "#include <string.h>",
            "fprintf",
            "fflush",
            "abort()",
            "g_fmx_trap_handler",
            "fmx_trap_dispatch",
            "fmx_trap_handler",
            "fmx_set_trap_handler",
        ):
            self.assertNotIn(banned, c_profile)
        self.assertIn("FMX_NORETURN void fermix_trap_code(uint32_t trap_code);", c_profile)
        self.assertIn(
            "#define FMX_TRAP(code) do { fermix_trap_code((uint32_t)(code)); for (;;) {} } while (0)",
            c_profile,
        )

    def test_default_emit_unchanged(self) -> None:
        c_default = self._emit([], "default.c").read_text(encoding="utf-8")
        self.assertIn("#include <stdio.h>", c_default)
        self.assertIn("fprintf(stderr", c_default)
        self.assertIn("fflush(stderr)", c_default)
        self.assertIn("abort();", c_default)
        self.assertNotIn("fmx_trap_dispatch", c_default)

    def test_invalid_trap_mode_rejected(self) -> None:
        proc = subprocess.run(
            [str(self.fermix1), "emit", "--trap=bogus", str(self.sample_fmx), str(self.work / "bad.c")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)

    def test_trap_hook_callback_catches_oob_and_contract_without_abort(self) -> None:
        prefix = self.work / "reg_lib"
        subprocess.run([str(self.fermix1), "emit", "--lib", "--profile=library", str(self.sample_fmx), str(prefix)], check=True)
        lib_c = self.work / "reg_lib.c"
        host_c = self.work / "reg_host.c"
        host_c.write_text(
            """\
#include "reg_lib.h"
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>

static jmp_buf g_jb;
static volatile int g_last_code = 0;

FMX_NORETURN void fermix_trap_code(uint32_t trap_code) {
    g_last_code = (int)trap_code;
    longjmp(g_jb, 1);
}

int main(void) {
    int64_t arr[3] = {10, 20, 30};

    if (get_elem(arr, 1) != 20) return 1;

    g_last_code = 0;
    if (setjmp(g_jb) == 0) {
        (void)get_elem(arr, 99);
        return 2; /* should have trapped */
    }
    if (g_last_code != 1) return 3; /* FMX_TRAP_OOB == 1 */

    g_last_code = 0;
    if (setjmp(g_jb) == 0) {
        (void)check_pos(-5);
        return 4; /* should have trapped */
    }
    if (g_last_code != 2) return 5; /* FMX_TRAP_CONTRACT == 2 */

    if (check_pos(7) != 7) return 6;
    printf("OK trap callback\\n");
    return 0;
}
""",
            encoding="utf-8",
        )
        exe = self.work / "reg_host"
        subprocess.run(
            [
                CC, "-std=c23", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined",
                f"-I{self.work}",
                str(lib_c), str(host_c), "-o", str(exe),
            ],
            check=True,
        )
        proc = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
        self.assertIn("OK trap callback", proc.stdout)

    def test_trap_hook_does_not_override_explicit_profile(self) -> None:
        for flags, expected in [
            (["--profile=freestanding", "--trap=hook"], "freestanding"),
            (["--profile=kernel", "--trap=hook"], "kernel"),
            (["--trap=hook", "--profile=kernel"], "kernel"),
        ]:
            out_c = self.work / f"prof_{expected}.c"
            subprocess.run(
                [str(self.fermix1), "emit", "--with-provenance", *flags, str(self.sample_fmx), str(out_c)],
                check=True,
            )
            first_line = out_c.read_text(encoding="utf-8").splitlines()[0]
            self.assertIn(f" profile={expected} ", first_line)
        kernel_c = (self.work / "prof_kernel.c").read_text(encoding="utf-8")
        # Kernel profiles still expose the single noreturn trap contract.
        self.assertIn("FMX_NORETURN void fermix_trap_code(uint32_t trap_code);", kernel_c)

    def test_emit_lib_pair_with_profile_library(self) -> None:
        prefix = self.work / "embed_mod"
        subprocess.run(
            [str(self.fermix1), "emit", "--lib", "--profile=library", str(self.sample_fmx), str(prefix)],
            check=True,
        )
        c_text = (self.work / "embed_mod.c").read_text(encoding="utf-8")
        h_text = (self.work / "embed_mod.h").read_text(encoding="utf-8")
        self.assertIn("FMX_NORETURN void fermix_trap_code(uint32_t trap_code);", h_text)
        self.assertIn("fermix_trap_code", c_text)
        self.assertNotIn("#include <stdio.h>", c_text)
        self.assertNotIn("#include <stdlib.h>", c_text)
        self.assertNotIn("#include <string.h>", c_text)
        self.assertNotIn("g_fmx_trap_handler", c_text)
        self.assertNotIn("fprintf", c_text)

    def test_library_profile_is_freestanding_and_emits_no_main_symbol(self) -> None:
        main_fmx = self.work / "lib_with_main.fmx"
        main_fmx.write_text(
            self.sample_fmx.read_text(encoding="utf-8")
            + "\nfn main() -> i32 {\n    return 0;\n}\n",
            encoding="utf-8",
        )
        prefix = self.work / "zero_main_lib"
        subprocess.run(
            [str(self.fermix1), "emit", "--lib", "--profile=library", str(main_fmx), str(prefix)],
            check=True,
        )
        c_text = (self.work / "zero_main_lib.c").read_text(encoding="utf-8")
        for banned in ("<stdio.h>", "<stdlib.h>", "<string.h>", "int main("):
            self.assertNotIn(banned, c_text)

        cc = self.cc
        include_dir = subprocess.run(
            [cc, "-print-file-name=include"], capture_output=True, text=True, check=True
        ).stdout.strip()
        obj = self.work / "zero_main_lib.o"
        subprocess.run(
            [
                cc,
                "-std=c11",
                "-ffreestanding",
                "-nostdinc",
                f"-I{include_dir}",
                "-c",
                str(self.work / "zero_main_lib.c"),
                "-o",
                str(obj),
            ],
            check=True,
        )
        nm = subprocess.run(["nm", "-g", str(obj)], capture_output=True, text=True, check=True)
        for line in nm.stdout.splitlines():
            parts = line.split()
            if parts and parts[-1] == "main":
                raise AssertionError(f"library profile emitted C main symbol: {line}")

    def test_freestanding_owned_closure_zero_malloc_and_c89_inline(self) -> None:
        src = self.work / "fs_ocl_nocap.fmx"
        src.write_text(
            "fn make_adder() -> sink fn(i64) -> i64 {\n"
            "    return sink fn(x: i64) -> i64 => x + 1;\n"
            "}\n",
            encoding="utf-8",
        )
        cc = self.cc
        include_dir = subprocess.run(
            [cc, "-print-file-name=include"], capture_output=True, text=True, check=True
        ).stdout.strip()
        for cstd in ("c89", "c99", "c23"):
            out_c = self.work / f"fs_ocl_nocap_{cstd}.c"
            self.run_fmx("emit", "--profile=freestanding", f"--c-std={cstd}", str(src), str(out_c), check=True)
            c_text = out_c.read_text(encoding="utf-8")
            self.assertNotIn("malloc(", c_text)
            self.assertNotIn("free(", c_text)
            self.assertNotIn("extern void *malloc", c_text)
            self.assertNotIn("extern void free", c_text)
            self.assertNotIn("static inline ", c_text)
            self.assertIn("static FMX_INLINE void __fmx_ocl_drop", c_text)
            flags = ["-std=c89", "-pedantic"] if cstd == "c89" else [f"-std={cstd}", "-Werror"]
            obj = self.work / f"fs_ocl_nocap_{cstd}.o"
            subprocess.run(
                [cc, *flags, "-Wall", "-Wextra", "-ffreestanding", "-nostdinc", f"-I{include_dir}", "-c", str(out_c), "-o", str(obj)],
                check=True,
            )
            nm = subprocess.run(["nm", str(obj)], capture_output=True, text=True, check=True)
            for line in nm.stdout.splitlines():
                parts = line.split()
                if parts and parts[-1] in ("malloc", "free"):
                    raise AssertionError(f"freestanding owned closure emitted heap symbol: {line}")

    def test_freestanding_capturing_owned_closure_rejected_without_malloc(self) -> None:
        src = self.work / "fs_ocl_cap.fmx"
        src.write_text(
            "fn make_adder_cap(k: i64) -> sink fn(i64) -> i64 using (Alloc) {\n"
            "    return sink fn(x: i64) -> i64 => x + k;\n"
            "}\n",
            encoding="utf-8",
        )
        out_c = self.work / "fs_ocl_cap_c23.c"
        self.run_fmx("emit", "--profile=freestanding", "--c-std=c23", str(src), str(out_c), check=True)
        c_text = out_c.read_text(encoding="utf-8")
        self.assertNotIn("malloc(", c_text)
        self.assertNotIn("free(", c_text)
        self.assertIn("unsupported under --profile=freestanding", c_text)
        proc = subprocess.run(
            [self.cc, "-std=c23", "-ffreestanding", "-nostdlib", "-c", str(out_c), "-o", str(self.work / "fs_ocl_cap_c23.o")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
