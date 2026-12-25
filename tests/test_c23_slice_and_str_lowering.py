"""Contract tests for C23 slice and string lowering."""

from __future__ import annotations

import os
import shutil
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
    for rel in ("target/fermix1", "target/fermix1.exe"):
        candidate = ROOT / rel
        if candidate.is_file():
            return candidate
    raise unittest.SkipTest("FERMIX1_BIN / FERMIX_STAGE1_BIN not set")


def _resolve_cc() -> str:
    env_cc = os.environ.get("CC", "").strip()
    if env_cc:
        return env_cc
    for name in ("clang", "gcc"):
        if shutil.which(name):
            return name
    raise unittest.SkipTest("No C23 compiler (clang/gcc) found on PATH")


def _rel_or_str(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


class TestC23SliceAndStrLowering(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fermix = _resolve_stage1_bin()
        cls.cc = _resolve_cc()

    def _emit_c(self, fmx_path: Path, out_c: Path, profile: str | None = None) -> str:
        cmd = [str(self.fermix), "emit"]
        if profile is not None:
            cmd.append(f"--profile={profile}")
        cmd.extend([_rel_or_str(fmx_path), _rel_or_str(out_c)])
        res = subprocess.run(
            cmd,
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"emit failed:\n{res.stderr}\n{res.stdout}")
        return out_c.read_text(encoding="utf-8")

    def _check_fmx(self, fmx_path: Path) -> None:
        res = subprocess.run(
            [str(self.fermix), "check", _rel_or_str(fmx_path)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"check failed:\n{res.stderr}\n{res.stdout}")

    def _compile_hosted_and_run(self, c_path: Path, bin_path: Path) -> int:
        comp = subprocess.run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Wpedantic",
                "-Werror",
                str(c_path),
                "-o",
                str(bin_path),
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(comp.returncode, 0, f"hosted C compile failed:\n{comp.stderr}\n{comp.stdout}")
        run = subprocess.run(
            [str(bin_path)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        return run.returncode

    def _compile_freestanding_obj(self, c_path: Path, obj_path: Path) -> None:
        comp = subprocess.run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-ffreestanding",
                "-Wall",
                "-Wextra",
                "-Wpedantic",
                "-Werror",
                "-c",
                str(c_path),
                "-o",
                str(obj_path),
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            comp.returncode,
            0,
            f"freestanding C compile failed:\n{comp.stderr}\n{comp.stdout}",
        )

    def _verify_program(self, src: str, expected_exit: int, *, freestanding_safe: bool = True) -> tuple[str, str]:
        with tempfile.TemporaryDirectory(prefix="_fmx_slstr_", dir=ROOT) as tmp_str:
            tmp = Path(tmp_str)
            fmx_path = tmp / "case.fmx"
            fmx_path.write_text(src, encoding="utf-8")
            self._check_fmx(fmx_path)

            hosted_c_path = tmp / "case_hosted.c"
            hosted_c = self._emit_c(fmx_path, hosted_c_path)
            bin_path = tmp / ("case.exe" if os.name == "nt" else "case")
            actual_exit = self._compile_hosted_and_run(hosted_c_path, bin_path)
            self.assertEqual(
                actual_exit,
                expected_exit,
                f"unexpected exit code {actual_exit} != {expected_exit}\n--- emitted C ---\n{hosted_c}",
            )

            fs_c = ""
            if freestanding_safe:
                fs_c_path = tmp / "case_fs.c"
                fs_c = self._emit_c(fmx_path, fs_c_path, profile="freestanding")
                self.assertNotIn("#include <string.h>", fs_c)
                self.assertNotIn("strlen(", fs_c)
                self._compile_freestanding_obj(fs_c_path, tmp / "case_fs.o")
            return hosted_c, fs_c

    def test_if_expr_slice_binding_nested_and_else_if(self) -> None:
        src = """module slice_if_expr;

fn sum_slice(s: [u8]) -> i64 {
    var total: i64 = 0;
    var i: i64 = 0;
    while i < s.len as i64 {
        total = total + (s[i] as i64);
        i = i + 1;
    }
    return total;
}

fn pick_slice(mode: i64, flag: bool, a: [u8], b: [u8]) -> i64 {
    let suf: [u8] = if mode == 0 {
        if flag { a } else { b }
    } else if mode == 1 {
        "xy"
    } else {
        a[1..3]
    };
    return (suf.len as i64) * 10 + (sum_slice(suf) % 10);
}

fn main() -> i64 {
    let x: [u8] = "abc";
    let y: [u8] = "de";
    let r0: i64 = pick_slice(0, true, x, y);
    let r1: i64 = pick_slice(0, false, x, y);
    let r2: i64 = pick_slice(1, false, x, y);
    let r3: i64 = pick_slice(2, false, x, y);
    // r0: len=3, 97+98+99=294 -> 34
    // r1: len=2, 100+101=201 -> 21
    // r2: len=2, 120+121=241 -> 21
    // r3: len=2, 98+99=197 -> 27
    if r0 == 34 && r1 == 21 && r2 == 21 && r3 == 27 {
        return 0;
    }
    return 1;
}
"""
        hosted_c, fs_c = self._verify_program(src, 0)
        self.assertNotIn("= if;", hosted_c)
        self.assertNotIn("if_len", hosted_c)
        self.assertNotIn("= if;", fs_c)

    def test_non_slice_if_expr_unaffected(self) -> None:
        src = """module scalar_if_expr;

fn choose(flag: bool, a: i64, b: i64) -> i64 {
    let x: i64 = if flag { a } else { b };
    return x;
}

fn main() -> i64 {
    if choose(true, 11, 22) == 11 && choose(false, 11, 22) == 22 {
        return 0;
    }
    return 1;
}
"""
        self._verify_program(src, 0)

    def test_str_and_byte_str_literal_args_and_bindings(self) -> None:
        src = """module slice_str_literals;

fn check6(a: i64, s: [u8], b: i64, c: i64, d: i64) -> i64 {
    var acc: i64 = a + b + c + d + (s.len as i64);
    if s.len as i64 > 0 {
        acc = acc + (s[0] as i64);
    }
    return acc;
}

fn main() -> i64 {
    let bound: [u8] = "localhost";
    let empty_s: [u8] = "";
    let esc_s: [u8] = "a\\nb\\x00c";
    let raw_s: [u8] = r"a\\nb";
    let bstr: [u8] = b"hi\\x00!";
    let empty_b: [u8] = b"";

    let ok_bind: bool = bound.len == 9
        && bound[0] == 108 && bound[8] == 116
        && empty_s.len == 0 && check6(0, empty_s, 0, 0, 0) == 0
        && esc_s.len == 5 && esc_s[1] == 10 && esc_s[3] == 0 && esc_s[4] == 99
        && raw_s.len == 4 && raw_s[1] == 92
        && bstr.len == 4 && bstr[2] == 0 && bstr[3] == 33
        && empty_b.len == 0 && check6(0, empty_b, 0, 0, 0) == 0;

    let c1: i64 = check6(1, "abc", 2, 3, 4);
    let c2: i64 = check6(1, "", 2, 3, 4);
    let c3: i64 = check6(1, "a\\nb\\x00c", 2, 3, 4);
    let c4: i64 = check6(1, b"XY", 2, 3, 4);
    let c5: i64 = check6(1, b"", 2, 3, 4);
    let ok_calls: bool = c1 == (10 + 3 + 97)
        && c2 == 10
        && c3 == (10 + 5 + 97)
        && c4 == (10 + 2 + 88)
        && c5 == 10;

    if ok_bind && ok_calls {
        return 0;
    }
    return 1;
}
"""
        hosted_c, fs_c = self._verify_program(src, 0)
        self.assertIn('(const uint8_t *)"localhost"', hosted_c)
        self.assertIn("(size_t)9", hosted_c)
        self.assertIn('(const uint8_t *)"abc", (size_t)3', hosted_c)
        self.assertNotIn('"localhost"_len', hosted_c)
        self.assertNotIn('"localhost"_len', fs_c)

    def test_str_param_and_local_len_freestanding_safe(self) -> None:
        src = """module cstr_len_lowering;

fn param_len(lit: str) -> i64 {
    return lit.len as i64;
}

fn main() -> i64 {
    let local_explicit: str = "fermix";
    let local_inferred = "c23";
    let empty_lit: str = "";
    if param_len("localhost") == 9
        && param_len("") == 0
        && (local_explicit.len as i64) == 6
        && (local_inferred.len as i64) == 3
        && (empty_lit.len as i64) == 0 {
        return 0;
    }
    return 1;
}
"""
        hosted_c, fs_c = self._verify_program(src, 0)
        self.assertNotIn("lit.len", hosted_c)
        self.assertIn("fmx_cstr_len(", hosted_c)
        self.assertIn("fmx_cstr_len(", fs_c)
        self.assertNotIn("strlen(", fs_c)
        self.assertNotIn("#include <string.h>", fs_c)

    def test_const_array_and_inline_subslice_call_args(self) -> None:
        src = """module const_slice_args;

const LIT_LOCALHOST: [u8; 9] = b"localhost";
const LIT_NUMS: [u8; 4] = [10, 20, 30, 40];

fn sum_bytes(s: [u8]) -> i64 {
    var acc: i64 = 0;
    var i: i64 = 0;
    while i < s.len as i64 {
        acc = acc + (s[i] as i64);
        i = i + 1;
    }
    return acc;
}

fn len_of(s: [u8]) -> i64 {
    if s.len == 0 {
        return 0;
    }
    if s[0] == 255 {
        return -1;
    }
    return s.len as i64;
}

fn dyn_sub(lo: i64, hi: i64) -> i64 {
    return len_of(LIT_LOCALHOST[lo..hi]) * 100 + (sum_bytes(LIT_LOCALHOST[lo..hi]) % 100);
}

fn main() -> i64 {
    let ok_full: bool = len_of(LIT_LOCALHOST) == 9
        && sum_bytes(LIT_LOCALHOST) == 969
        && len_of(LIT_NUMS) == 4
        && sum_bytes(LIT_NUMS) == 100;

    let ok_sub: bool = len_of(LIT_LOCALHOST[0..9]) == 9
        && len_of(LIT_LOCALHOST[2..7]) == 5
        && sum_bytes(LIT_LOCALHOST[2..7]) == (99 + 97 + 108 + 104 + 111)
        && len_of(LIT_LOCALHOST[..5]) == 5
        && sum_bytes(LIT_LOCALHOST[..5]) == (108 + 111 + 99 + 97 + 108)
        && len_of(LIT_LOCALHOST[4..]) == 5
        && sum_bytes(LIT_LOCALHOST[4..]) == (108 + 104 + 111 + 115 + 116)
        && len_of(LIT_LOCALHOST[..]) == 9
        && dyn_sub(2, 5) == (3 * 100 + ((99 + 97 + 108) % 100));

    let bound_const: [u8] = LIT_LOCALHOST;
    let bound_sub: [u8] = LIT_LOCALHOST[2..7];
    let ok_bind: bool = bound_const.len == 9 && bound_const[0] == 108
        && bound_sub.len == 5 && bound_sub[0] == 99;

    if ok_full && ok_sub && ok_bind {
        return 0;
    }
    return 1;
}
"""
        hosted_c, fs_c = self._verify_program(src, 0)
        self.assertIn("LIT_LOCALHOST, (size_t)9", hosted_c)
        self.assertIn("LIT_NUMS, (size_t)4", hosted_c)
        self.assertNotIn(", , ,", hosted_c)
        self.assertNotIn(", , ,", fs_c)


if __name__ == "__main__":
    unittest.main()
