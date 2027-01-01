"""Contract-scoped tests for multi-line C23 preamble helper and typedef formatting."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

from tests._stage1_harness import Stage1TestCase

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_INC = ROOT / "runtime"
CLANG = shutil.which("clang")


class C23PreambleReadabilityTests(Stage1TestCase):
    work_prefix = "fermix_c23_readability_"
    need_stage1 = True
    detect_c_std = True

    def _compile_and_run_with_cc(
        self, cc: str, c_path: Path, bin_path: Path, flags: list[str]
    ) -> subprocess.CompletedProcess[str]:
        res = subprocess.run(
            [cc, *flags, f"-I{RUNTIME_INC}", str(c_path), "-o", str(bin_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"{cc} compile failed:\n{res.stderr}",
        )
        run_res = subprocess.run(
            [str(bin_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            run_res.returncode,
            0,
            f"{bin_path} exited {run_res.returncode}:\n{run_res.stderr}",
        )
        return run_res

    def _assert_no_cramped_preamble_walls(self, c_text: str) -> None:
        preamble = c_text.split("\nint main(", 1)[0]
        offenders: list[tuple[int, int, str]] = []
        for idx, line in enumerate(preamble.splitlines(), 1):
            stripped = line.strip()
            if (
                stripped.startswith("typedef ")
                or stripped.startswith("static ")
                or stripped.startswith("FMX_MAYBE_UNUSED static ")
            ) and len(line) > 220:
                offenders.append((idx, len(line), line[:120]))
        self.assertEqual(
            offenders,
            [],
            f"Found cramped >220-char preamble typedef/helper lines: {offenders}",
        )

    def test_closure_typedefs_and_drop_are_multiline(self) -> None:
        src = """module c23_readability_closures;

fn make_adder(base: i64) -> sink fn(i64) -> i64 using (Alloc) {
    return sink [base] fn(x: i64) -> i64 {
        return base + x;
    };
}

fn main() -> i32 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(40);
    if f(2) != 42 { return 1; }
    return 0;
}
"""
        c_path = self.work / "closures.c"
        fmx_path = self.work / "closures.fmx"
        fmx_path.write_text(src, encoding="utf-8")
        subprocess.run(
            [str(self.stage1), "emit", str(fmx_path), str(c_path)],
            cwd=ROOT,
            check=True,
        )
        c_text = c_path.read_text(encoding="utf-8")
        self._assert_no_cramped_preamble_walls(c_text)
        self.assertIn(
            "typedef struct { uintptr_t fn; void *env; } FmxClosure;",
            c_text,
        )
        self.assertIn(
            "typedef struct FmxClosureVTable {\n    FmxAbiHeader header;\n    void (*drop)(void *env);\n} FmxClosureVTable;",
            c_text,
        )
        self.assertIn(
            "typedef struct FmxOwnedClosure {\n    void *env;\n    const FmxClosureVTable *vtable;\n} FmxOwnedClosure;",
            c_text,
        )
        self.assertIn(
            "FMX_MAYBE_UNUSED static FMX_INLINE void __fmx_ocl_drop(FmxOwnedClosure *c) {\n"
            "    if (c != NULL && c->env != NULL && c->vtable != NULL && c->vtable->drop != NULL) {\n"
            "        c->vtable->drop(c->env);\n"
            "    }\n"
            "    if (c != NULL) {\n"
            "        c->env = NULL;\n"
            "    }\n"
            "}",
            c_text,
        )
        self._compile_and_run_with_cc(
            "gcc",
            c_path,
            self.work / "closures_gcc",
            ["-pipe", "-std=c23", "-Wall", "-Wextra"],
        )
        if CLANG:
            self._compile_and_run_with_cc(
                CLANG,
                c_path,
                self.work / "closures_clang",
                ["-std=c23"],
            )

    def test_vla_vsetvl_and_arith_helpers_are_multiline(self) -> None:
        src = """module c23_readability_vla_arith;

fn sum_vla(xs: [i64]) -> i64 using (Simd) {
    var rem: usize = xs.len;
    var off: usize = 0;
    var acc: i64 = 0;
    while rem > 0 {
        let vl: usize = vsetvl(rem);
        var i: usize = 0;
        while i < vl {
            acc = acc + xs[off + i];
            i += 1;
        }
        off += vl;
        rem -= vl;
    }
    return acc;
}

fn main() -> i32 using (Simd) {
    let data: [i64; 5] = [1, 2, 3, 4, 5];
    if sum_vla(data[0..5]) != 15 { return 1; }
    return 0;
}
"""
        c_path = self.work / "vla_arith.c"
        fmx_path = self.work / "vla_arith.fmx"
        fmx_path.write_text(src, encoding="utf-8")
        subprocess.run(
            [str(self.stage1), "emit", str(fmx_path), str(c_path)],
            cwd=ROOT,
            check=True,
        )
        c_text = c_path.read_text(encoding="utf-8")
        self._assert_no_cramped_preamble_walls(c_text)
        self.assertIn(
            "FMX_MAYBE_UNUSED static FMX_INLINE size_t __fmx_vsetvl_u(uint64_t r) {\n"
            "    if (r == 0u) {\n"
            "        return 0u;\n"
            "    }",
            c_text,
        )
        self.assertIn(
            "FMX_MAYBE_UNUSED static FMX_INLINE size_t __fmx_vsetvl(int64_t rem) {",
            c_text,
        )
        self._compile_and_run_with_cc(
            "gcc",
            c_path,
            self.work / "vla_arith_gcc",
            ["-pipe", "-std=c23", "-Wall", "-Wextra"],
        )
        if CLANG:
            self._compile_and_run_with_cc(
                CLANG,
                c_path,
                self.work / "vla_arith_clang",
                ["-std=c23"],
            )


if __name__ == "__main__":
    unittest.main()
