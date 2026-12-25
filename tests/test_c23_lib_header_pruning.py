"""Unit tests for Issue #538: --lib .c/.h macro deduplication, on-demand
public .h pruning, and Slice[T] parameter naming parity.

Covers:
1. Minimal scalar/struct `--lib` export: `.h` omits `<stdatomic.h>` lock-free
   assertions, `fmx_str_t` (+ its 4 `_Static_assert`s), `FmxClosure`, VWT, and
   PWT; `.c` does not re-emit prelude macros already defined by `.h`.
2. Library profile `--lib` export: `.c` also deduplicates `FMX_TRAP_*` macros
   already provided by `.h`.
3. Exported `Slice[T]` function: `.h` and `.c` parameter lists match verbatim
   (no `data_ptr` vs `data` drift).
4. Exported `str` and closure `--lib` exports: required `fmx_str_t` (+ 4
   `_Static_assert`s), `FmxClosure`, and `<stdatomic.h>` lock-free assertions
   are retained.
5. Every generated `.h`/`.c` pair compiles cleanly under `-std=c23 -O2 -Wall
   -Wextra -Werror` (and executes a C23 consumer harness for Slice[T] parity).
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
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


MINIMAL_SCALAR_FMX = """\
module min_scalar;

@repr(C)
pub struct Pair {
    a: i32,
    b: i32,
}

@export("C")
pub fn add_pair(p: Pair, k: i32) -> i32 {
    return p.a + p.b + k;
}

@export("C")
pub fn mul_u32(x: u32, y: u32) -> u32 {
    return x * y;
}
"""

SLICE_PARITY_FMX = """\
module slice_parity;

@export("C")
pub fn sum_bytes(data: Slice[u8], seed: i32) -> i32 {
    if data.len == 0 {
        return seed;
    }
    return (data[0] as i32) + (data.len as i32) + seed;
}

@export("C")
pub fn fill_first(inout out: Slice[u8], val: u8) -> i32 {
    if out.len == 0 {
        return 0;
    }
    out[0] = val;
    return 1;
}
"""

STR_CLOSURE_FMX = """\
module str_closure;

pub type Transform = fn(i32) -> i32;

@export("C")
pub fn str_passthrough(s: str) -> str {
    return s;
}

@export("C")
pub fn apply_transform(f: Transform, x: i32) -> Transform {
    let _y: i32 = x;
    return f;
}
"""

SHARED_HEADER_MACROS = (
    "#define FMX_RESTRICT",
    "#define FMX_EXPORT",
    "#define FMX_HIDDEN",
    "#define FMX_WEAK",
    "#define FMX_MAYBE_UNUSED",
    "#define FMX_NORETURN",
)

TRAP_HEADER_MACROS = (
    "#define FMX_TRAP_OOB",
    "#define FMX_TRAP_CONTRACT",
    "#define FMX_TRAP_UNREACHABLE",
    "#define FMX_TRAP_AUDIT",
    "#define FMX_TRAP_ARITH",
    "#define FMX_TRAP_DECLARED",
)


def _extract_fn_params(text: str, fn_name: str, is_header: bool) -> str:
    end_tok = ";" if is_header else "{"
    pat = re.compile(rf"\b{re.escape(fn_name)}\s*\(([^)]*)\)\s*{re.escape(end_tok)}")
    m = pat.search(text)
    if not m:
        raise AssertionError(f"Could not find {fn_name} signature in {'header' if is_header else 'source'}:\n{text}")
    return re.sub(r"\s+", " ", m.group(1).strip())


class TestC23LibHeaderPruning(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_lib_prune_")
        cls.work = Path(cls._tmpdir.name)
        cls.fermix = _resolve_stage1(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _emit_lib(self, stem: str, source: str, extra_args: tuple[str, ...] = ()) -> tuple[Path, Path, str, str]:
        src_path = self.work / f"{stem}.fmx"
        prefix = self.work / stem
        h_path = self.work / f"{stem}.h"
        c_path = self.work / f"{stem}.c"
        src_path.write_text(source, encoding="utf-8")

        res = subprocess.run(
            [str(self.fermix), "emit", "--lib", *extra_args, str(src_path), str(prefix)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, msg=f"emit --lib failed for {stem}:\n{res.stderr}\n{res.stdout}")
        return h_path, c_path, h_path.read_text(encoding="utf-8"), c_path.read_text(encoding="utf-8")

    def _compile_lib_obj(self, stem: str, c_path: Path) -> Path:
        obj_path = self.work / f"{stem}.o"
        comp = subprocess.run(
            [
                CC,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                f"-I{RUNTIME_INC}",
                "-c",
                str(c_path),
                "-o",
                str(obj_path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(comp.returncode, 0, msg=f"GCC -Werror failed for {stem}.c:\n{comp.stderr}")
        return obj_path

    def test_minimal_scalar_struct_prunes_header_and_dedups_c_macros(self) -> None:
        h_path, c_path, h_text, c_text = self._emit_lib("min_scalar", MINIMAL_SCALAR_FMX)
        self.assertIn(f'#include "{h_path.name}"', c_text)

        # Public .h omits unused heavyweight sections.
        for omitted in (
            "<stdatomic.h>",
            "ATOMIC_POINTER_LOCK_FREE",
            "FMX_STR_T_DEFINED",
            "typedef struct fmx_str_t",
            "FMX_CLOSURE_DEFINED",
            "FmxClosure",
            "fermix_vwt_t",
            "FmxPwtHeader",
        ):
            self.assertNotIn(omitted, h_text, f"Minimal scalar header unexpectedly emitted {omitted!r}")

        # Companion .c does not re-emit macros already defined by .h.
        for macro_def in SHARED_HEADER_MACROS:
            self.assertNotIn(macro_def, c_text, f"Companion .c duplicated header macro {macro_def!r}")

        self._compile_lib_obj("min_scalar", c_path)

    def test_library_profile_dedups_trap_macros_in_c(self) -> None:
        _h_path, c_path, h_text, c_text = self._emit_lib(
            "slice_lib_prof", SLICE_PARITY_FMX, extra_args=("--profile=library",)
        )
        for macro_def in (*SHARED_HEADER_MACROS, *TRAP_HEADER_MACROS):
            self.assertNotIn(macro_def, c_text, f"Library .c duplicated header macro {macro_def!r}")
        for required_h in ("FMX_TRAP_OOB", "FMX_TRAP_CONTRACT", "fermix_trap_code"):
            self.assertIn(required_h, h_text)

        self._compile_lib_obj("slice_lib_prof", c_path)

    def test_slice_param_names_match_between_h_and_c(self) -> None:
        h_path, c_path, h_text, c_text = self._emit_lib("slice_parity", SLICE_PARITY_FMX)
        self.assertNotIn("_ptr, size_t", h_text)

        for fn_name in ("sum_bytes", "fill_first"):
            h_params = _extract_fn_params(h_text, fn_name, is_header=True)
            c_params = _extract_fn_params(c_text, fn_name, is_header=False)
            self.assertEqual(h_params, c_params, f"Parameter mismatch for {fn_name}: .h={h_params!r} vs .c={c_params!r}")

        self._compile_lib_obj("slice_parity", c_path)

        # Link and run a strict C23 consumer against the generated .h/.c pair.
        consumer_c = self.work / "slice_parity_consumer.c"
        consumer_bin = self.work / "slice_parity_consumer"
        consumer_c.write_text(
            f'#include "{h_path.name}"\n'
            "#include <stdint.h>\n"
            "int main(void) {\n"
            "    uint8_t buf[3] = {10, 20, 30};\n"
            "    if (sum_bytes(buf, 3, 7) != 20) return 1;\n"
            "    if (fill_first(buf, 3, 99) != 1 || buf[0] != 99) return 2;\n"
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                CC,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                f"-I{RUNTIME_INC}",
                str(consumer_c),
                str(c_path),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(consumer_bin),
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        run_res = subprocess.run([str(consumer_bin)], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run_res.returncode, 0, msg=run_res.stderr)

    def test_str_and_closure_exports_retain_required_typedefs_and_assertions(self) -> None:
        _h_path, c_path, h_text, c_text = self._emit_lib("str_closure", STR_CLOSURE_FMX)

        for required in (
            "<stdatomic.h>",
            "ATOMIC_POINTER_LOCK_FREE == 2",
            "FMX_STR_T_DEFINED",
            "typedef struct fmx_str_t",
            'sizeof(fmx_str_t) == 2 * sizeof(size_t)',
            'offsetof(fmx_str_t, ptr) == 0',
            'offsetof(fmx_str_t, len) == sizeof(void *)',
            '_Alignof(fmx_str_t) == _Alignof(void *)',
            "FMX_CLOSURE_DEFINED",
            "typedef struct { FmxClosureFn fn; void *env; } FmxClosure;",
        ):
            self.assertIn(required, h_text, f"str/closure header missing required declaration {required!r}")

        for macro_def in SHARED_HEADER_MACROS:
            self.assertNotIn(macro_def, c_text, f"str/closure .c duplicated header macro {macro_def!r}")

        self._compile_lib_obj("str_closure", c_path)


if __name__ == "__main__":
    unittest.main()
