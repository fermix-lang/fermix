"""End-to-end Stage-1 & C23 regression tests for `subscript` + `yield` indexing syntax (#549).

Covers:
1. `impl`-scoped and free-standing `subscript` + `yield` wired to `q[i]` (read),
   `q[i] = val` / `q[i] += val` (in-place mutation), `inout q[i]` (mutable borrow
   call arg), and `in q[i]` (read-only borrow call arg without `&(rvalue)`).
2. `-> inout`-only `subscript` accessed through `var` and `inout` parameters.
3. Negative borrow checks (`E1008`):
   - `inout q[i]` / `q[i] = val` on read-only `in q` parameter.
   - `inout q[i]` / `q[i] = val` through a read-only `subscript`.
   - `q[i]` on an immutable `in q` parameter when only `-> inout` `subscript` exists.
4. Fixed array and slice indexing remain unaffected.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

from tests._stage1_harness import (
    REPO_ROOT,
    RUNTIME_C,
    RUNTIME_DIR,
    detect_c_std_flag,
    find_cc,
    run_cmd,
)

EXE_SUFFIX = ".exe" if os.name == "nt" else ""
STAGE1_FMX = REPO_ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"


def _build_stage1_from_source(work: Path, cc: str, c_std: str) -> Path:
    """Resolve FERMIX_STAGE1_BIN override or bootstrap Stage-1 from current source."""
    override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
    if override:
        p = Path(override)
        if not p.is_file():
            raise RuntimeError(f"Configured Stage-1 binary does not exist: {p}")
        return p

    seed_bin = work / f"fermix1_seed{EXE_SUFFIX}"
    proc = run_cmd(
        [
            cc,
            c_std,
            "-O2",
            "-fwrapv",
            f"-I{RUNTIME_DIR}",
            str(SEED_C),
            str(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(seed_bin),
        ]
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to compile seed compiler:\n{proc.stderr}")

    stage1_c = work / "stage1.c"
    proc = run_cmd([str(seed_bin), str(STAGE1_FMX), str(stage1_c)])
    if proc.returncode != 0 or not stage1_c.is_file():
        raise RuntimeError(f"Failed to emit stage1.c:\n{proc.stderr}\n{proc.stdout}")

    stage1_bin = work / f"fermix1_stage1{EXE_SUFFIX}"
    proc = run_cmd(
        [
            cc,
            c_std,
            "-O0",
            "-fwrapv",
            f"-I{RUNTIME_DIR}",
            str(stage1_c),
            str(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(stage1_bin),
        ]
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to compile stage1_bin:\n{proc.stderr}")
    return stage1_bin


class TestStage1SubscriptYield(unittest.TestCase):
    cc: str
    c_std: str
    stage1_bin: Path
    _tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_sub_yield_")
        work = Path(cls._tmp.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, work)
        cls.stage1_bin = _build_stage1_from_source(work, cls.cc, cls.c_std)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _emit_compile_run(self, name: str, source: str) -> tuple[str, int]:
        work = Path(self._tmp.name)
        fmx_path = work / f"{name}.fmx"
        c_path = work / f"{name}.c"
        bin_path = work / f"{name}{EXE_SUFFIX}"
        fmx_path.write_text(source, encoding="utf-8")

        chk = run_cmd([str(self.stage1_bin), "check", str(fmx_path)])
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        em = run_cmd([str(self.stage1_bin), "emit", str(fmx_path), str(c_path)])
        self.assertEqual(em.returncode, 0, f"emit failed for {name}:\n{em.stdout}\n{em.stderr}")

        c_src = c_path.read_text(encoding="utf-8")
        cc_args = [
            self.cc,
            self.c_std,
            "-O2",
            "-DFMX_SINGLE_THREADED",
            "-fno-asynchronous-unwind-tables",
            "-ffunction-sections",
            "-fdata-sections",
            "-Wall",
            "-Wextra",
            "-Werror",
        ]
        if sys.platform.startswith("linux"):
            cc_args.append("-Wl,--gc-sections")
        cc_args.extend([f"-I{RUNTIME_DIR}", str(c_path), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(bin_path)])

        gcc = run_cmd(cc_args)
        self.assertEqual(gcc.returncode, 0, f"gcc failed for {name}:\n{gcc.stderr}\n{c_src[-1600:]}")

        run = run_cmd([str(bin_path)])
        return c_src, run.returncode

    def _run_check(self, name: str, source: str) -> tuple[int, str]:
        work = Path(self._tmp.name)
        fmx_path = work / f"{name}.fmx"
        fmx_path.write_text(source, encoding="utf-8")
        chk = run_cmd([str(self.stage1_bin), "check", str(fmx_path)])
        return chk.returncode, (chk.stdout or "") + (chk.stderr or "")

    def test_impl_subscript_read_and_mut_index_syntax(self) -> None:
        src = """module sub_impl_idx;

struct Quad {
    a: i64,
    b: i64,
    c: i64,
    d: i64,
}

impl Quad {
    subscript at(in self, idx: i64) -> i64 {
        if idx == 0 {
            yield self.a;
        } else if idx == 1 {
            yield self.b;
        } else if idx == 2 {
            yield self.c;
        } else {
            yield self.d;
        }
    }

    subscript at_mut(inout self, idx: i64) -> inout i64 {
        if idx == 0 {
            yield inout self.a;
        } else if idx == 1 {
            yield inout self.b;
        } else if idx == 2 {
            yield inout self.c;
        } else {
            yield inout self.d;
        }
    }
}

fn bump(inout x: i64) {
    x += 5;
}

fn read_ref(in x: i64) -> i64 {
    return x + 1;
}

fn main() -> i32 {
    var q: Quad = Quad.{ a: 1, b: 2, c: 3, d: 4 };
    let v0: i64 = q[0];
    let v3 = q[3];
    q[0] = 40;
    q[1] += 10;
    bump(inout q[2]);
    let r: i64 = read_ref(in q[0]);
    if v0 == 1 && v3 == 4 && q.a == 40 && q.b == 12 && q.c == 8 && r == 41 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("sub_impl_idx", src)
        self.assertIsNone(re.search(r"\binout\b", c_src), "inout leaked into C23 output")
        self.assertIsNone(re.search(r"\bsubscript\b", c_src), "subscript leaked into C23 output")
        self.assertIsNone(re.search(r"\byield\b", c_src), "yield leaked into C23 output")
        self.assertNotIn("malloc(", c_src)
        self.assertNotIn("calloc(", c_src)
        self.assertIn("Quad_at(&q, 0)", c_src)
        self.assertIn("(*Quad_at_mut(&q, 0)) = 40;", c_src)
        self.assertIn("bump(Quad_at_mut(&q, 2));", c_src)
        self.assertEqual(rc, 0)

    def test_free_subscript_read_and_mut_index_syntax(self) -> None:
        src = """module sub_free_idx;

struct Quad {
    a: i64,
    b: i64,
    c: i64,
    d: i64,
}

subscript elem(q: Quad, idx: i64) -> i64 {
    if idx == 0 {
        yield q.a;
    } else if idx == 1 {
        yield q.b;
    } else if idx == 2 {
        yield q.c;
    } else {
        yield q.d;
    }
}

subscript elem_mut(inout q: Quad, idx: i64) -> inout i64 {
    if idx == 0 {
        yield inout q.a;
    } else if idx == 1 {
        yield inout q.b;
    } else if idx == 2 {
        yield inout q.c;
    } else {
        yield inout q.d;
    }
}

fn bump(inout x: i64) {
    x += 7;
}

fn read_ro(in q: Quad) -> i64 {
    return q[0] + q[3];
}

fn main() -> i32 {
    var q: Quad = Quad.{ a: 10, b: 20, c: 30, d: 40 };
    let ro_sum: i64 = read_ro(in q);
    q[1] = 77;
    bump(inout q[2]);
    if ro_sum == 50 && q.b == 77 && q.c == 37 && q[1] == 77 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("sub_free_idx", src)
        self.assertIsNone(re.search(r"\binout\b", c_src))
        self.assertNotIn("malloc(", c_src)
        self.assertIn("elem(", c_src)
        self.assertIn("(*elem_mut(&q, 1)) = 77;", c_src)
        self.assertIn("bump(elem_mut(&q, 2));", c_src)
        self.assertEqual(rc, 0)

    def test_mut_only_subscript_on_var_and_inout_param(self) -> None:
        src = """module sub_mut_only;

struct Cell {
    val: i64,
}

impl Cell {
    subscript slot_mut(inout self, idx: i64) -> inout i64 {
        let _ = idx;
        yield inout self.val;
    }
}

fn bump(inout x: i64) {
    x += 3;
}

fn tweak(inout c: Cell) -> i64 {
    c[0] = 20;
    bump(inout c[0]);
    return c[0];
}

fn main() -> i32 {
    var c: Cell = Cell.{ val: 1 };
    let v: i64 = tweak(inout c);
    if v == 23 && c.val == 23 && c[0] == 23 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("sub_mut_only", src)
        self.assertIsNone(re.search(r"\binout\b", c_src))
        self.assertIn("(*Cell_slot_mut(c, 0)) = 20;", c_src)
        self.assertIn("bump(Cell_slot_mut(c, 0));", c_src)
        self.assertEqual(rc, 0)

    def test_raw_array_and_slice_indexing_unaffected(self) -> None:
        src = """module sub_with_arr_slice;

struct Cell {
    val: i64,
}

impl Cell {
    subscript at(in self, idx: i64) -> i64 {
        let _ = idx;
        yield self.val;
    }
}

fn sum_slice(in s: [i64]) -> i64 {
    return s[0] + s[1];
}

fn main() -> i32 {
    let arr: [i64; 2] = [10, 32];
    let c: Cell = Cell.{ val: 5 };
    if arr[0] + c[0] + sum_slice(in arr) == 57 {
        return 0;
    }
    return 1;
}
"""
        _, rc = self._emit_compile_run("sub_with_arr_slice", src)
        self.assertEqual(rc, 0)

    def test_negative_borrow_inout_on_in_param_rejected(self) -> None:
        rc, out = self._run_check(
            "neg_inout_on_in_param",
            """module neg_inout_on_in_param;

struct Cell {
    val: i64,
}

impl Cell {
    subscript at(in self, idx: i64) -> i64 {
        let _ = idx;
        yield self.val;
    }

    subscript at_mut(inout self, idx: i64) -> inout i64 {
        let _ = idx;
        yield inout self.val;
    }
}

fn bump(inout x: i64) {
    x += 1;
}

fn bad(in c: Cell) {
    bump(inout c[0]);
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("E1008", out)

    def test_negative_borrow_assign_on_in_param_rejected(self) -> None:
        rc, out = self._run_check(
            "neg_assign_on_in_param",
            """module neg_assign_on_in_param;

struct Cell {
    val: i64,
}

impl Cell {
    subscript at_mut(inout self, idx: i64) -> inout i64 {
        let _ = idx;
        yield inout self.val;
    }
}

fn bad(in c: Cell) {
    c[0] = 42;
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("E1008", out)

    def test_negative_borrow_mut_through_readonly_subscript_rejected(self) -> None:
        rc_inout, out_inout = self._run_check(
            "neg_inout_ro_sub",
            """module neg_inout_ro_sub;

struct RoCell {
    val: i64,
}

impl RoCell {
    subscript at(in self, idx: i64) -> i64 {
        let _ = idx;
        yield self.val;
    }
}

fn bump(inout x: i64) {
    x += 1;
}

fn main() -> i32 {
    var c: RoCell = RoCell.{ val: 5 };
    bump(inout c[0]);
    return 0;
}
""",
        )
        self.assertNotEqual(rc_inout, 0)
        self.assertIn("E1008", out_inout)

        rc_assign, out_assign = self._run_check(
            "neg_assign_ro_sub",
            """module neg_assign_ro_sub;

struct RoCell {
    val: i64,
}

impl RoCell {
    subscript at(in self, idx: i64) -> i64 {
        let _ = idx;
        yield self.val;
    }
}

fn main() -> i32 {
    var c: RoCell = RoCell.{ val: 5 };
    c[0] = 42;
    return 0;
}
""",
        )
        self.assertNotEqual(rc_assign, 0)
        self.assertIn("E1008", out_assign)

    def test_negative_borrow_mut_only_subscript_on_immutable_rejected(self) -> None:
        rc, out = self._run_check(
            "neg_mut_only_on_in",
            """module neg_mut_only_on_in;

struct MutCell {
    val: i64,
}

impl MutCell {
    subscript at_mut(inout self, idx: i64) -> inout i64 {
        let _ = idx;
        yield inout self.val;
    }
}

fn bad(in c: MutCell) -> i64 {
    return c[0];
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("E1008", out)


if __name__ == "__main__":
    unittest.main()
