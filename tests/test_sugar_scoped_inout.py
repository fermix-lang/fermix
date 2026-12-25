"""End-to-end Stage-1/Stage-2 & C23 tests for Wave 3B lexical scoped `inout` projection bindings (#532).

Covers:
1. Positive E2E tests (GCC 16 `-std=c23 -O2 -Wall -Wextra -Werror`):
   - Struct field projection (`inout f = s.x;`) with read, assign, `+=`, `inout` callee arg, `in` callee arg.
   - Nested struct field projection (`inout nested = s.inner.val;`).
   - Fixed array and slice (`[T]`) element projection (`inout slot = arr[i];`, `inout slot: i64 = arr[i];`).
   - `subscript ... -> inout` / `yield inout` container projection (`inout elem = q[i];`).
   - Sequential non-overlapping lexical blocks reusing the container.
2. Negative soundness tests:
   - Overlapping `inout` borrow / root access while scoped `inout` is live -> `E1003`.
   - Escaping scoped `inout` (`return inout slot;`, `sink fn` closure capture, `@ptr_of`/`@ptr_mut`) -> `E1004`.
   - Immutable `let` or `in` parameter root -> `E1008`.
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


def _resolve_stage_bin(work: Path, cc: str, c_std: str) -> Path:
    override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
    if override:
        p = Path(override)
        if not p.is_file():
            raise RuntimeError(f"Configured compiler binary does not exist: {p}")
        return p
    seed_bin = work / f"fermix1_seed{EXE_SUFFIX}"
    proc = run_cmd(
        [cc, c_std, "-O2", "-fwrapv", f"-I{RUNTIME_DIR}", str(SEED_C), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(seed_bin)]
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to compile seed compiler:\n{proc.stderr}")
    stage1_c = work / "stage1.c"
    proc = run_cmd([str(seed_bin), str(STAGE1_FMX), str(stage1_c)])
    if proc.returncode != 0 or not stage1_c.is_file():
        raise RuntimeError(f"Failed to emit stage1.c:\n{proc.stderr}\n{proc.stdout}")
    stage1_bin = work / f"fermix1_stage1{EXE_SUFFIX}"
    proc = run_cmd(
        [cc, c_std, "-O0", "-fwrapv", f"-I{RUNTIME_DIR}", str(stage1_c), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(stage1_bin)]
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to compile stage1_bin:\n{proc.stderr}")
    return stage1_bin


class TestSugarScopedInout(unittest.TestCase):
    cc: str
    c_std: str
    stage1_bin: Path
    _tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_scoped_inout_")
        work = Path(cls._tmp.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, work)
        cls.stage1_bin = _resolve_stage_bin(work, cls.cc, cls.c_std)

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
        cc_args.extend([f"-I{RUNTIME_DIR}", str(c_path), str(RUNTIME_C), "-o", str(bin_path)])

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

    def test_struct_field_and_nested_projection(self) -> None:
        src = """module scoped_inout_struct;

struct Inner {
    val: i64,
}

struct Outer {
    x: i64,
    inner: Inner,
}

fn bump(inout n: i64) {
    n += 5;
}

fn read_val(in n: i64) -> i64 {
    return n + 1;
}

fn main() -> i32 {
    var s: Outer = Outer.{ x: 1, inner: Inner.{ val: 10 } };
    var seen_x: i64 = 0;
    var seen_inner: i64 = 0;
    {
        inout f = s.x;
        f = 40;
        f += 2;
        bump(inout f);
        seen_x = read_val(in f);
    }
    {
        inout nested: i64 = s.inner.val;
        let before: i64 = nested;
        nested = before + 32;
        seen_inner = nested;
    }
    if s.x == 47 && seen_x == 48 && s.inner.val == 42 && seen_inner == 42 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("scoped_inout_struct", src)
        self.assertIsNone(re.search(r"\binout\b", c_src), "inout leaked into C23 output")
        self.assertNotIn("malloc(", c_src)
        self.assertNotIn("calloc(", c_src)
        self.assertIn("* const f = &(s.x);", c_src)
        self.assertIn("* const nested = &(s.inner.val);", c_src)
        self.assertEqual(rc, 0)

    def test_fixed_array_and_slice_projection(self) -> None:
        src = """module scoped_inout_arr_slice;

fn bump(inout n: i64) {
    n += 10;
}

fn update_slice(inout xs: [i64], idx: usize) {
    if idx < xs.len {
        inout slot: i64 = xs[idx];
        slot = 99;
        bump(inout slot);
    }
}

fn main() -> i32 {
    var arr: [i64; 4] = [1, 2, 3, 4];
    {
        inout slot = arr[1];
        let prev: i64 = slot;
        slot = prev + 20;
        bump(inout slot);
    }
    update_slice(inout arr, 2);
    if arr[0] == 1 && arr[1] == 32 && arr[2] == 109 && arr[3] == 4 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("scoped_inout_arr_slice", src)
        self.assertIsNone(re.search(r"\binout\b", c_src))
        self.assertNotIn("malloc(", c_src)
        self.assertEqual(rc, 0)

    def test_subscript_yield_inout_projection(self) -> None:
        src = """module scoped_inout_subscript;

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

fn double_it(inout x: i64) {
    x = x * 2;
}

fn main() -> i32 {
    var q: Quad = Quad.{ a: 1, b: 2, c: 3, d: 4 };
    {
        inout elem: i64 = q[2];
        elem += 7;
        double_it(inout elem);
    }
    if q.a == 1 && q.b == 2 && q.c == 20 && q.d == 4 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("scoped_inout_subscript", src)
        self.assertIsNone(re.search(r"\binout\b", c_src))
        self.assertIsNone(re.search(r"\byield\b", c_src))
        self.assertNotIn("malloc(", c_src)
        self.assertEqual(rc, 0)

    def test_sequential_non_overlapping_blocks(self) -> None:
        src = """module scoped_inout_seq;

struct Pair {
    a: i64,
    b: i64,
}

fn main() -> i32 {
    var p: Pair = Pair.{ a: 5, b: 6 };
    {
        inout fa = p.a;
        fa = 10;
    }
    p.b = 20;
    {
        inout fb = p.b;
        fb += 3;
    }
    if p.a == 10 && p.b == 23 {
        return 0;
    }
    return 1;
}
"""
        _, rc = self._emit_compile_run("scoped_inout_seq", src)
        self.assertEqual(rc, 0)

    def test_neg_overlapping_borrow_e1003(self) -> None:
        src = """module neg_overlap;

struct Pair {
    a: i64,
    b: i64,
}

fn main() -> i32 {
    var p: Pair = Pair.{ a: 1, b: 2 };
    {
        inout s1 = p.a;
        inout s2 = p.b;
        s1 = 10;
        s2 = 20;
    }
    return 0;
}
"""
        rc, out = self._run_check("neg_overlap", src)
        self.assertNotEqual(rc, 0, "expected overlapping scoped inout borrows to fail")
        self.assertIn("E1003", out, out)

    def test_neg_root_access_while_borrowed_e1003(self) -> None:
        src = """module neg_root_access;

struct Pair {
    a: i64,
    b: i64,
}

fn main() -> i32 {
    var p: Pair = Pair.{ a: 1, b: 2 };
    {
        inout s1 = p.a;
        let x: i64 = p.b;
        s1 = x;
    }
    return 0;
}
"""
        rc, out = self._run_check("neg_root_access", src)
        self.assertNotEqual(rc, 0, "expected root access while scoped inout borrow is live to fail")
        self.assertIn("E1003", out, out)

    def test_neg_escape_return_inout_e1004(self) -> None:
        src = """module neg_escape_ret;

struct Pair {
    a: i64,
    b: i64,
}

fn bad(inout p: Pair) -> i64 {
    inout slot = p.a;
    return inout slot;
}

fn main() -> i32 {
    var p: Pair = Pair.{ a: 1, b: 2 };
    let _v: i64 = bad(inout p);
    return 0;
}
"""
        rc, out = self._run_check("neg_escape_ret", src)
        self.assertNotEqual(rc, 0, "expected return inout slot to fail")
        self.assertIn("E1004", out, out)

    def test_neg_escape_ptr_of_e1004(self) -> None:
        src = """module neg_escape_ptr;

struct Pair {
    a: i64,
    b: i64,
}

fn main() -> i32 {
    var p: Pair = Pair.{ a: 1, b: 2 };
    {
        inout slot = p.a;
        raw(Mem) {
            let _raw = @ptr_of(slot);
        }
    }
    return 0;
}
"""
        rc, out = self._run_check("neg_escape_ptr", src)
        self.assertNotEqual(rc, 0, "expected @ptr_of(slot) on scoped inout to fail")
        self.assertIn("E1004", out, out)

    def test_neg_escape_sink_closure_e1004(self) -> None:
        src = """module neg_escape_closure;

struct Pair {
    a: i64,
    b: i64,
}

fn main() -> i32 {
    var p: Pair = Pair.{ a: 1, b: 2 };
    {
        inout slot = p.a;
        let _cl = sink fn() -> i64 {
            return slot;
        };
    }
    return 0;
}
"""
        rc, out = self._run_check("neg_escape_closure", src)
        self.assertNotEqual(rc, 0, "expected capturing scoped inout in sink fn to fail")
        self.assertIn("E1004", out, out)

    def test_neg_immutable_let_root_e1008(self) -> None:
        src = """module neg_immut_let;

struct Pair {
    a: i64,
    b: i64,
}

fn main() -> i32 {
    let p: Pair = Pair.{ a: 1, b: 2 };
    {
        inout slot = p.a;
        slot = 2;
    }
    return 0;
}
"""
        rc, out = self._run_check("neg_immut_let", src)
        self.assertNotEqual(rc, 0, "expected scoped inout from immutable let root to fail")
        self.assertIn("E1008", out, out)


if __name__ == "__main__":
    unittest.main()
