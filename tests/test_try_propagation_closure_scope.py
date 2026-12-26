"""Contract tests for closure-scoped `?` error propagation diagnostics (`E2003`).

Ensures that:
  1. `?` inside a non-fallible function is rejected with `E2003`.
  2. `?` inside a non-fallible closure nested in a fallible function is
     rejected with `E2003` referencing the enclosing closure.
  3. `?` inside a fallible closure nested in a non-fallible function is
     accepted (no false `E2003`).
  4. `?` inside a `catch` handler of a non-fallible function is rejected
     with `E2003`.
  5. Valid fallible functions and fallible closures check cleanly, emit C23,
     and compile under strict `-Wall -Wextra -Werror`.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd,
    )


class TryPropagationClosureScopeTests(Stage1TestCase):
    work_prefix = "fermix_try_closure_scope_"
    need_stage1 = False

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix=cls.work_prefix)
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.stage1 = resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check_json(self, name: str, source: str) -> tuple[int, list[dict]]:
        src_path = self.work / f"{name}.fmx"
        src_path.write_text(source, encoding="utf-8")
        res = run_cmd([str(self.stage1), "check", "--format=json", str(src_path)])
        payload = res.stdout.strip()
        if not payload:
            raise AssertionError(f"Expected JSON diagnostics on stdout, got stderr:\n{res.stderr}")
        return res.returncode, json.loads(payload)

    def _assert_e2003(
        self,
        name: str,
        source: str,
        *,
        expected_line: int,
        msg_substring: str,
    ) -> None:
        rc, diags = self._check_json(name, source)
        self.assertNotEqual(rc, 0, f"Expected check failure for {name}, got rc=0: {diags}")
        matches = [
            d
            for d in diags
            if d.get("code") == "E2003" and msg_substring in d.get("message", "")
        ]
        self.assertTrue(
            matches,
            f"Expected E2003 containing {msg_substring!r} for {name}, got: {diags}",
        )
        first = matches[0]
        self.assertEqual(first.get("line"), expected_line, f"Unexpected line in {first}")
        self.assertGreaterEqual(first.get("col", 0), 1, f"Expected 1-based col in {first}")
        self.assertTrue(first.get("hint"), f"Expected actionable hint in {first}")

    def test_try_in_non_fallible_fn_rejected(self) -> None:
        src = """module try_non_fallible_fn;

enum Err {
    Bad,
}

fn may_fail(x: u64) -> u64 ! Err {
    if x == 0 {
        fail Err.Bad;
    }
    return x;
}

fn caller(x: u64) -> u64 {
    let v: u64 = may_fail(x)?;
    return v;
}
"""
        self._assert_e2003(
            "try_non_fallible_fn",
            src,
            expected_line=15,
            msg_substring="non-fallible function",
        )

    def test_try_in_non_fallible_closure_inside_fallible_fn_rejected(self) -> None:
        src = """module try_non_fallible_closure;

enum Err {
    Bad,
}

fn may_fail(x: u64) -> u64 ! Err {
    if x == 0 {
        fail Err.Bad;
    }
    return x;
}

fn outer() -> u64 ! Err {
    let _c: fn(u64) -> u64 = fn(x: u64) -> u64 {
        let v: u64 = may_fail(x)?;
        return v;
    };
    return 1;
}
"""
        self._assert_e2003(
            "try_non_fallible_closure",
            src,
            expected_line=16,
            msg_substring="non-fallible closure",
        )

    def test_try_in_fallible_closure_inside_non_fallible_fn_accepted(self) -> None:
        src = """module try_fallible_closure;

enum Err {
    Bad,
}

fn may_fail(x: u64) -> u64 ! Err {
    if x == 0 {
        fail Err.Bad;
    }
    return x;
}

fn outer() -> u64 {
    let _c: fn(u64) -> u64 ! Err = fn(x: u64) -> u64 ! Err {
        let v: u64 = may_fail(x)?;
        return v + 1;
    };
    return 7;
}
"""
        rc, diags = self._check_json("try_fallible_closure", src)
        self.assertEqual(rc, 0, f"Unexpected diagnostics for valid fallible closure: {diags}")

    def test_valid_fallible_fn_try_compiles_strict_c23(self) -> None:
        src = """module try_valid_fn_c23;

enum Err {
    Bad,
}

fn may_fail(x: u64) -> u64 ! Err {
    if x == 0 {
        fail Err.Bad;
    }
    return x;
}

fn add_one(x: u64) -> u64 ! Err {
    let v: u64 = may_fail(x)?;
    return v + 1;
}

fn main() -> i32 {
    let a: u64 = add_one(4) catch 0;
    let b: u64 = add_one(0) catch 99;
    @assert(a == 5);
    @assert(b == 99);
    return 0;
}
"""
        src_path = self.work / "try_valid_fn_c23.fmx"
        rc, diags = self._check_json("try_valid_fn_c23", src)
        self.assertEqual(rc, 0, f"Unexpected diagnostics for valid fallible fn: {diags}")

        out_c = self.work / "try_valid_fn_c23.c"
        out_bin = self.work / f"try_valid_fn_c23{EXE_SUFFIX}"
        emit_res = run_cmd([str(self.stage1), "emit", str(src_path), str(out_c)])
        self.assertEqual(emit_res.returncode, 0, f"emit failed:\n{emit_res.stdout}\n{emit_res.stderr}")
        cc_res = run_cmd(
            [
                self.cc,
                self.c_std,
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-fwrapv",
                f"-I{RUNTIME_DIR}",
                str(out_c),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(out_bin),
            ]
        )
        self.assertEqual(cc_res.returncode, 0, f"strict C23 compile failed:\n{cc_res.stdout}\n{cc_res.stderr}")
        run_res = run_cmd([str(out_bin)])
        self.assertEqual(run_res.returncode, 0, f"runtime failed:\n{run_res.stdout}\n{run_res.stderr}")

    def test_try_in_catch_handler_of_non_fallible_fn_rejected(self) -> None:
        src = """module try_in_catch_non_fallible;

enum Err {
    Bad,
}

fn may_fail(x: u64) -> u64 ! Err {
    if x == 0 {
        fail Err.Bad;
    }
    return x;
}

fn caller(x: u64) -> u64 {
    let v: u64 = may_fail(x) catch _ => {
        may_fail(x + 1)?
    };
    return v;
}
"""
        self._assert_e2003(
            "try_in_catch_non_fallible",
            src,
            expected_line=16,
            msg_substring="non-fallible function",
        )


if __name__ == "__main__":
    unittest.main()
