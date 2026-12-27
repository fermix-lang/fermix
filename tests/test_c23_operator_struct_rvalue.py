"""Contract test: C23 lowering wraps large-struct / in-param operator operands as compound literals."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SAMPLE_FMX = """\
struct Rgb {
    r: i64,
    g: i64,
    b: i64,
}

impl Rgb {
    fn add(self, rhs: Rgb) -> Rgb {
        return Rgb.{ r: self.r + rhs.r, g: self.g + rhs.g, b: self.b + rhs.b };
    }

    fn neg(self) -> Rgb {
        return Rgb.{ r: 0 - self.r, g: 0 - self.g, b: 0 - self.b };
    }

    fn eq(self, rhs: Rgb) -> bool {
        return self.r == rhs.r && self.g == rhs.g && self.b == rhs.b;
    }

    fn ne(self, rhs: Rgb) -> bool {
        return self.r != rhs.r || self.g != rhs.g || self.b != rhs.b;
    }
}

fn make_rgb(r: i64, g: i64, b: i64) -> Rgb {
    return Rgb.{ r: r, g: g, b: b };
}

fn take_rgb(in c: Rgb) -> i64 {
    return c.r + c.g + c.b;
}

fn main() -> i32 {
    let a: Rgb = make_rgb(1, 2, 3);
    let b: Rgb = make_rgb(4, 5, 6);
    if !(make_rgb(5, 7, 9) == (a + b)) {
        return 1;
    }
    if make_rgb(1, 2, 3) != a {
        return 2;
    }
    let n: Rgb = -make_rgb(1, 2, 3);
    if !(n == make_rgb(-1, -2, -3)) {
        return 3;
    }
    if take_rgb(in make_rgb(10, 20, 30)) != 60 {
        return 4;
    }
    return 0;
}
"""


def _resolve_stage1_bin() -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    candidate = ROOT / ("target/fermix1.exe" if os.name == "nt" else "target/fermix1")
    if candidate.is_file():
        return candidate
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


def _find_c_compiler() -> str:
    env_cc = os.environ.get("CC", "").strip()
    if env_cc and shutil.which(env_cc):
        return env_cc
    for cand in ("gcc", "clang"):
        found = shutil.which(cand)
        if found:
            return found
    raise unittest.SkipTest("No C compiler found on PATH")


class C23OperatorStructRvalueTests(unittest.TestCase):
    def test_large_struct_rvalue_operator_and_in_param(self) -> None:
        fermix1 = _resolve_stage1_bin()
        cc = _find_c_compiler()
        with tempfile.TemporaryDirectory(prefix="fmx_op_rvalue_") as td:
            tmp = Path(td)
            src = tmp / "sample.fmx"
            out_c = tmp / "sample.c"
            out_bin = tmp / ("sample.exe" if os.name == "nt" else "sample")
            src.write_text(SAMPLE_FMX, encoding="utf-8")

            emit = subprocess.run(
                [str(fermix1), "emit", "--c-std=c23", str(src), str(out_c)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")

            c_code = out_c.read_text(encoding="utf-8")
            self.assertIn("(const Rgb[1]){", c_code)

            compile_cmd = [
                cc,
                "-std=c23",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{ROOT / 'runtime'}",
                str(out_c),
                str(ROOT / "runtime" / "fermix_std.c"),
                "-o",
                str(out_bin),
            ]
            if os.name != "nt":
                compile_cmd.extend(["-pthread", "-lm"])
            comp = subprocess.run(compile_cmd, capture_output=True, text=True, check=False)
            self.assertEqual(comp.returncode, 0, f"gcc failed:\n{comp.stdout}\n{comp.stderr}")

            run = subprocess.run([str(out_bin)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, f"binary failed: rc={run.returncode}")


if __name__ == "__main__":
    unittest.main()
