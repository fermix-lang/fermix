"""Differential contract test: C23 vs native x86-64 control flow, recursion, arrays, and arithmetic."""

from __future__ import annotations

import platform
import subprocess
import sys
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        REPO_ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )

NATIVE_EMITTER_FMX = REPO_ROOT / "backends" / "native" / "fcore_to_x86_64.fmx"

NESTED_WHILE_CONTROL_SRC = """\
fn main() -> i32 {
    var i: i32 = 0;
    var total: i32 = 0;
    var done: i32 = 0;
    while i < 6 && done == 0 {
        i = i + 1;
        if i == 5 {
            done = 1;
        } else {
            if i != 2 {
                var j: i32 = 0;
                var jdone: i32 = 0;
                while j < 5 && jdone == 0 {
                    j = j + 1;
                    if j == 4 {
                        jdone = 1;
                    } else {
                        if j != 2 {
                            total = total + i * 10 + j;
                        }
                    }
                }
            }
        }
    }
    return total;
}
"""

WHILE_EARLY_RETURN_SRC = """\
fn find_pair(target: i32) -> i32 {
    var i: i32 = 0;
    while i < 10 {
        var j: i32 = 0;
        while j < 10 && j <= i {
            if i * j == target {
                return i * 10 + j;
            }
            j = j + 1;
        }
        i = i + 1;
    }
    return -1;
}

fn main() -> i32 {
    let p1: i32 = find_pair(12);
    let p2: i32 = find_pair(17);
    if p2 != -1 {
        return 1;
    }
    return p1;
}
"""

FIB_RECURSIVE_SRC = """\
fn fib(n: i32) -> i32 {
    if n <= 1 {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

fn main() -> i32 {
    return fib(10);
}
"""

GCD_REC_AND_ITER_SRC = """\
fn gcd_rec(a: i32, b: i32) -> i32 {
    if b == 0 {
        return a;
    }
    return gcd_rec(b, a % b);
}

fn gcd_iter(x: i32, y: i32) -> i32 {
    var a: i32 = x;
    var b: i32 = y;
    while b != 0 {
        let t: i32 = a % b;
        a = b;
        b = t;
    }
    return a;
}

fn main() -> i32 {
    let r: i32 = gcd_rec(1071, 462);
    let it: i32 = gcd_iter(1071, 462);
    if r != it {
        return 1;
    }
    return r;
}
"""

MUTUAL_RECURSION_SRC = """\
fn is_even(n: i32) -> i32 {
    if n == 0 {
        return 1;
    }
    return is_odd(n - 1);
}

fn is_odd(n: i32) -> i32 {
    if n == 0 {
        return 0;
    }
    return is_even(n - 1);
}

fn main() -> i32 {
    return is_even(10) * 10 + is_odd(7) * 3 + is_even(9) * 100 + is_odd(8) * 50;
}
"""

DEEP_CALL_CHAIN_AND_LOCALS_SRC = """\
fn leaf(a: i32, b: i32, c: i32) -> i32 {
    return a * 3 + b * 2 + c;
}

fn mid(x: i32, y: i32) -> i32 {
    let t1: i32 = x + 1;
    let t2: i32 = y + 2;
    let r: i32 = leaf(t1, t2, x + y);
    return r + t1 + t2;
}

fn top(n: i32) -> i32 {
    let k1: i32 = n * 2;
    let k2: i32 = n + 5;
    let r: i32 = mid(k1, k2);
    return r + k1 - k2;
}

fn deep(n: i32, a: i32, b: i32, c: i32, d: i32, e: i32) -> i32 {
    if n == 0 {
        return a + b + c + d + e;
    }
    let l1: i32 = a + n;
    let l2: i32 = b - n;
    let l3: i32 = c + 1;
    let sub: i32 = deep(n - 1, l1, l2, l3, d + 2, e - 1);
    return sub + (l1 - l2) + (l3 - d);
}

fn main() -> i32 {
    return (top(4) + deep(5, 1, 2, 3, 4, 5)) % 200;
}
"""

FIXED_ARRAY_I32_LOOP_SRC = """\
fn main() -> i32 {
    var arr: [i32; 6] = [1, 2, 3, 4, 5, 6];
    var i: i32 = 0;
    while i < 6 {
        arr[i] = arr[i] + i * 2;
        i = i + 1;
    }
    var sum: i32 = 0;
    i = 0;
    while i < 6 {
        sum = sum + arr[i];
        i = i + 1;
    }
    return sum;
}
"""

FIXED_ARRAY_REVERSE_SRC = """\
fn main() -> i32 {
    var arr: [i32; 5] = [10, 20, 30, 40, 50];
    var l: i32 = 0;
    var r: i32 = 4;
    while l < r {
        let tmp: i32 = arr[l];
        arr[l] = arr[r];
        arr[r] = tmp;
        l = l + 1;
        r = r - 1;
    }
    return arr[0] + arr[1] - arr[4];
}
"""

FIXED_ARRAY_I64_AND_TWO_ARRAYS_SRC = """\
fn main() -> i32 {
    var arr: [i64; 4] = [100i64, 200i64, 300i64, 400i64];
    var i: i32 = 0;
    while i < 4 {
        arr[i] = arr[i] * 2i64 + 1i64;
        i = i + 1;
    }
    var sum: i64 = 0i64;
    i = 0;
    while i < 4 {
        sum = sum + arr[i];
        i = i + 1;
    }
    if sum != 2004i64 {
        return 1;
    }

    var a: [i32; 4] = [1, 3, 5, 7];
    var b: [i32; 4] = [2, 4, 6, 8];
    i = 0;
    while i < 4 {
        a[i] = a[i] + b[3 - i];
        i = i + 1;
    }
    return a[0] + a[1] + a[2] + a[3];
}
"""

SIGNED_DIV_MOD_NEG_SRC = """\
fn sdiv(a: i32, b: i32) -> i32 {
    return a / b;
}

fn smod(a: i32, b: i32) -> i32 {
    return a % b;
}

fn sdiv64(a: i64, b: i64) -> i64 {
    return a / b;
}

fn smod64(a: i64, b: i64) -> i64 {
    return a % b;
}

fn main() -> i32 {
    let lq1: i32 = -7 / 2;
    let lr1: i32 = -7 % 2;
    let lq2: i32 = 7 / -2;
    let lr2: i32 = 7 % -2;
    let lq3: i32 = -7 / -2;
    let lr3: i32 = -7 % -2;
    if lq1 != -3 { return 1; }
    if lr1 != -1 { return 2; }
    if lq2 != -3 { return 3; }
    if lr2 != 1 { return 4; }
    if lq3 != 3 { return 5; }
    if lr3 != -1 { return 6; }

    if sdiv(-7, 2) != -3 { return 7; }
    if smod(-7, 2) != -1 { return 8; }
    if sdiv(7, -2) != -3 { return 9; }
    if smod(7, -2) != 1 { return 10; }
    if sdiv(-7, -2) != 3 { return 11; }
    if smod(-7, -2) != -1 { return 12; }

    if sdiv64(-1000000000007i64, 3i64) != -333333333335i64 { return 13; }
    if smod64(-1000000000007i64, 3i64) != -2i64 { return 14; }

    var i: i32 = -15;
    while i <= 15 {
        let q: i32 = i / 4;
        let r: i32 = i % 4;
        if q * 4 + r != i {
            return 15;
        }
        i = i + 1;
    }

    let d: i64 = (0i64 - 50i64) - (0i64 - 12i64);
    if d != -38i64 { return 16; }
    return 0;
}
"""

UNSIGNED_DIV_MOD_AND_SHIFTS_SRC = """\
fn udiv64(a: u64, b: u64) -> u64 {
    return a / b;
}

fn umod64(a: u64, b: u64) -> u64 {
    return a % b;
}

fn main() -> i32 {
    let u: u32 = 0xFFFFFFF0u32;
    let q: u32 = u / 16u32;
    let r: u32 = u % 13u32;
    if q != 0x0FFFFFFFu32 { return 1; }
    if r != (0xFFFFFFF0u32 - (0xFFFFFFF0u32 / 13u32) * 13u32) { return 2; }

    let a: u64 = 1000000000000u64;
    let b: u64 = 333333333333u64;
    if udiv64(a, b) != 3u64 { return 3; }
    if umod64(a, b) != 1u64 { return 4; }

    let c: i64 = -16i64;
    if (c >> 2) != -4i64 { return 5; }
    let s: u32 = 0x80000000u32;
    if (s >> 1) != 0x40000000u32 { return 6; }
    return 0;
}
"""


def _build_native_emitter(stage1: Path, cc: str, c_std: str, work: Path) -> Path:
    emit_c = work / "fcore_to_x86_64.c"
    res = run_cmd([str(stage1), str(NATIVE_EMITTER_FMX), str(emit_c)], check=False)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to emit fcore_to_x86_64.c:\n{res.stderr or res.stdout}")
    exe = work / f"fcore_to_x86_64{EXE_SUFFIX}"
    res = run_cmd(
        [cc, c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(emit_c), str(RUNTIME_C), "-pthread", "-o", str(exe)],
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to compile fcore_to_x86_64:\n{res.stderr or res.stdout}")
    return exe


@unittest.skipUnless(
    sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64"),
    "Native x86-64 SysV execution test requires Linux x86_64",
)
class TestNativeX86_64ControlFlowParity(Stage1TestCase):
    work_prefix = "fmx_native_cf_"
    detect_c_std = True
    emitter: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.emitter = _build_native_emitter(cls.stage1, cls.cc, cls.c_std, cls.work)

    def _assert_c23_native_parity(self, name: str, source: str, expected_rc: int | None = None) -> None:
        src = self.write_file(f"{name}.fmx", source)

        c_out = self.work / f"{name}.c"
        res = run_cmd([str(self.stage1), str(src), str(c_out)], check=False)
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_bin = self.work / f"{name}_c23{EXE_SUFFIX}"
        res = run_cmd(
            [self.cc, self.c_std, "-O1", "-fwrapv", f"-I{RUNTIME_DIR}", str(c_out), str(RUNTIME_C), "-pthread", "-o", str(c_bin)],
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        c_run = subprocess.run([str(c_bin)], capture_output=True, text=True, check=False)
        if expected_rc is not None:
            self.assertEqual(c_run.returncode, expected_rc, f"{name}: C23 rc={c_run.returncode} != expected {expected_rc}")

        fcore = self.work / f"{name}.fcore"
        res = run_cmd([str(self.stage1), "emit-fcore-v2", str(src), str(fcore)], check=False)
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        fcore_text = fcore.read_text(encoding="utf-8")

        for opt_flag in ("--O0", "--O2"):
            with self.subTest(case=name, opt=opt_flag):
                asm_proc = subprocess.run(
                    [str(self.emitter), opt_flag],
                    input=fcore_text,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(asm_proc.returncode, 0, asm_proc.stderr or asm_proc.stdout)
                asm_path = self.work / f"{name}_{opt_flag.strip('-')}.s"
                asm_path.write_text(asm_proc.stdout, encoding="utf-8")
                nat_bin = self.work / f"{name}_{opt_flag.strip('-')}{EXE_SUFFIX}"
                link = run_cmd([self.cc, str(asm_path), "-o", str(nat_bin)], check=False)
                self.assertEqual(link.returncode, 0, link.stderr or link.stdout)
                nat_run = subprocess.run([str(nat_bin)], capture_output=True, text=True, check=False)
                self.assertEqual(
                    nat_run.returncode,
                    c_run.returncode,
                    f"{name}: native {opt_flag} rc={nat_run.returncode} != C23 rc={c_run.returncode}",
                )

    def test_nested_while_loops(self) -> None:
        self._assert_c23_native_parity("nested_while_control", NESTED_WHILE_CONTROL_SRC, expected_rc=172)

    def test_nested_while_early_return(self) -> None:
        self._assert_c23_native_parity("while_early_return", WHILE_EARLY_RETURN_SRC, expected_rc=43)

    def test_recursive_fibonacci(self) -> None:
        self._assert_c23_native_parity("fib_recursive", FIB_RECURSIVE_SRC, expected_rc=55)

    def test_gcd_recursive_and_iterative(self) -> None:
        self._assert_c23_native_parity("gcd_rec_and_iter", GCD_REC_AND_ITER_SRC, expected_rc=21)

    def test_mutual_recursion(self) -> None:
        self._assert_c23_native_parity("mutual_recursion", MUTUAL_RECURSION_SRC, expected_rc=13)

    def test_deep_call_chain_and_locals(self) -> None:
        self._assert_c23_native_parity("deep_call_chain_and_locals", DEEP_CALL_CHAIN_AND_LOCALS_SRC, expected_rc=5)

    def test_fixed_array_i32_loop_mutation(self) -> None:
        self._assert_c23_native_parity("fixed_array_i32_loop", FIXED_ARRAY_I32_LOOP_SRC, expected_rc=51)

    def test_fixed_array_reverse_inplace(self) -> None:
        self._assert_c23_native_parity("fixed_array_reverse", FIXED_ARRAY_REVERSE_SRC, expected_rc=80)

    def test_fixed_array_i64_and_two_arrays(self) -> None:
        self._assert_c23_native_parity("fixed_array_i64_two", FIXED_ARRAY_I64_AND_TWO_ARRAYS_SRC, expected_rc=36)

    def test_signed_div_mod_negative_arithmetic(self) -> None:
        self._assert_c23_native_parity("signed_div_mod_neg", SIGNED_DIV_MOD_NEG_SRC, expected_rc=0)

    def test_unsigned_div_mod_and_shifts(self) -> None:
        self._assert_c23_native_parity("unsigned_div_mod_shifts", UNSIGNED_DIV_MOD_AND_SHIFTS_SRC, expected_rc=0)


if __name__ == "__main__":
    unittest.main()
