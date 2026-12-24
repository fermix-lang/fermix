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

pub fn sum_first_two(in xs: [i64]) -> i64 {
    if xs.len < 2 {
        return 0;
    }
    if xs[0] == 10 && xs[1] == 20 {
        return 0;
    }
    return 1;
}

pub fn main() -> i64 {
    let arr: [i64; 2] = [10, 20];
    return sum_first_two(in arr);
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
            [CC, "-O2", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), "-o", str(s0_bin)],
            check=True,
        )
        subprocess.run([str(s0_bin), str(STAGE1_SRC), str(s1_c)], check=True)
        subprocess.run(
            [CC, "-std=c23", "-O2", f"-I{RUNTIME_INC}", str(s1_c), str(RUNTIME_C), "-o", str(s1_bin)],
            check=True,
        )
        cls._stage1_bin = s1_bin

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._tmpdir is not None:
            cls._tmpdir.cleanup()

    def _emit_compile_run(self, name: str, source: str) -> str:
        assert self._stage1_bin is not None
        with tempfile.TemporaryDirectory(prefix=f"fmx_514_{name}_") as td:
            tmp = Path(td)
            src_path = tmp / f"{name}.fmx"
            c_path = tmp / f"{name}.c"
            bin_path = tmp / name
            src_path.write_text(source, encoding="utf-8")

            subprocess.run([str(self._stage1_bin), str(src_path), str(c_path)], check=True)
            c_text = c_path.read_text(encoding="utf-8")

            subprocess.run(
                [
                    CC,
                    "-std=c23",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    f"-I{RUNTIME_INC}",
                    str(c_path),
                    str(RUNTIME_C),
                    "-o",
                    str(bin_path),
                ],
                check=True,
            )
            run = subprocess.run([str(bin_path)], check=False)
            self.assertEqual(run.returncode, 0, f"{name} exited with {run.returncode}")
            return c_text

    def test_pure_logic_omits_unused_prelude_helpers(self) -> None:
        c_text = self._emit_compile_run("pure_logic", PURE_LOGIC_FMX)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("FMX_MMIO_BARRIER", c_text)
        self.assertNotIn("FMX_DEF_U_ARITH", c_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c_text)
        self.assertNotIn("fmx_idx_check", c_text)
        self.assertNotIn("FmxClosure", c_text)

    def test_volatile_mmio_emits_volatile_rw_helpers_only(self) -> None:
        c_text = self._emit_compile_run("vol_pos", VOLATILE_FMX)
        self.assertIn("FMX_MMIO_BARRIER", c_text)
        self.assertIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("FMX_DEF_U_ARITH", c_text)
        self.assertNotIn("FMX_DEF_I_ARITH", c_text)
        self.assertNotIn("FmxClosure", c_text)

    def test_arith_intrinsics_emit_arith_helpers(self) -> None:
        c_text = self._emit_compile_run("arith_pos", ARITH_INTRINSIC_FMX)
        self.assertIn("FMX_DEF_U_ARITH", c_text)
        self.assertIn("FMX_DEF_I_ARITH", c_text)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("fmx_idx_check", c_text)
        self.assertNotIn("FmxClosure", c_text)

    def test_ordinary_arith_op_emits_arith_helpers(self) -> None:
        c_text = self._emit_compile_run("arith_op_pos", ARITH_OP_FMX)
        self.assertIn("FMX_DEF_U_ARITH", c_text)
        self.assertIn("FMX_DEF_I_ARITH", c_text)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("FmxClosure", c_text)

    def test_slice_indexing_emits_idx_check_helper(self) -> None:
        c_text = self._emit_compile_run("idx_pos", IDX_CHECK_FMX)
        self.assertIn("fmx_idx_check", c_text)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)
        self.assertNotIn("FmxClosure", c_text)

    def test_closure_emits_fmx_closure_typedef(self) -> None:
        c_text = self._emit_compile_run("closure_pos", CLOSURE_FMX)
        self.assertIn("FmxClosureFn", c_text)
        self.assertIn("FmxClosure", c_text)
        self.assertNotIn("FMX_DEFINE_VOLATILE_RW", c_text)


if __name__ == "__main__":
    unittest.main()
