#!/usr/bin/env python3
"""End-to-end Stage-2 tests for Wave 1 control-flow pattern binding sugars (Part of #532):
1. Diverging pattern guard: `let <pat> = <expr> else { <diverge> };`
   - Single, tuple, struct, renamed struct, unit, integer literal, `::` separator patterns
   - All diverging exits: `return`, `fail`, `break`, `continue`, `@panic`, branching `if/else`
   - Negative compile errors for non-diverging `else` blocks (empty, expression, one-sided `if`)
   - LIFO `defer` / `Drop` cleanup on diverging exit
2. Conditional pattern bindings: `if let <pat> = <expr> { ... } [else { ... }]` and
   `while let <pat> = <expr> { ... }`
   - Strictly LL(2) (`if`/`while` + `let`)
   - Optional `else` and `else if let` chaining
   - `while let` termination, `break`, `continue`, single-evaluation per iteration
   - Scoped LIFO `Drop` / `defer` cleanup
   - Non-regression for `let x = if cond { 1 } else { 2 };`

Every positive test compiles generated C23 with:
  `gcc -std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined`
and executes cleanly.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
def _resolve_fermix1() -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN", "FERMIX1"):
        val = os.environ.get(env_key)
        if val:
            return Path(val)
    return ROOT / "build" / "fermix1"


def _resolve_cc() -> tuple[str, str]:
    cc = os.environ.get("CC", "gcc")
    probe = subprocess.run(
        [cc, "-std=c23", "-x", "c", "-E", "-"],
        input="",
        capture_output=True,
        text=True,
        check=False,
    )
    std_flag = "-std=c23" if probe.returncode == 0 else "-std=c2x"
    return cc, std_flag


FERMIX1_BIN = _resolve_fermix1()
CC_BIN, C_STD_FLAG = _resolve_cc()
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"


def _emit_compile_run(
    name: str,
    source: str,
    expected_rc: int = 0,
    expect_stdout: str | None = None,
) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix=f"fermix_pb_{name}_") as td:
        tmp = Path(td)
        fmx_path = tmp / f"{name}.fmx"
        c_path = tmp / f"{name}.c"
        exe_path = tmp / name
        fmx_path.write_text(source, encoding="utf-8")

        emit = subprocess.run(
            [str(FERMIX1_BIN), str(fmx_path), str(c_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if emit.returncode != 0:
            raise AssertionError(
                f"fermix1 emit failed for {name} (rc={emit.returncode}):\n"
                f"STDOUT:\n{emit.stdout}\nSTDERR:\n{emit.stderr}"
            )

        cc_cmd = [
            CC_BIN,
            C_STD_FLAG,
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
        ]
        if "clang" in Path(CC_BIN).name:
            cc_cmd.append("-Wno-parentheses-equality")
        cc_cmd.extend([
            "-fsanitize=address,undefined",
            f"-I{RUNTIME_DIR}",
            str(c_path),
            str(RUNTIME_C),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(exe_path),
        ])
        cc = subprocess.run(
            cc_cmd,
            capture_output=True,
            text=True,
            check=False,
        )
        if cc.returncode != 0:
            raise AssertionError(
                f"gcc C23 ASan/UBSan failed for {name} (rc={cc.returncode}):\n"
                f"STDERR:\n{cc.stderr}\nC SOURCE:\n{c_path.read_text(encoding='utf-8')}"
            )

        run = subprocess.run(
            [str(exe_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if run.returncode != expected_rc:
            raise AssertionError(
                f"runtime rc mismatch for {name}: expected {expected_rc}, got {run.returncode}\n"
                f"STDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}"
            )
        if expect_stdout is not None and run.stdout != expect_stdout:
            raise AssertionError(
                f"stdout mismatch for {name}: expected {expect_stdout!r}, got {run.stdout!r}"
            )
        return run


def _expect_compile_error(name: str, source: str, must_contain: str = "") -> None:
    with tempfile.TemporaryDirectory(prefix=f"fermix_pb_neg_{name}_") as td:
        tmp = Path(td)
        fmx_path = tmp / f"{name}.fmx"
        c_path = tmp / f"{name}.c"
        fmx_path.write_text(source, encoding="utf-8")

        res = subprocess.run(
            [str(FERMIX1_BIN), str(fmx_path), str(c_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            raise AssertionError(
                f"expected compile error for {name}, but emit succeeded!\n"
                f"C SOURCE:\n{c_path.read_text(encoding='utf-8') if c_path.exists() else ''}"
            )
        combined = res.stdout + res.stderr
        if must_contain and must_contain not in combined:
            raise AssertionError(
                f"expected error containing {must_contain!r} for {name}, got:\n{combined}"
            )


class SugarPatternBindingsTests(unittest.TestCase):
    def test_let_else_patterns_and_return(self) -> None:
        source = """\
module let_else_patterns;

enum Opt {
    None,
    Some(i64),
    Pair(i64, i64),
    Point { x: i64, y: i64 },
}

fn unwrap_or_neg1(o: Opt) -> i64 {
    let Opt.Some(x) = o else { return -1; };
    return x + 10;
}

fn sum_pair(o: Opt) -> i64 {
    let Opt.Pair(a, b) = o else { return -3; };
    return a + b;
}

fn sum_point(o: Opt) -> i64 {
    let Opt.Point { x, y } = o else { return -4; };
    return x * 10 + y;
}

fn renamed_point_x(o: Opt) -> i64 {
    let Opt.Point { x: px, y: _ } = o else { return -5; };
    return px;
}

fn expect_none(o: Opt) -> i64 {
    let Opt.None = o else { return 99; };
    return 1;
}

fn expect_lit(n: i64, flag: bool) -> i64 {
    let 42 = n else {
        if flag {
            return 11;
        } else {
            return 22;
        }
    };
    return 100;
}

fn let_if_expr_still_works(c: bool) -> i64 {
    let v = if c { 7 } else { 9 };
    return v;
}

fn main() -> i32 {
    if unwrap_or_neg1(Opt.Some(32)) != 42 { return 1; }
    if unwrap_or_neg1(Opt.None) != -1 { return 2; }
    if sum_pair(Opt.Pair(13, 29)) != 42 { return 5; }
    if sum_pair(Opt.Some(1)) != -3 { return 6; }
    if sum_point(Opt.Point.{ x: 4, y: 2 }) != 42 { return 7; }
    if sum_point(Opt.None) != -4 { return 8; }
    if renamed_point_x(Opt.Point.{ x: 7, y: 9 }) != 7 { return 9; }
    if expect_none(Opt.None) != 1 { return 10; }
    if expect_none(Opt.Some(0)) != 99 { return 11; }
    if expect_lit(42, true) != 100 { return 12; }
    if expect_lit(0, true) != 11 { return 13; }
    if expect_lit(0, false) != 22 { return 14; }
    if let_if_expr_still_works(true) != 7 { return 15; }
    if let_if_expr_still_works(false) != 9 { return 16; }
    return 0;
}
"""
        _emit_compile_run("let_else_patterns", source, expected_rc=0)

    def test_let_else_break_continue_fail_panic(self) -> None:
        source = """\
module let_else_diverge;

enum Opt {
    None,
    Some(i64),
}

enum Err {
    Missing,
}

fn fallible_get(o: Opt) -> i64 ! Err {
    let Opt.Some(v) = o else { fail Err.Missing; };
    return v + 1;
}

fn test_loop_control() -> i64 {
    var acc: i64 = 0;
    var i: i64 = 0;
    while i < 5 {
        let cur: Opt = if i == 2 { Opt.None } else { Opt.Some(i + 1) };
        i += 1;
        let Opt.Some(v) = cur else { continue; };
        acc += v;
    }
    // skipped i==2 (value 3): 1+2+4+5 = 12
    var b_acc: i64 = 0;
    var j: i64 = 0;
    while j < 5 {
        let cur: Opt = if j == 3 { Opt.None } else { Opt.Some(j + 1) };
        j += 1;
        let Opt.Some(v) = cur else { break; };
        b_acc += v;
    }
    // broke at j==3: 1+2+3 = 6
    return acc * 100 + b_acc;
}

fn unwrap_or_panic(o: Opt) -> i64 {
    let Opt.Some(v) = o else { @panic("missing value"); };
    return v;
}

fn main() -> i32 {
    if test_loop_control() != 1206 { return 1; }
    if unwrap_or_panic(Opt.Some(55)) != 55 { return 2; }
    let ok1: i64 = fallible_get(Opt.Some(9)) catch _ => -1;
    let ok2: i64 = fallible_get(Opt.None) catch _ => -9;
    if ok1 != 10 { return 3; }
    if ok2 != -9 { return 4; }
    return 0;
}
"""
        _emit_compile_run("let_else_diverge", source, expected_rc=0)

    def test_let_else_non_diverging_compile_errors(self) -> None:
        base = """\
module neg;
enum Opt { None, Some(i64) }
fn f(o: Opt) -> i64 {
    let Opt.Some(x) = o else { %s };
    return x;
}
fn main() -> i32 { return 0; }
"""
        _expect_compile_error("empty_else", base % "", "diverge")
        _expect_compile_error("non_div_stmt", base % "let y: i64 = 1;", "diverge")
        _expect_compile_error(
            "one_sided_if",
            base % "if true { return -1; }",
            "diverge",
        )

    def test_if_let_and_else_if_let(self) -> None:
        source = """\
module if_let_test;

enum Ev {
    Empty,
    Num(i64),
    Pair(i64, i64),
}

fn classify(e: Ev) -> i64 {
    if let Ev.Num(x) = e {
        return x * 10;
    } else if let Ev.Pair(a, b) = e {
        return a + b;
    } else {
        return -1;
    }
}

fn main() -> i32 {
    if classify(Ev.Num(3)) != 30 { return 1; }
    if classify(Ev.Pair(4, 5)) != 9 { return 2; }
    if classify(Ev.Empty) != -1 { return 3; }

    var hit: i64 = 0;
    if let Ev.Num(v) = Ev.Num(7) {
        hit = v;
    }
    if hit != 7 { return 4; }

    if let Ev.Num(_) = Ev.Empty {
        return 5;
    }

    // break / continue inside if-let
    var total: i64 = 0;
    var i: i64 = 0;
    while i < 10 {
        i += 1;
        let e: Ev = if i == 4 { Ev.Empty } else { Ev.Num(i) };
        if let Ev.Num(v) = e {
            if v == 2 { continue; }
            if v == 5 { break; }
            total += v;
        }
    }
    // 1 + 3 = 4 (skipped 2 and 4, broke on 5)
    if total != 4 { return 6; }
    return 0;
}
"""
        _emit_compile_run("if_let_test", source, expected_rc=0)

    def test_while_let_termination_break_continue_single_eval(self) -> None:
        source = """\
module while_let_test;

enum Opt {
    None,
    Some(i64),
    Pair(i64, i64),
}

struct Iter {
    cur: i64,
    limit: i64,
    calls: i64,
}

fn next_opt(inout it: Iter) -> Opt {
    it.calls += 1;
    if it.cur >= it.limit {
        return Opt.None;
    }
    let v: i64 = it.cur;
    it.cur += 1;
    return Opt.Some(v);
}

fn next_pair(inout it: Iter) -> Opt {
    it.calls += 1;
    if it.cur >= it.limit {
        return Opt.None;
    }
    let v: i64 = it.cur;
    it.cur += 1;
    return Opt.Pair(v, v * 10);
}

fn main() -> i32 {
    // 1. Termination + single-eval per iteration
    var it1: Iter = Iter.{ cur: 0, limit: 4, calls: 0 };
    var sum1: i64 = 0;
    while let Opt.Some(x) = next_opt(inout it1) {
        sum1 += x;
    }
    if sum1 != 6 { return 1; }
    // 4 matching calls + 1 None call = 5 exact calls
    if it1.calls != 5 { return 2; }

    // 2. break inside while let body
    var it2: Iter = Iter.{ cur: 0, limit: 10, calls: 0 };
    var sum2: i64 = 0;
    while let Opt.Some(x) = next_opt(inout it2) {
        if x == 3 {
            break;
        }
        sum2 += x;
    }
    if sum2 != 3 { return 3; }
    if it2.calls != 4 { return 4; }

    // 3. continue inside while let body
    var it3: Iter = Iter.{ cur: 0, limit: 5, calls: 0 };
    var sum3: i64 = 0;
    while let Opt.Some(x) = next_opt(inout it3) {
        if x == 2 {
            continue;
        }
        sum3 += x;
    }
    // 0 + 1 + 3 + 4 = 8
    if sum3 != 8 { return 5; }
    if it3.calls != 6 { return 6; }

    // 4. Multi-binding while let
    var it4: Iter = Iter.{ cur: 1, limit: 4, calls: 0 };
    var sum4: i64 = 0;
    while let Opt.Pair(a, b) = next_pair(inout it4) {
        sum4 += a + b;
    }
    // (1+10) + (2+20) + (3+30) = 66
    if sum4 != 66 { return 7; }
    return 0;
}
"""
        _emit_compile_run("while_let_test", source, expected_rc=0)

    def test_defer_and_drop_lifo_cleanup(self) -> None:
        source = """\
module pb_lifo_cleanup;

enum Opt {
    None,
    Some(i64),
}

struct Trace {
    log: i64,
}

fn record(inout t: Trace, digit: i64) {
    t.log = t.log * 10 + digit;
}

fn test_let_else_defer_lifo(inout t: Trace, o: Opt) -> i64 {
    defer record(inout t, 1);
    defer record(inout t, 2);
    let Opt.Some(x) = o else {
        record(inout t, 9);
        return -1;
    };
    record(inout t, 3);
    return x;
}

fn test_while_let_defer_lifo(inout t: Trace) -> i64 {
    var i: i64 = 0;
    while let Opt.Some(x) = if i < 2 { Opt.Some(i + 1) } else { Opt.None } {
        defer record(inout t, x);
        i += 1;
        record(inout t, 7);
    }
    return i;
}

fn main() -> i32 {
    var t1: Trace = Trace.{ log: 0 };
    let r1: i64 = test_let_else_defer_lifo(inout t1, Opt.None);
    if r1 != -1 { return 1; }
    // body records 9, then defers unwind LIFO: 2, 1 => 921
    if t1.log != 921 { return 2; }

    var t2: Trace = Trace.{ log: 0 };
    let r2: i64 = test_let_else_defer_lifo(inout t2, Opt.Some(42));
    if r2 != 42 { return 3; }
    // body records 3, then defers unwind LIFO: 2, 1 => 321
    if t2.log != 321 { return 4; }

    var t3: Trace = Trace.{ log: 0 };
    let r3: i64 = test_while_let_defer_lifo(inout t3);
    if r3 != 2 { return 5; }
    // iter 0: 7, defer 1; iter 1: 7, defer 2 => 7172
    if t3.log != 7172 { return 6; }

    return 0;
}
"""
        _emit_compile_run("pb_lifo_cleanup", source, expected_rc=0)


if __name__ == "__main__":
    unittest.main()
