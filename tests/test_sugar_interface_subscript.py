"""End-to-end Stage-2 & C23 tests for `interface` `subscript` declarations (#532 Wave 3D).

Covers:
1. Read-only `in self` interface `subscript(in self, idx: usize) -> i64;` and
   generic caller `fn read_at[C: IndexedI64](in c: C, i: usize) -> i64 { return c[i]; }`.
2. Mutable `inout self` interface `subscript(inout self, idx: usize) -> inout i64;`,
   in-place mutation `c[i] = v` / `c[i] += 1` / `bump(inout c[i])`, and generic caller
   `fn write_at[C: MutIndexedI64](inout c: C, i: usize, v: i64) { c[i] = v; }`.
3. Both `IndexedI64` and `MutIndexedI64` implemented on the same struct without
   C symbol collision (`__subscript` vs `__subscript_mut`).
4. Monotone-prefix `FmxPwtHeader` ABI compatibility with `dyn` interface PWTs.
5. Named interface `subscript at(in self, idx: usize) -> i64;`.
6. Negative soundness tests (`E3006`):
   - Missing `subscript` implementation in `impl Iface for Type`.
   - `in` vs `inout` return mode mismatch between `interface` and `impl`.
   - `in` vs `inout` receiver mode mismatch between `interface` and `impl`.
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


def _resolve_stage1_bin(work: Path, cc: str, c_std: str) -> Path:
    override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
    if override:
        p = Path(override)
        if not p.is_file():
            raise RuntimeError(f"Configured Stage-1 binary does not exist: {p}")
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


class TestSugarInterfaceSubscript(unittest.TestCase):
    cc: str
    c_std: str
    stage1_bin: Path
    _tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_iface_sub_")
        work = Path(cls._tmp.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, work)
        cls.stage1_bin = _resolve_stage1_bin(work, cls.cc, cls.c_std)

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
        if os.name == "nt":
            cc_args.append("-D_CRT_SECURE_NO_WARNINGS")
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

    def test_interface_subscript_readonly_and_generic(self) -> None:
        src = """module iface_sub_ro;

interface IndexedI64 {
    subscript(in self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl IndexedI64 for MyBuf {
    subscript(in self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn read_at[C: IndexedI64](in c: C, i: usize) -> i64 {
    return c[i];
}

fn main() -> i32 {
    let b: MyBuf = MyBuf.{ data: [10, 20, 30, 40] };
    let v0: i64 = b[0];
    let v2: i64 = read_at(in b, 2);
    if v0 == 10 && v2 == 30 && b[3] == 40 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("iface_sub_ro", src)
        self.assertIsNone(re.search(r"\binout\b", c_src), "inout leaked into C23 output")
        self.assertIsNone(re.search(r"\bsubscript\b", c_src), "subscript leaked into C23 output")
        self.assertIsNone(re.search(r"\byield\b", c_src), "yield leaked into C23 output")
        self.assertIn("MyBuf___subscript(", c_src)
        self.assertNotIn("malloc(", c_src)
        self.assertEqual(rc, 0)

    def test_interface_subscript_mutable_and_generic(self) -> None:
        src = """module iface_sub_mut;

interface MutIndexedI64 {
    subscript(inout self, idx: usize) -> inout i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl MutIndexedI64 for MyBuf {
    subscript(inout self: MyBuf, idx: usize) -> inout i64 {
        yield inout self.data[idx];
    }
}

fn bump(inout x: i64) {
    x += 5;
}

fn write_at[C: MutIndexedI64](inout c: C, i: usize, v: i64) {
    c[i] = v;
}

fn add_one[C: MutIndexedI64](inout c: C, i: usize) {
    c[i] += 1;
}

fn main() -> i32 {
    var b: MyBuf = MyBuf.{ data: [1, 2, 3, 4] };
    b[0] = 100;
    write_at(inout b, 1, 200);
    add_one(inout b, 1);
    bump(inout b[2]);
    if b.data[0] == 100 && b.data[1] == 201 && b.data[2] == 8 && b.data[3] == 4 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("iface_sub_mut", src)
        self.assertIsNone(re.search(r"\binout\b", c_src))
        self.assertIn("MyBuf___subscript_mut(", c_src)
        self.assertNotIn("malloc(", c_src)
        self.assertEqual(rc, 0)

    def test_interface_subscript_both_ro_and_mut_on_same_type(self) -> None:
        src = """module iface_sub_both;

interface IndexedI64 {
    subscript(in self, idx: usize) -> i64;
}

interface MutIndexedI64 {
    subscript(inout self, idx: usize) -> inout i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl IndexedI64 for MyBuf {
    subscript(in self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

impl MutIndexedI64 for MyBuf {
    subscript(inout self: MyBuf, idx: usize) -> inout i64 {
        yield inout self.data[idx];
    }
}

fn read_at[C: IndexedI64](in c: C, i: usize) -> i64 {
    return c[i];
}

fn write_at[C: MutIndexedI64](inout c: C, i: usize, v: i64) {
    c[i] = v;
}

fn main() -> i32 {
    var b: MyBuf = MyBuf.{ data: [5, 10, 15, 20] };
    let before: i64 = read_at(in b, 2);
    write_at(inout b, 2, before + 27);
    let after: i64 = read_at(in b, 2);
    if before == 15 && after == 42 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("iface_sub_both", src)
        self.assertIn("MyBuf___subscript(", c_src)
        self.assertIn("MyBuf___subscript_mut(", c_src)
        self.assertEqual(rc, 0)

    def test_interface_subscript_named_and_pwt_compat(self) -> None:
        src = """module iface_sub_named_pwt;

interface NamedIndexed {
    subscript at(in self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl NamedIndexed for MyBuf {
    subscript at(in self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn touch_dyn(in _d: dyn NamedIndexed) -> i64 {
    let _ = _d;
    return 1;
}

fn main() -> i32 {
    let b: MyBuf = MyBuf.{ data: [7, 8, 9, 10] };
    if b[1] == 8 && b[3] == 10 {
        return 0;
    }
    return 1;
}
"""
        c_src, rc = self._emit_compile_run("iface_sub_named_pwt", src)
        self.assertIn("FmxPwtHeader", c_src)
        self.assertIn("sizeof(FmxPwtHeader) == 64", c_src)
        self.assertIn("MyBuf_at(", c_src)
        self.assertEqual(rc, 0)

    def test_negative_missing_subscript_impl_rejected(self) -> None:
        rc, out = self._run_check(
            "neg_missing_sub_impl",
            """module neg_missing_sub_impl;

interface IndexedI64 {
    subscript(in self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl IndexedI64 for MyBuf {
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("E3006", out)

    def test_negative_mode_mismatch_ro_iface_mut_impl_rejected(self) -> None:
        rc, out = self._run_check(
            "neg_mode_ro_vs_mut",
            """module neg_mode_ro_vs_mut;

interface IndexedI64 {
    subscript(in self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl IndexedI64 for MyBuf {
    subscript(inout self: MyBuf, idx: usize) -> inout i64 {
        yield inout self.data[idx];
    }
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("E3006", out)

    def test_negative_mode_mismatch_mut_iface_ro_impl_rejected(self) -> None:
        rc, out = self._run_check(
            "neg_mode_mut_vs_ro",
            """module neg_mode_mut_vs_ro;

interface MutIndexedI64 {
    subscript(inout self, idx: usize) -> inout i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl MutIndexedI64 for MyBuf {
    subscript(in self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("E3006", out)

    def test_negative_receiver_mode_mismatch_only_rejected(self) -> None:
        rc, out = self._run_check(
            "neg_recv_mode_mismatch",
            """module neg_recv_mode_mismatch;

interface IndexedI64 {
    subscript(in self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl IndexedI64 for MyBuf {
    subscript(inout self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn main() -> i32 {
    return 0;
}
""",
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("E3006", out)


if __name__ == "__main__":
    unittest.main()
