"""Contract and end-to-end C23 tests for void `.inout.method(...)` lowering (`Refs: #613`)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from tests._stage1_harness import (
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from _stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from _stage1_harness import (
        run_cmd as _run,
    )


class VoidInoutMethodLoweringTests(unittest.TestCase):
    """Verify C23 lowering of `.inout.method(...)` for slice, `inout`, `in`, and mixed args."""

    def test_void_and_value_inout_method_args_end_to_end(self) -> None:
        cc = find_cc()
        if cc is None:
            self.skipTest("No C compiler found")

        src = """module void_inout_method_test;

struct Tag {
    val: i64,
}

struct Buf {
    total: i64,
    first_byte: u8,
}

impl Buf {
    fn noop(inout self: Buf) {
        self.total += 1;
    }

    fn push_bytes(inout self: Buf, data: [u8]) {
        if data.len > 0 {
            self.first_byte = data[0];
        }
        self.total += data.len as i64;
    }

    fn push_tag(inout self: Buf, inout t: Tag) {
        self.total += t.val;
        t.val = 99;
    }

    fn push_in_tag(inout self: Buf, in t: Tag) {
        self.total += t.val;
    }

    fn push_mixed(inout self: Buf, data: [u8], inout t: Tag, k: i64) {
        if data.len > 0 {
            self.first_byte = data[0];
        }
        self.total += data.len as i64 + t.val + k;
        t.val = 77;
    }

    fn push_ret(inout self: Buf, data: [u8], inout t: Tag) -> i64 {
        if data.len > 0 {
            self.first_byte = data[0];
        }
        self.total += data.len as i64 + t.val;
        t.val = 55;
        return self.total;
    }
}

fn check_param_receiver(inout b: Buf, data: [u8], inout t: Tag) -> i64 {
    b.inout.noop();
    b.inout.push_bytes(data);
    b.inout.push_tag(inout t);
    b.inout.push_in_tag(in t);
    b.inout.push_mixed(data, inout t, 10);
    let r: i64 = b.inout.push_ret(data, inout t);
    return r;
}

pub fn main() -> i32 {
    var b: Buf = Buf.{ total: 0, first_byte: 0 };
    var t: Tag = Tag.{ val: 5 };
    let arr: [u8; 3] = [42, 2, 3];

    // Local value receiver: must take &b, expand slice fat pointer, and strip inout/in keywords.
    b.inout.noop();
    b.inout.push_bytes(arr);
    b.inout.push_tag(inout t);
    b.inout.push_in_tag(in t);
    b.inout.push_mixed(arr, inout t, 10);
    let r1: i64 = b.inout.push_ret(arr, inout t);
    // total: 1 + 3 + 5 + 99 + (3 + 99 + 10) + (3 + 77) = 300; t.val = 55
    if r1 != 300 || b.first_byte != 42 || t.val != 55 {
        return 1;
    }

    // Inout pointer receiver: must pass b directly (not &b) and t directly (not (*t)).
    var t2: Tag = Tag.{ val: 7 };
    let r2: i64 = check_param_receiver(inout b, arr, inout t2);
    // total: 300 + 1 + 3 + 7 + 99 + (3 + 99 + 10) + (3 + 77) = 602; t2.val = 55
    if r2 != 602 || b.total != 602 || t2.val != 55 {
        return 2;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_void_inout_") as tmpdir:
            tmp = Path(tmpdir)
            std_flag = detect_c_std_flag(cc, tmp)
            stage1 = resolve_stage1_compiler(tmp, cc=cc)
            fmx_path = tmp / "void_inout_method_test.fmx"
            c_path = tmp / "void_inout_method_test.c"
            exe_path = tmp / f"void_inout_method_test{EXE_SUFFIX}"
            fmx_path.write_text(src, encoding="utf-8")

            c_gen = _run([str(stage1), str(fmx_path), str(c_path)], cwd=ROOT)
            self.assertEqual(c_gen.returncode, 0, f"Stage-1 emit failed:\n{c_gen.stderr}\n{c_gen.stdout}")

            c_text = c_path.read_text(encoding="utf-8")
            self.assertNotIn("inout,", c_text, f"Leaked `inout` keyword in C output:\n{c_text}")
            self.assertIn("Buf_push_bytes(&b, arr, (size_t)3);", c_text)
            self.assertIn("Buf_push_tag(&b, &t);", c_text)
            self.assertIn("Buf_push_in_tag(&b, &(t));", c_text)
            self.assertIn("Buf_push_mixed(&b, arr, (size_t)3, &t, 10);", c_text)
            self.assertIn("Buf_push_bytes(b, data, data_len);", c_text)
            self.assertIn("Buf_push_tag(b, t);", c_text)
            self.assertIn("Buf_push_in_tag(b, t);", c_text)
            self.assertIn("Buf_push_mixed(b, data, data_len, t, 10);", c_text)
            self.assertIn("int64_t r = Buf_push_ret(b, data, data_len, t);", c_text)

            cc_res = _run(
                [cc, std_flag, "-O2", "-Wall", "-Wextra", "-Werror", str(c_path), "-o", str(exe_path)],
                cwd=ROOT,
            )
            self.assertEqual(cc_res.returncode, 0, f"C compile failed:\n{cc_res.stderr}\n{cc_res.stdout}")

            run_res = _run([str(exe_path)], cwd=tmp)
            self.assertEqual(run_res.returncode, 0, f"Binary returned {run_res.returncode}:\n{run_res.stderr}\n{run_res.stdout}")


if __name__ == "__main__":
    unittest.main()
