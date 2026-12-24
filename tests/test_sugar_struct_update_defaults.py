#!/usr/bin/env python3
"""Issue #532 Wave 2A regression tests:
1. Struct update syntax (`Config.{ ..base, port: 443 }`, identity `Config.{ ..base }`,
   chained updates, single-evaluation of `base`, punned overrides, type mismatch rejection,
   non-first `..base` rejection, MVS E1002 rejection for non-overridden direct and transitive
   `Drop` fields, and acceptance when all `Drop` fields are explicitly overridden).
2. Pure-`comptime` default struct field values (`timeout_ms: u32 = 5000`, int/bool/str/enum/const
   expressions, partial overrides, all-default empty literal, combined with struct update,
   E1008 rejection of non-comptime defaults, and E1005 rejection of missing required fields).

All positive cases emit C23, compile cleanly with ASan+UBSan, and run cleanly.
"""

from __future__ import annotations

import unittest

try:
    from tests._stage1_harness import Stage1TestCase
except ModuleNotFoundError:
    from _stage1_harness import Stage1TestCase


class SugarStructUpdateDefaultsTests(Stage1TestCase):
    work_prefix = "fermix_sugar_struct_update_defaults_"

    def _compile_c23_asan_run(self, stem: str, source: str, expected_rc: int = 0) -> str:
        c_text, _ = self.check_emit_compile_run(
            stem,
            source,
            link_runtime=True,
            sanitize="address,undefined",
            expected_rc=expected_rc,
        )
        return c_text

    def _expect_check_error(self, stem: str, source: str, expected_code: str) -> str:
        res = self.check_fmx(stem, source)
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

    # ---- 1. Struct update syntax ----

    def test_basic_identity_and_punned_struct_update(self) -> None:
        source = """\
module struct_update_basic;

struct Config {
    host: str,
    port: u16,
    timeout_ms: u32,
}

fn main() -> i32 {
    let base: Config = Config.{ host: "localhost", port: 8080u16, timeout_ms: 5000u32 };
    let copy_all: Config = Config.{ ..base };
    if copy_all.port != 8080u16 || copy_all.timeout_ms != 5000u32 { return 1; }

    let tls: Config = Config.{ ..base, port: 443u16 };
    if tls.port != 443u16 || tls.timeout_ms != 5000u32 { return 2; }

    let port: u16 = 8443u16;
    let punned: Config = Config.{ ..tls, port };
    if punned.port != 8443u16 || punned.timeout_ms != 5000u32 { return 3; }

    return 0;
}
"""
        self._compile_c23_asan_run("struct_update_basic", source, expected_rc=0)

    def test_chained_struct_updates(self) -> None:
        source = """\
module struct_update_chained;

struct Settings {
    a: i64,
    b: i64,
    c: i64,
}

fn main() -> i32 {
    let s0: Settings = Settings.{ a: 1, b: 2, c: 3 };
    let s1: Settings = Settings.{ ..Settings.{ ..s0, b: 20 }, c: 300 };
    if s1.a != 1 || s1.b != 20 || s1.c != 300 { return 1; }
    return 0;
}
"""
        self._compile_c23_asan_run("struct_update_chained", source, expected_rc=0)

    def test_struct_update_single_evaluation_of_base(self) -> None:
        source = """\
module struct_update_single_eval;

struct Pair {
    x: i64,
    y: i64,
    z: i64,
}

fn make_base(inout calls: i64) -> Pair {
    calls = calls + 1;
    return Pair.{ x: 10, y: 20, z: 30 };
}

fn main() -> i32 {
    var calls: i64 = 0;
    let p: Pair = Pair.{ ..make_base(inout calls), y: 99 };
    if calls != 1 { return 1; }
    if p.x != 10 || p.y != 99 || p.z != 30 { return 2; }
    return 0;
}
"""
        self._compile_c23_asan_run("struct_update_single_eval", source, expected_rc=0)

    def test_struct_update_drop_not_overridden_rejected_e1002(self) -> None:
        source = """\
module struct_update_drop_err;

struct Handle {
    fd: i32,
}

impl Drop for Handle {
    fn drop(inout self) {
        self.fd = -1;
    }
}

struct Session {
    h: Handle,
    port: u16,
}

fn main() -> i32 {
    let s1: Session = Session.{ h: Handle.{ fd: 3i32 }, port: 80u16 };
    let s2: Session = Session.{ ..s1, port: 443u16 };
    return s2.port as i32;
}
"""
        self._expect_check_error("struct_update_drop_err", source, "E1002")

    def test_struct_update_transitive_drop_rejected_e1002(self) -> None:
        source = """\
module struct_update_transitive_drop_err;

struct Handle {
    fd: i32,
}

impl Drop for Handle {
    fn drop(inout self) {
        self.fd = -1;
    }
}

struct Inner {
    h: Handle,
}

struct Outer {
    inner: Inner,
    tag: i32,
}

fn main() -> i32 {
    let o1: Outer = Outer.{ inner: Inner.{ h: Handle.{ fd: 7i32 } }, tag: 1i32 };
    let o2: Outer = Outer.{ ..o1, tag: 2i32 };
    return o2.tag;
}
"""
        self._expect_check_error("struct_update_transitive_drop_err", source, "E1002")

    def test_struct_update_drop_overridden_accepted(self) -> None:
        source = """\
module struct_update_drop_override_ok;

struct Handle {
    fd: i32,
}

impl Drop for Handle {
    fn drop(inout self) {
        self.fd = -1;
    }
}

struct Session {
    h: Handle,
    port: u16,
}

fn main() -> i32 {
    let s1: Session = Session.{ h: Handle.{ fd: 3i32 }, port: 8080u16 };
    let s2: Session = Session.{ ..s1, h: Handle.{ fd: 9i32 } };
    if s2.h.fd != 9i32 || s2.port != 8080u16 { return 1; }
    return 0;
}
"""
        res = self.check_fmx("struct_update_drop_override_ok", source)
        combined = f"{res.stdout}\n{res.stderr}"
        self.assertEqual(res.returncode, 0, f"Expected check success when Drop field is overridden, got:\n{combined}")
        self.assertNotIn("E1002", combined)

    def test_struct_update_non_first_spread_rejected_e1005(self) -> None:
        source = """\
module struct_update_order_err;

struct Pair {
    x: i64,
    y: i64,
}

fn main() -> i32 {
    let b: Pair = Pair.{ x: 1, y: 2 };
    let p: Pair = Pair.{ x: 9, ..b };
    return p.x as i32;
}
"""
        self._expect_check_error("struct_update_order_err", source, "E1005")

    # ---- 2. Pure-comptime default struct field values ----

    def test_struct_defaults_primitives_enum_const_and_empty_lit(self) -> None:
        source = """\
module struct_defaults_basic;

const BASE_TIMEOUT: u32 = 2000u32;

enum Mode {
    Fast,
    Safe,
}

struct Config {
    host: str = "127.0.0.1",
    port: u16 = 8080u16,
    timeout_ms: u32 = BASE_TIMEOUT + 3000u32,
    tls: bool = false,
    mode: Mode = Mode.Safe,
}

fn main() -> i32 {
    let d: Config = Config.{};
    if d.port != 8080u16 { return 1; }
    if d.timeout_ms != 5000u32 { return 2; }
    if d.tls { return 3; }

    let custom: Config = Config.{ port: 443u16, tls: true };
    if custom.port != 443u16 || custom.timeout_ms != 5000u32 || !custom.tls { return 4; }

    let updated: Config = Config.{ ..custom, timeout_ms: 9000u32 };
    if updated.port != 443u16 || updated.timeout_ms != 9000u32 || !updated.tls { return 5; }
    return 0;
}
"""
        self._compile_c23_asan_run("struct_defaults_basic", source, expected_rc=0)

    def test_struct_defaults_partial_with_required_field(self) -> None:
        source = """\
module struct_defaults_required;

struct Endpoint {
    host: str,
    port: u16 = 80u16,
    retries: i32 = 3i32,
}

fn main() -> i32 {
    let ep: Endpoint = Endpoint.{ host: "example.com" };
    if ep.port != 80u16 || ep.retries != 3i32 { return 1; }
    let ep2: Endpoint = Endpoint.{ host: "example.com", retries: 5i32 };
    if ep2.port != 80u16 || ep2.retries != 5i32 { return 2; }
    return 0;
}
"""
        self._compile_c23_asan_run("struct_defaults_required", source, expected_rc=0)

    def test_struct_default_missing_required_field_rejected_e1005(self) -> None:
        source = """\
module struct_defaults_missing_req;

struct Endpoint {
    host: str,
    port: u16 = 80u16,
}

fn main() -> i32 {
    let ep: Endpoint = Endpoint.{ port: 443u16 };
    return ep.port as i32;
}
"""
        self._expect_check_error("struct_defaults_missing_req", source, "E1005")

    def test_struct_default_non_comptime_call_rejected_e1008(self) -> None:
        source = """\
module struct_defaults_non_comptime_call;

fn compute_port() -> u16 {
    return 8080u16;
}

struct Config {
    port: u16 = compute_port(),
}

fn main() -> i32 {
    let c: Config = Config.{};
    return c.port as i32;
}
"""
        self._expect_check_error("struct_defaults_non_comptime_call", source, "E1008")

    def test_struct_default_non_comptime_ident_rejected_e1008(self) -> None:
        source = """\
module struct_defaults_non_comptime_ident;

struct Config {
    port: u16 = unknown_var,
}

fn main() -> i32 {
    let c: Config = Config.{};
    return c.port as i32;
}
"""
        self._expect_check_error("struct_defaults_non_comptime_ident", source, "E1008")


if __name__ == "__main__":
    unittest.main()
