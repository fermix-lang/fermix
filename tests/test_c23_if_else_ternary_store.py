"""Contract tests for pure same-lvalue if/else -> ternary store folding in C23 codegen."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve_stage1_bin() -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    candidate = ROOT / "target/fermix1"
    if candidate.is_file():
        return candidate
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


def _extract_fn_body(c_src: str, fn_name: str) -> str:
    m = re.search(rf"\b{re.escape(fn_name)}\s*\([^)]*\)\s*\{{", c_src)
    if not m:
        raise AssertionError(f"function {fn_name!r} not found in emitted C")
    depth = 0
    i = m.end() - 1
    while i < len(c_src):
        ch = c_src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return c_src[m.start() : i + 1]
        i += 1
    raise AssertionError(f"unterminated body for {fn_name!r}")


def _gcc_major_version(cc: str) -> int | None:
    try:
        res = subprocess.run([cc, "-dumpfullversion", "-dumpversion"], check=False, capture_output=True, text=True)
    except OSError:
        return None
    if res.returncode != 0:
        return None
    m = re.match(r"^(\d+)", res.stdout.strip())
    return int(m.group(1)) if m else None


class TestC23IfElseTernaryStore(unittest.TestCase):
    detect_c_std = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = os.environ.get("CC", "gcc")

    def _emit_c(self, fmx_path: Path, out_c: Path) -> str:
        res = subprocess.run(
            [str(self.fermix), "emit", str(fmx_path), str(out_c)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"emit failed:\n{res.stderr}\n{res.stdout}")
        return out_c.read_text(encoding="utf-8")

    def _compile_and_run(self, c_path: Path, bin_path: Path) -> subprocess.CompletedProcess[str]:
        comp = subprocess.run(
            [
                self.cc,
                "-pipe",
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(ROOT / "runtime"),
                str(c_path),
                str(ROOT / "runtime/fermix_std.c"),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(comp.returncode, 0, f"C compile failed:\n{comp.stderr}\n{comp.stdout}")
        return subprocess.run([str(bin_path)], cwd=ROOT, check=False, capture_output=True, text=True)

    def test_sat_add_u8_folds_to_single_ternary_store_and_runs_exact(self) -> None:
        src = """module ternary_store_pos;

fn sat_add_u8(in a: Slice[u8], in b: Slice[u8], inout dst: Slice[u8], n: usize)
    where requires(n <= a.len && n <= b.len && n <= dst.len)
{
    for i in 0..n {
        let sum: u32 = (a[i] as u32) + (b[i] as u32);
        if sum > 255 {
            dst[i] = 255;
        } else {
            dst[i] = sum as u8;
        }
    }
}

fn scalar_fold(x: i32) -> i32 {
    var r: i32 = 0;
    if x > 10 {
        r = x + 1;
    } else {
        r = x - 1;
    }
    return r;
}

fn main() -> i32 {
    var a: [u8; 8] = [0, 10, 200, 255, 128, 127, 50, 250];
    var b: [u8; 8] = [0, 20, 100, 1, 128, 128, 205, 10];
    var dst: [u8; 8] = [0; 8];
    sat_add_u8(in a, in b, inout dst, 8);
    let expected: [u8; 8] = [0, 30, 255, 255, 255, 255, 255, 255];
    for i in 0..8 {
        if dst[i] != expected[i] {
            return 1;
        }
    }
    if scalar_fold(20) != 21 {
        return 2;
    }
    if scalar_fold(5) != 4 {
        return 3;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_ternary_pos_") as td:
            fmx_path = Path(td) / "pos.fmx"
            c_path = Path(td) / "pos.c"
            bin_path = Path(td) / "pos_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            sat_body = _extract_fn_body(c_src, "sat_add_u8")
            loop_idx = sat_body.find("for (")
            self.assertGreaterEqual(loop_idx, 0, f"for loop not found in sat_add_u8:\n{sat_body}")
            sat_loop = sat_body[loop_idx:]
            self.assertIn("?", sat_loop)
            self.assertIn(":", sat_loop)
            self.assertNotIn("if (", sat_loop)
            # Single conditional store assignment to dst element via narrow u8 wrap-check.
            self.assertEqual(len(re.findall(r"dst\[i\]\s*=\s*\(\(.*\)\s*\?\s*\(.*\)\s*:\s*\(", sat_loop)), 1)
            self.assertIn("uint8_t __fmx_sat_a_", sat_loop)
            self.assertIn("uint8_t __fmx_sat_s_", sat_loop)
            self.assertNotIn("uint32_t sum", sat_loop)

            scalar_body = _extract_fn_body(c_src, "scalar_fold")
            self.assertIn("?", scalar_body)
            self.assertNotIn("if (", scalar_body)

            run = self._compile_and_run(c_path, bin_path)
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")

    def test_negative_cases_not_folded(self) -> None:
        src = """module ternary_store_neg;

fn side_fx(x: i32) -> i32 {
    return x + 1;
}

fn call_in_branch(cond: bool, x: i32) -> i32 {
    var r: i32 = 0;
    if cond {
        r = side_fx(x);
    } else {
        r = 0;
    }
    return r;
}

fn call_in_cond(x: i32) -> i32 {
    var r: i32 = 0;
    if side_fx(x) > 5 {
        r = 1;
    } else {
        r = 2;
    }
    return r;
}

fn mismatched_lvalue(cond: bool) -> i32 {
    var a: i32 = 0;
    var b: i32 = 0;
    if cond {
        a = 1;
    } else {
        b = 2;
    }
    return a + b;
}

fn multi_stmt_branch(cond: bool) -> i32 {
    var a: i32 = 0;
    var b: i32 = 0;
    if cond {
        b = 1;
        a = 2;
    } else {
        a = 3;
    }
    return a + b;
}

fn else_if_chain(x: i32) -> i32 {
    var a: i32 = 0;
    if x < 0 {
        a = -1;
    } else if x > 0 {
        a = 1;
    } else {
        a = 0;
    }
    return a;
}

fn main() -> i32 {
    if call_in_branch(true, 4) != 5 { return 1; }
    if call_in_cond(5) != 1 { return 2; }
    if mismatched_lvalue(false) != 2 { return 3; }
    if multi_stmt_branch(true) != 3 { return 4; }
    if else_if_chain(0) != 0 { return 5; }
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_ternary_neg_") as td:
            fmx_path = Path(td) / "neg.fmx"
            c_path = Path(td) / "neg.c"
            bin_path = Path(td) / "neg_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)
            for fn_name in (
                "call_in_branch",
                "call_in_cond",
                "mismatched_lvalue",
                "multi_stmt_branch",
                "else_if_chain",
            ):
                body = _extract_fn_body(c_src, fn_name)
                self.assertIn("if (", body, f"{fn_name} should NOT be folded")
                self.assertNotIn("?", body, f"{fn_name} should NOT emit ternary")

            run = self._compile_and_run(c_path, bin_path)
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")

    def test_sat_add_u8_variants_and_live_sum_fallback(self) -> None:
        src = """module ternary_store_sat_variants;

fn sat_add_u8_le(in a: Slice[u8], in b: Slice[u8], inout dst: Slice[u8], n: usize)
    where requires(n <= a.len && n <= b.len && n <= dst.len)
{
    for i in 0..n {
        let sum: u32 = (a[i] as u32) + (b[i] as u32);
        if sum <= 255 {
            dst[i] = sum as u8;
        } else {
            dst[i] = 255;
        }
    }
}

fn sat_add_u8_inplace(inout a: Slice[u8], in b: Slice[u8], n: usize)
    where requires(n <= a.len && n <= b.len)
{
    for i in 0..n {
        let sum: u32 = (a[i] as u32) + (b[i] as u32);
        if sum > 255 {
            a[i] = 255;
        } else {
            a[i] = sum as u8;
        }
    }
}

fn sat_add_u8_live_sum(in a: Slice[u8], in b: Slice[u8], inout dst: Slice[u8], n: usize) -> i32
    where requires(n <= a.len && n <= b.len && n <= dst.len)
{
    var hi: i32 = 0;
    for i in 0..n {
        let sum: u32 = (a[i] as u32) + (b[i] as u32);
        if sum > 255 {
            dst[i] = 255;
        } else {
            dst[i] = sum as u8;
        }
        if sum > 300 {
            hi += 1;
        }
    }
    return hi;
}

fn main() -> i32 {
    var a: [u8; 9] = [0, 0, 255, 255, 255, 127, 128, 200, 200];
    var b: [u8; 9] = [0, 255, 0, 1, 255, 128, 128, 55, 56];
    let expected: [u8; 9] = [0, 255, 255, 255, 255, 255, 255, 255, 255];
    var dst: [u8; 9] = [0; 9];

    sat_add_u8_le(in a, in b, inout dst, 9);
    for i in 0..9 {
        if dst[i] != expected[i] {
            return 1;
        }
    }

    let hi: i32 = sat_add_u8_live_sum(in a, in b, inout dst, 9);
    if hi != 1 {
        return 2;
    }
    for i in 0..9 {
        if dst[i] != expected[i] {
            return 3;
        }
    }

    sat_add_u8_inplace(inout a, in b, 9);
    for i in 0..9 {
        if a[i] != expected[i] {
            return 4;
        }
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_ternary_sat_var_") as td:
            fmx_path = Path(td) / "var.fmx"
            c_path = Path(td) / "var.c"
            bin_path = Path(td) / "var_bin"
            fmx_path.write_text(src, encoding="utf-8")

            c_src = self._emit_c(fmx_path, c_path)

            le_body = _extract_fn_body(c_src, "sat_add_u8_le")
            self.assertIn("uint8_t __fmx_sat_a_", le_body)
            self.assertNotIn("uint32_t sum", le_body)
            self.assertNotIn("if (", le_body[le_body.find("for (") :])

            ip_body = _extract_fn_body(c_src, "sat_add_u8_inplace")
            self.assertIn("uint8_t __fmx_sat_a_", ip_body)
            self.assertNotIn("uint32_t sum", ip_body)
            self.assertNotIn("if (", ip_body[ip_body.find("for (") :])

            live_body = _extract_fn_body(c_src, "sat_add_u8_live_sum")
            self.assertIn("uint32_t sum", live_body)
            self.assertNotIn("__fmx_sat_a_", live_body)
            self.assertIn("?", live_body)

            run = self._compile_and_run(c_path, bin_path)
            self.assertEqual(run.returncode, 0, f"unexpected rc={run.returncode}: {run.stderr}")

    def test_gcc16_vectorizes_sat_add_u8_to_paddusb(self) -> None:
        ver = _gcc_major_version(self.cc)
        if ver is None or ver < 15:
            self.skipTest(f"host CC {self.cc!r} is GCC {ver} (< 15)")

        src = """module ternary_store_vec;

export fn sat_add_u8(in a: Slice[u8], in b: Slice[u8], inout dst: Slice[u8], n: usize)
    where requires(n <= a.len && n <= b.len && n <= dst.len)
{
    for i in 0..n {
        let sum: u32 = (a[i] as u32) + (b[i] as u32);
        if sum > 255 {
            dst[i] = 255;
        } else {
            dst[i] = sum as u8;
        }
    }
}

fn main() -> i32 {
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="fmx_ternary_vec_") as td:
            fmx_path = Path(td) / "vec.fmx"
            c_path = Path(td) / "vec.c"
            s_path = Path(td) / "vec.s"
            fmx_path.write_text(src, encoding="utf-8")
            self._emit_c(fmx_path, c_path)

            asm = subprocess.run(
                [
                    self.cc,
                    "-pipe",
                    "-std=c23",
                    "-O3",
                    "-S",
                    "-I",
                    str(ROOT / "runtime"),
                    str(c_path),
                    "-o",
                    str(s_path),
                ],
                cwd=ROOT,
                check=False,
            capture_output=True,
                text=True,
            )
            self.assertEqual(asm.returncode, 0, f"asm compile failed:\n{asm.stderr}\n{asm.stdout}")
            s_text = s_path.read_text(encoding="utf-8")
            self.assertTrue(
                ("vpaddusb" in s_text) or ("paddusb" in s_text),
                f"expected paddusb/vpaddusb in GCC {ver} -O3 assembly",
            )


if __name__ == "__main__":
    unittest.main()
