#!/usr/bin/env python3
"""Issue #532 Wave 3C regression tests: Fuel-bounded `comptime for` unrolling.

Covers:
1. Exclusive range `comptime for i in 0..4 { ... }` -> unrolled straight-line C23 (no loops).
2. Inclusive range `comptime for i in 0..=3 { ... }` -> unrolled straight-line C23 (no loops).
3. Constant identifier and arithmetic bounds `const N: i64 = 4; comptime for i in 0..N { ... }`.
4. Constant array literal `comptime for v in [10, 20, 30] { ... }` and negative elements.
5. Nested `comptime for` (including dependent inner bound `0..i`).
6. Array indexing `arr[i]`, per-iteration lexical scoping, and LIFO `defer` per unrolled block.
7. Negative soundness: runtime variable bound (`0..n`) and non-const array element rejected with E0401.
8. Negative fuel enforcement: `--comptime-fuel=4` on `0..10` and huge range `0..100000` fail deterministically with E0401.
"""

from __future__ import annotations

import subprocess
import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


def _extract_c_fn_body(c_text: str, fn_name: str) -> str:
    marker = f"{fn_name}("
    idx = c_text.find(marker)
    if idx < 0:
        return c_text
    brace = c_text.find("{", idx)
    if brace < 0:
        return c_text[idx:]
    depth = 0
    for i in range(brace, len(c_text)):
        ch = c_text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return c_text[brace : i + 1]
    return c_text[brace:]


class SugarComptimeForTests(Stage1TestCase):
    work_prefix = "fermix_sugar_comptime_for_"

    def _compile_c23_run(self, stem: str, source: str, expected_rc: int = 0) -> tuple[str, str]:
        c_text, res = self.check_emit_compile_run(
            stem,
            source,
            extra_cflags=["-O2", "-Wall", "-Wextra", "-Werror", "-pthread"],
            link_runtime=True,
            expected_rc=expected_rc,
        )
        return c_text, res.stdout

    def _expect_check_error(self, stem: str, source: str, expected_code: str, extra_args: list[str] | None = None) -> str:
        fmx_path = self.work / f"{stem}.fmx"
        fmx_path.write_text(source, encoding="utf-8")
        cmd = [str(self.fermix1), "check"]
        if extra_args:
            cmd.extend(extra_args)
        cmd.append(str(fmx_path))
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        combined = f"{res.stdout}\n{res.stderr}"
        self.assertNotEqual(
            res.returncode,
            0,
            f"Expected `check` failure ({expected_code}) for {stem}, but succeeded:\n{combined}",
        )
        self.assertIn(
            expected_code,
            combined,
            f"Expected diagnostic `{expected_code}` for {stem}, got:\n{combined}",
        )
        return combined

    def test_exclusive_range_unrolled(self) -> None:
        source = """\
module ct_for_excl;

fn main() -> i32 using (IO) {
    var acc: i64 = 0;
    comptime for i in 0..4 {
        acc += i * 10 + 1;
    }
    // (0*10+1) + (1*10+1) + (2*10+1) + (3*10+1) = 1 + 11 + 21 + 31 = 64
    if acc != 64 { return 1; }
    @print_kv("ct_excl", acc);
    return 0;
}
"""
        c_text, out = self._compile_c23_run("ct_for_excl", source)
        body = _extract_c_fn_body(c_text, "main")
        self.assertNotIn("for (", body)
        self.assertNotIn("while (", body)
        self.assertIn("ct_excl = 64", out)

    def test_inclusive_range_unrolled(self) -> None:
        source = """\
module ct_for_incl;

fn main() -> i32 using (IO) {
    var acc: i64 = 0;
    comptime for i in 0..=3 {
        acc += (i + 1) * (i + 1);
    }
    // 1 + 4 + 9 + 16 = 30
    if acc != 30 { return 1; }
    @print_kv("ct_incl", acc);
    return 0;
}
"""
        c_text, out = self._compile_c23_run("ct_for_incl", source)
        body = _extract_c_fn_body(c_text, "main")
        self.assertNotIn("for (", body)
        self.assertNotIn("while (", body)
        self.assertIn("ct_incl = 30", out)

    def test_const_bound_and_arith(self) -> None:
        source = """\
module ct_for_const;

const N: i64 = 4;
const BASE: i64 = 1;

fn main() -> i32 using (IO) {
    var acc: i64 = 0;
    comptime for i in 0..N {
        acc += i;
    }
    comptime for j in BASE..(N + 1) {
        acc += j;
    }
    // 0+1+2+3 = 6; 1+2+3+4 = 10; total = 16
    if acc != 16 { return 1; }
    @print_kv("ct_const", acc);
    return 0;
}
"""
        c_text, out = self._compile_c23_run("ct_for_const", source)
        body = _extract_c_fn_body(c_text, "main")
        self.assertNotIn("for (", body)
        self.assertNotIn("while (", body)
        self.assertIn("ct_const = 16", out)

    def test_array_literal_and_negative_values(self) -> None:
        source = """\
module ct_for_arr;

const BONUS: i64 = 5;

fn main() -> i32 using (IO) {
    var acc: i64 = 0;
    comptime for v in [10, 20, 30] {
        acc += v;
    }
    var neg_acc: i64 = 0;
    comptime for x in [-5, BONUS, 10] {
        neg_acc += x * 2;
    }
    if acc != 60 { return 1; }
    if neg_acc != 20 { return 2; }
    @print_kv("ct_arr", acc);
    @print_kv("ct_neg", neg_acc);
    return 0;
}
"""
        c_text, out = self._compile_c23_run("ct_for_arr", source)
        body = _extract_c_fn_body(c_text, "main")
        self.assertNotIn("for (", body)
        self.assertNotIn("while (", body)
        self.assertIn("ct_arr = 60", out)
        self.assertIn("ct_neg = 20", out)

    def test_nested_comptime_for_and_dependent_bound(self) -> None:
        source = """\
module ct_for_nested;

fn main() -> i32 using (IO) {
    var acc: i64 = 0;
    comptime for i in 0..3 {
        comptime for j in 0..2 {
            acc += i * 10 + j;
        }
    }
    // (0+1) + (10+11) + (20+21) = 1 + 21 + 41 = 63
    if acc != 63 { return 1; }

    var tri: i64 = 0;
    comptime for r in 1..=3 {
        comptime for c in 0..r {
            tri += r + c;
        }
    }
    // r=1: c=0 -> 1
    // r=2: c=0,1 -> 2+3=5
    // r=3: c=0,1,2 -> 3+4+5=12
    // total = 18
    if tri != 18 { return 2; }
    @print_kv("ct_nested", acc);
    @print_kv("ct_tri", tri);
    return 0;
}
"""
        c_text, out = self._compile_c23_run("ct_for_nested", source)
        body = _extract_c_fn_body(c_text, "main")
        self.assertNotIn("for (", body)
        self.assertNotIn("while (", body)
        self.assertIn("ct_nested = 63", out)
        self.assertIn("ct_tri = 18", out)

    def test_array_indexing_and_per_iteration_defer(self) -> None:
        source = """\
module ct_for_idx_defer;

fn main() -> i32 using (IO) {
    var arr: [i64; 4] = [0, 0, 0, 0];
    var order: i64 = 0;
    comptime for i in 0..4 {
        let val: i64 = i * 5;
        defer { order = order * 10 + (i + 1); }
        arr[i] = val;
    }
    // defer runs LIFO at end of each unrolled iteration block: 1, 2, 3, 4
    if arr[0] != 0 || arr[1] != 5 || arr[2] != 10 || arr[3] != 15 { return 1; }
    if order != 1234 { return 2; }
    @print_kv("ct_order", order);
    return 0;
}
"""
        c_text, out = self._compile_c23_run("ct_for_idx_defer", source)
        body = _extract_c_fn_body(c_text, "main")
        self.assertNotIn("for (", body)
        self.assertNotIn("while (", body)
        self.assertIn("ct_order = 1234", out)

    def test_negative_runtime_bound_rejected(self) -> None:
        source = """\
module ct_for_runtime_bad;

fn bad(n: i64) -> i64 {
    var acc: i64 = 0;
    comptime for i in 0..n {
        acc += i;
    }
    return acc;
}

fn main() -> i32 {
    let _r: i64 = bad(4);
    return 0;
}
"""
        self._expect_check_error("ct_for_runtime_bad", source, "E0401")

    def test_negative_nonconst_array_element_rejected(self) -> None:
        source = """\
module ct_for_nonconst_arr;

fn bad(n: i64) -> i64 {
    var acc: i64 = 0;
    comptime for v in [1, n, 3] {
        acc += v;
    }
    return acc;
}

fn main() -> i32 {
    let _r: i64 = bad(2);
    return 0;
}
"""
        self._expect_check_error("ct_for_nonconst_arr", source, "E0401")

    def test_negative_fuel_exceeded_small_limit(self) -> None:
        source = """\
module ct_for_fuel_small;

fn main() -> i32 {
    var acc: i64 = 0;
    comptime for i in 0..10 {
        acc += i;
    }
    return 0;
}
"""
        self._expect_check_error("ct_for_fuel_small", source, "E0401", extra_args=["--comptime-fuel=4"])

    def test_negative_huge_range_fuel_exhausted_fast(self) -> None:
        source = """\
module ct_for_fuel_huge;

fn main() -> i32 {
    var acc: i64 = 0;
    comptime for i in 0..100000 {
        acc += i;
    }
    return 0;
}
"""
        self._expect_check_error("ct_for_fuel_huge", source, "E0401", extra_args=["--comptime-fuel=100"])


if __name__ == "__main__":
    unittest.main()
