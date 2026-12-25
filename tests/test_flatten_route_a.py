"""Tests aligning `@flatten` (`E6001`) large-parameter audit with Route A (`Refs: #613`).

Under Route A (`SPEC.md` §3.1), internal non-exported, non-generic free functions
and `impl` methods automatically lower read-only `x: T` large struct parameters
to `const T * FMX_RESTRICT`. `@flatten` (`E6001`) must therefore accept those
functions while continuing to reject functions that still pass >64B aggregates
by value (`export "C"`, `pub` under `--lib`, generic functions/impls,
`var`/`sink` parameters) as well as large fixed-array parameters `[T; N]`.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from tests._stage1_harness import (
        RUNTIME_C,
        asan_env,
        detect_c_std_flag,
        find_cc,
    )
    from tests._stage1_harness import (
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from _stage1_harness import (
        RUNTIME_C,
        asan_env,
        detect_c_std_flag,
        find_cc,
    )
    from _stage1_harness import (
        run_cmd as _run,
    )

SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STAGE1_SRC = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def _rel(path: Path) -> str:
    return os.path.relpath(path, ROOT).replace("\\", "/")


def _build_stage1_cur(work: Path, cc: str, c_std: str) -> Path:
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
    emit_res = _run([str(seed_bin), "emit", _rel(STAGE1_SRC), _rel(stage1_c)])
    if emit_res.returncode != 0:
        raise RuntimeError(
            f"seed emit failed (rc={emit_res.returncode}):\n{emit_res.stdout}\n{emit_res.stderr}"
        )
    stage1_bin = work / f"stage1_cur{EXE_SUFFIX}"
    comp_res = _run(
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
        ]
    )
    if comp_res.returncode != 0:
        raise RuntimeError(
            f"stage1 C compile failed (rc={comp_res.returncode}):\n{comp_res.stdout}\n{comp_res.stderr}"
        )
    return stage1_bin


class FlattenRouteATests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(dir=ROOT, prefix=".tmp_flatten_route_a_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = _build_stage1_cur(cls.work, cls.cc, cls.c_std)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check(self, name: str, source: str, use_emit_lib: bool = False) -> tuple[int, str]:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        if use_emit_lib:
            out_prefix = self.work / f"{name}_lib"
            proc = _run([str(self.fermix1), "emit", "--lib", _rel(fmx), _rel(out_prefix)])
        else:
            proc = _run([str(self.fermix1), "check", _rel(fmx)])
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    def test_internal_static_readonly_large_struct_accepted_and_lowered(self) -> None:
        source = (
            "module route_a_pos;\n"
            "struct BigBuf { pub data: [u8; 128], pub tag: i64 }\n"
            "impl BigBuf {\n"
            "    @flatten fn sum_tag(self: BigBuf, idx: usize) -> i64 {\n"
            "        return (self.data[idx & 127] as i64) + self.tag;\n"
            "    }\n"
            "}\n"
            "struct Holder { pub v: i64 }\n"
            "impl Holder {\n"
            "    @flatten fn read_big(self, b: BigBuf, idx: usize) -> i64 {\n"
            "        return (b.data[idx & 127] as i64) + self.v;\n"
            "    }\n"
            "}\n"
            "@flatten fn read_at(b: BigBuf, idx: usize) -> i64 {\n"
            "    return (b.data[idx & 127] as i64) + b.tag;\n"
            "}\n"
            "@flatten fn read_let(let b: BigBuf, idx: usize) -> i64 {\n"
            "    return read_at(b, idx);\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    var buf: BigBuf = BigBuf.{ data: [0; 128], tag: 10 };\n"
            "    buf.data[3] = 7;\n"
            "    let h: Holder = Holder.{ v: 5 };\n"
            "    @assert(read_let(buf, 3) == 17);\n"
            "    @assert(buf.sum_tag(3) == 17);\n"
            "    @assert(h.read_big(buf, 3) == 12);\n"
            "    return 0;\n"
            "}\n"
        )
        fmx = self.work / "route_a_pos.fmx"
        c_path = self.work / "route_a_pos.c"
        exe_path = self.work / f"route_a_pos{EXE_SUFFIX}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", _rel(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", _rel(fmx), _rel(c_path)])
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        c_src = c_path.read_text(encoding="utf-8")
        self.assertIn("const BigBuf * FMX_RESTRICT", c_src)

        cc_args = [
            self.cc,
            self.c_std,
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-Iruntime",
            *(["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else []),
            _rel(c_path),
            _rel(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread", "-fsanitize=address,undefined"]),
            "-o",
            _rel(exe_path),
        ]
        comp = _run(cc_args)
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stdout}\n{comp.stderr}")

        run = _run([str(exe_path)], env=asan_env(halt_on_error=True))
        self.assertEqual(run.returncode, 0, f"run failed:\n{run.stdout}\n{run.stderr}")

    def test_still_byval_cases_rejected_with_route_a_diag(self) -> None:
        cases: list[tuple[str, str, bool]] = [
            (
                "neg_export_c",
                'module t; frozen struct Big { pub data: [u8; 128] } @flatten export "C" fn bad(b: Big) -> u8 { return b.data[0]; }\n',
                False,
            ),
            (
                "neg_export_attr",
                'module t; frozen struct Big { pub data: [u8; 128] } @export("C") @flatten fn bad(b: Big) -> u8 { return b.data[0]; }\n',
                False,
            ),
            (
                "neg_generic_impl_method",
                "module t; struct S[T] { pub v: T } struct Big { pub data: [u8; 128] } impl[T] S[T] { @flatten fn bad(self, b: Big) -> u8 { return b.data[0]; } }\n",
                False,
            ),
            (
                "neg_generic_fn",
                "module t; struct Big { pub data: [u8; 128] } @flatten fn bad[T](b: Big, x: T) -> T { let _u: u8 = b.data[0]; return x; }\n",
                False,
            ),
            (
                "neg_var_param",
                "module t; struct Big { pub data: [u8; 128] } @flatten fn bad(var b: Big) -> u8 { return b.data[0]; }\n",
                False,
            ),
            (
                "neg_sink_param",
                "module t; struct Big { pub data: [u8; 128] } @flatten fn bad(sink b: Big) -> u8 { return b.data[0]; }\n",
                False,
            ),
            (
                "neg_fixed_array",
                "module t; @flatten fn bad_arr(a: [u64; 16]) -> u64 { return a[0]; }\n",
                False,
            ),
            (
                "neg_pub_check",
                "module t; frozen struct Big { pub data: [u8; 128] } @flatten pub fn bad(b: Big) -> u8 { return b.data[0]; }\n",
                False,
            ),
            (
                "neg_pub_lib_mode",
                "module t; frozen struct Big { pub data: [u8; 128] } @flatten pub fn bad(b: Big) -> u8 { return b.data[0]; }\n",
                True,
            ),
        ]
        for name, source, use_emit_lib in cases:
            with self.subTest(case=name):
                rc, diag = self._check(name, source, use_emit_lib=use_emit_lib)
                self.assertNotEqual(rc, 0, f"expected E6001 for {name}, got rc=0:\n{diag}")
                self.assertIn("E6001", diag, f"expected E6001 for {name}:\n{diag}")
                self.assertNotIn("use `in`", diag, f"obsolete Route A advice in {name}:\n{diag}")


if __name__ == "__main__":
    unittest.main()
