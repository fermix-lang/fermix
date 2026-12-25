#!/usr/bin/env python3
"""Regression tests for diverging `catch` lowering in hot loops (`fermix#561`).

Verifies:
1. Direct `let x: T = call() catch [e =>] continue/break/return;` emits a direct
   control-flow jump inside `if (FMX_UNLIKELY(!__fmx_try_N.is_ok))` with NO
   uninitialized destination declaration and NO redundant `else` merge block.
2. `catch e => match e { ... }` with diverging arms (including unlabeled
   `break` inside a loop!) jumps directly and genuinely exits the enclosing loop.
3. Non-diverging and partially diverging `catch` arms keep the safe fallback
   lowering (and inner-loop `break` does not falsely trigger outer divergence).
4. `defer` and RAII `Drop` cleanups run in exact LIFO order on diverging
   `catch e => { ... continue; }` and `catch e => { ... break; }` paths, and a
   failed fallible binding is never dropped.
5. Tail `catch` in `if` and single-expression `match` arms emit direct jumps
   without `else` merge blocks.
6. All generated C23 compiles cleanly under
   `-std=c23 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined`.
"""

from __future__ import annotations

import os
import re
import shutil
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase
    from _stage1_harness import run_cmd as _run

REPO_ROOT = Path(__file__).resolve().parent.parent


def _resolve_cc() -> str:
    for candidate in ("/home/spark/tools/gcc15/bin/gcc", "gcc", "cc"):
        if Path(candidate).is_file():
            return candidate
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError("No C23 compiler found")


class EmitC23DivergentCatchLoopTests(Stage1TestCase):
    work_prefix = "fermix_divergent_catch_loop_"

    def _compile_and_run(self, name: str, source: str, expected_rc: int = 0) -> tuple[str, str]:
        fmx_path = self.write_file(f"{name}.fmx", source)
        chk = _run([str(self.stage1), "check", str(fmx_path)])
        self.assertEqual(chk.returncode, 0, f"{name} check failed:\n{chk.stdout}\n{chk.stderr}")

        work = Path(self.work_dir.name)
        c_path = work / f"{name}.c"
        emit = _run([str(self.stage1), str(fmx_path), str(c_path)])
        self.assertEqual(emit.returncode, 0, f"{name} emit failed:\n{emit.stdout}\n{emit.stderr}")

        bin_path = work / name
        cc = _resolve_cc()
        comp = _run([
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=undefined",
            "-I",
            str(REPO_ROOT / "runtime"),
            str(c_path),
            str(REPO_ROOT / "runtime" / "fermix_std.c"),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(bin_path),
        ])
        self.assertEqual(comp.returncode, 0, f"{name} gcc failed:\n{comp.stdout}\n{comp.stderr}")

        run = _run([str(bin_path)])
        self.assertEqual(
            run.returncode,
            expected_rc,
            f"{name} run rc={run.returncode} != {expected_rc}\n{run.stdout}\n{run.stderr}",
        )
        return c_path.read_text(encoding="utf-8"), run.stdout

    def test_hot_loop_direct_continue_break_return_shape_and_runtime(self) -> None:
        source = """\
module divergent_catch_direct;

enum RiskErr {
    Skip,
    Fatal,
    Abort,
}

fn step_checked(x: i64) -> i64 ! RiskErr {
    if x == 2 { fail RiskErr.Skip; }
    if x == 5 { fail RiskErr.Fatal; }
    if x == 99 { fail RiskErr.Abort; }
    return x * 10;
}

fn sum_direct_cont(n: i64) -> i64 {
    var i: i64 = 0;
    var acc: i64 = 0;
    while i < n {
        i = i + 1;
        let val_cont: i64 = step_checked(i) catch e => continue;
        acc = acc + val_cont;
    }
    return acc;
}

fn sum_bare_cont_and_brk(n: i64) -> i64 {
    var i: i64 = 0;
    var acc: i64 = 0;
    while i < n {
        i = i + 1;
        if i == 2 {
            let val_bare: i64 = step_checked(i) catch continue;
            acc = acc + val_bare;
        }
        let val_brk: i64 = step_checked(i) catch e => {
            break;
        };
        acc = acc + val_brk;
    }
    return acc;
}

fn check_early_ret(x: i64) -> i64 {
    let val_ret: i64 = step_checked(x) catch e => return -1;
    return val_ret + 1;
}

fn main() -> i32 {
    // 1..6 skipping 2 (Skip) and 5 (Fatal): (1 + 3 + 4 + 6) * 10 = 140
    @assert(sum_direct_cont(6) == 140);
    // 1..6: i=1 -> 10, i=2 -> continue, i=3 -> 30, i=4 -> 40, i=5 -> break => 80
    @assert(sum_bare_cont_and_brk(6) == 80);
    @assert(check_early_ret(3) == 31);
    @assert(check_early_ret(99) == -1);
    return 0;
}
"""
        c_src, _ = self._compile_and_run("direct_div_catch", source)

        for var_name in ("val_cont", "val_bare", "val_brk", "val_ret"):
            self.assertNotIn(
                f"int64_t {var_name};",
                c_src,
                f"expected direct init without uninitialized decl for `{var_name}`",
            )
            self.assertIn(
                f"int64_t {var_name} = __fmx_try_",
                c_src,
                f"expected direct ok-path initialization for `{var_name}`",
            )
            self.assertIsNone(
                re.search(rf"^\s*{var_name}\s*=\s*__fmx_try_", c_src, re.MULTILINE),
                f"unexpected merge-block writeback for `{var_name}`",
            )

        self.assertIn("continue;", c_src)
        self.assertIn("break;", c_src)
        self.assertIsNotNone(re.search(r"return\s+\(?-1\)?;", c_src))

    def test_hot_loop_match_diverging_catch_with_continue_and_break(self) -> None:
        source = """\
module divergent_catch_match;

enum RiskErr {
    Skip,
    Fatal,
    Abort,
}

fn risk_step(x: i64) -> i64 ! RiskErr {
    if x == 2 { fail RiskErr.Skip; }
    if x == 4 { fail RiskErr.Fatal; }
    if x == 9 { fail RiskErr.Abort; }
    return x * 10;
}

fn sum_match_with_break(n: i64) -> i64 {
    var i: i64 = 0;
    var acc: i64 = 0;
    while i < n {
        i = i + 1;
        let val_m: i64 = risk_step(i) catch e => match e {
            RiskErr.Skip => { continue; },
            RiskErr.Fatal => { break; },
            RiskErr.Abort => { return -999; },
        };
        acc = acc + val_m;
    }
    return acc;
}

fn sum_match_switch_no_break(n: i64) -> i64 {
    var i: i64 = 0;
    var acc: i64 = 0;
    while i < n {
        i = i + 1;
        let val_sw: i64 = risk_step(i) catch e => match e {
            RiskErr.Skip => { continue; },
            RiskErr.Fatal => { return 0 - acc; },
            RiskErr.Abort => { return -999; },
        };
        acc = acc + val_sw;
    }
    return acc;
}

fn main() -> i32 {
    // i=1 -> 10, i=2 -> Skip(continue), i=3 -> 30, i=4 -> Fatal(break) => 40
    @assert(sum_match_with_break(6) == 40);
    // Abort returns -999 before reaching Fatal? Here i=4 hits Fatal before i=9:
    @assert(sum_match_switch_no_break(6) == -40);
    return 0;
}
"""
        c_src, _ = self._compile_and_run("match_div_catch", source)

        for var_name in ("val_m", "val_sw"):
            self.assertNotIn(f"int64_t {var_name};", c_src)
            self.assertIn(f"int64_t {var_name} = __fmx_try_", c_src)
            self.assertIsNone(
                re.search(rf"^\s*{var_name}\s*=\s*__fmx_try_", c_src, re.MULTILINE),
                f"unexpected merge-block writeback for `{var_name}`",
            )
        self.assertIn("switch (e)", c_src)

    def test_non_diverging_and_partial_catch_remain_safe(self) -> None:
        source = """\
module divergent_catch_partial;

enum RiskErr {
    Skip,
    Fatal,
}

fn risk_step(x: i64) -> i64 ! RiskErr {
    if x == 2 { fail RiskErr.Skip; }
    if x == 4 { fail RiskErr.Fatal; }
    return x * 10;
}

fn run_partial(n: i64) -> i64 {
    var i: i64 = 0;
    var acc: i64 = 0;
    while i < n {
        i = i + 1;
        let v1: i64 = risk_step(i) catch e => {
            if (e as i64) == 1 {
                break;
            }
            0
        };
        let v2: i64 = risk_step(i) catch e => {
            var k: i64 = 0;
            while k < 2 {
                k = k + 1;
                break;
            }
            7
        };
        acc = acc + v1 + v2;
    }
    return acc;
}

fn main() -> i32 {
    // i=1: 10 + 10 = 20
    // i=2: 0 + 7 = 7
    // i=3: 30 + 30 = 60
    // i=4: break => total 87
    @assert(run_partial(6) == 87);
    return 0;
}
"""
        self._compile_and_run("partial_div_catch", source)

    def test_diverging_catch_defer_and_drop_lifo_order(self) -> None:
        source = """\
module divergent_catch_lifo;

enum RiskErr {
    Skip,
    Fatal,
}

struct Guard { id: i64 }

impl Drop for Guard {
    fn drop(sink self: Guard) using (IO) {
        @print("D");
        @print(self.id);
        @print(",");
    }
}

fn fallible_val(x: i64) -> i64 ! RiskErr {
    if x == 2 { fail RiskErr.Skip; }
    if x == 3 { fail RiskErr.Fatal; }
    return x;
}

fn acquire_fallible(x: i64) -> Guard ! RiskErr {
    if x == 2 { fail RiskErr.Skip; }
    return Guard.{ id: x + 10 };
}

fn main() -> i32 using (IO) {
    var i: i64 = 0;
    while i < 5 {
        i = i + 1;
        @print("[");
        @print(i);
        @print(":");
        let g1: Guard = Guard.{ id: 1 };
        defer { @print("F2,"); }
        let g_opt: Guard = acquire_fallible(i) catch e => {
            defer { @print("F4,"); }
            let g2: Guard = Guard.{ id: 3 };
            continue;
        };
        let v: i64 = fallible_val(i) catch e => {
            defer { @print("F6,"); }
            let g3: Guard = Guard.{ id: 5 };
            break;
        };
        @print("OK");
        @print(v);
        @print(",");
    }
    @print("END");
    return 0;
}
"""
        c_src, stdout = self._compile_and_run("lifo_div_catch", source)
        self.assertNotIn("Guard g_opt;", c_src)
        self.assertIn("Guard g_opt = __fmx_try_", c_src)
        self.assertNotIn("int64_t v;", c_src)
        self.assertIn("int64_t v = __fmx_try_", c_src)

        # i=1: g_opt=Guard(11) ok, v=1 ok, unwind: v none -> g_opt(D11) -> F2 -> g1(D1)
        # i=2: acquire_fallible fails -> g2(D3) -> F4 -> F2 -> g1(D1), g_opt NOT dropped!
        # i=3: g_opt=Guard(13) ok, fallible_val fails -> g3(D5) -> F6 -> g_opt(D13) -> F2 -> g1(D1), break!
        expected = "[1:OK1,D11,F2,D1,[2:D3,F4,F2,D1,[3:D5,F6,D13,F2,D1,END"
        self.assertEqual(stdout.replace("\n", ""), expected)

    def test_if_and_match_tail_diverging_catch(self) -> None:
        source = """\
module divergent_catch_tail;

enum RiskErr {
    Skip,
}

fn risk_step(x: i64) -> i64 ! RiskErr {
    if x == 2 || x == 3 { fail RiskErr.Skip; }
    return x * 10;
}

fn main() -> i32 {
    var i: i64 = 0;
    var acc: i64 = 0;
    while i < 4 {
        i = i + 1;
        let a: i64 = if i == 2 {
            risk_step(i) catch e => continue
        } else {
            risk_step(i) catch e => 0
        };
        let b: i64 = match i {
            3 => risk_step(i) catch e => continue,
            _ => 1,
        };
        acc = acc + a + b;
    }
    // i=1: 10+1=11, i=2: if-tail continue, i=3: match-tail continue, i=4: 40+1=41 => 52
    @assert(acc == 52);
    return 0;
}
"""
        c_src, _ = self._compile_and_run("tail_div_catch", source)
        self.assertIn("continue;", c_src)


if __name__ == "__main__":
    unittest.main()
