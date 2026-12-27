"""Regression tests for C23 dead-prelude pruning (#514).

Verifies that the stage-1 compiler emits MMIO/volatile (`FMX_DEFINE_VOLATILE_RW`),
arithmetic (`emit_arith_helpers`), bounds-check (`fmx_idx_check`), and base closure
(`FmxClosure`) preamble helpers on demand instead of unconditionally, while still
emitting every required helper when referenced and compiling/running cleanly under
strict `gcc -std=c23 -O2 -Wall -Wextra -Werror`.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_SRC = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
CC = os.environ.get("CC", "gcc")

PURE_LOGIC_FMX = """module pure_logic;

pub fn pick_max(a: i64, b: i64) -> i64 {
    if a >= b {
        return a;
    }
    return b;
}

pub fn clamp_bool(x: i64, lo: i64, hi: i64) -> bool {
    return x >= lo && x <= hi;
}

pub fn main() -> i64 {
    let m: i64 = pick_max(12, 42);
    if clamp_bool(m, 10, 50) {
        return 0;
    }
    return 1;
}
"""

VOLATILE_FMX = """module vol_pos;

fn rw_reg(addr: usize) -> u32 using (Mem) {
    raw(Mem) {
        @volatile_write.[u32](addr, 7);
        return @volatile_read.[u32](addr);
    }
}

pub fn main() -> i64 using (Mem) {
    var reg: u32 = 0;
    if reg == 0 {
        return 0;
    }
    let got: u32 = rw_reg(0);
    if got == 7 {
        return 0;
    }
    return 1;
}
"""

ARITH_INTRINSIC_FMX = """module arith_pos;

pub fn main() -> i64 {
    let a: u32 = 4294967295;
    let b: u32 = @wrap_add(a, 2);
    let c: u32 = @sat_add(a, 5);
    if b == 1 && c == 4294967295 {
        return 0;
    }
    return 1;
}
"""

ARITH_OP_FMX = """module arith_op_pos;

pub fn add_pair(a: i64, b: i64) -> i64 {
    return a + b;
}

pub fn main() -> i64 {
    if add_pair(19, 23) == 42 {
        return 0;
    }
    return 1;
}
"""

IDX_CHECK_FMX = """module idx_pos;

pub fn get_at(xs: [i64], i: i64) -> i64 {
    return xs[i];
}

pub fn main() -> i64 {
    let arr: [i64; 2] = [10, 20];
    if get_at(arr, 0) == 10 && get_at(arr, 1) == 20 {
        return 0;
    }
    return 1;
}
"""

CLOSURE_FMX = """module closure_pos;

fn apply(f: fn(i64) -> i64, x: i64) -> i64 {
    return f(x);
}

pub fn main() -> i64 {
    let inc = fn(v: i64) -> i64 { return v; };
    if apply(inc, 7) == 7 {
        return 0;
    }
    return 1;
}
"""


BCE_SLICE_NEG_LIT_FMX = """module bce_parse;

pub fn parse_magic(buf: [u8]) -> i64 {
    if buf.len < 2 {
        return -1;
    }
    if buf[0] == 70 && buf[1] == 77 {
        return 0;
    }
    return -2;
}

pub fn main() -> i64 {
    let data: [u8; 2] = [70, 77];
    return parse_magic(data);
}
"""

STRING_LITERAL_NOISE_FMX = """module str_noise;

pub fn main() -> i64 {
    let _msg: str = "printf malloc memcpy FMX_TRAP FMX_PACKED FMX_INTERRUPT fmx_copy_raw";
    return 0;
}
"""

ATTR_DEMAND_FMX = """module attr_pos;

@packed
struct WireHdr {
    tag: u8,
    len: u16,
}

@weak
@used
@link_name("fmx_attr_custom_sym")
pub fn attr_sym() -> i64 {
    return 0;
}

pub fn main() -> i64 {
    let h: WireHdr = WireHdr.{ tag: 1, len: 2 };
    if h.tag == 1 {
        return attr_sym();
    }
    return 1;
}
"""

UNUSED_PORTABLE_MACROS = (
    "FMX_INTERRUPT",
    "FMX_PACKED",
    "FMX_NAKED",
    "FMX_MS_ABI",
    "FMX_USED",
    "FMX_WEAK",
    "FMX_FLATTEN",
    "FMX_LINK_NAME",
    "FMX_NORETURN",
    "FMX_HIDDEN",
    "FMX_ALIGNOF",
    "FMX_LIKELY",
    "FMX_UNLIKELY",
    "FMX_TRAP",
    "FMX_UNREACHABLE",
    "FMX_AUTO",
    "fmx_copy_raw",
)

OPTIONAL_STDLIB_HEADERS = (
    "#include <stdio.h>",
    "#include <stdlib.h>",
    "#include <string.h>",
)


class C23DeadPreludePruningTest(unittest.TestCase):
    _tmpdir: tempfile.TemporaryDirectory[str] | None = None
    _stage1_bin: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        env_bin = os.environ.get("FERMIX_STAGE1_BIN")
        if env_bin and Path(env_bin).is_file():
            cls._stage1_bin = Path(env_bin)
            return

        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_dead_prelude_")
        tmp = Path(cls._tmpdir.name)
        s0_bin = tmp / "s0"
        s1_c = tmp / "s1.c"
        s1_bin = tmp / "s1"

        subprocess.run(
            [CC, "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(s0_bin)],
            check=True,
        )
        subprocess.run([str(s0_bin), str(STAGE1_SRC), str(s1_c)], check=True)
        subprocess.run(
            [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(s1_c), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(s1_bin)],
            check=True,
        )
        cls._stage1_bin = s1_bin

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._tmpdir is not None:
            cls._tmpdir.cleanup()

    def _emit_compile_run(
        self,
        name: str,
        source: str,
        emit_flags: tuple[str, ...] = (),
        cc_std: str = "-std=c23",
        compile_only: bool = False,
    ) -> str:
        assert self._stage1_bin is not None
        with tempfile.TemporaryDirectory(prefix=f"fmx_526_{name}_") as td:
            tmp = Path(td)
            src_path = tmp / f"{name}.fmx"
            c_path = tmp / f"{name}.c"
            out_path = tmp / (f"{name}.o" if compile_only else name)
            src_path.write_text(source, encoding="utf-8")

            subprocess.run(
                [str(self._stage1_bin), "emit", *emit_flags, str(src_path), str(c_path)],
                check=True,
            )
            c_text = c_path.read_text(encoding="utf-8")

            cc_cmd = [
                CC,
                cc_std,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{RUNTIME_INC}",
            ]
            if compile_only:
                cc_cmd.extend(["-c", str(c_path), "-o", str(out_path)])
            else:
                cc_cmd.extend([str(c_path), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(out_path)])
            subprocess.run(cc_cmd, check=True)
            if not compile_only:
                run = subprocess.run([str(out_path)], check=False)
                self.assertEqual(run.returncode, 0, f"{name} exited with {run.returncode}")
            return c_text

    def test_pure_logic_omits_unused_prelude_helpers(self) -> None:
        c_text = self._emit_compile_run("pure_logic", PURE_LOGIC_FMX)
        line_count = len(c_text.splitlines())
        print(f"[#526 metric] pure_logic.c lines={line_count}")
        self.assertLess(line_count, 45, f"Expected pure_logic.c < 45 lines, got {line_count}:\n{c_text}")
        for needle in (
            "FMX_DEFINE_VOLATILE_RW",
            "FMX_MMIO_BARRIER",
            "FMX_DEF_U_ARITH",
            "FMX_DEF_I_ARITH",
            "fmx_idx_check",
            "FmxClosure",
            *UNUSED_PORTABLE_MACROS,
            *OPTIONAL_STDLIB_HEADERS,
        ):
            self.assertNotIn(needle, c_text)

    def test_bce_slice_parser_with_negative_literals_under_45_lines(self) -> None:
        c_text = self._emit_compile_run("bce_parse", BCE_SLICE_NEG_LIT_FMX)
        line_count = len(c_text.splitlines())
        print(f"[#526 metric] bce_parse.c lines={line_count}")
        self.assertLess(line_count, 45, f"Expected bce_parse.c < 45 lines, got {line_count}:\n{c_text}")
        for needle in (
            "FMX_DEF_U_ARITH",
            "FMX_DEF_I_ARITH",
            "fmx_idx_check",
            "FMX_DEFINE_VOLATILE_RW",
            "FmxClosure",
            *UNUSED_PORTABLE_MACROS,
            *OPTIONAL_STDLIB_HEADERS,
        ):
            self.assertNotIn(needle, c_text)

    def test_string_literals_do_not_trigger_unused_headers_or_macros(self) -> None:
        c_text = self._emit_compile_run("str_noise", STRING_LITERAL_NOISE_FMX)
        line_count = len(c_text.splitlines())
        print(f"[#526 metric] str_noise.c lines={line_count}")
        self.assertLess(line_count, 45, f"Expected str_noise.c < 45 lines, got {line_count}:\n{c_text}")
        for needle in (
            "#include <stdio.h>",
            "#include <stdlib.h>",
            "#include <string.h>",
            "#define FMX_TRAP",
            "#define FMX_PACKED",
            "#define FMX_INTERRUPT",
            "void fmx_copy_raw(",
        ):
            self.assertNotIn(needle, c_text)

    def test_attributes_emitted_only_when_referenced(self) -> None:
        c_text = self._emit_compile_run("attr_pos", ATTR_DEMAND_FMX)
        for required in ("#define FMX_PACKED", "#define FMX_WEAK", "#define FMX_USED", "#define FMX_LINK_NAME"):
            self.assertIn(required, c_text)
        for omitted in (
            "#define FMX_INTERRUPT",
            "#define FMX_NAKED",
            "#define FMX_MS_ABI",
            "#define FMX_FLATTEN",
            "#define FMX_DEF_U_ARITH",
            "#define FMX_DEF_I_ARITH",
            "#define FMX_TRAP",
            "#include <stdio.h>",
            "#include <stdlib.h>",
            "#include <string.h>",
        ):
            self.assertNotIn(omitted, c_text)

    def test_volatile_mmio_emits_volatile_rw_helpers_only(self) -> None:
        c_text = self._emit_compile_run("vol_pos", VOLATILE_FMX)
        self.assertIn("FMX_MMIO_BARRIER", c_text)
        self.assertIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertIn("#define FMX_UNLIKELY", c_text)
        self.assertIn("#define FMX_TRAP", c_text)
        self.assertIn("#define FMX_TRAP_CONTRACT", c_text)
        self.assertNotIn("FMX_DEF_U_ARITH", c_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c_text)
        self.assertNotIn("FmxClosure", c_text)
        self.assertNotIn("#define FMX_INTERRUPT", c_text)
        self.assertNotIn("#define FMX_NAKED", c_text)

    def test_arith_intrinsics_emit_arith_helpers(self) -> None:
        c_text = self._emit_compile_run("arith_pos", ARITH_INTRINSIC_FMX)
        self.assertIn("fmx_sat_add_u32", c_text)
        self.assertNotIn("FMX_DEF_U_ARITH", c_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c_text)
        self.assertNotIn("fmx_sat_add_u8", c_text)
        self.assertNotIn("fmx_sat_add_i16", c_text)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("fmx_idx_check", c_text)
        self.assertNotIn("FmxClosure", c_text)
        self.assertNotIn("#define FMX_INTERRUPT", c_text)

    def test_ordinary_arith_op_emits_arith_helpers(self) -> None:
        c_text = self._emit_compile_run("arith_op_pos", ARITH_OP_FMX)
        self.assertIn("fmx_wrap_add_i64", c_text)
        self.assertIn("fmx_from_u_i64", c_text)
        self.assertNotIn("FMX_DEF_U_ARITH", c_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c_text)
        self.assertNotIn("fmx_wrap_add_u8", c_text)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("FmxClosure", c_text)

    def test_slice_indexing_emits_idx_check_helper(self) -> None:
        c_text = self._emit_compile_run("idx_pos", IDX_CHECK_FMX)
        self.assertIn("fmx_idx_check", c_text)
        self.assertIn("#define FMX_UNLIKELY", c_text)
        self.assertIn("#define FMX_TRAP_OOB", c_text)
        self.assertIn("#define FMX_INLINE", c_text)
        self.assertIn("#define FMX_MAYBE_UNUSED", c_text)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("FmxClosure", c_text)
        self.assertNotIn("#define FMX_PACKED", c_text)

    def test_closure_emits_fmx_closure_typedef(self) -> None:
        c_text = self._emit_compile_run("closure_pos", CLOSURE_FMX)
        self.assertNotIn("FmxClosureFn", c_text)
        self.assertIn("typedef struct { uintptr_t fn; void *env; } FmxClosure;", c_text)
        self.assertIn("FmxClosure", c_text)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("#define FMX_PACKED", c_text)

    def test_c89_freestanding_and_library_modes(self) -> None:
        c89_text = self._emit_compile_run(
            "pure_c89",
            PURE_LOGIC_FMX,
            emit_flags=("--c-std=c89",),
            cc_std="-std=c89",
            compile_only=True,
        )
        self.assertIn("fmx_bool", c89_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c89_text)
        self.assertNotIn("FMX_INTERRUPT", c89_text)

        fs_text = self._emit_compile_run(
            "bce_fs",
            BCE_SLICE_NEG_LIT_FMX,
            emit_flags=("--profile=freestanding",),
            compile_only=True,
        )
        self.assertLess(len(fs_text.splitlines()), 45)
        for banned in (*OPTIONAL_STDLIB_HEADERS, "FMX_DEF_I_ARITH", "FMX_TRAP", "FMX_INTERRUPT"):
            self.assertNotIn(banned, fs_text)

        fs_idx = self._emit_compile_run(
            "idx_fs",
            IDX_CHECK_FMX,
            emit_flags=("--profile=freestanding",),
            compile_only=True,
        )
        self.assertIn("FMX_NORETURN void fermix_trap_code(uint32_t trap_code);", fs_idx)
        self.assertIn("#define FMX_NORETURN", fs_idx)
        for banned in OPTIONAL_STDLIB_HEADERS:
            self.assertNotIn(banned, fs_idx)

        assert self._stage1_bin is not None
        with tempfile.TemporaryDirectory(prefix="fmx_526_lib_") as td:
            tmp = Path(td)
            src_path = tmp / "lib_pure.fmx"
            prefix = tmp / "lib_pure"
            src_path.write_text(BCE_SLICE_NEG_LIT_FMX, encoding="utf-8")
            subprocess.run(
                [str(self._stage1_bin), "emit", "--lib", str(src_path), str(prefix)],
                check=True,
            )
            lib_c = (tmp / "lib_pure.c").read_text(encoding="utf-8")
            for banned in (*OPTIONAL_STDLIB_HEADERS, "FMX_DEF_I_ARITH", "FMX_TRAP", "FMX_INTERRUPT"):
                self.assertNotIn(banned, lib_c)
            for std in ("-std=c89", "-std=c99", "-std=c23"):
                subprocess.run(
                    [CC, std, "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(tmp / "lib_pure.c"), "-o", str(tmp / f"lib_pure_{std[5:]}.o")],
                    check=True,
                )

    def test_lib_mode_default_emits_portable_macro_guards_for_c89_c99_c23(self) -> None:
        assert self._stage1_bin is not None
        with tempfile.TemporaryDirectory(prefix="fmx_606_lib_") as td:
            tmp = Path(td)
            src_path = tmp / "lib_idx.fmx"
            prefix = tmp / "lib_idx"
            src_path.write_text(IDX_CHECK_FMX, encoding="utf-8")
            subprocess.run(
                [str(self._stage1_bin), "emit", "--lib", str(src_path), str(prefix)],
                check=True,
            )
            lib_c = (tmp / "lib_idx.c").read_text(encoding="utf-8")
            lib_h = (tmp / "lib_idx.h").read_text(encoding="utf-8")
            # Default `--lib` must remain hosted (not flipped to PROFILE_LIBRARY)
            self.assertIn("#include <stdlib.h>", lib_c)
            self.assertIn("#define FMX_TRAP(code)", lib_c)
            # Portable C89/C99 guards must be emitted in `--lib` output even without `--profile=library`
            self.assertIn(
                "#ifndef FMX_INLINE\n#if defined(__STDC_VERSION__) && (__STDC_VERSION__ >= 199901L)\n#define FMX_INLINE inline\n",
                lib_c,
            )
            self.assertNotIn("#ifndef FMX_INLINE\n#define FMX_INLINE inline\n#endif\n", lib_c)
            self.assertNotIn("#ifndef FMX_RESTRICT\n#define FMX_RESTRICT restrict\n#endif\n", lib_c)
            self.assertNotIn("#ifndef FMX_MAYBE_UNUSED\n#define FMX_MAYBE_UNUSED [[maybe_unused]]\n#endif\n", lib_c)
            self.assertIn(
                "#ifndef FMX_RESTRICT\n#if defined(__STDC_VERSION__) && (__STDC_VERSION__ >= 199901L)\n",
                lib_h,
            )
            self.assertIn(
                "#ifndef FMX_MAYBE_UNUSED\n#if defined(__STDC_VERSION__) && (__STDC_VERSION__ >= 202311L)\n",
                lib_h,
            )
            for std in ("-std=c89", "-std=c99", "-std=c23"):
                subprocess.run(
                    [
                        CC,
                        std,
                        "-O2",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        "-c",
                        str(tmp / "lib_idx.c"),
                        "-o",
                        str(tmp / f"lib_idx_{std[5:]}.o"),
                    ],
                    check=True,
                )


if __name__ == "__main__":
    unittest.main()
