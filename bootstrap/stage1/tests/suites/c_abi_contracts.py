#!/usr/bin/env python3
"""Regression tests for Issue #143 (C1-C5 C ABI stress fixes).

Covers:
  - C1: `export "C" fn ... -> ()` emits `void` consistently in both `.h` and `.c`.
  - C2: `emit --lib` keeps `pub resilient struct` opaque in `.h` and exports the
        namespaced `fmx_vwt_<mod>_<Type>` `.rodata` symbol + trampolines in `.c`/`.so`.
  - C3: `fermix check` rejects plain non-`frozen` internal `struct` passed or returned
        by value across `export "C"` with `E4001`, while allowing `frozen struct`,
        `inout`, and raw pointers.
  - C4: Freestanding `fermix_trap_code(uint32_t)` coexists cleanly with hosted
        `fermix_std.h` (`fermix_trap(const char *)`) in a single C23 TU and link.
  - C5: Multi-slice `min(a.len, b.len, out.len)` upper-bound propagation eliminates
        in-loop `fmx_idx_check` / `fermix_trap*` calls in C and `-O3` assembly,
        while soundly invalidating bounds if `n` is mutated or clamped in the wrong direction.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang"):
        if cand and shutil.which(cand):
            return cand
    raise RuntimeError("No C compiler (CC/gcc/clang) found on PATH")


def _build_stage1_compiler(work: Path, cc: str) -> Path:
    prebuilt = os.environ.get("FERMIX_STAGE1_BIN")
    if prebuilt and Path(prebuilt).is_file():
        return Path(prebuilt).resolve()
    exe = ".exe" if os.name == "nt" else ""
    compiler = work / f"fermix_stage1_143{exe}"
    seed = ROOT / "bootstrap" / "seed" / "fermix1.c"
    std_c = ROOT / "runtime" / "fermix_std.c"
    std_inc = ROOT / "runtime"
    subprocess.run(
        [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            str(seed),
            str(std_c),
            f"-I{std_inc}",
            *(["-pthread"] if os.name != "nt" else []),
            "-o",
            str(compiler),
        ],
        cwd=ROOT,
        check=True,
    )
    return compiler


class TestCAbiStressFixes143(unittest.TestCase):
    """End-to-end regression suite for Issue #143 (C1-C5)."""

    _tmp_ctx: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    compiler: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_ctx = tempfile.TemporaryDirectory(prefix="fermix_cabi_143_")
        cls.work = Path(cls._tmp_ctx.name)
        cls.cc = _find_cc()
        cls.compiler = _build_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_ctx.cleanup()

    def _run(self, cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            cmd,
            cwd=self.work,
            capture_output=True,
            text=True,
            check=check,
        )

    def test_c1_explicit_unit_return_emits_void_in_header_and_c(self) -> None:
        """C1: `export "C" fn ... -> ()` and omitted return both emit `void` in .h and .c."""
        fmx = self.work / "c1_unit_ret.fmx"
        fmx.write_text(
            "module c1_unit_ret;\n\n"
            'export "C" fn add_into_unit(inout dst: i64, delta: i64) -> () {\n'
            "    dst = dst + delta;\n"
            "}\n\n"
            'export "C" fn add_into_omitted(inout dst: i64, delta: i64) {\n'
            "    dst = dst + delta;\n"
            "}\n",
            encoding="utf-8",
        )
        prefix = self.work / "c1_lib"
        self._run([str(self.compiler), "emit", "--lib", str(fmx), str(prefix)])

        h_text = (self.work / "c1_lib.h").read_text(encoding="utf-8")
        c_text = (self.work / "c1_lib.c").read_text(encoding="utf-8")
        self.assertIn("FMX_EXPORT void add_into_unit(", h_text)
        self.assertIn("FMX_EXPORT void add_into_unit(", c_text)
        self.assertNotIn("int64_t add_into_unit(", c_text)
        self.assertIn("FMX_EXPORT void add_into_omitted(", h_text)
        self.assertIn("FMX_EXPORT void add_into_omitted(", c_text)

        host_c = self.work / "c1_host.c"
        host_c.write_text(
            '#include "c1_lib.h"\n'
            "#include <assert.h>\n"
            "int main(void) {\n"
            "    int64_t v = 10;\n"
            "    add_into_unit(&v, 32);\n"
            "    add_into_omitted(&v, 8);\n"
            "    assert(v == 50);\n"
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
        )
        host_bin = self.work / "c1_host"
        self._run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                str(host_c),
                str(self.work / "c1_lib.c"),
                "-o",
                str(host_bin),
            ]
        )
        self._run([str(host_bin)])

    def test_c2_emit_lib_resilient_header_opacity_and_vwt_export(self) -> None:
        """C2: `emit --lib` keeps `pub resilient struct` opaque in .h and exports VWT in .c/.so."""
        fmx = self.work / "c2_resilient.fmx"
        fmx.write_text(
            "module c2_resilient;\n\n"
            "pub resilient struct SecretBox {\n"
            "    pub secret_alpha: i64,\n"
            "    pub secret_beta: u64,\n"
            "}\n\n"
            'export "C" fn box_init(inout b: SecretBox, a: i64, c: u64) -> () {\n'
            "    b.secret_alpha = a;\n"
            "    b.secret_beta = c;\n"
            "}\n\n"
            'export "C" fn box_sum(inout b: SecretBox) -> i64 {\n'
            "    return b.secret_alpha + (b.secret_beta as i64);\n"
            "}\n",
            encoding="utf-8",
        )

        # Check both hosted and freestanding emit --lib
        for profile in ("hosted", "freestanding"):
            prefix = self.work / f"c2_{profile}"
            self._run(
                [
                    str(self.compiler),
                    "emit",
                    "--lib",
                    f"--profile={profile}",
                    str(fmx),
                    str(prefix),
                ]
            )
            h_text = (self.work / f"c2_{profile}.h").read_text(encoding="utf-8")
            c_text = (self.work / f"c2_{profile}.c").read_text(encoding="utf-8")

            # Header MUST be opaque and MUST NOT leak internal fields
            self.assertIn("typedef struct SecretBox SecretBox;", h_text)
            self.assertIn("extern const fermix_vwt_t fmx_vwt_c2_resilient_SecretBox;", h_text)
            self.assertNotIn("secret_alpha", h_text)
            self.assertNotIn("secret_beta", h_text)

            # .c MUST define private struct layout + exported VWT instance
            self.assertIn("struct SecretBox {", c_text)
            self.assertIn("FMX_EXPORT const fermix_vwt_t fmx_vwt_c2_resilient_SecretBox =", c_text)

        # Build shared library from hosted emit --lib .c and verify exported VWT symbol via nm -D
        so_path = self.work / "libc2_resilient.so"
        self._run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-shared",
                "-fPIC",
                f"-I{self.work}",
                str(self.work / "c2_hosted.c"),
                "-o",
                str(so_path),
            ]
        )
        nm_bin = shutil.which("nm")
        if nm_bin:
            nm_proc = self._run([nm_bin, "-D", str(so_path)])
            self.assertIn("fmx_vwt_c2_resilient_SecretBox", nm_proc.stdout)

        # Emit export-h separately and link an external C23 consumer against libc2_resilient.so
        exp_h = self.work / "c2_export.h"
        self._run([str(self.compiler), "export-h", str(fmx), "-o", str(exp_h)])
        consumer_c = self.work / "c2_consumer.c"
        consumer_c.write_text(
            '#include "c2_export.h"\n'
            "#include <assert.h>\n"
            "#include <stdlib.h>\n"
            "int main(void) {\n"
            "    const fermix_vwt_t *vwt = &fmx_vwt_c2_resilient_SecretBox;\n"
            "    assert(vwt->header.abi_magic == FERMIX_VWT_MAGIC);\n"
            "    assert(vwt->header.abi_major == FERMIX_ABI_MAJOR);\n"
            "    assert(vwt->header.struct_bytes >= (uint32_t)sizeof(fermix_vwt_t));\n"
            "    assert(vwt->_pad0 == 0U && vwt->_pad1 == 0U);\n"
            "    assert(vwt->reserved[0] == 0U && vwt->reserved[1] == 0U);\n"
            "    assert(vwt->size >= 16u);\n"
            "    assert(vwt->init_default != NULL);\n"
            "    assert(vwt->destroy != NULL);\n"
            "    uint8_t *buf = (uint8_t *)malloc((size_t)vwt->size);\n"
            "    assert(buf != NULL);\n"
            "    vwt->init_default(buf);\n"
            "    SecretBox *b = (SecretBox *)buf;\n"
            "    box_init(b, 19, 23u);\n"
            "    assert(box_sum(b) == 42);\n"
            "    vwt->destroy(buf);\n"
            "    free(buf);\n"
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
        )
        consumer_bin = self.work / "c2_consumer"
        self._run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                str(consumer_c),
                str(so_path),
                f"-Wl,-rpath,{self.work}",
                "-o",
                str(consumer_bin),
            ]
        )
        self._run([str(consumer_bin)])

    def test_c3_e4001_rejects_plain_internal_struct_by_value(self) -> None:
        """C3: Plain non-`frozen` structs by value across `export "C"` fail with E4001."""
        neg_cases = [
            (
                "param",
                "module c3_neg_param;\n"
                "struct InternalOnly { x: i64, }\n"
                'export "C" fn bad_param(v: InternalOnly) -> i64 { return v.x; }\n',
            ),
            (
                "ret",
                "module c3_neg_ret;\n"
                "struct InternalOnly { x: i64, }\n"
                'export "C" fn bad_ret() -> InternalOnly { return InternalOnly.{ x: 1 }; }\n',
            ),
            (
                "pub_non_frozen",
                "module c3_neg_pub;\n"
                "pub struct PubNonFrozen { x: i64, }\n"
                'export "C" fn bad_pub(v: PubNonFrozen) -> i64 { return v.x; }\n',
            ),
            (
                "fallible_err",
                "module c3_neg_err;\n"
                "struct InternalErr { code: i32, }\n"
                'export "C" fn bad_err() -> i64 ! InternalErr { fail InternalErr.{ code: 1 }; }\n',
            ),
        ]
        for label, src_text in neg_cases:
            fmx = self.work / f"c3_neg_{label}.fmx"
            fmx.write_text(src_text, encoding="utf-8")
            proc = self._run([str(self.compiler), "check", str(fmx)], check=False)
            combined = proc.stdout + proc.stderr
            self.assertNotEqual(proc.returncode, 0, f"Expected failure for {label}: {combined}")
            self.assertIn("E4001", combined, f"Expected E4001 for {label}: {combined}")

        # Positive: frozen struct by value + internal struct via inout / pointer MUST pass
        pos_fmx = self.work / "c3_pos.fmx"
        pos_fmx.write_text(
            "module c3_pos;\n"
            "pub frozen struct FrozenPair { pub a: i64, pub b: i64, }\n"
            "struct InternalOnly { x: i64, }\n"
            'export "C" fn good_frozen(p: FrozenPair) -> FrozenPair {\n'
            "    return FrozenPair.{ a: p.a + 1, b: p.b + 2 };\n"
            "}\n"
            'export "C" fn good_inout(inout v: InternalOnly) -> i64 {\n'
            "    v.x = v.x + 1;\n"
            "    return v.x;\n"
            "}\n"
            'export "C" fn good_ptr(p: *InternalOnly) -> i64 {\n'
            "    if p == 0 { return 0; }\n"
            "    return 1;\n"
            "}\n",
            encoding="utf-8",
        )
        pos_proc = self._run([str(self.compiler), "check", str(pos_fmx)], check=False)
        self.assertEqual(
            pos_proc.returncode,
            0,
            f"Expected clean check for frozen/inout/ptr: {pos_proc.stdout + pos_proc.stderr}",
        )

    def test_c4_freestanding_trap_code_coexists_with_fermix_std_h(self) -> None:
        """C4: Freestanding `fermix_trap_code(uint32_t)` compiles and links with `fermix_std.h`."""
        fmx = self.work / "c4_free.fmx"
        fmx.write_text(
            "module c4_free;\n\n"
            'export "C" fn free_read_u8(buf: [u8], idx: usize) -> u8 {\n'
            "    return buf[idx];\n"
            "}\n",
            encoding="utf-8",
        )
        prefix = self.work / "c4_free_lib"
        self._run(
            [
                str(self.compiler),
                "emit",
                "--lib",
                "--profile=freestanding",
                str(fmx),
                str(prefix),
            ]
        )
        h_text = (self.work / "c4_free_lib.h").read_text(encoding="utf-8")
        c_text = (self.work / "c4_free_lib.c").read_text(encoding="utf-8")
        self.assertIn("FMX_NORETURN void fermix_trap_code(uint32_t trap_code);", h_text)
        self.assertNotIn("fermix_trap(", h_text)
        self.assertIn("fermix_trap_code(", c_text)

        # Single C23 TU including BOTH fermix_std.h AND c4_free_lib.h, linked with both .c files
        mixed_c = self.work / "c4_mixed_host.c"
        mixed_c.write_text(
            '#include "fermix_std.h"\n'
            '#include "c4_free_lib.h"\n'
            "#include <assert.h>\n"
            "#include <setjmp.h>\n"
            "static jmp_buf g_trap_env;\n"
            "static uint32_t g_last_code = 0;\n"
            "FMX_NORETURN void fermix_trap_code(uint32_t trap_code) {\n"
            "    g_last_code = trap_code;\n"
            "    longjmp(g_trap_env, 1);\n"
            "}\n"
            "int main(void) {\n"
            "    FermixVecI64 v = fermix_vec_i64_new();\n"
            "    fermix_vec_i64_push(&v, 77);\n"
            "    assert(fermix_vec_i64_get(&v, 0) == 77);\n"
            "    fermix_vec_i64_free(&v);\n"
            "    const uint8_t data[3] = { 10, 20, 30 };\n"
            "    assert(free_read_u8(data, 3, 2) == 30);\n"
            "    if (setjmp(g_trap_env) == 0) {\n"
            "        (void)free_read_u8(data, 3, 9);\n"
            "        assert(0 && \"expected OOB trap\");\n"
            "    }\n"
            "    assert(g_last_code == FMX_TRAP_OOB);\n"
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
        )
        std_inc = ROOT / "runtime"
        std_c = std_inc / "fermix_std.c"
        mixed_bin = self.work / "c4_mixed_host"
        self._run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{std_inc}",
                f"-I{self.work}",
                str(mixed_c),
                str(self.work / "c4_free_lib.c"),
                str(std_c),
                *(["-pthread"] if os.name != "nt" else []),
                "-o",
                str(mixed_bin),
            ]
        )
        self._run([str(mixed_bin)])

    def test_c5_multi_slice_min_len_bce_and_soundness(self) -> None:
        """C5: Multi-slice `min` loop eliminates bounds checks in C & -O3 asm; mutations stay checked."""
        fmx = self.work / "c5_vec_add.fmx"
        fmx.write_text(
            "module c5_vec_add;\n\n"
            'export "C" fn cabi_vec_add_u32(a: [u32], b: [u32], inout out: [u32]) -> usize {\n'
            "    var n: usize = a.len;\n"
            "    if b.len < n { n = b.len; }\n"
            "    if out.len < n { n = out.len; }\n"
            "    var i: usize = 0;\n"
            "    while i < n {\n"
            "        out[i] = a[i] + b[i];\n"
            "        i = i + 1;\n"
            "    }\n"
            "    return n;\n"
            "}\n\n"
            'export "C" fn cabi_vec_add_for_u32(a: [u32], b: [u32], inout out: [u32]) -> usize {\n'
            "    var n: usize = a.len;\n"
            "    if n > b.len { n = b.len; }\n"
            "    if n >= out.len { n = out.len; }\n"
            "    for i in 0..n {\n"
            "        out[i] = a[i] + b[i];\n"
            "    }\n"
            "    return n;\n"
            "}\n\n"
            'export "C" fn unsound_mutated_n(a: [u32], b: [u32], inout out: [u32]) -> usize {\n'
            "    var n: usize = a.len;\n"
            "    if b.len < n { n = b.len; }\n"
            "    if out.len < n { n = out.len; }\n"
            "    n = n + 1;\n"
            "    var i: usize = 0;\n"
            "    while i < n {\n"
            "        out[i] = a[i] + b[i];\n"
            "        i = i + 1;\n"
            "    }\n"
            "    return n;\n"
            "}\n\n"
            'export "C" fn unsound_wrong_dir(a: [u32], b: [u32], inout out: [u32]) -> usize {\n'
            "    var n: usize = a.len;\n"
            "    if b.len > n { n = b.len; }\n"
            "    var i: usize = 0;\n"
            "    while i < n {\n"
            "        out[i] = a[i] + b[i];\n"
            "        i = i + 1;\n"
            "    }\n"
            "    return n;\n"
            "}\n",
            encoding="utf-8",
        )
        prefix = self.work / "c5_lib"
        self._run(
            [
                str(self.compiler),
                "emit",
                "--lib",
                "--profile=freestanding",
                str(fmx),
                str(prefix),
            ]
        )
        c_text = (self.work / "c5_lib.c").read_text(encoding="utf-8")

        def _extract_fn(name: str) -> str:
            m = re.search(rf"FMX_EXPORT\s+size_t\s+{name}\b.*?\n\}}\n", c_text, re.DOTALL)
            self.assertIsNotNone(m, f"Function {name} not found in emitted C")
            assert m is not None
            return m.group(0)

        # Positive functions: ZERO fmx_idx_check calls
        for pos_fn in ("cabi_vec_add_u32", "cabi_vec_add_for_u32"):
            body = _extract_fn(pos_fn)
            self.assertNotIn("fmx_idx_check(", body, f"Unexpected bounds check in {pos_fn}:\n{body}")

        # Negative soundness functions: MUST keep fmx_idx_check calls
        for neg_fn in ("unsound_mutated_n", "unsound_wrong_dir"):
            body = _extract_fn(neg_fn)
            self.assertIn("fmx_idx_check(", body, f"Missing soundness bounds check in {neg_fn}:\n{body}")

        # Compile with -O3 -S and verify ZERO trap calls in cabi_vec_add_u32 assembly
        asm_path = self.work / "c5_lib.s"
        self._run(
            [
                self.cc,
                "-std=c23",
                "-O3",
                "-S",
                f"-I{self.work}",
                str(self.work / "c5_lib.c"),
                "-o",
                str(asm_path),
            ]
        )
        asm_text = asm_path.read_text(encoding="utf-8")
        fn_asm_match = re.search(
            r"(?ms)^cabi_vec_add_u32:.*?^\s*\.size\s+cabi_vec_add_u32,",
            asm_text,
        )
        self.assertIsNotNone(fn_asm_match, "cabi_vec_add_u32 assembly block not found")
        assert fn_asm_match is not None
        fn_asm = fn_asm_match.group(0)
        trap_re = re.compile(
            r"(?m)^\s*(?:(?:call|jmp)[bwlq]?|bl|b)\s+[^\n#;]*\b(?:fermix_trap|fermix_trap_code|fmx_idx_check|abort)\b"
        )
        self.assertIsNone(
            trap_re.search(fn_asm),
            f"Found unexpected trap call in cabi_vec_add_u32 -O3 assembly:\n{fn_asm}",
        )

        # Runtime correctness test
        host_c = self.work / "c5_host.c"
        host_c.write_text(
            '#include "c5_lib.h"\n'
            "#include <assert.h>\n"
            "#include <stdlib.h>\n"
            "FMX_NORETURN void fermix_trap_code(uint32_t code) { (void)code; abort(); }\n"
            "int main(void) {\n"
            "    const uint32_t a[5] = { 1, 2, 3, 4, 5 };\n"
            "    const uint32_t b[3] = { 10, 20, 30 };\n"
            "    uint32_t out[4] = { 0, 0, 0, 99 };\n"
            "    size_t n = cabi_vec_add_u32(a, 5, b, 3, out, 4);\n"
            "    assert(n == 3);\n"
            "    assert(out[0] == 11 && out[1] == 22 && out[2] == 33 && out[3] == 99);\n"
            "    uint32_t out2[2] = { 0, 0 };\n"
            "    size_t n2 = cabi_vec_add_for_u32(a, 5, b, 3, out2, 2);\n"
            "    assert(n2 == 2);\n"
            "    assert(out2[0] == 11 && out2[1] == 22);\n"
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
        )
        host_bin = self.work / "c5_host"
        self._run(
            [
                self.cc,
                "-std=c23",
                "-O3",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                str(host_c),
                str(self.work / "c5_lib.c"),
                "-o",
                str(host_bin),
            ]
        )
        self._run([str(host_bin)])


if __name__ == "__main__":
    unittest.main()
