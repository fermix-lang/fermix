"""End-to-end C23 parity regression tests for Issue #446.

Covers:
1. Top-level `const` initialized by calling a `comptime fn` (including nested,
   recursive, iterative, and fail-closed un-foldable cases).
2. Free-standing and `impl`-method `subscript` with `-> inout T` and
   `yield inout <place>` (verifying `inout` never leaks into C23 output).
3. `with (name = expr) { ... }` + named `using (name: inout T)` capability
   passing and forwarding through intermediate functions.
"""

from __future__ import annotations

import os
import re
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


class TestIssue446C23Parity(unittest.TestCase):
    cc: str
    c_std: str
    stage1_bin: Path
    _tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_446_")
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
        gcc = run_cmd(
            [
                self.cc,
                self.c_std,
                "-Wall",
                "-Wextra",
                "-Wno-unused-parameter",
                "-Werror",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(c_path),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(gcc.returncode, 0, f"gcc failed for {name}:\n{gcc.stderr}\n{c_src[-1200:]}")

        run = run_cmd([str(bin_path)])
        return c_src, run.returncode

    def test_top_level_const_comptime_fn_folding(self) -> None:
        src = """
comptime fn square(x: i64) -> i64 {
    return x * x;
}

comptime fn fact(n: i64) -> i64 {
    if n <= 1 {
        return 1;
    }
    return n * fact(n - 1);
}

comptime fn sum_to(n: i64) -> i64 {
    var acc: i64 = 0;
    var i: i64 = 1;
    while i <= n {
        acc = acc + i;
        i = i + 1;
    }
    return acc;
}

const MAX_ITEMS: i64 = square(4);
const COMBINED: i64 = square(3) + fact(4) + sum_to(5);

fn main() -> i32 {
    if MAX_ITEMS == 16 && COMBINED == 48 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("const_comptime", src)
        self.assertIn("MAX_ITEMS = 16;", c_src)
        self.assertIn("COMBINED = 48;", c_src)
        self.assertNotIn("MAX_ITEMS = square(", c_src)
        self.assertEqual(rc, 0)

    def test_top_level_const_unfoldable_comptime_fn_fails_closed(self) -> None:
        work = Path(self._tmp.name)
        fmx_path = work / "const_unfoldable.fmx"
        c_path = work / "const_unfoldable.c"
        fmx_path.write_text(
            """
fn runtime_only(x: i64) -> i64 {
    return x + 1;
}

comptime fn bad(x: i64) -> i64 {
    return runtime_only(x);
}

const X: i64 = bad(3);

fn main() -> i32 {
    return 0;
}
""",
            encoding="utf-8",
        )
        em = run_cmd([str(self.stage1_bin), "emit", str(fmx_path), str(c_path)])
        self.assertEqual(em.returncode, 0)
        c_src = c_path.read_text(encoding="utf-8")
        self.assertIn("#error", c_src)
        self.assertNotIn("X = bad(3)", c_src)

    def test_free_subscript_yield_inout(self) -> None:
        src = """
struct Box {
    val: i64,
}

subscript slot_mut(inout b: Box, idx: i64) -> inout i64 {
    yield inout b.val;
}

    fn main() -> i32 {
    var b: Box = Box.{ val: 10 };
    slot_mut(inout b, 0) = 42;
    if b.val == 42 && slot_mut(inout b, 0) == 42 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("subscript_free", src)
        self.assertIsNone(re.search(r"\binout\b", c_src), "inout keyword leaked into C23 output")
        self.assertIn("(*slot_mut(&b, 0)) = 42;", c_src)
        self.assertEqual(rc, 0)

    def test_impl_subscript_yield_inout(self) -> None:
        src = """
struct Box {
    val: i64,
}

impl Box {
    subscript slot_mut(inout self, idx: i64) -> inout i64 {
        yield inout self.val;
    }
}

fn main() -> i32 {
    var b: Box = Box.{ val: 10 };
    b.slot_mut(0) = 42;
    if b.val == 42 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("subscript_impl", src)
        self.assertIsNone(re.search(r"\binout\b", c_src), "inout keyword leaked into C23 output")
        self.assertIn("Box_slot_mut(FMX_MAYBE_UNUSED Box * FMX_RESTRICT self", c_src)
        self.assertIn("(*Box_slot_mut(&b, 0)) = 42;", c_src)
        self.assertEqual(rc, 0)

    def test_with_and_named_using_forwarding(self) -> None:
        src = """
struct Logger {
    count: i64,
}

fn record(x: i64) using (log: inout Logger) {
    log.count = log.count + x;
}

fn record_twice(x: i64) using (log: inout Logger) {
    record(x);
    record(x);
}

fn main() -> i32 {
    var logger: Logger = Logger.{ count: 0 };
    with (log = logger) {
        record(10);
        record_twice(16);
    }
    if logger.count == 42 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("with_named_using", src)
        self.assertNotIn("with(log", c_src)
        self.assertIn("record(10, log);", c_src)
        self.assertIn("record_twice(16, log);", c_src)
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
