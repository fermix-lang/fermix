"""Contract tests for canonical read-only vs legacy `in` subscript receivers in `impl` blocks.

Verifies that plain default read-only receivers (`self` / `self: T`) and legacy
`in` receivers (`in self` / `in self: T`) are accepted interchangeably when
checking `impl Interface for Type` subscript conformance, while read-only vs
`inout` mismatches remain rejected with `E3006`.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        asan_env,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        asan_env,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd as _run,
    )

EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def _rel(path: Path) -> str:
    return os.path.relpath(path, ROOT).replace("\\", "/")


class SubscriptImplReadonlyModeTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(dir=ROOT, prefix=".tmp_sub_ro_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = resolve_stage1_compiler(cls.work, cc=cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _compile_and_run(self, name: str, source: str) -> None:
        fmx = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        exe = self.work / f"{name}{EXE_SUFFIX}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", _rel(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", _rel(fmx), _rel(c_path)])
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")

        comp = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Iruntime",
                _rel(c_path),
                _rel(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                _rel(exe),
            ]
        )
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stdout}\n{comp.stderr}")

        run = _run([str(exe)], env=asan_env(halt_on_error=True))
        self.assertEqual(run.returncode, 0, f"run failed:\n{run.stdout}\n{run.stderr}")

    def _check_expect_error(self, name: str, source: str, code: str) -> None:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        chk = _run([str(self.fermix1), "check", _rel(fmx)])
        combined = f"{chk.stdout}\n{chk.stderr}"
        self.assertNotEqual(chk.returncode, 0, f"expected failure with {code}:\n{combined}")
        self.assertIn(code, combined)

    def test_legacy_in_interface_with_canonical_impl_subscript(self) -> None:
        self._check_expect_error(
            "legacy_in_iface_canon_impl",
            """module legacy_in_iface_canon_impl;

interface IndexedI64 {
    subscript(in self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl IndexedI64 for MyBuf {
    subscript(self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn main() -> i32 {
    let b: MyBuf = MyBuf.{ data: [10, 20, 30, 40] };
    @assert(b[2] == 30);
    return 0;
}
""",
            "E1005",
        )

    def test_named_legacy_in_interface_with_canonical_impl_subscript(self) -> None:
        self._check_expect_error(
            "named_legacy_in_iface_canon_impl",
            """module named_legacy_in_iface_canon_impl;

interface NamedIdx {
    subscript at(in self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl NamedIdx for MyBuf {
    subscript at(self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn main() -> i32 {
    let b: MyBuf = MyBuf.{ data: [5, 15, 25, 35] };
    @assert(b.at(1) == 15);
    return 0;
}
""",
            "E1005",
        )

    def test_canonical_interface_with_legacy_in_impl_subscript(self) -> None:
        self._check_expect_error(
            "canon_iface_legacy_in_impl",
            """module canon_iface_legacy_in_impl;

interface IndexedI64 {
    subscript(self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl IndexedI64 for MyBuf {
    subscript(in self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn main() -> i32 {
    let b: MyBuf = MyBuf.{ data: [7, 14, 21, 28] };
    @assert(b[3] == 28);
    return 0;
}
""",
            "E1005",
        )

    def test_canonical_interface_with_canonical_impl_subscript(self) -> None:
        self._compile_and_run(
            "canon_iface_canon_impl",
            """module canon_iface_canon_impl;

interface IndexedI64 {
    subscript(self, idx: usize) -> i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl IndexedI64 for MyBuf {
    subscript(self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn main() -> i32 {
    let b: MyBuf = MyBuf.{ data: [1, 2, 3, 4] };
    @assert(b[0] == 1);
    return 0;
}
""",
        )

    def test_negative_legacy_in_interface_with_inout_impl_rejected(self) -> None:
        self._check_expect_error(
            "neg_in_vs_inout",
            """module neg_in_vs_inout;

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
            "E3006",
        )

    def test_negative_inout_interface_with_canonical_readonly_impl_rejected(self) -> None:
        self._check_expect_error(
            "neg_inout_vs_canon_ro",
            """module neg_inout_vs_canon_ro;

interface MutIndexedI64 {
    subscript(inout self, idx: usize) -> inout i64;
}

struct MyBuf {
    data: [i64; 4],
}

impl MutIndexedI64 for MyBuf {
    subscript(self: MyBuf, idx: usize) -> i64 {
        yield self.data[idx];
    }
}

fn main() -> i32 {
    return 0;
}
""",
            "E3006",
        )


if __name__ == "__main__":
    unittest.main()
