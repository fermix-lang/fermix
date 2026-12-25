"""Regression tests for suppressing unreachable trailing closure drop cleanup (#614)."""

from __future__ import annotations

import re
import unittest

try:
    from tests._stage1_harness import EXE_SUFFIX, Stage1TestCase
    from tests._stage1_harness import run_cmd as _run
except ModuleNotFoundError:
    from _stage1_harness import EXE_SUFFIX, Stage1TestCase
    from _stage1_harness import run_cmd as _run


def _extract_c_fn_body(c_text: str, fn_name: str) -> str:
    """Return the C function body (between outer braces) for the definition of `fn_name`."""
    pattern = re.compile(rf"\b{re.escape(fn_name)}\s*\([^;]*\)\s*\{{")
    match = pattern.search(c_text)
    if match is None:
        raise AssertionError(f"Could not find C function definition for `{fn_name}`")
    start = match.end()
    depth = 1
    i = start
    while i < len(c_text) and depth > 0:
        ch = c_text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    if depth != 0:
        raise AssertionError(f"Unbalanced braces in C function `{fn_name}`")
    return c_text[start : i - 1]


def _last_stmt_line(fn_body: str) -> str:
    lines = [line.strip() for line in fn_body.splitlines() if line.strip()]
    return lines[-1] if lines else ""


class ClosureTrailingDropTests(Stage1TestCase):
    work_prefix = "fmx_closure_trailing_drop_"

    def _emit_and_compile(self, name: str, source: str) -> tuple[str, object]:
        fmx = self.write_file(f"{name}.fmx", source)
        c_file = self.work / f"{name}.c"
        chk = self.run_fmx("check", str(fmx))
        self.assertEqual(chk.returncode, 0, f"{chk.stdout}\n{chk.stderr}")
        em = self.run_fmx("emit", str(fmx), str(c_file))
        self.assertEqual(em.returncode, 0, f"{em.stdout}\n{em.stderr}")
        c_text = c_file.read_text(encoding="utf-8")

        bin_file = self.work / f"{name}{EXE_SUFFIX}"
        cc_res = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-pipe",
                str(c_file),
                "-o",
                str(bin_file),
            ]
        )
        self.assertEqual(cc_res.returncode, 0, f"{cc_res.stdout}\n{cc_res.stderr}\n{c_text}")
        return c_text, bin_file

    def test_unreachable_trailing_closure_drop_suppressed(self) -> None:
        src = """module test_cl_trailing_drop_diverging;

fn make_adder(k: i64) -> sink fn(i64) -> i64 using (Alloc) {
    return sink [k] fn(x: i64) -> i64 {
        return x + k;
    };
}

fn d_simple_return() -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    return f(32);
}

fn d_if_else_return(x: i64) -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    if x > 0 {
        return f(1);
    } else {
        return f(2);
    }
}

fn d_loop_return(x: i64) -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    loop {
        return f(x);
    }
}

fn d_loop_inner_break(x: i64) -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    loop {
        loop {
            break;
        }
        return f(x);
    }
}

fn d_raw_return() -> i64 using (Alloc, Mem) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    raw(Mem) {
        return f(1);
    }
}

fn d_raw_then_return() -> i64 using (Alloc, Mem) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    raw(Mem) {
        let _x: i64 = f(1);
    }
    return f(2);
}

fn d_ghost_then_return() -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    ghost {
        let _g: i64 = 1;
    }
    return f(3);
}

fn d_defer_block_then_return() -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    var v: i64 = 4;
    defer {
        v += 1;
    }
    return f(v);
}

fn d_labeled_block_return() -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    blk: {
        return f(5);
    }
}

fn d_labeled_loop_break_then_return(x: i64) -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    outer: loop {
        loop {
            if x > 0 {
                break:outer;
            }
            return f(x);
        }
    }
    return f(0);
}

fn d_match_inner_loop_return(x: i64) -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    match x {
        0 => {
            loop {
                return f(0);
            }
        },
        _ => {
            return f(1);
        },
    }
}

fn d_if_loop_else_return(x: i64) -> i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    if x > 0 {
        loop {
            return f(x);
        }
    } else {
        return f(0);
    }
}

fn d_defer_errdefer(x: i64) -> i64 ! i64 using (Alloc) {
    let f: sink fn(i64) -> i64 = make_adder(10);
    var flag: i64 = 0;
    defer flag += 1;
    errdefer flag += 10;
    if x > 0 {
        fail 7;
    } else {
        return f(flag);
    }
}

fn main() -> i64 using (Alloc, Mem) {
    if d_simple_return() != 42 { return 1; }
    if d_if_else_return(1) != 11 { return 2; }
    if d_if_else_return(-1) != 12 { return 3; }
    if d_loop_return(5) != 15 { return 4; }
    if d_loop_inner_break(6) != 16 { return 5; }
    if d_raw_return() != 11 { return 6; }
    if d_raw_then_return() != 12 { return 7; }
    if d_ghost_then_return() != 13 { return 8; }
    if d_defer_block_then_return() != 14 { return 9; }
    if d_labeled_block_return() != 15 { return 10; }
    if d_labeled_loop_break_then_return(1) != 10 { return 11; }
    if d_labeled_loop_break_then_return(0) != 10 { return 12; }
    if d_match_inner_loop_return(0) != 10 { return 13; }
    if d_match_inner_loop_return(2) != 11 { return 14; }
    if d_if_loop_else_return(3) != 13 { return 15; }
    if d_if_loop_else_return(-2) != 10 { return 16; }
    let ok_v: i64 = d_defer_errdefer(0) catch _e => -1;
    if ok_v != 10 { return 17; }
    let err_v: i64 = d_defer_errdefer(1) catch e => e;
    if err_v != 7 { return 18; }
    return 0;
}
"""
        c_text, bin_file = self._emit_and_compile("cl_trailing_drop_div", src)
        trailing_drop = "if (_fmx_drop_f) { __fmx_ocl_drop(&f); }"
        diverging_fns = (
            "d_simple_return",
            "d_if_else_return",
            "d_loop_return",
            "d_loop_inner_break",
            "d_raw_return",
            "d_raw_then_return",
            "d_ghost_then_return",
            "d_defer_block_then_return",
            "d_labeled_block_return",
            "d_labeled_loop_break_then_return",
            "d_match_inner_loop_return",
            "d_if_loop_else_return",
            "d_defer_errdefer",
        )
        for fn_name in diverging_fns:
            body = _extract_c_fn_body(c_text, fn_name)
            self.assertNotEqual(
                _last_stmt_line(body),
                trailing_drop,
                f"Unexpected unreachable trailing drop in `{fn_name}`:\n{body}",
            )
            # Cleanup must still run on every return/fail path (no leak).
            self.assertIn(
                trailing_drop,
                body,
                f"Missing return-path closure drop in `{fn_name}`:\n{body}",
            )

        run_res = _run([str(bin_file)])
        self.assertEqual(run_res.returncode, 0, f"{run_res.stdout}\n{run_res.stderr}")

    def test_reachable_fallthrough_retains_closure_drop(self) -> None:
        src = """module test_cl_trailing_drop_fallthrough;

struct DropSpy {
    id: i64,
}

impl Drop for DropSpy {
    fn drop(sink self: DropSpy) using (IO) {
        @print("D");
        @print(self.id);
    }
}

fn make_spy(id: i64) -> sink fn(i64) -> i64 using (IO, Alloc) {
    let spy: DropSpy = DropSpy.{ id: id };
    return sink [spy] fn(x: i64) -> i64 {
        return spy.id + x;
    };
}

fn r_early_return_fallthrough(x: i64) using (IO, Alloc) {
    let f: sink fn(i64) -> i64 = make_spy(1);
    if x > 0 {
        return;
    }
    let _y: i64 = f(1);
}

fn r_loop_break_fallthrough(x: i64) using (IO, Alloc) {
    let f: sink fn(i64) -> i64 = make_spy(2);
    loop {
        if x > 0 {
            break;
        }
        return;
    }
}

fn r_loop_max_fallthrough(x: i64) using (IO, Alloc) {
    let f: sink fn(i64) -> i64 = make_spy(3);
    loop (max = 3) {
        if x > 0 {
            return;
        }
    }
}

fn r_labeled_block_break_fallthrough(x: i64) using (IO, Alloc) {
    let f: sink fn(i64) -> i64 = make_spy(4);
    blk: {
        if x > 0 {
            break:blk;
        }
        return;
    }
}

fn main() -> i64 using (IO, Alloc) {
    r_early_return_fallthrough(0);
    r_early_return_fallthrough(1);
    r_loop_break_fallthrough(0);
    r_loop_break_fallthrough(1);
    r_loop_max_fallthrough(0);
    r_loop_max_fallthrough(1);
    r_labeled_block_break_fallthrough(0);
    r_labeled_block_break_fallthrough(1);
    return 0;
}
"""
        c_text, bin_file = self._emit_and_compile("cl_trailing_drop_keep", src)
        trailing_drop = "if (_fmx_drop_f) { __fmx_ocl_drop(&f); }"
        fallthrough_fns = (
            "r_early_return_fallthrough",
            "r_loop_break_fallthrough",
            "r_loop_max_fallthrough",
            "r_labeled_block_break_fallthrough",
        )
        for fn_name in fallthrough_fns:
            body = _extract_c_fn_body(c_text, fn_name)
            self.assertEqual(
                _last_stmt_line(body),
                trailing_drop,
                f"Expected reachable trailing drop to be kept in `{fn_name}`:\n{body}",
            )

        run_res = _run([str(bin_file)])
        self.assertEqual(run_res.returncode, 0, f"{run_res.stdout}\n{run_res.stderr}")
        compact = run_res.stdout.replace("\n", "").replace(" ", "")
        self.assertEqual(compact, "D1D1D2D2D3D3D4D4")


if __name__ == "__main__":
    unittest.main()
