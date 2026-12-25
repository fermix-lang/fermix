#!/usr/bin/env python3
"""Regression tests for single-expression `match` arms containing `catch e => expr`.

Covers:
1. Return-position `match` with consecutive single-expression arms using `catch e => ...`
2. Let-expression `match` with consecutive single-expression arms using `catch e => ...`
3. Guarded `match` arms (`pat if cond => call(...) catch e => expr`) using the chain emitter
4. Exact runtime output verification compiled with `-std=c23 -O2 -Wall -Wextra -Werror`
"""

from __future__ import annotations

import os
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


class MatchArmCatchArrowTests(Stage1TestCase):
    work_prefix = "fermix_match_catch_arrow_"

    def _compile_and_run(self, name: str, source: str, expected_rc: int = 0) -> str:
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
            cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror",
            "-I", str(REPO_ROOT / "runtime"),
            str(c_path),
            str(REPO_ROOT / "runtime" / "fermix_std.c"),
            *([] if os.name == "nt" else ["-pthread"]),
            "-o", str(bin_path),
        ])
        self.assertEqual(comp.returncode, 0, f"{name} gcc failed:\n{comp.stdout}\n{comp.stderr}")

        run = _run([str(bin_path)])
        self.assertEqual(run.returncode, expected_rc, f"{name} run rc={run.returncode} != {expected_rc}\n{run.stdout}\n{run.stderr}")
        return c_path.read_text(encoding="utf-8")

    def test_match_return_and_let_with_catch_arms(self) -> None:
        source = """\
module match_catch_ret_let;

enum Err {
    Invalid,
    Overflow,
}

enum Cmd {
    Add(i64, i64),
    Sub(i64, i64),
    Get(i64),
}

fn add_checked(a: i64, b: i64) -> i64 ! Err {
    if a < 0 { fail Err.Invalid; }
    if b > 100 { fail Err.Overflow; }
    return a + b;
}

fn dispatch_ret(c: Cmd) -> i64 {
    return match c {
        Cmd.Add(id, score) => add_checked(id, score) catch e => 0 - (e as i64) - 10,
        Cmd.Sub(id, score) => add_checked(id, score) catch e => 0 - (e as i64) - 20,
        Cmd.Get(id) => add_checked(id, 5) catch e => 0 - (e as i64) - 30,
    };
}

fn dispatch_let(c: Cmd) -> i64 {
    let x: i64 = match c {
        Cmd.Add(id, score) => add_checked(id, score) catch e => 0 - (e as i64) - 10,
        Cmd.Sub(id, score) => add_checked(id, score) catch e => 0 - (e as i64) - 20,
        Cmd.Get(id) => add_checked(id, 5) catch e => 0 - (e as i64) - 30,
    };
    return x;
}

fn main() -> i64 {
    // Ok path: 3 + 4 = 7
    if dispatch_ret(Cmd.Add(3, 4)) != 7 { return 1; }
    // Err.Invalid (0) path: 0 - 0 - 10 = -10
    if dispatch_ret(Cmd.Add(-1, 5)) != -10 { return 2; }
    // Err.Overflow (1) path: 0 - 1 - 20 = -21
    if dispatch_ret(Cmd.Sub(1, 200)) != -21 { return 3; }
    // Get ok: 10 + 5 = 15
    if dispatch_ret(Cmd.Get(10)) != 15 { return 4; }
    // Get err: 0 - 0 - 30 = -30
    if dispatch_ret(Cmd.Get(-1)) != -30 { return 5; }

    // Let-expression match paths
    if dispatch_let(Cmd.Add(3, 4)) != 7 { return 6; }
    if dispatch_let(Cmd.Add(-1, 5)) != -10 { return 7; }
    if dispatch_let(Cmd.Sub(1, 200)) != -21 { return 8; }
    if dispatch_let(Cmd.Get(10)) != 15 { return 9; }
    if dispatch_let(Cmd.Get(-1)) != -30 { return 10; }
    return 0;
}
"""
        c_src = self._compile_and_run("ret_let_catch", source, expected_rc=0)
        self.assertNotIn("case catch:", c_src)
        self.assertNotIn("case =:", c_src)

    def test_guarded_match_chain_with_catch_arms(self) -> None:
        source = """\
module match_catch_guard;

enum Err {
    Bad,
    Full,
}

enum Cmd {
    Add(i64, i64),
    Get(i64),
}

fn add_checked(a: i64, b: i64) -> i64 ! Err {
    if a < 0 { fail Err.Bad; }
    if b > 50 { fail Err.Full; }
    return a + b;
}

fn dispatch_guard_ret(c: Cmd) -> i64 {
    return match c {
        Cmd.Add(id, score) if score > 0 => add_checked(id, score) catch e => 0 - (e as i64) - 10,
        Cmd.Add(id, score) => 99,
        Cmd.Get(id) => add_checked(id, 10) catch e => 0 - (e as i64) - 20,
    };
}

fn dispatch_guard_let(c: Cmd) -> i64 {
    let v: i64 = match c {
        Cmd.Add(id, score) if score > 0 => add_checked(id, score) catch e => 0 - (e as i64) - 10,
        Cmd.Add(id, score) => 99,
        Cmd.Get(id) => add_checked(id, 10) catch e => 0 - (e as i64) - 20,
    };
    return v;
}

fn main() -> i64 {
    if dispatch_guard_ret(Cmd.Add(4, 6)) != 10 { return 1; }
    if dispatch_guard_ret(Cmd.Add(-1, 5)) != -10 { return 2; }
    if dispatch_guard_ret(Cmd.Add(1, 99)) != -11 { return 3; }
    if dispatch_guard_ret(Cmd.Add(1, 0)) != 99 { return 4; }
    if dispatch_guard_ret(Cmd.Get(-1)) != -20 { return 5; }
    if dispatch_guard_ret(Cmd.Get(5)) != 15 { return 6; }

    if dispatch_guard_let(Cmd.Add(4, 6)) != 10 { return 7; }
    if dispatch_guard_let(Cmd.Add(-1, 5)) != -10 { return 8; }
    if dispatch_guard_let(Cmd.Add(1, 99)) != -11 { return 9; }
    if dispatch_guard_let(Cmd.Add(1, 0)) != 99 { return 10; }
    if dispatch_guard_let(Cmd.Get(-1)) != -20 { return 11; }
    if dispatch_guard_let(Cmd.Get(5)) != 15 { return 12; }
    return 0;
}
"""
        c_src = self._compile_and_run("guard_catch", source, expected_rc=0)
        self.assertNotIn("__fmx_match == catch", c_src)


if __name__ == "__main__":
    unittest.main()
