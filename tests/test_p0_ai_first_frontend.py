"""Regression tests for AI-First P0 frontend soundness, !E closures, and diagnostics."""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class P0AiFirstFrontendTests(Stage1TestCase):
    work_prefix = "fmx_p0_ai_first_"

    def _expect_check_error(self, name: str, source: str, code: str, substr: str = "") -> str:
        chk = self.check_fmx(name, source)
        combined = chk.stdout + "\n" + chk.stderr
        self.assertNotEqual(chk.returncode, 0, f"[{name}] expected check error, got 0")
        self.assertIn(code, combined, f"[{name}] expected {code} in:\n{combined}")
        if substr:
            self.assertIn(substr, combined, f"[{name}] expected {substr!r} in:\n{combined}")
        return combined

    def test_let_initializer_type_mismatch_e1006(self) -> None:
        self._expect_check_error(
            "let_str_to_i32",
            'fn main() -> i32 { let x: i32 = "hello"; return x; }\n',
            "E1006",
            "expected integer, got str",
        )
        self._expect_check_error(
            "let_int_to_bool",
            "fn main() -> i32 { let a: bool = 123; if a { return 1; } return 0; }\n",
            "E1006",
            "expected bool, got integer",
        )

    def test_undefined_function_calls_e1005(self) -> None:
        for fn_name, call in (
            ("print", "print(1);"),
            ("println_i64", "println_i64(2);"),
            ("assert", "assert(true);"),
            ("no_such_fn", "no_such_fn();"),
        ):
            out = self._expect_check_error(
                f"undef_{fn_name}",
                f"fn main() -> i32 {{ {call} return 0; }}\n",
                "E1005",
                f"undefined function `{fn_name}`",
            )
            if fn_name in ("print", "println_i64", "assert"):
                self.assertIn("@print", out)

    def test_empty_fn_context_omits_in_backticks(self) -> None:
        out = self._expect_check_error(
            "empty_fn_ctx",
            "struct S { a: i64 }\nfn main() -> i32 { let s: S = S { a: 1 }; return 0; }\n",
            "E1005",
        )
        self.assertNotIn("in ``", out)
        self.assertIn("error[E1005]:", out)

    def test_fallible_closure_unannotated_catch_and_orelse_c23(self) -> None:
        src = """
enum MyErr { Bad }

enum OptI64 {
    None,
    Some(i64),
}

fn main() -> i32 {
    let f = fn(x: i64) -> i64 ! MyErr {
        if x < 0 { fail MyErr.Bad; }
        return x + 1;
    };
    let r1 = f(41) catch e => { 0 };
    if r1 != 42 { return 1; }
    let r2 = f(-1) catch e => { 99 };
    if r2 != 99 { return 2; }
    let opt = OptI64.Some(7);
    let v = opt orelse 0;
    if v != 7 { return 3; }
    return 0;
}
"""
        c_text, _ = self.check_emit_compile_run("fallible_closure_catch_orelse", src)
        self.assertNotIn("auto r1;", c_text)
        self.assertNotIn("auto r2;", c_text)
        self.assertNotIn("auto v;", c_text)

    def test_return_bool_as_int_e1006(self) -> None:
        self._expect_check_error(
            "ret_bool_as_i64",
            "module m;\nfn f() -> i64 { return true; }\n",
            "E1006",
            "expected integer, got bool",
        )
        self._expect_check_error(
            "ret_int_as_bool",
            "module m;\nfn f() -> bool { return 1; }\n",
            "E1006",
            "expected bool, got integer",
        )
        chk_ok = self.check_fmx("ret_ok", "module m;\nfn f() -> i64 { return 42; }\n")
        self.assertEqual(chk_ok.returncode, 0, chk_ok.stdout + chk_ok.stderr)

    def test_enum_payload_type_mismatch_e1006(self) -> None:
        self._expect_check_error(
            "enum_payload_bool_as_i64",
            "module m;\nenum E { Num(i64), Empty }\nfn f() -> i64 { let _e = E.Num(true); return 0; }\n",
            "E1006",
            "expected integer, got bool",
        )
        chk_ok = self.check_fmx(
            "enum_payload_ok",
            "module m;\nenum E { Num(i64), Empty }\nfn f() -> i64 { let _e = E.Num(7); return 0; }\n",
        )
        self.assertEqual(chk_ok.returncode, 0, chk_ok.stdout + chk_ok.stderr)

    def test_undefined_generic_type_and_enum_e1005(self) -> None:
        self._expect_check_error(
            "undef_generic_param",
            "module m;\nfn f(o: Option[i64]) -> i64 { return 0; }\n",
            "E1005",
            "undefined generic type `Option`",
        )
        self._expect_check_error(
            "undef_generic_ret",
            "module m;\nfn f() -> Option[i64] { return Option.Some(1); }\n",
            "E1005",
            "undefined generic type `Option`",
        )
        self._expect_check_error(
            "undef_generic_let",
            "module m;\nfn main() -> i64 { let _o: Option[i64] = Option.Some(1); return 0; }\n",
            "E1005",
            "undefined generic type `Option`",
        )
        self._expect_check_error(
            "undef_enum_ctor",
            "module m;\nfn main() -> i64 { let _o = Option.Some(1); return 0; }\n",
            "E1005",
            "undefined type or enum `Option`",
        )


if __name__ == "__main__":
    unittest.main()
