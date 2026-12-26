"""Contract tests for Issue #613 Item 2 (Route A: default read-only borrow).

Verifies:
1. Internal (non-`export "C"`, non-generic) functions automatically lower large
   default read-only struct parameters (`x: T`, >16B) to `const T * FMX_RESTRICT`
   at prototype, definition, body dereference, and call sites, pass
   `-Wall -Wextra -Werror` + runtime execution, and are accepted by `@flatten`
   (`E6001`). Small structs (<=16B) remain by-value. Legacy `in x: T` remains
   accepted during the transition window.
2. `export "C"` boundary behavior is unchanged: default `x: T` for a large
   frozen struct is NOT auto-lowered to `const T * FMX_RESTRICT`.
3. `fermix-fmt` mechanically normalizes `in x: T` (and legacy `let x: T`)
   parameter modifiers to canonical `x: T` idempotently.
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
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        asan_env,
        detect_c_std_flag,
        find_cc,
        run_cmd as _run,
    )

SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_SRC = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def _rel(path: Path) -> str:
    return os.path.relpath(path, ROOT).replace("\\", "/")


def _build_stage1(work: Path, cc: str, c_std: str) -> Path:
    override = os.environ.get("FERMIX_STAGE1_BIN")
    if override and Path(override).is_file():
        return Path(override)

    seed_bin = work / f"seed_fermix1{EXE_SUFFIX}"
    _run(
        [
            cc,
            c_std,
            "-O2",
            "-DFMX_SINGLE_THREADED",
            "-fwrapv",
            "-Iruntime",
            _rel(SEED_C),
            _rel(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            _rel(seed_bin),
        ],
        check=True,
    )
    stage1_c = work / "stage1_cur.c"
    _run([str(seed_bin), "emit", _rel(STAGE1_SRC), _rel(stage1_c)], check=True)
    stage1_bin = work / f"stage1_cur{EXE_SUFFIX}"
    _run(
        [
            cc,
            c_std,
            "-O2",
            "-DFMX_SINGLE_THREADED",
            "-fwrapv",
            "-Iruntime",
            _rel(stage1_c),
            _rel(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            _rel(stage1_bin),
        ],
        check=True,
    )
    return stage1_bin


class ReadonlyBorrowRouteAContractTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path
    fmt_bin: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(dir=ROOT, prefix=".tmp_ro_borrow_ra_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = _build_stage1(cls.work, cls.cc, cls.c_std)
        fmt_src = ROOT / "tools" / "fermix-fmt" / "fermix_fmt.fmx"
        fmt_c = cls.work / "fermix_fmt.c"
        cls.fmt_bin = cls.work / f"fermix-fmt{EXE_SUFFIX}"
        _run([str(cls.fermix1), "emit", _rel(fmt_src), _rel(fmt_c)], check=True)
        _run(
            [
                cls.cc,
                cls.c_std,
                "-O2",
                "-DFMX_SINGLE_THREADED",
                "-fwrapv",
                "-Iruntime",
                _rel(fmt_c),
                _rel(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                _rel(cls.fmt_bin),
            ],
            check=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def test_internal_large_default_param_emits_const_restrict_and_passes_flatten(self) -> None:
        source = (
            "module ro_borrow_route_a;\n"
            "struct Small { pub x: i64, pub y: i64 }\n"
            "struct Big { pub data: [u8; 128], pub tag: i64 }\n"
            "fn sum_small(s: Small) -> i64 {\n"
            "    return s.x + s.y;\n"
            "}\n"
            "@flatten fn read_big_default(b: Big, idx: usize) -> i64 {\n"
            "    return (b.data[idx & 127] as i64) + b.tag;\n"
            "}\n"
            "fn read_big_legacy_in(in b: Big, idx: usize) -> i64 {\n"
            "    return (b.data[idx & 127] as i64) + b.tag;\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    let s: Small = Small.{ x: 3, y: 4 };\n"
            "    var b: Big = Big.{ data: [0; 128], tag: 100 };\n"
            "    b.data[5] = 23;\n"
            "    @assert(sum_small(s) == 7);\n"
            "    @assert(read_big_default(b, 5) == 123);\n"
            "    @assert(read_big_legacy_in(in b, 5) == 123);\n"
            "    return 0;\n"
            "}\n"
        )
        fmx = self.work / "ro_borrow.fmx"
        c_path = self.work / "ro_borrow.c"
        exe = self.work / f"ro_borrow{EXE_SUFFIX}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", _rel(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", _rel(fmx), _rel(c_path)])
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        c_src = c_path.read_text(encoding="utf-8")

        self.assertIn("const Big * FMX_RESTRICT b", c_src)
        self.assertIn("Small s", c_src)
        self.assertNotIn("const Small * FMX_RESTRICT", c_src)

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

    def test_export_c_boundary_remains_by_value(self) -> None:
        source = (
            "module export_c_unchanged;\n"
            "frozen struct BigAbi { pub data: [u8; 32], pub tag: i64 }\n"
            'export "C" fn read_abi(b: BigAbi) -> i64 {\n'
            "    return (b.data[0] as i64) + b.tag;\n"
            "}\n"
        )
        fmx = self.work / "export_c_unchanged.fmx"
        c_path = self.work / "export_c_unchanged.c"
        fmx.write_text(source, encoding="utf-8")

        emit = _run([str(self.fermix1), "emit", _rel(fmx), _rel(c_path)])
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        c_src = c_path.read_text(encoding="utf-8")

        self.assertIn("int64_t read_abi(BigAbi b)", c_src)
        self.assertNotIn("const BigAbi * FMX_RESTRICT", c_src)

    def test_fermix_fmt_normalizes_in_and_let_params_idempotently(self) -> None:
        source = (
            "module fmt_norm;\n"
            "struct Big { pub data: [u8; 32], pub tag: i64 }\n"
            "fn read_pair(in a: Big, let b: i64) -> i64 {\n"
            "    return (a.data[0] as i64) + b;\n"
            "}\n"
        )
        first = _run([str(self.fmt_bin)], input_text=source)
        self.assertEqual(first.returncode, 0, f"fmt pass 1 failed:\n{first.stderr}")
        self.assertIn("fn read_pair(a: Big, b: i64) -> i64 {\n", first.stdout)
        self.assertNotIn("in a:", first.stdout)
        self.assertNotIn("let b:", first.stdout)

        second = _run([str(self.fmt_bin)], input_text=first.stdout)
        self.assertEqual(second.returncode, 0, f"fmt pass 2 failed:\n{second.stderr}")
        self.assertEqual(second.stdout, first.stdout)


if __name__ == "__main__":
    unittest.main()
