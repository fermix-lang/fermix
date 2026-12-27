#!/usr/bin/env python3
"""Behavior-level contract tests & monotonic ratchets for pre-1.0 language foundation.

Locks down real compile/run/exit-code/error-code gaps audited across `#613`, `#549`,
`#615`, `#561`, and `#552` — zero token-count or regex soft metrics:

Known-failing behaviors (held in `KNOWN_PRE1_BEHAVIOR_FAILURES`; remove each entry
when fixed; NEVER add new entries or weaken assertions):
  1. `generic_turbofish_named_using_arg_threading` (`#615`): calling a generic
     function with named `using(inout c: Ctx)` via turbofish (`bump_ret.[i64](7)`)
     drops the hidden capability argument during C23 emission.
  2. `dyn_interface_named_using_no_false_e2008` (`#615`): calling a `dyn Worker`
     method that requires `using(inout c: Ctx)` falsely reports `E2008`.
  3. `stack_closure_named_using_no_false_e2008` (`#615`): invoking a stack closure
     parameter typed `fn(i64) -> i64 using (inout c: Ctx)` falsely reports `E2008`.
  4. `local_slice_binding_from_array_subslice` (`#549`): `let s: Slice[u8] = data[0..4];`
     emits a bare `const uint8_t *` instead of a fat slice pointer `{ ptr, len }`.
  5. `fn_decl_rejects_dot_bracket_generics` (`#549`): malformed generic declaration
     `fn identity.[T](x: T) -> T` passes `fermix check` exit 0 and emits broken C.
"""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        run_cmd,
    )


# Strict monotonic ratchet: remove entries as real fixes land; NEVER add new ones.
KNOWN_PRE1_BEHAVIOR_FAILURES: frozenset[str] = frozenset(
    {
        "generic_turbofish_named_using_arg_threading",
        "dyn_interface_named_using_no_false_e2008",
        "stack_closure_named_using_no_false_e2008",
        "local_slice_binding_from_array_subslice",
        "fn_decl_rejects_dot_bracket_generics",
    }
)


class Pre1LanguageFoundationContractTests(Stage1TestCase):
    work_prefix = "fmx_pre1_foundation_"
    detect_c_std = True

    def _compile_and_run_rel(self, name: str, source: str) -> tuple[str, int, str]:
        """Run `check`, `emit`, strict C compile, and execute; return `(stage, rc, detail)`."""
        fmx_name = f"{name}.fmx"
        c_name = f"{name}.c"
        exe_name = f"{name}{EXE_SUFFIX}"
        (self.work / fmx_name).write_text(source, encoding="utf-8")

        chk = run_cmd([str(self.fermix1), "check", fmx_name], cwd=self.work)
        if chk.returncode != 0:
            return ("check", chk.returncode, chk.stdout + chk.stderr)

        em = run_cmd([str(self.fermix1), "emit", fmx_name, c_name], cwd=self.work)
        if em.returncode != 0:
            return ("emit", em.returncode, em.stdout + em.stderr)

        c_src = (self.work / c_name).read_text(encoding="utf-8")
        cc_args = [
            self.cc,
            self.c_std,
            "-O1",
            "-DFMX_SINGLE_THREADED",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(RUNTIME_DIR),
            c_name,
            str(RUNTIME_C),
        ]
        if os.name == "nt":
            cc_args.extend(["-D_CRT_SECURE_NO_WARNINGS", "-Wl,/stack:16777216"])
        else:
            cc_args.append("-pthread")
        cc_args.extend(["-o", exe_name])

        cc = run_cmd(cc_args, cwd=self.work)
        if cc.returncode != 0:
            return ("cc", cc.returncode, cc.stdout + cc.stderr)

        exe_path = self.work / exe_name
        rp = run_cmd([str(exe_path)], cwd=self.work)
        return ("run", rp.returncode, c_src)

    def _assert_ratcheted_run_zero(
        self,
        key: str,
        source: str,
        expected_failure_stage: str,
        expected_failure_needle: str,
    ) -> None:
        stage, rc, detail = self._compile_and_run_rel(key, source)
        if key in KNOWN_PRE1_BEHAVIOR_FAILURES:
            if stage == "run" and rc == 0:
                self.fail(
                    f"Ratchet entry `{key}` now passes end-to-end! "
                    "Remove it from KNOWN_PRE1_BEHAVIOR_FAILURES."
                )
            self.assertEqual(
                stage,
                expected_failure_stage,
                f"Expected `{key}` to fail at `{expected_failure_stage}`, got `{stage}` ({rc}):\n{detail[:600]}",
            )
            self.assertIn(
                expected_failure_needle,
                detail,
                f"Failure signature changed for `{key}`:\n{detail[:600]}",
            )
            return

        self.assertEqual(
            stage,
            "run",
            f"Expected `{key}` to reach `run`, failed at `{stage}` ({rc}):\n{detail[:600]}",
        )
        self.assertEqual(rc, 0, f"Expected exit code 0 for `{key}`, got {rc}")

    # ---- Live positive baseline contracts ----

    def test_large_struct_default_borrow_and_flatten(self) -> None:
        src = """module t_large_borrow;
struct Big { a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64 }
@flatten
fn sum_big(x: Big) -> i64 { return x.a + x.h; }
fn main() -> i32 {
    let b: Big = Big.{ a: 1, b: 2, c: 3, d: 4, e: 5, f: 6, g: 7, h: 8 };
    if sum_big(b) == 9 { return 0; }
    return 1;
}
"""
        stage, rc, detail = self._compile_and_run_rel("large_borrow_pos", src)
        self.assertEqual(stage, "run", detail[:600])
        self.assertEqual(rc, 0)
        self.assertIn("const Big * FMX_RESTRICT", detail)

    def test_anon_with_feeds_read_and_inout_named_using(self) -> None:
        src = """module t_anon_with;
struct Ctx { v: i64 }
fn bump() using (inout c: Ctx) { c.v += 5; }
fn read_v() -> i64 using (c: Ctx) { return c.v; }
fn main() -> i32 {
    var ctx: Ctx = Ctx.{ v: 37 };
    with (inout ctx) {
        bump();
        if read_v() == 42 { return 0; }
    }
    return 1;
}
"""
        stage, rc, detail = self._compile_and_run_rel("anon_with_pos", src)
        self.assertEqual(stage, "run", detail[:600])
        self.assertEqual(rc, 0)

    def test_contract_bce_unchecked_helper_and_divergent_catch(self) -> None:
        src = """module t_bce_catch;
enum E { Skip }
fn rb(buf: Slice[u8], off: usize) -> u8 where requires off < buf.len {
    return buf[off];
}
fn maybe_fail(x: i64) -> i64 ! E {
    if x == 3 { fail E.Skip; }
    return x;
}
fn sum_all(s: Slice[u8]) -> i64 {
    var i: usize = 0;
    var acc: i64 = 0;
    while i < s.len {
        let v: i64 = maybe_fail(rb(s, i) as i64) catch _ => { i += 1; continue; };
        acc += v;
        i += 1;
    }
    return acc;
}
fn main() -> i32 {
    let d: [u8; 4] = [1, 2, 3, 4];
    if sum_all(d) == 7 { return 0; }
    return 1;
}
"""
        stage, rc, detail = self._compile_and_run_rel("bce_catch_pos", src)
        self.assertEqual(stage, "run", detail[:600])
        self.assertEqual(rc, 0)
        self.assertIn("__fmx_unchecked_", detail)
        self.assertIn("continue;", detail)

    def test_bare_fail_void_and_missing_io_cap_rejected(self) -> None:
        cases = (
            (
                "bare_fail",
                "module m;\nenum E { Bad }\nfn f(x: i64) -> i64 { if x < 0 { fail E.Bad; } return x; }\nfn main() -> i32 { return 0; }\n",
                "E1006",
            ),
            (
                "bare_void",
                "module m;\nfn noop() -> void { return; }\nfn main() -> i32 { noop(); return 0; }\n",
                "E1005",
            ),
            (
                "missing_io_cap",
                'module m;\nfn bad(x: i64) { @print_kv("x", x); }\nfn main() -> i32 using (IO) { bad(1); return 0; }\n',
                "E2007",
            ),
        )
        for name, src, expected_code in cases:
            fmx_name = f"{name}.fmx"
            (self.work / fmx_name).write_text(src, encoding="utf-8")
            res = run_cmd([str(self.fermix1), "check", fmx_name], cwd=self.work)
            self.assertNotEqual(res.returncode, 0, f"expected {expected_code} for {name}")
            self.assertIn(expected_code, res.stdout + res.stderr)

    # ---- Ratcheted known behavioral gaps ----

    def test_generic_turbofish_named_using_arg_threading(self) -> None:
        src = """module t_gen_named_using;
struct Ctx { v: i64 }
fn bump_ret[T](x: T) -> T using (inout c: Ctx) {
    c.v += 1;
    return x;
}
fn main() -> i32 {
    var ctx: Ctx = Ctx.{ v: 41 };
    with (c = inout ctx) {
        let y = bump_ret.[i64](7);
        if y == 7 && ctx.v == 42 { return 0; }
    }
    return 1;
}
"""
        self._assert_ratcheted_run_zero(
            "generic_turbofish_named_using_arg_threading",
            src,
            "cc",
            "too few arguments",
        )

    def test_dyn_interface_named_using_no_false_e2008(self) -> None:
        src = """module t_dyn_named_using;
struct Ctx { v: i64 }
interface Worker {
    fn work(self) -> i64 using (inout c: Ctx);
}
struct Adder { delta: i64 }
impl Worker for Adder {
    fn work(self) -> i64 using (inout c: Ctx) {
        c.v += self.delta;
        return c.v;
    }
}
fn run_it(w: dyn Worker using (inout c: Ctx)) -> i64 using (inout c: Ctx) {
    return w.work();
}
fn main() -> i32 {
    var ctx: Ctx = Ctx.{ v: 10 };
    let a: Adder = Adder.{ delta: 32 };
    with (c = inout ctx) {
        if run_it(a) == 42 { return 0; }
    }
    return 1;
}
"""
        self._assert_ratcheted_run_zero(
            "dyn_interface_named_using_no_false_e2008",
            src,
            "check",
            "E2008",
        )

    def test_stack_closure_named_using_no_false_e2008(self) -> None:
        src = """module t_cl_named_using;
struct Ctx { v: i64 }
fn apply(f: fn(i64) -> i64 using (inout c: Ctx), x: i64) -> i64 using (inout c: Ctx) {
    return f(x);
}
fn main() -> i32 {
    var ctx: Ctx = Ctx.{ v: 1 };
    with (c = inout ctx) {
        if apply(fn(x: i64) -> i64 using (inout c: Ctx) { c.v += x; return c.v; }, 41) == 42 { return 0; }
    }
    return 1;
}
"""
        self._assert_ratcheted_run_zero(
            "stack_closure_named_using_no_false_e2008",
            src,
            "check",
            "E2008",
        )

    def test_local_slice_binding_from_array_subslice(self) -> None:
        src = """module t_subslice_bind;
fn main() -> i32 {
    let data: [u8; 4] = [10, 20, 30, 42];
    let s: Slice[u8] = data[0..4];
    if s.len == 4 { return 0; }
    return 1;
}
"""
        self._assert_ratcheted_run_zero(
            "local_slice_binding_from_array_subslice",
            src,
            "cc",
            "not a structure or union",
        )

    def test_fn_decl_rejects_dot_bracket_generics(self) -> None:
        key = "fn_decl_rejects_dot_bracket_generics"
        src = """module t_bad_gen_decl;
fn identity.[T](x: T) -> T { return x; }
fn main() -> i32 { return 0; }
"""
        fmx_name = f"{key}.fmx"
        (self.work / fmx_name).write_text(src, encoding="utf-8")
        chk = run_cmd([str(self.fermix1), "check", fmx_name], cwd=self.work)
        if key in KNOWN_PRE1_BEHAVIOR_FAILURES:
            if chk.returncode != 0:
                self.fail(
                    f"Ratchet entry `{key}` is now rejected by `check`! "
                    "Remove it from KNOWN_PRE1_BEHAVIOR_FAILURES."
                )
            return
        self.assertNotEqual(chk.returncode, 0, "expected `check` to reject `fn name.[T]`")


if __name__ == "__main__":
    unittest.main()
