#!/usr/bin/env python3
"""Regression & monotonic ratchet gate for `export "C"` `fmx_str_t` ABI handling.

Locks down the real-world ABI 1.0 boundary failure surfaced in `fermix-os#139`:
when `emit --lib` lowers `export "C" fn hal_serial_puts(s: str)` to
`FMX_EXPORT void hal_serial_puts(fmx_str_t s);`:
  1. Passing a `str` parameter straight through (`fermix_os_panic(msg)` ->
     `hal_serial_puts(msg)`) MUST compile cleanly under strict C23.
  2. Passing a string literal (`hal_serial_puts("\\n")`,
     `fermix_os_panic("FMX_TRAP...")`) MUST produce a valid `fmx_str_t` value,
     never a bare `char *`.
  3. Reading/casting `s` (`let p: usize = s as usize;`) inside an `export "C"`
     callee MUST NOT emit an invalid struct-to-integer C cast `((size_t)(s))`.

Known-broken cases are held in `KNOWN_FMX_STR_EXPORT_FAILURES` as a strict
monotonic ratchet: deleting header assertions or silently leaving a fixed entry
in the allowlist fails this test.
"""

from __future__ import annotations

import os
import unittest

try:
    from tests._stage1_harness import RUNTIME_DIR, Stage1TestCase, run_cmd
except ModuleNotFoundError:
    from _stage1_harness import RUNTIME_DIR, Stage1TestCase, run_cmd


# Strict monotonic ratchet: remove entries as fixes land; NEVER add new ones.
KNOWN_FMX_STR_EXPORT_FAILURES: frozenset[str] = frozenset()
MIN_EXPECTED_H_SIGNATURES = 3


PASSTHROUGH_SRC = """\
export module os_str_pass;

pub export "C" fn hal_serial_puts(s: str) {
    if false {
        hal_serial_puts(s);
    }
}

pub export "C" fn fermix_os_panic(msg: str) {
    hal_serial_puts(msg);
}
"""

LOCAL_BIND_SRC = """\
export module os_str_bind;

pub export "C" fn hal_serial_puts(s: str) {
    let copy: str = s;
    let _ = copy;
}
"""

LITERAL_CALL_SRC = """\
export module os_str_lit;

pub export "C" fn hal_serial_puts(s: str) {
    let _copy: str = s;
    let _ = _copy;
}

pub export "C" fn fermix_os_panic(msg: str) {
    hal_serial_puts(msg);
}

pub export "C" fn kernel_trap(code: u32) {
    hal_serial_puts("[fermix-os] FMX_TRAP code=");
    hal_serial_puts("\\n");
    fermix_os_panic("FMX_TRAP triggered in bare-metal kernel");
    if code == 0 {
        return;
    }
}
"""

CAST_USIZE_SRC = """\
export module os_str_cast;

pub export "C" fn hal_serial_puts(s: str) {
    let p: usize = s as usize;
    if p == 0 {
        return;
    }
}
"""

PTR_CAST_SRC = """\
export module os_str_ptr_cast;

pub export "C" fn hal_serial_puts(s: str) using (Mem) {
    let addr: usize = raw(Mem) { @ptr_to_int(s) };
    let nested: usize = (s as uintptr_t) as usize;
    let parenthesized: usize = (s) as uintptr_t;
    if addr == 0 {
        return;
    }
    if nested == 0 {
        return;
    }
    if parenthesized == 0 {
        return;
    }
}
"""

CSTR_HELPER_SRC = """\
export module os_str_cstr_arg;

fn exception_mnemonic(vec: u32) -> str {
    if vec == 0 {
        return "#DE";
    }
    return "#GP";
}

pub export "C" fn hal_serial_puts(s: str) {
    let _copy: str = s;
    let _ = _copy;
}

pub export "C" fn kernel_trap(vec: u32) {
    hal_serial_puts(exception_mnemonic(vec));
}
"""


class AbiExportStrLiteralTests(Stage1TestCase):
    work_prefix = "fermix_abi_export_str_"

    def _emit_and_compile_lib(
        self, name: str, src: str, profile: str | None = None
    ) -> tuple[str, str, int, str]:
        fmx_name = f"{name}.fmx"
        (self.work / fmx_name).write_text(src, encoding="utf-8")
        emit_args = [str(self.stage1), "emit", "--lib"]
        if profile is not None:
            emit_args.append(f"--profile={profile}")
        emit_args.extend([fmx_name, name])
        r_emit = run_cmd(emit_args, cwd=self.work)
        self.assertEqual(r_emit.returncode, 0, r_emit.stdout + r_emit.stderr)
        h_text = (self.work / f"{name}.h").read_text(encoding="utf-8", errors="replace")
        c_text = (self.work / f"{name}.c").read_text(encoding="utf-8", errors="replace")
        cc_flags = [
            getattr(self, "c_std", "-std=c23"),
            *(["-ffreestanding"] if profile in ("freestanding", "kernel") else []),
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            *(["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else []),
            "-I",
            ".",
            "-I",
            str(RUNTIME_DIR),
            "-c",
            f"{name}.c",
            "-o",
            f"{name}.o",
        ]
        r_cc = run_cmd([self.cc, *cc_flags], cwd=self.work)
        return h_text, c_text, r_cc.returncode, r_cc.stdout + r_cc.stderr

    def test_export_c_str_passthrough_compiles_cleanly(self) -> None:
        h_text, c_text, cc_rc, cc_diag = self._emit_and_compile_lib("os_str_pass", PASSTHROUGH_SRC)
        self.assertIn("typedef struct fmx_str_t", h_text)
        self.assertIn("sizeof(fmx_str_t) == 2 * sizeof(size_t)", h_text)
        self.assertIn("FMX_EXPORT void hal_serial_puts(fmx_str_t s);", h_text)
        self.assertIn("FMX_EXPORT void fermix_os_panic(fmx_str_t msg);", h_text)
        self.assertIn("FMX_EXPORT void hal_serial_puts(fmx_str_t s)", c_text)
        self.assertEqual(cc_rc, 0, f"passthrough fmx_str_t failed C23 compile:\n{cc_diag}\n{c_text}")

    def test_export_c_str_literal_and_cast_ratchet(self) -> None:
        self.assertLessEqual(
            len(KNOWN_FMX_STR_EXPORT_FAILURES),
            3,
            "KNOWN_FMX_STR_EXPORT_FAILURES ratchet may only shrink, never grow",
        )

        # Case 1: passing string literals to FMX_EXPORT fmx_str_t parameters.
        h_lit, c_lit, rc_lit, diag_lit = self._emit_and_compile_lib("os_str_lit", LITERAL_CALL_SRC)
        required_sigs = (
            "FMX_EXPORT void hal_serial_puts(fmx_str_t s);",
            "FMX_EXPORT void fermix_os_panic(fmx_str_t msg);",
            "FMX_EXPORT void kernel_trap(uint32_t code);",
        )
        matched = [sig for sig in required_sigs if sig in h_lit]
        self.assertGreaterEqual(
            len(matched),
            MIN_EXPECTED_H_SIGNATURES,
            f"missing expected fmx_str_t export signatures in header:\n{h_lit}",
        )
        if "literal_to_fmx_str_t" in KNOWN_FMX_STR_EXPORT_FAILURES:
            self.assertNotEqual(
                rc_lit,
                0,
                "literal_to_fmx_str_t now compiles cleanly! Remove it from "
                "KNOWN_FMX_STR_EXPORT_FAILURES to lock the fix permanently.",
            )
            self.assertIn(
                "fmx_str_t",
                diag_lit,
                f"expected fmx_str_t incompatibility diagnostic, got:\n{diag_lit}\n{c_lit}",
            )
        else:
            self.assertEqual(
                rc_lit,
                0,
                f"FMX_EXPORT fmx_str_t literal call failed C23 compile:\n{diag_lit}\n{c_lit}",
            )

        # Case 2: casting fmx_str_t parameter to usize inside FMX_EXPORT callee.
        h_cast, c_cast, rc_cast, diag_cast = self._emit_and_compile_lib("os_str_cast", CAST_USIZE_SRC)
        self.assertIn("FMX_EXPORT void hal_serial_puts(fmx_str_t s);", h_cast)
        if "fmx_str_t_cast_to_usize" in KNOWN_FMX_STR_EXPORT_FAILURES:
            self.assertNotEqual(
                rc_cast,
                0,
                "fmx_str_t_cast_to_usize now compiles cleanly! Remove it from "
                "KNOWN_FMX_STR_EXPORT_FAILURES to lock the fix permanently.",
            )
            self.assertIn(
                "((size_t)(s))",
                c_cast,
                f"expected invalid struct-to-size_t cast in emitted C:\n{c_cast}",
            )
            self.assertTrue(
                any(
                    tok in diag_cast
                    for tok in (
                        "fmx_str_t",
                        "aggregate value used where an integer was expected",
                        "cannot convert",
                    )
                ),
                f"expected fmx_str_t struct-cast diagnostic (GCC/Clang), got:\n{diag_cast}\n{c_cast}",
            )
        else:
            self.assertEqual(
                rc_cast,
                0,
                f"FMX_EXPORT fmx_str_t cast to usize failed C23 compile:\n{diag_cast}\n{c_cast}",
            )


        # Case 3: binding fmx_str_t parameter to a local `str` variable.
        h_bind, c_bind, rc_bind, diag_bind = self._emit_and_compile_lib("os_str_bind", LOCAL_BIND_SRC)
        self.assertIn("FMX_EXPORT void hal_serial_puts(fmx_str_t s);", h_bind)
        if "local_bind_fmx_str_t" in KNOWN_FMX_STR_EXPORT_FAILURES:
            self.assertNotEqual(
                rc_bind,
                0,
                "local_bind_fmx_str_t now compiles cleanly! Remove it from "
                "KNOWN_FMX_STR_EXPORT_FAILURES to lock the fix permanently.",
            )
            self.assertIn(
                "fmx_str_t",
                diag_bind,
                f"expected fmx_str_t local-binding diagnostic, got:\n{diag_bind}\n{c_bind}",
            )
        else:
            self.assertEqual(
                rc_bind,
                0,
                f"FMX_EXPORT fmx_str_t local bind failed C23 compile:\n{diag_bind}\n{c_bind}",
            )

    def test_export_c_str_uintptr_cast_and_cstr_helper_arg(self) -> None:
        # Case 4: @ptr_to_int / nested uintptr_t casts unwrap the marked
        # export "C" str parameter to its .ptr field.
        h_ptr, c_ptr, rc_ptr, diag_ptr = self._emit_and_compile_lib("os_str_ptr_cast", PTR_CAST_SRC)
        self.assertIn("FMX_EXPORT void hal_serial_puts(fmx_str_t s);", h_ptr)
        self.assertEqual(
            rc_ptr,
            0,
            f"FMX_EXPORT fmx_str_t uintptr_t casts failed C23 compile:\n{diag_ptr}\n{c_ptr}",
        )
        self.assertIn("(uintptr_t)((s).ptr)", c_ptr)
        self.assertNotIn("uintptr_t)((s))", c_ptr)

        # Case 5: passing a const char *-returning helper call into an
        # FMX_EXPORT fmx_str_t parameter wraps it with a freestanding-safe
        # length scan (no <string.h>).
        h_cs, c_cs, rc_cs, diag_cs = self._emit_and_compile_lib("os_str_cstr_arg", CSTR_HELPER_SRC)
        self.assertIn("FMX_EXPORT void hal_serial_puts(fmx_str_t s);", h_cs)
        self.assertEqual(
            rc_cs,
            0,
            f"FMX_EXPORT fmx_str_t cstr helper arg failed C23 compile:\n{diag_cs}\n{c_cs}",
        )
        self.assertIn("(fmx_str_t){", c_cs)
        self.assertNotIn("<string.h>", c_cs + h_cs)

        h_fs, c_fs, rc_fs, diag_fs = self._emit_and_compile_lib(
            "os_str_cstr_arg_fs", CSTR_HELPER_SRC, profile="freestanding"
        )
        self.assertIn("FMX_EXPORT void hal_serial_puts(fmx_str_t s);", h_fs)
        self.assertEqual(
            rc_fs,
            0,
            f"FMX_EXPORT fmx_str_t cstr helper arg failed freestanding compile:\n{diag_fs}\n{c_fs}",
        )
        self.assertNotIn("<string.h>", c_fs + h_fs)


if __name__ == "__main__":
    unittest.main()
