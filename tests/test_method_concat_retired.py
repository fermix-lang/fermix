"""Behavior tests for retirement of legacy `<type>_<method>` method-call concat sugar (`Refs: #833`)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from tests._stage1_harness import (
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from _stage1_harness import (
        run_cmd as _run,
    )


class MethodConcatRetiredTests(unittest.TestCase):
    """Legacy `<Type>_<method>` concat sugar must fail check; impl/free calls succeed."""

    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_method_concat_retired_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check(self, name: str, source: str):
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        return _run([str(self.fermix1), "check", fmx.name], cwd=self.work)

    def _build_and_run(self, name: str, source: str):
        fmx = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        bin_path = self.work / f"{name}{EXE_SUFFIX}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", fmx.name], cwd=self.work)
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", fmx.name, c_path.name], cwd=self.work)
        self.assertEqual(emit.returncode, 0, f"emit failed for {name}:\n{emit.stdout}\n{emit.stderr}")

        cc = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_C.parent}",
                "-o",
                str(bin_path),
                "-pthread",
            ]
        )
        self.assertEqual(cc.returncode, 0, f"C23 compile failed for {name}:\n{cc.stdout}\n{cc.stderr}")

        return _run([str(bin_path)], cwd=self.work)

    def test_legacy_concat_method_call_rejected_with_impl_hint(self) -> None:
        proc = self._check(
            "legacy_concat",
            """
struct Box {
    v: i64,
}

fn box_get(x: Box) -> i64 {
    return x.v;
}

fn main() -> i64 using (IO) {
    let b: Box = Box.{ v: 7 };
    return b.get();
}
""",
        )
        self.assertNotEqual(proc.returncode, 0, f"expected concat sugar rejection:\n{proc.stdout}\n{proc.stderr}")
        output = proc.stdout + proc.stderr
        self.assertIn("E1007", output)
        self.assertIn("legacy `<Type>_<method>`", output)
        self.assertIn("impl Box", output)
        self.assertIn("box_get", output)

    def test_legacy_concat_inout_method_call_rejected(self) -> None:
        proc = self._check(
            "legacy_concat_inout",
            """
struct Box {
    v: i64,
}

fn box_set(inout x: Box, val: i64) {
    x.v = val;
}

fn main() -> i64 using (IO) {
    var b: Box = Box.{ v: 1 };
    b.inout.set(9);
    return b.v;
}
""",
        )
        self.assertNotEqual(proc.returncode, 0, f"expected inout concat sugar rejection:\n{proc.stdout}\n{proc.stderr}")
        output = proc.stdout + proc.stderr
        self.assertIn("E1007", output)
        self.assertIn("impl Box", output)

    def test_impl_method_call_compiles_and_exits_zero(self) -> None:
        run = self._build_and_run(
            "impl_method",
            """
struct Box {
    v: i64,
}

impl Box {
    fn get(self: Box) -> i64 {
        return self.v;
    }
}

fn main() -> i64 using (IO) {
    let b: Box = Box.{ v: 7 };
    if b.get() == 7 {
        return 0;
    }
    return 1;
}
""",
        )
        self.assertEqual(run.returncode, 0, f"impl method run failed:\n{run.stdout}\n{run.stderr}")

    def test_direct_free_function_call_still_allowed(self) -> None:
        run = self._build_and_run(
            "direct_free",
            """
struct Box {
    v: i64,
}

fn box_get(x: Box) -> i64 {
    return x.v;
}

fn main() -> i64 using (IO) {
    let b: Box = Box.{ v: 7 };
    if box_get(b) == 7 {
        return 0;
    }
    return 1;
}
""",
        )
        self.assertEqual(run.returncode, 0, f"direct free fn run failed:\n{run.stdout}\n{run.stderr}")

    def test_generic_interface_method_dispatch_unaffected(self) -> None:
        run = self._build_and_run(
            "generic_interface_method",
            """
interface Measured {
    fn measure(self: Self) -> i64;
}

struct Seg {
    len: i64,
}

impl Measured for Seg {
    fn measure(self: Seg) -> i64 {
        return self.len;
    }
}

fn total[T](item: T) -> i64
    where T: Measured,
{
    return item.measure();
}

fn main() -> i64 using (IO) {
    let s: Seg = Seg.{ len: 42 };
    if total.[Seg](s) == 42 {
        return 0;
    }
    return 1;
}
""",
        )
        self.assertEqual(run.returncode, 0, f"generic interface run failed:\n{run.stdout}\n{run.stderr}")

    def test_generic_interface_bound_not_misclassified_as_concat_suffix(self) -> None:
        run = self._build_and_run(
            "generic_interface_suffix",
            """
interface Measurable {
    fn measure(self: Self) -> i64;
}

struct Segment {
    len: i64,
}

impl Measurable for Segment {
    fn measure(self: Segment) -> i64 {
        return self.len;
    }
}

fn double_measure[T](item: T) -> i64
    where T: Measurable,
{
    return item.measure() * 2;
}

fn main() -> i64 using (IO) {
    let s: Segment = Segment.{ len: 21 };
    if double_measure.[Segment](s) == 42 {
        return 0;
    }
    return 1;
}
""",
        )
        self.assertEqual(run.returncode, 0, f"generic interface suffix run failed:\n{run.stdout}\n{run.stderr}")


if __name__ == "__main__":
    unittest.main()
