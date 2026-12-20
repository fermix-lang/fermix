"""Regression tests for passing struct fixed-size array fields to slice parameters."""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase, run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase, run_cmd as _run


class StructArrayFieldSliceArgTests(Stage1TestCase):
    work_prefix = "fermix_struct_arr_slice_"

    def _run_e2e_sanitized(self, case_name: str, source: str, expected_rc: int = 0) -> str:
        c_text, _ = self.check_emit_compile_run(case_name, source, expected_rc=expected_rc)
        c_path = self.work / f"{case_name}.c"
        bin_path = self.work / f"{case_name}_san"
        cc = "gcc"
        comp = subprocess.run(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                str(c_path),
                "-o",
                str(bin_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            comp.returncode,
            0,
            f"ASan+UBSan compile failed:\nSTDOUT:\n{comp.stdout}\nSTDERR:\n{comp.stderr}\nC:\n{c_text}",
        )
        run = subprocess.run(
            [str(bin_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            run.returncode,
            expected_rc,
            f"ASan+UBSan run failed:\nSTDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}",
        )
        return c_text

    def test_in_struct_param_u8_array_field_to_in_slice(self) -> None:
        source = """\
module struct_arr_in_slice;

struct Holder {
    buf: [u8; 8],
    count: i64
}

fn sum_bytes(in data: [u8]) -> i64 {
    var total: i64 = 0;
    var i: usize = 0;
    while i < data.len {
        total += data[i] as i64;
        i += 1;
    }
    return total;
}

fn check_holder(in h: Holder) -> i64 {
    return sum_bytes(in h.buf);
}

fn main() -> i32 {
    var h = Holder.{ buf: [1u8, 2u8, 3u8, 4u8, 5u8, 6u8, 7u8, 8u8], count: 8 };
    let total = check_holder(in h);
    if total != 36 {
        return 1;
    }
    return 0;
}
"""
        c_text = self._run_e2e_sanitized("in_struct_u8_to_in_slice", source, expected_rc=0)
        self.assertIn("h->buf, (size_t)8", c_text)
        self.assertNotIn("&(h->buf)", c_text)

    def test_inout_struct_param_u8_array_field_to_inout_slice_mutates_in_place(self) -> None:
        source = """\
module struct_arr_inout_slice;

struct Holder {
    buf: [u8; 6],
    tag: i32
}

fn fill_seq(inout data: [u8], base: u8) {
    var i: usize = 0;
    while i < data.len {
        data[i] = (base + (i as u8));
        i += 1;
    }
}

fn populate_holder(inout h: Holder, base: u8) {
    fill_seq(inout h.buf, base);
}

fn main() -> i32 {
    var h = Holder.{ buf: [0u8, 0u8, 0u8, 0u8, 0u8, 0u8], tag: 7 };
    populate_holder(inout h, 10u8);
    if h.buf[0] != 10u8 { return 1; }
    if h.buf[5] != 15u8 { return 2; }
    if h.tag != 7 { return 3; }
    return 0;
}
"""
        c_text = self._run_e2e_sanitized("inout_struct_u8_to_inout_slice", source, expected_rc=0)
        self.assertIn("h->buf, (size_t)6", c_text)
        self.assertNotIn("&(h->buf)", c_text)

    def test_value_local_struct_i64_array_field_to_in_and_inout_slice(self) -> None:
        source = """\
module value_struct_i64_slice;

struct Holder {
    vals: [i64; 4]
}

fn sum_i64(in xs: [i64]) -> i64 {
    var s: i64 = 0;
    var i: usize = 0;
    while i < xs.len {
        s += xs[i];
        i += 1;
    }
    return s;
}

fn double_i64(inout xs: [i64]) {
    var i: usize = 0;
    while i < xs.len {
        xs[i] = xs[i] * 2;
        i += 1;
    }
}

fn main() -> i32 {
    var h = Holder.{ vals: [10, 20, 30, 40] };
    let before = sum_i64(in h.vals);
    if before != 100 { return 1; }
    double_i64(inout h.vals);
    let after = sum_i64(in h.vals);
    if after != 200 { return 2; }
    if h.vals[3] != 80 { return 3; }
    return 0;
}
"""
        c_text = self._run_e2e_sanitized("value_struct_i64_slice", source, expected_rc=0)
        self.assertIn("h.vals, (size_t)4", c_text)
        self.assertNotIn("&(h.vals)", c_text)

    def test_nested_struct_array_field_to_slice(self) -> None:
        source = """\
module nested_struct_arr_slice;

struct Inner {
    arr: [u8; 4]
}

struct Outer {
    b: Inner,
    marker: i64
}

fn sum_bytes(in xs: [u8]) -> i64 {
    var s: i64 = 0;
    var i: usize = 0;
    while i < xs.len {
        s += xs[i] as i64;
        i += 1;
    }
    return s;
}

fn bump_bytes(inout xs: [u8]) {
    var i: usize = 0;
    while i < xs.len {
        xs[i] = xs[i] + 1u8;
        i += 1;
    }
}

fn read_outer(in a: Outer) -> i64 {
    return sum_bytes(in a.b.arr);
}

fn mutate_outer(inout a: Outer) {
    bump_bytes(inout a.b.arr);
}

fn main() -> i32 {
    var a = Outer.{ b: Inner.{ arr: [1u8, 2u8, 3u8, 4u8] }, marker: 9 };
    if sum_bytes(in a.b.arr) != 10 { return 1; }
    if read_outer(in a) != 10 { return 2; }
    mutate_outer(inout a);
    if read_outer(in a) != 14 { return 3; }
    bump_bytes(inout a.b.arr);
    if a.b.arr[0] != 3u8 || a.b.arr[3] != 6u8 { return 4; }
    return 0;
}
"""
        c_text = self._run_e2e_sanitized("nested_struct_arr_slice", source, expected_rc=0)
        self.assertIn("a.b.arr, (size_t)4", c_text)
        self.assertIn("a->b.arr, (size_t)4", c_text)

    def test_in_struct_param_array_field_rejected_for_inout_slice_e1008(self) -> None:
        source = """\
module reject_in_struct_inout_slice;

struct Holder {
    buf: [u8; 4]
}

fn mutate(inout xs: [u8]) {
    if xs.len > 0 {
        xs[0] = 9u8;
    }
}

fn bad(in s: Holder) {
    mutate(inout s.buf);
}

fn main() -> i32 {
    var h = Holder.{ buf: [1u8, 2u8, 3u8, 4u8] };
    bad(in h);
    return 0;
}
"""
        src_path = self.work / "reject_in_struct_inout_slice.fmx"
        src_path.write_text(source, encoding="utf-8")
        chk = _run([str(self.stage1), "check", str(src_path)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E1008", chk.stdout + chk.stderr)

    def test_immutable_let_struct_array_field_rejected_for_inout_slice_e1008(self) -> None:
        source = """\
module reject_let_struct_inout_slice;

struct Holder {
    vals: [i64; 4]
}

fn mutate(inout xs: [i64]) {
    if xs.len > 0 {
        xs[0] = 99;
    }
}

fn main() -> i32 {
    let h = Holder.{ vals: [1, 2, 3, 4] };
    mutate(inout h.vals);
    return 0;
}
"""
        src_path = self.work / "reject_let_struct_inout_slice.fmx"
        src_path.write_text(source, encoding="utf-8")
        chk = _run([str(self.stage1), "check", str(src_path)])
        self.assertNotEqual(chk.returncode, 0)
        self.assertIn("E1008", chk.stdout + chk.stderr)


if __name__ == "__main__":
    unittest.main()
