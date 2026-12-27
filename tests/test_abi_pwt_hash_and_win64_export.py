"""Contract tests for PWT required-slot hashing, subscript witness slots, and Win64 FMX_EXPORT.

Verifies:
1. Required interface methods declared after a default method body remain included in
   the 256-bit PWT `interface_hash` (`export-h` and `emit-fmxi`), while additive trailing
   default methods leave `interface_hash` unchanged and match the `<module>::<Interface>`
   SHA-256 SSOT digest.
2. Non-`dyn` `--lib` PWT initializers emit 1:1 slots for both `subscript` (read and
   `inout` mutable) and `fn` members, compile cleanly under strict `-Wall -Wextra -Werror`,
   and dispatch correctly at runtime via `fmx_pwt_call_*`.
3. Both `export-h` (`abi_ir.fmx`) and standalone C emission (`emit_expr_types.fmx`) use
   the unified `_WIN32` tri-state `FMX_EXPORT` macro where static builds expand to empty.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        find_cc,
        resolve_stage1_compiler,
    )
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        find_cc,
        resolve_stage1_compiler,
    )
    from _stage1_harness import (
        REPO_ROOT as ROOT,
    )


def _extract_c_pwt_hash(header_text: str, macro_name: str) -> str:
    pat = re.compile(rf"#define\s+{re.escape(macro_name)}\s+\{{([^}}]+)\}}")
    m = pat.search(header_text)
    if not m:
        raise AssertionError(f"Missing {macro_name} in header:\n{header_text}")
    limbs = re.findall(r"0x([0-9a-fA-F]{16})", m.group(1))
    if len(limbs) != 4:
        raise AssertionError(f"Expected 4 64-bit limbs for {macro_name}, got {limbs}")
    return "0x" + "".join(limbs).lower()


def _extract_fmxi_pwt_hash(fmxi_text: str, symbol: str) -> str:
    pat = re.compile(rf"pwt\s+{re.escape(symbol)}\s+.*?hash=(0x[0-9a-fA-F]{{64}})")
    m = pat.search(fmxi_text)
    if not m:
        raise AssertionError(f"Missing hash for {symbol} in .fmxi:\n{fmxi_text}")
    return m.group(1).lower()


def _extract_fmx_export_block(text: str) -> str:
    marker = "#ifndef FMX_EXPORT"
    start = text.find(marker)
    if start < 0:
        raise AssertionError(f"Missing `{marker}` block in output")
    lines = text[start:].splitlines()
    depth = 0
    collected: list[str] = []
    for line in lines:
        collected.append(line)
        if line.startswith("#if"):
            depth += 1
        elif line.startswith("#endif"):
            depth -= 1
            if depth == 0:
                break
    return "\n".join(collected) + "\n"


SUBSCRIPT_AND_FN_LIB_FMX = """export module pwt_sub_fn_lib;

pub interface Grid {
    subscript(self, idx: usize) -> i64;
    fn sum(self) -> i64;
}

pub interface MutGrid {
    subscript(inout self, idx: usize) -> inout i64;
    fn total(self) -> i64;
}

pub struct Cells {
    a: i64,
    b: i64,
    c: i64,
}

impl Grid for Cells {
    subscript(self: Cells, idx: usize) -> i64 {
        if idx == 0 { yield self.a; }
        if idx == 1 { yield self.b; }
        yield self.c;
    }

    fn sum(self: Cells) -> i64 {
        return self.a + self.b + self.c;
    }
}

impl MutGrid for Cells {
    subscript(inout self: Cells, idx: usize) -> inout i64 {
        if idx == 0 { yield inout self.a; }
        if idx == 1 { yield inout self.b; }
        yield inout self.c;
    }

    fn total(self: Cells) -> i64 {
        return self.a + self.b + self.c;
    }
}

@export("C") pub fn grid_marker() -> i64 {
    return 77;
}
"""


class TestAbiPwtHashAndWin64Export(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_pwt_win64_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.fermix1 = resolve_stage1_compiler(cls.work, cc=cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _emit_pwt_hashes(self, stem: str, source: str, iface_sym: str) -> tuple[str, str]:
        fmx = self.work / f"{stem}.fmx"
        hdr = self.work / f"{stem}.h"
        fmxi = self.work / f"{stem}.fmxi"
        fmx.write_text(source, encoding="utf-8")

        subprocess.run(
            [str(self.fermix1), "export-h", str(fmx), "-o", str(hdr)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        subprocess.run(
            [str(self.fermix1), "emit-fmxi", str(fmx), "-o", str(fmxi)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        h_hash = _extract_c_pwt_hash(hdr.read_text(encoding="utf-8"), f"FMX_PWT_HASH_{iface_sym}")
        f_hash = _extract_fmxi_pwt_hash(fmxi.read_text(encoding="utf-8"), f"fmx_pwt_{iface_sym}")
        self.assertEqual(h_hash, f_hash)
        return h_hash, f_hash

    def test_required_slot_after_default_changes_interface_hash(self) -> None:
        base_v1 = """export module hash_demo;

pub interface Mixed {
    fn a(self) -> i64;
    fn b(self) -> i64 {
        return 1;
    }
    fn c(self, x: i32) -> i32;
}
"""
        mutated_c = """export module hash_demo;

pub interface Mixed {
    fn a(self) -> i64;
    fn b(self) -> i64 {
        return 1;
    }
    fn c(self, x: i64) -> i64;
}
"""
        additive_default = """export module hash_demo;

pub interface Mixed {
    fn a(self) -> i64;
    fn b(self) -> i64 {
        return 1;
    }
    fn c(self, x: i32) -> i32;
    fn d(self) -> i64 {
        return 2;
    }
}
"""
        h_base, _ = self._emit_pwt_hashes("hash_base", base_v1, "hash_demo_Mixed")
        h_mut, _ = self._emit_pwt_hashes("hash_mut", mutated_c, "hash_demo_Mixed")
        h_add, _ = self._emit_pwt_hashes("hash_add", additive_default, "hash_demo_Mixed")

        self.assertNotEqual(
            h_base,
            h_mut,
            "Changing required method `c` after default method `b` MUST change PWT interface_hash",
        )
        self.assertEqual(
            h_base,
            h_add,
            "Appending a trailing default method `d` MUST preserve PWT interface_hash",
        )

        # Verify exact SSOT preimage `<module>::<Interface>|<slot_idx>:<tokens> `
        # (single-module Stage-1 compiler has no `<pkg>::` prefix).
        expected_preimage = "hash_demo::Mixed|0:fn a ( self ) -> i64 |2:fn c ( self , x : i32 ) -> i32 "
        expected_hash = "0x" + hashlib.sha256(expected_preimage.encode("utf-8")).hexdigest()
        self.assertEqual(h_base, expected_hash)

    def test_lib_pwt_initializer_includes_subscript_and_fn_slots_and_dispatches(self) -> None:
        fmx = self.work / "pwt_sub_fn_lib.fmx"
        prefix = self.work / "pwt_sub_fn_lib"
        hdr = self.work / "pwt_sub_fn_lib.h"
        c_path = self.work / "pwt_sub_fn_lib.c"
        fmx.write_text(SUBSCRIPT_AND_FN_LIB_FMX, encoding="utf-8")

        subprocess.run(
            [str(self.fermix1), "emit", "--lib", fmx.name, prefix.name],
            cwd=self.work,
            capture_output=True,
            text=True,
            check=True,
        )
        h_text = hdr.read_text(encoding="utf-8")
        c_text = c_path.read_text(encoding="utf-8")

        self.assertIn("FMX_PWT_SLOTS_pwt_sub_fn_lib_Grid 2U", h_text)
        self.assertIn("FMX_PWT_SLOTS_pwt_sub_fn_lib_MutGrid 2U", h_text)
        self.assertIn("Grid_for_Cells___subscript", c_text)
        self.assertIn("Grid_for_Cells_sum", c_text)
        self.assertIn("MutGrid_for_Cells___subscript_mut", c_text)
        self.assertIn("MutGrid_for_Cells_total", c_text)
        # Ensure slot initializer order matches declaration order 1:1.
        idx_sub = c_text.find("Grid_for_Cells___subscript,")
        idx_sum = c_text.find("Grid_for_Cells_sum\n")
        self.assertTrue(0 < idx_sub < idx_sum, f"Misaligned Grid PWT initializer:\n{c_text}")
        idx_mut = c_text.find("MutGrid_for_Cells___subscript_mut,")
        idx_tot = c_text.find("MutGrid_for_Cells_total\n")
        self.assertTrue(0 < idx_mut < idx_tot, f"Misaligned MutGrid PWT initializer:\n{c_text}")

        consumer = self.work / "pwt_sub_fn_consumer.c"
        exe = self.work / f"pwt_sub_fn_consumer{EXE_SUFFIX}"
        consumer.write_text(
            f'#include "{hdr.name}"\n'
            "#include <stdint.h>\n"
            "typedef struct Cells { int64_t a; int64_t b; int64_t c; } Cells;\n"
            "int main(void) {\n"
            "    Cells cells = { 10, 20, 30 };\n"
            "    const FmxPwt_pwt_sub_fn_lib_Grid *pwt = fmx_get_pwt_pwt_sub_fn_lib_Grid_for_Cells();\n"
            "    const FmxPwt_pwt_sub_fn_lib_MutGrid *mpwt = fmx_get_pwt_pwt_sub_fn_lib_MutGrid_for_Cells();\n"
            "    if (!fmx_pwt_validate_pwt_sub_fn_lib_Grid(&pwt->header)) return 1;\n"
            "    if (!fmx_pwt_validate_pwt_sub_fn_lib_MutGrid(&mpwt->header)) return 2;\n"
            "    if (pwt->header.slot_count != 2U || mpwt->header.slot_count != 2U) return 3;\n"
            "    if (fmx_pwt_call_pwt_sub_fn_lib_Grid___subscript(&pwt->header, &cells, 1U) != 20) return 4;\n"
            "    int64_t *slot_ptr = fmx_pwt_call_pwt_sub_fn_lib_MutGrid___subscript_mut(&mpwt->header, &cells, 2U);\n"
            "    if (!slot_ptr || *slot_ptr != 30) return 5;\n"
            "    *slot_ptr = 70;\n"
            "    if (fmx_pwt_call_pwt_sub_fn_lib_Grid_sum(&pwt->header, &cells) != 100) return 6;\n"
            "    if (fmx_pwt_call_pwt_sub_fn_lib_MutGrid_total(&mpwt->header, &cells) != 100) return 7;\n"
            "    if (grid_marker() != 77) return 8;\n"
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
        )
        cflags = [
            self.cc,
            "-std=c23",
            "-O1",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{self.work}",
            f"-I{RUNTIME_DIR}",
        ]
        if os.name == "nt":
            cflags.append("-D_CRT_SECURE_NO_WARNINGS")
        else:
            cflags.append("-pthread")
        subprocess.run(
            [*cflags, str(c_path), str(consumer), str(RUNTIME_C), "-o", str(exe)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        subprocess.run([str(exe)], cwd=self.work, capture_output=True, text=True, check=True)

    def test_win64_fmx_export_tristate_macro_in_header_and_standalone(self) -> None:
        export_src = """export module export_macro_demo;

@export("C") pub fn ping() -> i64 {
    return 42;
}
"""
        fmx = self.work / "export_macro_demo.fmx"
        hdr = self.work / "export_macro_demo.h"
        c_standalone = self.work / "export_macro_demo_standalone.c"
        fmx.write_text(export_src, encoding="utf-8")

        subprocess.run(
            [str(self.fermix1), "export-h", str(fmx), "-o", str(hdr)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        subprocess.run(
            [str(self.fermix1), "emit", str(fmx), str(c_standalone)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )

        hdr_block = _extract_fmx_export_block(hdr.read_text(encoding="utf-8"))
        c_block = _extract_fmx_export_block(c_standalone.read_text(encoding="utf-8"))
        self.assertEqual(
            hdr_block,
            c_block,
            "export-h (abi_ir.fmx) and standalone emit (emit_expr_types.fmx) MUST emit identical FMX_EXPORT macro",
        )

        probe = self.work / "fmx_export_probe.c"
        probe.write_text(
            f"{hdr_block}\nint64_t EXPORT_RESULT = FMX_EXPORT 0;\n",
            encoding="utf-8",
        )

        cases = [
            (["-U__GNUC__", "-U__clang__", "-U__CYGWIN__", "-D_WIN32"], "int64_t EXPORT_RESULT =  0;"),
            (
                ["-U__GNUC__", "-U__clang__", "-U__CYGWIN__", "-D_WIN32", "-DFMX_BUILD_DLL"],
                "int64_t EXPORT_RESULT = __declspec(dllexport) 0;",
            ),
            (
                ["-U__GNUC__", "-U__clang__", "-U__CYGWIN__", "-D_WIN32", "-DFMX_DLL_IMPORT"],
                "int64_t EXPORT_RESULT = __declspec(dllimport) 0;",
            ),
            (
                ["-U_WIN32", "-U__CYGWIN__", "-D__clang__"],
                'int64_t EXPORT_RESULT = __attribute__((visibility("default"))) 0;',
            ),
        ]
        for extra_flags, expected_line in cases:
            proc = subprocess.run(
                [self.cc, "-E", "-P", *extra_flags, str(probe)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
            normalized = re.sub(r"[ \t]+", " ", proc.stdout.strip())
            expected_norm = re.sub(r"[ \t]+", " ", expected_line)
            self.assertEqual(
                normalized,
                expected_norm,
                f"Unexpected FMX_EXPORT expansion for flags={extra_flags}: got {proc.stdout!r}",
            )


if __name__ == "__main__":
    unittest.main()
