"""Contract-scoped Stage-1 verification suite module."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from ._common import (
    C23_FLAGS,
    CLEAN_CHECK_FILES,
    EMIT_TARGETS,
    EXPECTED_DIAG_CODES,
    LIBRARY_EXAMPLE_REL,
    NEGATIVE_CHECKER_REL,
    NEGATIVE_SAFETY_REL,
    EmitTarget,
    _extract_c_fn_body,
    _find_lean_bin,
    _tv_collect_ops,
    resolve_c_compiler,
    run_cmd,
)

def verify_inout_inplace_and_e1008(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify in-place inout, const-ptr large structs, C-ABI preservation, and E1008 root checks."""
    src = root / "bootstrap/stage1/tests/test_inout_inplace_and_e1008.fmx"
    out_c = work / "test_inout_inplace_and_e1008_audit.c"
    run_cmd([str(stage1), "emit", str(src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")

    # 1. `inout` must use direct in-place pointer access with zero copy-in/copy-out
    for expected in (
        "RingQueue * FMX_RESTRICT q",
        "q->head = head;",
        "q->buf[",
        "(*q) = (*replacement);",
        "(*x) = fmx_wrap_add_i64((*x), delta);",
        "const RingQueue * FMX_RESTRICT q",
        "q->head",
        "q->buf[",
        "int64_t ffi_ring_len(RingQueue q)",
        "int64_t small_sum(SmallPair p)",
        "int64_t ring_mutate_local_copy(RingQueue q, int64_t head)",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected C23 pattern missing in emitted output: {expected!r}")

    for forbidden in (
        "__fmx_inout_",
        "int64_t ffi_ring_len(const RingQueue * FMX_RESTRICT",
    ):
        if forbidden in emitted:
            raise RuntimeError(f"Forbidden C23 pattern found in emitted output: {forbidden!r}")

    # 2. Compile & execute with -std=c23 -O2 -fwrapv -Wall -Wextra -Werror
    opt_bin = work / f"test_inout_inplace_opt{exe_suffix}"
    run_cmd(
        [cc, "-std=c23", "-O2", "-fwrapv", "-Wall", "-Wextra", "-Werror", str(out_c), "-o", str(opt_bin)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd([str(opt_bin)], cwd=root, env=env, expect_success=True)
    print("[PASS] stage1 C23 in-place inout & const-ptr audit (-O2 -fwrapv)")

    # 3. Compile & execute under ASan+UBSan on non-Windows hosts
    if os.name != "nt":
        san_bin = work / f"test_inout_inplace_san{exe_suffix}"
        san_proc = subprocess.run(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-fwrapv",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(out_c),
                "-o",
                str(san_bin),
            ],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
        )
        if san_proc.returncode == 0:
            run_cmd([str(san_bin)], cwd=root, env=env, expect_success=True)
            print("[PASS] stage1 C23 in-place inout & const-ptr runtime (ASan+UBSan)")
        else:
            raise RuntimeError(
                f"ASan+UBSan compilation failed:\nstdout:\n{san_proc.stdout}\nstderr:\n{san_proc.stderr}"
            )

    # 4. Negative E1008 test: mutating a field of an immutable `let` struct must still fail with E1008
    neg_fmx = work / "neg_e1008_immutable_field.fmx"
    neg_fmx.write_text(
        "module neg_e1008_immutable_field;\n"
        "struct Pair { head: i64, tail: i64 }\n"
        "fn bad(q: Pair) -> i64 {\n"
        "    q.head = 1;\n"
        "    return q.head;\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
        encoding="utf-8",
    )
    neg_diag = work / "neg_e1008_immutable_field.diag"
    run_cmd([str(stage1), "check", str(neg_fmx), str(neg_diag)], cwd=root, env=env, expect_success=False)
    diag_text = neg_diag.read_text(encoding="utf-8") if neg_diag.is_file() else ""
    if "E1008" not in diag_text or "`q`" not in diag_text:
        raise RuntimeError(f"Expected E1008 on root receiver `q`, got: {diag_text!r}")
    print("[PASS] stage1 E1008 immutable struct field mutation check")

    # 5. Strict call-site `inout` mode (`E1007`) and mutable place (`E1008`) checks
    inout_cases = [
        (
            "missing_inout_direct",
            "module t;\nfn bump(inout v: i64) { v += 1; }\nfn main() -> i32 { var x: i64 = 1; bump(x); return 0; }\n",
            "E1007",
        ),
        (
            "missing_inout_second_arg",
            "module t;\nfn add_to(d: i64, inout v: i64) { v += d; }\nfn main() -> i32 { var x: i64 = 1; add_to(2, x); return 0; }\n",
            "E1007",
        ),
        (
            "unexpected_inout",
            "module t;\nfn read_v(v: i64) -> i64 { return v; }\nfn main() -> i32 { var x: i64 = 1; let _ = read_v(inout x); return 0; }\n",
            "E1007",
        ),
        (
            "missing_inout_generic",
            "module t;\nfn reset_g[T](inout a: T, b: T) { a = b; }\nfn main() -> i32 { var x: i64 = 1; reset_g.[i64](x, 2); return 0; }\n",
            "E1007",
        ),
        (
            "missing_inout_extern",
            "module t;\nextern \"C\" fn c_bump(inout v: i64) using (FFI);\nfn f() using (FFI) { var x: i64 = 1; c_bump(x); }\nfn main() -> i32 { return 0; }\n",
            "E1007",
        ),
        (
            "non_place_literal_inout",
            "module t;\nfn bump(inout v: i64) { v += 1; }\nfn main() -> i32 { bump(inout 42); return 0; }\n",
            "E1008",
        ),
        (
            "non_place_expr_inout",
            "module t;\nfn bump(inout v: i64) { v += 1; }\nfn main() -> i32 { var x: i64 = 1; bump(inout x + 1); return 0; }\n",
            "E1008",
        ),
        (
            "immutable_let_inout",
            "module t;\nfn bump(inout v: i64) { v += 1; }\nfn main() -> i32 { let c: i64 = 1; bump(inout c); return 0; }\n",
            "E1008",
        ),
    ]
    for cname, csrc, expected_code in inout_cases:
        cfmx = work / f"neg_inout_{cname}.fmx"
        cdiag = work / f"neg_inout_{cname}.diag"
        cfmx.write_text(csrc, encoding="utf-8")
        run_cmd([str(stage1), "check", str(cfmx), str(cdiag)], cwd=root, env=env, expect_success=False)
        ctext = cdiag.read_text(encoding="utf-8") if cdiag.is_file() else ""
        if expected_code not in ctext:
            raise RuntimeError(f"Case {cname}: expected {expected_code}, got: {ctext!r}")
    print(f"[PASS] stage1 strict call-site inout checks ({len(inout_cases)} cases verified: E1007/E1008)")


def verify_safety_p0_g1_g2_g4(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify P0 safety gaps G1 (MVS exclusivity), G2 (loop sink/Drop/drop flags), and G4 (caps/Send)."""
    src = root / "bootstrap/stage1/tests/test_safety_p0_g1_g2_g4.fmx"
    out_c = work / "test_safety_p0_g1_g2_g4_audit.c"
    run_cmd([str(stage1), "emit", str(src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")

    # 1. Audit C23 runtime drop flags for conditional sink & reassignment
    for expected in (
        "bool _fmx_drop_b = true;",
        "(_fmx_drop_b = false, b)",
        "if (_fmx_drop_b) { TrackedBox_drop(b); }",
        "_fmx_drop_b = true;",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected drop-flag C23 pattern missing: {expected!r}")

    # 2. Execute positive G1/G2/G4 suite under ASan+UBSan (zero double-free, zero leak)
    if os.name != "nt":
        san_bin = work / f"test_safety_p0_san{exe_suffix}"
        run_cmd(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-fwrapv",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(out_c),
                "-o",
                str(san_bin),
            ],
            cwd=root,
            env=env,
            expect_success=True,
        )
        proc = run_cmd([str(san_bin)], cwd=root, env=env, expect_success=True)
        if "p0_safety_g1_g2_g4_passed" not in proc.stdout:
            raise RuntimeError(f"Unexpected stdout from ASan+UBSan P0 safety test: {proc.stdout!r}")
        print("[PASS] stage1 P0 safety G1/G2/G4 drop-flag runtime (ASan+UBSan)")

    # 3. Negative regression cases covering every sub-requirement of G1, G2, and G4
    neg_cases: tuple[tuple[str, str, str], ...] = (
        # G1: MVS exclusivity (inout x let, receiver alias, dynamic/duplicate array indices)
        (
            "g1_inout_let_same",
            "E1003",
            "module g1_a; fn f(inout a: i64, b: i64) {} fn bad() { var x: i64 = 1; f(inout x, x); }\n",
        ),
        (
            "g1_let_inout_reversed",
            "E1003",
            "module g1_b; fn f(a: i64, inout b: i64) {} fn bad() { var x: i64 = 1; f(x, inout x); }\n",
        ),
        (
            "g1_inout_field_vs_parent",
            "E1003",
            "module g1_c; struct S { a: i64, b: i64 } fn f(inout a: i64, s: S) {} fn bad() { var s: S = S.{ a: 1, b: 2 }; f(inout s.a, s); }\n",
        ),
        (
            "g1_inout_parent_vs_field",
            "E1003",
            "module g1_d; struct S { a: i64, b: i64 } fn f(inout s: S, a: i64) {} fn bad() { var s: S = S.{ a: 1, b: 2 }; f(inout s, s.a); }\n",
        ),
        (
            "g1_receiver_alias_same",
            "E1003",
            "module g1_e; struct S { a: i64 } fn bad() { var x: S = S.{ a: 1 }; x.m(inout x); }\n",
        ),
        (
            "g1_receiver_alias_field",
            "E1003",
            "module g1_f; struct S { a: i64, b: i64 } fn bad() { var s: S = S.{ a: 1, b: 2 }; s.m(inout s.a); }\n",
        ),
        (
            "g1_dynamic_array_index_inout",
            "E1003",
            "module g1_g; fn f(inout a: i64, inout b: i64) {} fn bad(i: i64, j: i64) { var a: [i64; 4] = [0, 1, 2, 3]; f(inout a[i], inout a[j]); }\n",
        ),
        (
            "g1_same_const_array_index_inout",
            "E1003",
            "module g1_h; fn f(inout a: i64, inout b: i64) {} fn bad() { var a: [i64; 4] = [0, 1, 2, 3]; f(inout a[0], inout a[0]); }\n",
        ),
        (
            "g1_dynamic_array_inout_read",
            "E1003",
            "module g1_i; fn f(inout a: i64, b: i64) {} fn bad(i: i64, j: i64) { var a: [i64; 4] = [0, 1, 2, 3]; f(inout a[i], a[j]); }\n",
        ),
        # G2: Loop sink fixpoint + Drop implicit shallow copy prevention
        (
            "g2_while_loop_sink_witness",
            "E1002",
            "module g2_a; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} fn bad() { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 2 { eat(sink x); i += 1; } }\n",
        ),
        (
            "g2_for_loop_sink_witness",
            "E1002",
            "module g2_b; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} fn bad() { var x: G = G.{ id: 1 }; for i in 0..2 { eat(sink x); } }\n",
        ),
        (
            "g2_while_branch_sink_witness",
            "E1002",
            "module g2_c; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} fn bad(flag: bool) { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 2 { if flag { eat(sink x); } i += 1; } }\n",
        ),
        (
            "g2_drop_shallow_copy_let",
            "E1002",
            "module g2_d; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn bad() { let x: G = G.{ id: 1 }; let y: G = x; }\n",
        ),
        (
            "g2_drop_shallow_copy_inferred_var",
            "E1002",
            "module g2_e; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn mk() -> G { return G.{ id: 1 }; } fn bad() { let x = mk(); var y = x; }\n",
        ),
        (
            "g2_drop_by_value_twice",
            "E1002",
            "module g2_f; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn take_val(sink g: G) {} fn bad() { let x: G = G.{ id: 1 }; take_val(x); take_val(x); }\n",
        ),
        # G4: Complete capability propagation + enum/inferred-type Send check
        (
            "g4_transitive_mem",
            "E2007",
            "module g4_a; fn mem_fn() using (Mem) { raw(Mem) { let a: i64 = 1; a; } } fn bad() { mem_fn(); }\n",
        ),
        (
            "g4_transitive_asm",
            "E2007",
            "module g4_b; fn asm_fn() using (Asm) { raw(Asm) { let a: i64 = 1; a; } } fn bad() { asm_fn(); }\n",
        ),
        (
            "g4_transitive_spawn",
            "E5002",
            "module g4_c; fn sp_fn() using (Spawn) {} fn bad() { sp_fn(); }\n",
        ),
        (
            "g4_enum_raw_ptr_not_send",
            "E5001",
            "module g4_d; enum RawHandle { None, Ptr(*u8) } fn bad(h: RawHandle) using (Spawn) { spawn(worker, h); }\n",
        ),
        (
            "g4_struct_wrapping_non_send_enum",
            "E5001",
            "module g4_e; enum RawHandle { None, Ptr(*var i64) } struct Wrap { h: RawHandle } fn bad(w: Wrap) using (Spawn) { spawn(worker, w); }\n",
        ),
        (
            "g4_inferred_let_non_send",
            "E5001",
            "module g4_f; struct VecI64 { p: *var i64 } fn make_vec() -> VecI64 { return VecI64.{ p: 0 }; } fn bad() using (Spawn) { let v = make_vec(); spawn(worker, v); }\n",
        ),
        (
            "g4_call_expr_arg_non_send",
            "E5001",
            "module g4_g; struct VecI64 { p: *var i64 } fn make_vec() -> VecI64 { return VecI64.{ p: 0 }; } fn bad() using (Spawn) { spawn(worker, make_vec()); }\n",
        ),
        (
            "g4_enum_variant_arg_non_send",
            "E5001",
            "module g4_h; enum RawHandle { None, Ptr(*u8) } fn bad(p: *u8) using (Spawn) { spawn(worker, RawHandle.Ptr(p)); }\n",
        ),
    )

    for name, expected_code, code in neg_cases:
        fmx_file = work / f"neg_{name}.fmx"
        diag_file = work / f"neg_{name}.diag"
        fmx_file.write_text(code, encoding="utf-8")
        proc = run_cmd(
            [str(stage1), "check", str(fmx_file), str(diag_file)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        diag_text = diag_file.read_text(encoding="utf-8") if diag_file.is_file() else ""
        if proc.returncode == 0 or expected_code not in diag_text:
            raise RuntimeError(
                f"Negative P0 safety case `{name}` failed: expected non-zero + {expected_code}, "
                f"got rc={proc.returncode}, diag={diag_text!r}"
            )
    print(f"[PASS] stage1 P0 safety G1/G2/G4 negative checks ({len(neg_cases)} cases verified)")


def verify_narrow_int_layout_and_e1006(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify narrow-int compact struct layout, C23 ABI headers, and E1006 parity."""
    src = root / "bootstrap/stage1/tests/test_narrow_int_layout.fmx"
    lib_prefix = work / "narrow_layout_lib"
    run_cmd([str(stage1), "emit", "--lib", str(src), str(lib_prefix)], cwd=root, env=env)
    hdr_path = work / "narrow_layout_lib.h"
    c_path = work / "narrow_layout_lib.c"
    hdr = hdr_path.read_text(encoding="utf-8")

    required_tokens = (
        "uint8_t magic;",
        "uint8_t flags;",
        "uint8_t payload[4];",
        "uint16_t crc;",
        "int8_t status;",
        "int16_t temp_c;",
        "uint32_t ticks;",
        "int32_t bias;",
        "int16_t samples[4];",
        "uint16_t adc[4];",
        "uint16_t uart_checksum(UartFrame f);",
    )
    for tok in required_tokens:
        if tok not in hdr:
            raise RuntimeError(f"Expected `{tok}` in Stage-1 narrow-int header, got:\n{hdr}")

    host_c = work / "narrow_layout_host.c"
    host_c.write_text(
        r"""#include <stdalign.h>
#include <stdint.h>
#include <stdio.h>
#include "narrow_layout_lib.h"

_Static_assert(sizeof(UartFrame) == 8, "UartFrame must be compact 8 bytes");
_Static_assert(alignof(UartFrame) == 2, "UartFrame alignment must be 2 bytes");
_Static_assert(sizeof(SensorSample) == 28, "SensorSample must be compact 28 bytes");
_Static_assert(alignof(SensorSample) == 4, "SensorSample alignment must be 4 bytes");

int main(void) {
    UartFrame f = { .magic = 0xAAu, .flags = 0x05u, .payload = {1u, 2u, 3u, 4u}, .crc = 0u };
    uint16_t crc = uart_checksum(f);
    if (crc != 185u) {
        fprintf(stderr, "unexpected crc=%u\n", (unsigned)crc);
        return 1;
    }
    int64_t rt = narrow_roundtrip(-128, -40, -50000, 0xAAu, 65535u, 100000u);
    int64_t expected = (int64_t)-128 - 40 - 50000 + 170 + 65535 + 100000;
    if (rt != expected) {
        fprintf(stderr, "unexpected rt=%lld expected=%lld\n", (long long)rt, (long long)expected);
        return 2;
    }
    return 0;
}
""",
        encoding="utf-8",
    )
    lib_obj = work / "narrow_layout_lib.o"
    host_bin = work / f"narrow_layout_host{exe_suffix}"
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-Dmain=fermix_test_main", "-I", str(work), *san_flags, "-c", str(c_path), "-o", str(lib_obj)],
        cwd=root,
        env=env,
    )
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-I", str(work), *san_flags, str(host_c), str(lib_obj), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 narrow-int compact layout & C23 ABI host (sizeof(UartFrame)=8B, sizeof(SensorSample)=28B, ASan+UBSan)")

    neg_cases = (
        (
            "narrow_init_i64_to_u8",
            "module n1; fn bad(w: i64) -> u8 { let b: u8 = w; return b; }\n",
        ),
        (
            "narrow_assign_u32_to_u16",
            "module n2; fn bad(w: u32) -> u16 { var v: u16 = 0; v = w; return v; }\n",
        ),
        (
            "narrow_return_i32_to_i8",
            "module n3; fn bad(w: i32) -> i8 { return w; }\n",
        ),
        (
            "narrow_call_i64_to_u16",
            "module n4; fn take_u16(x: u16) -> u16 { return x; } fn bad(w: i64) -> u16 { return take_u16(w); }\n",
        ),
        (
            "narrow_signed_unsigned_i8_to_u8",
            "module n5; fn bad(s: i8) -> u8 { let u: u8 = s; return u; }\n",
        ),
        (
            "narrow_signed_unsigned_u16_to_i16",
            "module n6; fn bad(u: u16) -> i16 { var s: i16 = 0; s = u; return s; }\n",
        ),
        (
            "narrow_lit_u8_256",
            "module n7; fn bad() -> u8 { let b: u8 = 256; return b; }\n",
        ),
        (
            "narrow_lit_u8_neg1",
            "module n8; fn bad() -> u8 { let b: u8 = -1; return b; }\n",
        ),
        (
            "narrow_lit_i8_128",
            "module n9; fn bad() -> i8 { let s: i8 = 128; return s; }\n",
        ),
        (
            "narrow_lit_i8_neg129",
            "module n10; fn bad() -> i8 { let s: i8 = -129; return s; }\n",
        ),
    )
    for name, code in neg_cases:
        fmx_file = work / f"neg_{name}.fmx"
        diag_file = work / f"neg_{name}.diag"
        fmx_file.write_text(code, encoding="utf-8")
        proc = run_cmd(
            [str(stage1), "check", str(fmx_file), str(diag_file)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        diag_text = diag_file.read_text(encoding="utf-8") if diag_file.is_file() else ""
        if proc.returncode == 0 or "E1006" not in diag_text:
            raise RuntimeError(
                f"Negative narrow-int case `{name}` failed: expected non-zero + E1006, "
                f"got rc={proc.returncode}, diag={diag_text!r}"
            )

    pos_file = work / "pos_narrow_explicit_casts.fmx"
    pos_file.write_text(
        """module pos_narrow;
fn take_u8(x: u8) -> u8 { return x; }
fn ok(w: i64, u: u32, s: i32) -> i8 {
    let b: u8 = 0xAA;
    let t: i16 = -40;
    let lo: i8 = -128;
    var v: u16 = u as u16;
    v = (w as u16) + (b as u16);
    let _c: u8 = take_u8(w as u8);
    let _k: i16 = t + (v as i16);
    return (s as i8) + lo;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_file)], cwd=root, env=env)
    print(f"[PASS] stage1 narrow-int E1006 checks ({len(neg_cases)} negative cases + explicit `as` positive verified)")


def verify_unit_enum_and_e3005(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify lightweight C23 unit enum/switch layout and E3005 exhaustive match parity."""
    src = root / "bootstrap/stage1/tests/test_unit_enum_match.fmx"
    lib_prefix = work / "unit_enum_lib"
    run_cmd([str(stage1), "emit", "--lib", str(src), str(lib_prefix)], cwd=root, env=env)
    hdr_path = work / "unit_enum_lib.h"
    c_path = work / "unit_enum_lib.c"
    hdr = hdr_path.read_text(encoding="utf-8")
    c_src = c_path.read_text(encoding="utf-8")

    for tok in (
        "typedef uint32_t MotorState;",
        "MotorState_Idle = 0,",
        "MotorState_Fault = 3",
        "MotorState state;",
        "int64_t motor_state_code(MotorState s);",
        "int64_t controller_power(MotorController ctrl);",
        "int64_t bool_to_weight(bool flag);",
        "int64_t classify_u8(uint8_t cmd);",
        "int64_t classify_i64(int64_t code);",
    ):
        if tok not in hdr:
            raise RuntimeError(f"Expected `{tok}` in Stage-1 unit-enum header, got:\n{hdr}")

    for tok in (
        "switch (s) {",
        "switch (ctrl.state) {",
        "switch ((int)(flag)) {",
        "switch (cmd) {",
        "switch (code) {",
    ):
        if tok not in c_src:
            raise RuntimeError(f"Expected `{tok}` in Stage-1 unit-enum C23 output")

    host_c = work / "unit_enum_host.c"
    host_c.write_text(
        r"""#include <stdalign.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include "unit_enum_lib.h"

_Static_assert(sizeof(MotorState) == 4, "unit enum MotorState must be 4 bytes");
_Static_assert(alignof(MotorState) == 4, "unit enum MotorState alignment must be 4 bytes");
_Static_assert(sizeof(MotorController) == 8, "MotorController with unit enum field must be 8 bytes");
_Static_assert(alignof(MotorController) == 4, "MotorController alignment must be 4 bytes");

int main(void) {
    if (motor_state_code(MotorState_Idle) != 10) return 1;
    if (motor_state_code(MotorState_Fault) != 99) return 2;
    MotorController ctrl = { .state = MotorState_Running, .rpm = 1800u, .flags = 1u };
    if (controller_power(ctrl) != 1800) return 3;
    if (bool_to_weight(true) != 7 || bool_to_weight(false) != 3) return 4;
    if (classify_u8(0u) != 100 || classify_u8(7u) != 999) return 5;
    if (classify_i64(2) != 20 || classify_i64(-5) != -1) return 6;
    return 0;
}
""",
        encoding="utf-8",
    )
    lib_obj = work / "unit_enum_lib.o"
    host_bin = work / f"unit_enum_host{exe_suffix}"
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-Dmain=fermix_test_main", "-I", str(work), *san_flags, "-c", str(c_path), "-o", str(lib_obj)],
        cwd=root,
        env=env,
    )
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-I", str(work), *san_flags, str(host_c), str(lib_obj), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 unit-enum C23 layout & switch host (sizeof(MotorState)=4B, sizeof(MotorController)=8B, ASan+UBSan)")

    neg_cases = (
        (
            "unit_enum_missing_variant",
            """module e3005_u;
enum MotorState { Idle, Armed, Running, Fault }
fn bad(s: MotorState) -> i64 {
    var r: i64 = 0;
    match s {
        MotorState.Idle => { r = 1; }
        MotorState.Armed => { r = 2; }
        MotorState.Running => { r = 3; }
    }
    return r;
}
""",
        ),
        (
            "payload_enum_missing_variant",
            """module e3005_p;
enum Event { Ping, Data(i64), Close(u8) }
fn bad(e: Event) -> i64 {
    var r: i64 = 0;
    match e {
        Event.Ping => { r = 1; }
        Event.Data(v) => { r = v; }
    }
    return r;
}
""",
        ),
        (
            "bool_missing_false",
            """module e3005_bf;
fn bad(b: bool) -> i64 {
    var r: i64 = 0;
    match b {
        true => { r = 1; }
    }
    return r;
}
""",
        ),
        (
            "bool_missing_true",
            """module e3005_bt;
fn bad(b: bool) -> i64 {
    var r: i64 = 0;
    match b {
        false => { r = 0; }
    }
    return r;
}
""",
        ),
        (
            "i64_missing_wildcard",
            """module e3005_i64;
fn bad(x: i64) -> i64 {
    var r: i64 = 0;
    match x {
        0 => { r = 10; }
        1 => { r = 20; }
    }
    return r;
}
""",
        ),
        (
            "u8_missing_wildcard",
            """module e3005_u8;
fn bad(x: u8) -> i64 {
    var r: i64 = 0;
    match x {
        0 => { r = 10; }
        1 => { r = 20; }
    }
    return r;
}
""",
        ),
    )

    for name, code in neg_cases:
        fmx_file = work / f"neg_e3005_{name}.fmx"
        diag_file = work / f"neg_e3005_{name}.diag"
        fmx_file.write_text(code, encoding="utf-8")
        proc = run_cmd(
            [str(stage1), "check", str(fmx_file), str(diag_file)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        diag_text = diag_file.read_text(encoding="utf-8") if diag_file.is_file() else ""
        if proc.returncode == 0 or "E3005" not in diag_text:
            raise RuntimeError(
                f"Negative E3005 case `{name}` failed: expected non-zero + E3005, "
                f"got rc={proc.returncode}, diag={diag_text!r}"
            )

    pos_cases = (
        (
            "exhaustive_unit_enum_no_wildcard",
            """module e3005_pos_u;
enum MotorState { Idle, Armed, Running, Fault }
fn ok(s: MotorState) -> i64 {
    var r: i64 = 0;
    match s {
        MotorState.Idle => { r = 1; }
        MotorState.Armed => { r = 2; }
        MotorState.Running => { r = 3; }
        MotorState.Fault => { r = 4; }
    }
    return r;
}
""",
        ),
        (
            "exhaustive_bool_no_wildcard",
            """module e3005_pos_b;
fn ok(b: bool) -> i64 {
    var r: i64 = 0;
    match b {
        true => { r = 1; }
        false => { r = 0; }
    }
    return r;
}
""",
        ),
    )

    for name, code in pos_cases:
        fmx_file = work / f"pos_e3005_{name}.fmx"
        fmx_file.write_text(code, encoding="utf-8")
        run_cmd([str(stage1), "check", str(fmx_file)], cwd=root, env=env)

    print(
        f"[PASS] stage1 exhaustive match E3005 parity checks "
        f"({len(neg_cases)} negative E3005 + {len(pos_cases)} positive exhaustive verified)"
    )


def verify_generic_containers(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 native generic containers Vec[T], HashMap[K, V], RingBuf[T] (#30)."""
    stdlib_src = root / "bootstrap/stage1/stdlib_generic.fmx"
    stdlib_code = "\n".join(
        line.split("//", 1)[0] for line in stdlib_src.read_text(encoding="utf-8").splitlines()
    )
    for forbidden in ("raw(FFI)", 'extern "C"'):
        if forbidden in stdlib_code:
            raise RuntimeError(
                f"stdlib_generic.fmx must be pure Fermix without {forbidden!r}"
            )

    test_src = root / "bootstrap/stage1/tests/test_generic_containers.fmx"
    out_c = work / "test_generic_containers_audit.c"
    run_cmd([str(stage1), "emit", str(test_src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")
    for expected in (
        "typedef struct Vec__i64",
        "typedef struct Vec__Point",
        "typedef struct HashMap__i64__i64",
        "typedef struct HashMap__u64__Point",
        "typedef struct RingBuf__u8",
        "Vec__i64_drop",
        "HashMap__i64__i64_drop",
        "RingBuf__u8_drop",
        "Pipeline_drop",
        "Vec__Tracked_drop",
        "RingBuf__Tracked_drop",
        "HashMap__i64__Tracked_drop",
        "i64_hash",
        "i64_equals",
        "PairKey_hash",
        "PairKey_equals",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected generic container C23 symbol missing: {expected!r}")

    if os.name != "nt":
        san_bin = work / f"test_generic_containers_san{exe_suffix}"
        run_cmd(
            [
                cc,
                "-std=c23",
                "-O1",
                "-g",
                "-fwrapv",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(out_c),
                "-o",
                str(san_bin),
            ],
            cwd=root,
            env=env,
            expect_success=True,
        )
        proc = run_cmd([str(san_bin)], cwd=root, env=env, expect_success=True)
        if "generic_containers_passed" not in proc.stdout:
            raise RuntimeError(f"Unexpected stdout from ASan+UBSan generic containers test: {proc.stdout!r}")

    shutil.copy2(stdlib_src, work / "stdlib_generic.fmx")
    neg_cases: tuple[tuple[str, str, str], ...] = (
        (
            "generic_vec_shallow_copy",
            "E1002",
            (
                "module neg_gc1;\n"
                "struct Vec[T] { data: *var T, len: i64, cap: i64 }\n"
                "impl[T] Drop for Vec[T] { fn drop(sink self: Vec[T]) {} }\n"
                "fn vec_new[T]() -> Vec[T] { return Vec.[T].{ data: @null_ptr.[T](), len: 0, cap: 0 }; }\n"
                "fn bad() { let v = vec_new.[i64](); let v2 = v; }\n"
            ),
        ),
        (
            "generic_hashmap_use_after_sink",
            "E1002",
            (
                "module neg_gc2;\n"
                "struct HashMap[K, V] { keys: *var K, values: *var V, len: i64 }\n"
                "impl[K, V] Drop for HashMap[K, V] { fn drop(sink self: HashMap[K, V]) {} }\n"
                "fn eat(sink m: HashMap[i64, i64]) {}\n"
                "fn bad() { let m: HashMap[i64, i64] = HashMap.[i64, i64].{ keys: @null_ptr.[i64](), values: @null_ptr.[i64](), len: 0 }; eat(sink m); let n: i64 = m.len; }\n"
            ),
        ),
        (
            "generic_vec_non_send_spawn",
            "E5001",
            (
                "module neg_gc3;\n"
                "struct Vec[T] { data: *var T, len: i64, cap: i64 }\n"
                "impl[T] Drop for Vec[T] { fn drop(sink self: Vec[T]) {} }\n"
                "fn worker(v: Vec[i64]) {}\n"
                "fn spawn(f: fn(Vec[i64]), arg: Vec[i64]) using (Spawn) {}\n"
                "fn bad() using (Spawn) { let v: Vec[i64] = Vec.[i64].{ data: @null_ptr.[i64](), len: 0, cap: 0 }; spawn(worker, sink v); }\n"
            ),
        ),
        (
            "generic_heap_alloc_outside_raw_mem",
            "E2007",
            (
                "module neg_gc4;\n"
                "fn bad() using (Mem) { let p: *var i64 = @heap_alloc.[i64](4); }\n"
            ),
        ),
        (
            "generic_containers_shallow_copy_tracked",
            "E1002",
            (
                "module neg_gc5;\n"
                "import \"stdlib_generic.fmx\";\n"
                "struct Tracked { pub id: i64 }\n"
                "impl Drop for Tracked { fn drop(sink self: Tracked) {} }\n"
                "fn main() -> i32 using (Mem) {\n"
                "    let v: Vec[Tracked] = vec_new.[Tracked]();\n"
                "    let v2 = v;\n"
                "    return 0;\n"
                "}\n"
            ),
        ),
    )
    for cname, expected_code, csrc in neg_cases:
        cfmx = work / f"neg_gc_{cname}.fmx"
        cdiag = work / f"neg_gc_{cname}.diag"
        cfmx.write_text(csrc, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(cfmx), str(cdiag)], cwd=root, env=env, expect_success=False)
        if proc.returncode == 0:
            raise RuntimeError(f"Generic container negative case {cname} unexpectedly passed check")
        ctext = cdiag.read_text(encoding="utf-8") if cdiag.is_file() else ""
        if expected_code not in ctext:
            raise RuntimeError(f"Generic container negative case {cname}: expected {expected_code}, got: {ctext!r}")
    print(f"[PASS] stage1 generic containers Vec/HashMap/RingBuf (#30, {len(neg_cases)} negative safety checks)")


def verify_stage1_safety_diagnostics(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Verify Stage-1 safety diagnostics E1001, E1004, E1009, E2005, E3001, E3002 (text + JSON)."""
    sdir = work / "stage1_safety_diags"
    sdir.mkdir(parents=True, exist_ok=True)

    neg_cases: tuple[tuple[str, str, str], ...] = (
        ("e1001_struct_bare_ref", "E1001", "module t;\nstruct Bad { r: &i64 }\n"),
        ("e1001_struct_inout_field", "E1001", "module t;\nstruct Bad { r: inout i64 }\n"),
        ("e1001_struct_nested_slice_ref", "E1001", "module t;\nstruct Bad { s: [&i64] }\n"),
        ("e1001_enum_payload_ref", "E1001", "module t;\nenum Bad { Ref(&i64), Empty }\n"),
        ("e1004_fn_return_inout_ty", "E1004", "module t;\nfn bad(inout x: i64) -> inout i64 { return x; }\n"),
        ("e1004_return_inout_borrow", "E1004", "module t;\nfn bad(var x: i64) -> i64 { return inout x; }\n"),
        ("e1004_let_inout_borrow", "E1004", "module t;\nfn bad(var x: i64) { let r = inout x; }\n"),
        ("e1004_assign_inout_borrow", "E1004", "module t;\nfn bad(var x: i64, var y: i64) { x = inout y; }\n"),
        ("e1004_sink_inout_param", "E1004", "module t;\nfn consume(sink v: i64) {}\nfn bad(inout x: i64) { consume(sink x); }\n"),
        (
            "e1004_subscript_projection_let",
            "E1004",
            "module t;\nstruct Boxed { v: i64 }\nsubscript slot(inout b: Boxed) -> inout i64 { yield inout b.v; }\nfn bad(var b: Boxed) { let r = slot(inout b); }\n",
        ),
        (
            "e1004_subscript_projection_return",
            "E1004",
            "module t;\nstruct Boxed { v: i64 }\nsubscript slot(inout b: Boxed) -> inout i64 { yield inout b.v; }\nfn bad(var b: Boxed) -> i64 { return slot(inout b); }\n",
        ),
        ("e1009_yield_outside_subscript", "E1009", "module t;\nfn bad(x: i64) -> i64 { yield x; }\n"),
        ("e1009_subscript_missing_yield", "E1009", "module t;\nsubscript bad(x: i64) -> i64 { let y: i64 = x + 1; }\n"),
        ("e1009_inout_subscript_plain_yield", "E1009", "module t;\nsubscript bad(inout x: i64) -> inout i64 { yield x; }\n"),
        ("e1009_immut_subscript_yield_inout", "E1009", "module t;\nsubscript bad(x: i64) -> i64 { yield inout x; }\n"),
        ("e2005_must_use_fn", "E2005", "module t;\n@must_use\nfn make_id() -> i64 { return 1; }\nfn bad() { make_id(); }\n"),
        ("e2005_must_use_struct_ret", "E2005", "module t;\n@must_use\nstruct Token { id: i64 }\nfn mint() -> Token { return Token.{ id: 1 }; }\nfn bad() { mint(); }\n"),
        ("e2005_must_use_struct_lit", "E2005", "module t;\n@must_use\nstruct Token { id: i64 }\nfn bad() { Token.{ id: 1 }; }\n"),
        ("e3001_read_uninit_buf", "E3001", "module t;\nfn bad() -> i64 {\n    var b: UninitBuf[i64, 4] = uninit_buf();\n    return buf_read(b, 0);\n}\n"),
        ("e3001_read_partial_unwritten_idx", "E3001", "module t;\nfn bad() -> i64 {\n    var b: UninitBuf[i64, 4] = uninit_buf();\n    buf_write(b, 0, 42);\n    return buf_read(b, 1);\n}\n"),
        ("e3001_index_uninit_buf", "E3001", "module t;\nfn bad() -> i64 {\n    var b: UninitBuf[i64, 4] = uninit_buf();\n    return b[0];\n}\n"),
        ("e3001_branch_partial_init", "E3001", "module t;\nfn bad(cond: bool) -> i64 {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    if cond { buf_fill(b, 1); }\n    return buf_read(b, 0);\n}\n"),
        ("e3002_freeze_uninit_buf", "E3002", "module t;\nfn bad() {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    let _s = buf_freeze(b);\n}\n"),
        ("e3002_freeze_partial_buf", "E3002", "module t;\nfn bad() {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    buf_write(b, 0, 10);\n    let _s = buf_freeze(b);\n}\n"),
    )

    for name, expected_code, code in neg_cases:
        nf = sdir / f"{name}.fmx"
        df = sdir / f"{name}.diag"
        nf.write_text(code, encoding="utf-8")

        tproc = run_cmd([str(stage1), "check", str(nf), str(df)], cwd=root, env=env, expect_success=False)
        if tproc.returncode == 0:
            raise RuntimeError(f"Expected non-zero exit in text mode for {name}")
        ttext = df.read_text(encoding="utf-8") if df.is_file() else (tproc.stdout + tproc.stderr)
        if expected_code not in ttext:
            raise RuntimeError(f"Expected {expected_code} in text diag for {name}, got:\n{ttext}")

        jproc = run_cmd([str(stage1), "check", "--format=json", str(nf)], cwd=root, env=env, expect_success=False)
        if jproc.returncode == 0:
            raise RuntimeError(f"Expected non-zero exit in JSON mode for {name}")
        arr = json.loads(jproc.stdout)
        matches = [d for d in arr if d.get("code") == expected_code]
        if not matches:
            raise RuntimeError(f"Expected {expected_code} in JSON diag for {name}, got: {arr!r}")
        d0 = matches[0]
        if d0.get("severity") != "error":
            raise RuntimeError(f"Expected severity=error for {name}, got: {d0!r}")
        if not isinstance(d0.get("end_col"), int) or d0["end_col"] <= d0.get("col", 0):
            raise RuntimeError(f"Expected end_col > col for {name}, got: {d0!r}")

    pos_cases: tuple[tuple[str, str], ...] = (
        ("pos_owned_struct_and_bitand_len", "module t;\nconst M: i64 = 7;\nstruct Good { data: [u8; M & 3], ptr: *i64 }\nenum Ok { Val(i64), Empty }\n"),
        ("pos_valid_subscripts", "module t;\nstruct Boxed { v: i64 }\nsubscript get(b: Boxed) -> i64 { yield b.v; }\nsubscript get_mut(inout b: Boxed) -> inout i64 { yield inout b.v; }\nfn ok(b: Boxed) -> i64 { let x: i64 = get(b); return x; }\n"),
        ("pos_must_use_consumed", "module t;\n@must_use\nfn make_id() -> i64 { return 1; }\nfn ok() -> i64 { let x: i64 = make_id(); return make_id() + x; }\n"),
        ("pos_uninit_buf_elementwise_init", "module t;\nfn ok() -> i64 {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    buf_write(b, 0, 10);\n    let a: i64 = buf_read(b, 0);\n    b[1] = 20;\n    let c: i64 = b[1];\n    let _s = buf_freeze(b);\n    return a + c;\n}\n"),
        ("pos_uninit_buf_both_branches_fill", "module t;\nfn ok(cond: bool) -> i64 {\n    var b: UninitBuf[i64, 2] = uninit_buf();\n    if cond { buf_fill(b, 1); } else { buf_fill(b, 2); }\n    let _s = buf_freeze(b);\n    return buf_read(b, 0);\n}\n"),
        ("pos_sink_inout_reinit_in_place", "module t;\nstruct Widget { id: i64 }\nfn destroy_in_place(inout w: Widget) {\n    let owned: Widget = sink w;\n    w = Widget.{ id: 0 };\n}\n"),
    )
    for name, code in pos_cases:
        pf = sdir / f"{name}.fmx"
        pf.write_text(code, encoding="utf-8")
        run_cmd([str(stage1), "check", str(pf)], cwd=root, env=env, expect_success=True)

    print(f"[PASS] stage1 safety diagnostics ({len(neg_cases)} negative text+JSON + {len(pos_cases)} positive cases for E1001/E1004/E1009/E2005/E3001/E3002)")


def verify_hir_cfg_g6(stage1: Path, root: Path, work: Path, env: dict[str, str]) -> None:
    """Verify Issue #34 G6: Stage-1 Typed HIR + Explicit CFG Worklist Dataflow (positive + negative)."""
    g6_dir = work / "hir_cfg_g6"
    g6_dir.mkdir(parents=True, exist_ok=True)

    pos_cases = (
        (
            "g6_pos_early_return_sink",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok(cond: bool) -> i64 { let x: G = G.{ id: 7 }; if cond { eat(sink x); return 1; } return x.id; }\n",
        ),
        (
            "g6_pos_loop_reinit",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok() -> i64 { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 3 { eat(sink x); x = G.{ id: i + 2 }; i += 1; } return x.id; }\n",
        ),
        (
            "g6_pos_loop_break_after_sink",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok() { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 3 { eat(sink x); break; } }\n",
        ),
        (
            "g6_pos_uninit_buf_early_return",
            "module t; fn ok(cond: bool) -> i64 { var b: UninitBuf[i64, 2] = uninit_buf(); "
            "if cond { return 0; } else { buf_fill(b, 7); } let _s = buf_freeze(b); return buf_read(b, 0); }\n",
        ),
        (
            "g6_pos_uninit_buf_both_elem_write",
            "module t; fn ok(cond: bool) -> i64 { var b: UninitBuf[i64, 2] = uninit_buf(); "
            "if cond { buf_write(b, 0, 1); } else { buf_write(b, 0, 2); } return buf_read(b, 0); }\n",
        ),
        (
            "g6_pos_lexical_shadow_sink",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok() -> i64 { let x: G = G.{ id: 1 }; { let x: G = G.{ id: 2 }; eat(sink x); } return x.id; }\n",
        ),
        (
            "g6_pos_match_early_return_sink",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn ok(flag: bool) -> i64 { let x: G = G.{ id: 5 }; match flag { true => { eat(sink x); return 0; } false => {} } return x.id; }\n",
        ),
    )

    for name, code in pos_cases:
        fmx = g6_dir / f"{name}.fmx"
        diag = g6_dir / f"{name}.diag"
        fmx.write_text(code, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(fmx), str(diag)], cwd=root, env=env, expect_success=False)
        if proc.returncode != 0:
            diag_txt = diag.read_text(encoding="utf-8") if diag.is_file() else ""
            raise RuntimeError(f"G6 positive case `{name}` unexpectedly failed:\n{diag_txt}")

    neg_cases = (
        (
            "g6_neg_if_branch_join_sink",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn bad(cond: bool) -> i64 { let x: G = G.{ id: 7 }; if cond { eat(sink x); } return x.id; }\n",
        ),
        (
            "g6_neg_match_arm_join_sink",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn bad(flag: bool) -> i64 { let x: G = G.{ id: 5 }; match flag { true => { eat(sink x); } false => {} } return x.id; }\n",
        ),
        (
            "g6_neg_loop_continue_sink",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn bad(flag: bool) { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 3 { if flag { eat(sink x); continue; } i += 1; } }\n",
        ),
        (
            "g6_neg_loop_break_use_after",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } fn eat(sink g: G) {} "
            "fn bad() -> i64 { var x: G = G.{ id: 1 }; var i: i64 = 0; while i < 3 { eat(sink x); break; } return x.id; }\n",
        ),
        (
            "g6_neg_uninit_buf_partial_branch",
            "E3001",
            "module t; fn bad(cond: bool) -> i64 { var b: UninitBuf[i64, 2] = uninit_buf(); "
            "if cond { buf_write(b, 0, 1); } else { buf_write(b, 1, 2); } return buf_read(b, 0); }\n",
        ),
        (
            "g6_neg_uninit_buf_loop_0_iters",
            "E3002",
            "module t; fn bad(n: i64) { var b: UninitBuf[i64, 2] = uninit_buf(); var i: i64 = 0; "
            "while i < n { buf_fill(b, 1); i += 1; } let _s = buf_freeze(b); }\n",
        ),
        (
            "g6_neg_inferred_field_non_send",
            "E5001",
            "module t; struct BoxPtr { p: *u8 } fn bad(b: BoxPtr) using (Spawn) { let ptr = b.p; spawn(worker, ptr); }\n",
        ),
        (
            "g6_neg_inferred_array_idx_non_send",
            "E5001",
            "module t; fn bad(ptrs: [*u8; 4]) using (Spawn) { let p = ptrs[0]; spawn(worker, p); }\n",
        ),
        (
            "g6_neg_inferred_cast_non_send",
            "E5001",
            "module t; fn bad(addr: i64) using (Spawn) { let p = addr as *u8; spawn(worker, p); }\n",
        ),
        (
            "g6_neg_inferred_field_drop_copy",
            "E1002",
            "module t; struct G { id: i64 } impl Drop for G { fn drop(sink self: G) {} } "
            "struct Holder { g: G } fn bad(h: Holder) { let x = h.g; let y = x; }\n",
        ),
    )

    for name, expected_code, code in neg_cases:
        fmx = g6_dir / f"{name}.fmx"
        diag = g6_dir / f"{name}.diag"
        fmx.write_text(code, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(fmx), str(diag)], cwd=root, env=env, expect_success=False)
        diag_txt = diag.read_text(encoding="utf-8") if diag.is_file() else ""
        if proc.returncode == 0 or expected_code not in diag_txt:
            raise RuntimeError(
                f"G6 negative case `{name}` expected `{expected_code}`, got exit={proc.returncode}:\n{diag_txt}"
            )

    print(
        f"[PASS] stage1 #34 G6 Typed HIR + CFG basic-block dataflow "
        f"({len(pos_cases)} positive + {len(neg_cases)} negative cases verified)"
    )


def verify_defer_stmt_builtins(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify single-stmt and block defer/errdefer with @print, @assert, locals, and control flow."""
    ddir = work / "defer_stmt_builtins"
    ddir.mkdir(parents=True, exist_ok=True)

    fmx_path = ddir / "defer_builtins.fmx"
    fmx_path.write_text(
        """module defer_builtins;

fn test_defer_lifo() using (IO) {
    defer @print_kv("single", 42);
    defer { @print_kv("block", 42); }
    defer {
        let x: i64 = 40;
        if x > 0 {
            @print_kv("compound", x + 2);
        }
    }
    defer @assert(true);
    defer { @assert(true); }
    @print_kv("body", 1);
}

fn may_fail(should_fail: bool) -> i64 ! i32 using (IO) {
    errdefer @print_kv("err_single", 99);
    errdefer { @print_kv("err_block", 88); }
    defer @assert(true);
    defer { @assert(true); }
    if should_fail {
        fail 7;
    }
    return 10;
}

fn main() -> i32 using (IO) {
    test_defer_lifo();
    let ok_val: i64 = may_fail(false) catch -1;
    @print_kv("ok_path", ok_val);
    let err_val: i64 = may_fail(true) catch -1;
    @print_kv("err_path", err_val);
    return 0;
}
""",
        encoding="utf-8",
    )

    run_cmd([str(stage1), "check", str(fmx_path)], cwd=root, env=env, expect_success=True)

    c_path = ddir / "defer_builtins.c"
    bin_path = ddir / f"defer_builtins{exe_suffix}"
    run_cmd([str(stage1), str(fmx_path), str(c_path)], cwd=root, env=env, expect_success=True)

    c_text = c_path.read_text(encoding="utf-8")
    if "print(" in c_text.replace("fprintf(", "").replace("printf(", "").replace("__fmx_print_", ""):
        raise RuntimeError("Generated C still contains bare `print(` call from broken defer lowering")

    run_cmd(
        [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(c_path), "-o", str(bin_path)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    proc = run_cmd([str(bin_path)], cwd=root, env=env, expect_success=True)
    expected_lines = [
        "body = 1",
        "compound = 42",
        "block = 42",
        "single = 42",
        "ok_path = 10",
        "err_block = 88",
        "err_single = 99",
        "err_path = -1",
    ]
    actual_lines = [ln.strip() for ln in proc.stdout.strip().splitlines() if ln.strip()]
    if actual_lines != expected_lines:
        raise RuntimeError(
            f"Unexpected defer/errdefer output:\n  expected: {expected_lines!r}\n  actual:   {actual_lines!r}"
        )

    # Also verify a failing `defer @assert(false);` actually traps at runtime.
    trap_fmx = ddir / "defer_assert_trap.fmx"
    trap_fmx.write_text(
        """module defer_assert_trap;

fn main() -> i32 {
    defer @assert(false);
    return 0;
}
""",
        encoding="utf-8",
    )
    trap_c = ddir / "defer_assert_trap.c"
    trap_bin = ddir / f"defer_assert_trap{exe_suffix}"
    run_cmd([str(stage1), str(trap_fmx), str(trap_c)], cwd=root, env=env, expect_success=True)
    run_cmd(
        [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(trap_c), "-o", str(trap_bin)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    trap_proc = run_cmd([str(trap_bin)], cwd=root, env=env, expect_success=False)
    if trap_proc.returncode == 0:
        raise RuntimeError("Expected `defer @assert(false);` to trap with non-zero exit code")

    print("[PASS] defer/errdefer statement-builtin & compound-block lowering (LIFO @print, @assert, let/if, ok/err paths)")


def verify_strict_ll2_and_ffi_main_guard(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Wave 15 negative regression tests for strict LL(2) syntax lock, legacy backdoor removal, @aligned, and B5 main FFI."""
    d = work / "wave15_ll2_lock"
    d.mkdir(parents=True, exist_ok=True)
    cases = [
        (
            "neg_dotless_struct_lit.fmx",
            "module w15_1;\nstruct Point { x: i64, y: i64 }\n"
            "fn f() -> Point {\n    return Point { x: 1, y: 2 };\n}\n",
            "E1005",
            "Type.{ ... }",
        ),
        (
            "neg_double_colon_path.fmx",
            "module w15_2;\nenum Mode { A, B }\n"
            "fn f() -> Mode {\n    return Mode::A;\n}\n",
            "E1005",
            "Enum.Variant",
        ),
        (
            "neg_dotless_struct_variant.fmx",
            "module w15_3;\nenum Input { Mouse { x: i32, y: i32 }, Quit }\n"
            "fn f() -> Input {\n    return Input.Mouse { x: 1, y: 2 };\n}\n",
            "E1005",
            "Enum.Variant.{ ... }",
        ),
        (
            "neg_legacy_star_mut.fmx",
            "module w15_4;\nfn f(p: *mut i64) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "*var T",
        ),
        (
            "neg_legacy_star_const.fmx",
            "module w15_5;\nfn f(p: *const i64) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "*T",
        ),
        (
            "neg_legacy_slice_mut.fmx",
            "module w15_6;\nfn f(s: []mut u8) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "Slice[var T]",
        ),
        (
            "neg_legacy_bracket_mut_slice.fmx",
            "module w15_7;\nfn f(s: [mut] u8) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "Slice[var T]",
        ),
        (
            "neg_legacy_zig_slice.fmx",
            "module w15_8;\nfn f(s: []u8) -> i64 {\n    return 0;\n}\n",
            "E1005",
            "Slice[T]",
        ),
        (
            "neg_legacy_aligned_attr.fmx",
            "module w15_9;\n@aligned(32)\nstruct Block { x: u32 }\n",
            "E1006",
            "@align(N)",
        ),
        (
            "neg_b5_main_implicit_ffi.fmx",
            "module w15_10;\nextern \"C\" fn c_ext_fn() -> i32;\n"
            "fn main() -> i32 {\n    return c_ext_fn();\n}\n",
            "E2004",
            "using (FFI)",
        ),
        (
            "neg_b5_main_raw_ffi.fmx",
            "module w15_11;\nfn main() -> i32 {\n    raw(FFI) { }\n    return 0;\n}\n",
            "E2007",
            "using (FFI)",
        ),
    ]
    for fname, code, expected_code, expected_hint in cases:
        f = d / fname
        f.write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [str(stage1), "check", "--format=json", str(f)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            raise RuntimeError(f"Wave 15 negative case {fname} unexpectedly passed check!")
        items = json.loads(proc.stdout)
        matched = False
        for it in items:
            if it.get("code") == expected_code and (
                expected_hint in (it.get("message") or "")
                or expected_hint in (it.get("hint") or "")
            ):
                matched = True
                break
        if not matched:
            raise RuntimeError(
                f"Wave 15 negative case {fname} expected {expected_code} with `{expected_hint}`, got: {items!r}"
            )
    print(f"[PASS] wave15 strict LL(2), legacy backdoor, @aligned, and B5 main FFI rejection ({len(cases)}/{len(cases)} negative diagnostics)")


def verify_unit_fallible_underflow_loop_move(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    # Bug #7: `errdefer` inside `fn ... -> () ! E` with `return ();`, `fail E`, and `?`
    bug7_src = """module bug7_unit_errdefer;

struct FrameStats {
    ok_runs: i32,
    err_cleanups: i32,
}

enum DecodeError {
    BadFrame,
    Truncated,
}

fn run_all_tests(inout stats: FrameStats, should_fail: bool) -> () ! DecodeError {
    errdefer {
        stats.err_cleanups += 1;
    }
    if should_fail {
        fail DecodeError.BadFrame;
    }
    stats.ok_runs += 1;
    return ();
}

fn run_wrapper(inout stats: FrameStats, should_fail: bool) -> i32 ! DecodeError {
    run_all_tests(inout stats, should_fail)?;
    return 1;
}

fn main() -> i32 using (IO) {
    var st: FrameStats = FrameStats.{ ok_runs: 0, err_cleanups: 0 };
    let r1: i32 = run_wrapper(inout st, false) catch 0;
    let r2: i32 = run_wrapper(inout st, true) catch 0;
    if r1 != 1 || r2 != 0 || st.ok_runs != 1 || st.err_cleanups != 1 {
        return 1;
    }
    @print_kv("bug7_unit_errdefer_ok", st.err_cleanups);
    return 0;
}
"""
    bug7_fmx = work / "bug7_unit_errdefer.fmx"
    bug7_c = work / "bug7_unit_errdefer.c"
    bug7_bin = work / f"bug7_unit_errdefer{exe_suffix}"
    bug7_fmx.write_text(bug7_src, encoding="utf-8")
    run_cmd([str(stage1), "check", str(bug7_fmx)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), str(bug7_fmx), str(bug7_c)], cwd=root, env=env, expect_success=True)
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(bug7_c), "-o", str(bug7_bin)], cwd=root, env=env, expect_success=True)
    proc7 = run_cmd([str(bug7_bin)], cwd=root, env=env, expect_success=True)
    if "bug7_unit_errdefer_ok" not in proc7.stdout:
        raise RuntimeError(f"Bug #7 runtime check failed: {proc7.stdout!r}")
    print("[PASS] wave15 bug #7 unit-Ok fallible `-> () ! E` with errdefer")

    # Bug #8 (negative): `@flatten` MUST reject unproven unsigned underflow `pkt.data[total_len - 1]`
    bug8_neg_src = """module bug8_flatten_underflow_neg;

struct Packet {
    length: usize,
    data: [u8; 64],
}

@flatten
fn last_byte_bad(in pkt: Packet, total_len: usize) -> u8 {
    if total_len > pkt.length || total_len > 64 {
        return 0;
    }
    return pkt.data[total_len - 1];
}
"""
    bug8_neg = work / "bug8_flatten_underflow_neg.fmx"
    bug8_neg.write_text(bug8_neg_src, encoding="utf-8")
    proc8_neg = subprocess.run(
        [str(stage1), "check", "--format=json", str(bug8_neg)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    if proc8_neg.returncode == 0:
        raise RuntimeError("Bug #8 negative `@flatten` unsigned underflow unexpectedly passed check!")
    items8 = json.loads(proc8_neg.stdout)
    if not any(it.get("code") == "E6001" for it in items8):
        raise RuntimeError(f"Bug #8 negative case expected E6001, got: {items8!r}")
    print("[PASS] wave15 bug #8 negative `@flatten` unsigned underflow rejected (E6001)")

    # Bug #8 (positive) + Enhancement #9 (positive): guarded `total_len - 1` + const-folded `idx & (CAP - 1)` and `((1 << 10) - 1)`
    bug89_pos_src = """module bug89_flatten_pos;

const CAP: usize = 1024;

struct Packet {
    length: usize,
    data: [u8; 64],
}

@flatten
fn last_byte_good(in pkt: Packet, total_len: usize) -> u8 {
    if total_len < 1 || total_len > pkt.length || total_len > 64 {
        return 0;
    }
    return pkt.data[total_len - 1];
}

@flatten
fn ring_push(inout buf: [u32; CAP], idx: usize, v: u32) -> u32 {
    buf[idx & (CAP - 1)] = v;
    return buf[idx & ((1 << 10) - 1)];
}

fn main() -> i32 using (IO) {
    var pkt: Packet = Packet.{ length: 4, data: [0; 64] };
    pkt.data[0] = 11;
    pkt.data[2] = 42;
    let b0: u8 = last_byte_good(in pkt, 0);
    let b3: u8 = last_byte_good(in pkt, 3);
    var ring: [u32; CAP] = [0; CAP];
    let rv: u32 = ring_push(inout ring, 1029, 777);
    if b0 != 0 || b3 != 42 || rv != 777 || ring[5] != 777 {
        return 1;
    }
    @print_kv("bug89_flatten_const_bitmask_ok", rv);
    return 0;
}
"""
    bug89_fmx = work / "bug89_flatten_pos.fmx"
    bug89_c = work / "bug89_flatten_pos.c"
    bug89_bin = work / f"bug89_flatten_pos{exe_suffix}"
    bug89_fmx.write_text(bug89_pos_src, encoding="utf-8")
    run_cmd([str(stage1), "check", str(bug89_fmx)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), str(bug89_fmx), str(bug89_c)], cwd=root, env=env, expect_success=True)
    c_text = bug89_c.read_text(encoding="utf-8")
    ring_fn_start = c_text.find("ring_push(")
    ring_fn_end = c_text.find("}", ring_fn_start)
    if ring_fn_start < 0 or "fmx_idx_check" in c_text[ring_fn_start:ring_fn_end]:
        raise RuntimeError("Enhancement #9: expected zero fmx_idx_check inside ring_push C23 output!")
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(bug89_c), "-o", str(bug89_bin)], cwd=root, env=env, expect_success=True)
    proc89 = run_cmd([str(bug89_bin)], cwd=root, env=env, expect_success=True)
    if "bug89_flatten_const_bitmask_ok" not in proc89.stdout:
        raise RuntimeError(f"Bug #8/#9 runtime check failed: {proc89.stdout!r}")
    print("[PASS] wave15 bug #8 positive guarded `@flatten` + enhancement #9 const-folded bitmask BCE")

    # Bug #10 (positive): loop-local match pattern binding moved on every iteration MUST PASS
    bug10_pos_src = """module bug10_loop_pat_move_pos;

struct Frame {
    seq: i32,
}

enum Step {
    Done(Frame),
    Empty,
}

fn deliver(sink f: Frame) -> i32 {
    return f.seq;
}

fn main() -> i32 using (IO) {
    var count: i32 = 3;
    var acc: i32 = 0;
    while count > 0 {
        let step: Step = Step.Done(Frame.{ seq: count });
        match step {
            Step.Done(f) => {
                acc += deliver(sink f);
            },
            Step.Empty => {},
        }
        count -= 1;
    }
    if acc != 6 {
        return 1;
    }
    @print_kv("bug10_loop_pat_ok", acc);
    return 0;
}
"""
    bug10_pos = work / "bug10_loop_pat_move_pos.fmx"
    bug10_pos_c = work / "bug10_loop_pat_move_pos.c"
    bug10_pos_bin = work / f"bug10_loop_pat_move_pos{exe_suffix}"
    bug10_pos.write_text(bug10_pos_src, encoding="utf-8")
    run_cmd([str(stage1), "check", str(bug10_pos)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), str(bug10_pos), str(bug10_pos_c)], cwd=root, env=env, expect_success=True)
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(bug10_pos_c), "-o", str(bug10_pos_bin)], cwd=root, env=env, expect_success=True)
    proc10 = run_cmd([str(bug10_pos_bin)], cwd=root, env=env, expect_success=True)
    if "bug10_loop_pat_ok" not in proc10.stdout:
        raise RuntimeError(f"Bug #10 runtime check failed: {proc10.stdout!r}")

    # Bug #10 (negative 1 & 2): outer var moved in loop + double-move of pattern binding in same arm MUST fail with E1002
    bug10_neg_cases = [
        (
            "bug10_neg_outer_loop_move.fmx",
            "module bug10_neg1;\nstruct Frame { seq: i32 }\n"
            "fn deliver(sink f: Frame) -> i32 { return f.seq; }\n"
            "fn bad_outer() -> i32 {\n    let outer: Frame = Frame.{ seq: 1 };\n"
            "    var n: i32 = 2;\n    while n > 0 {\n        let _ = deliver(sink outer);\n        n -= 1;\n    }\n    return 0;\n}\n",
        ),
        (
            "bug10_neg_double_pat_move.fmx",
            "module bug10_neg2;\nstruct Frame { seq: i32 }\nenum Step { Done(Frame), Empty }\n"
            "fn deliver(sink f: Frame) -> i32 { return f.seq; }\n"
            "fn bad_double(step: Step) -> i32 {\n    match step {\n"
            "        Step.Done(f) => {\n            let a: i32 = deliver(sink f);\n            let b: i32 = deliver(sink f);\n            return a + b;\n        },\n"
            "        Step.Empty => { return 0; },\n    }\n}\n",
        ),
    ]
    for fname, code in bug10_neg_cases:
        nf = work / fname
        nf.write_text(code, encoding="utf-8")
        pr = subprocess.run(
            [str(stage1), "check", "--format=json", str(nf)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
        )
        if pr.returncode == 0 or not any(it.get("code") == "E1002" for it in json.loads(pr.stdout)):
            raise RuntimeError(f"Bug #10 negative case {fname} expected E1002, got rc={pr.returncode}, out={pr.stdout!r}")
    print("[PASS] wave15 bug #10 loop-local match pattern move (pos + 2 E1002 neg checks)")


def verify_closure_and_dyn_capability_contracts(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify escaping sink closure `Alloc` contract and contravariant `using(...)` checks."""
    d = work / "closure_dyn_caps"
    d.mkdir(parents=True, exist_ok=True)

    # 1. Hosted check rejects heap-boxed escaping closure captures without `using (Alloc)`.
    no_alloc = d / "no_alloc.fmx"
    no_alloc.write_text(
        """module no_alloc;

fn make(x: i64) -> sink fn(i64) -> i64 {
    return sink [x] fn(y: i64) -> i64 { return x + y; };
}

fn main() -> i32 { return 0; }
""",
        encoding="utf-8",
    )
    proc = run_cmd([str(stage1), "check", str(no_alloc)], cwd=root, env=env, expect_success=False)
    out = proc.stdout + proc.stderr
    if proc.returncode == 0 or "E2001" not in out or "Alloc" not in out:
        raise RuntimeError(f"Expected E2001 for missing Alloc on escaping sink capture, got rc={proc.returncode}: {out}")

    # 2. Freestanding emit fails closed instead of silently dropping captures.
    no_alloc_c = d / "no_alloc_fs.c"
    proc = run_cmd(
        [str(stage1), "emit", "--profile=freestanding", str(no_alloc), str(no_alloc_c)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    out = proc.stdout + proc.stderr
    if proc.returncode == 0 or "E2001" not in out or "freestanding" not in out:
        raise RuntimeError(f"Expected freestanding E2001 failure for missing Alloc, got rc={proc.returncode}: {out}")

    # 3. `using (Alloc)` accepts captures, emits heap boxing, and runs correctly.
    with_alloc = d / "with_alloc.fmx"
    with_alloc.write_text(
        """module with_alloc;

fn make(x: i64) -> sink fn(i64) -> i64 using (Alloc) {
    return sink [x] fn(y: i64) -> i64 { return x + y; };
}

fn main() -> i32 using (Alloc) {
    let f: sink fn(i64) -> i64 = make(40);
    if f(2) == 42 { return 0; }
    return 1;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(with_alloc)], cwd=root, env=env)
    with_alloc_c = d / "with_alloc.c"
    run_cmd([str(stage1), "emit", str(with_alloc), str(with_alloc_c)], cwd=root, env=env)
    c_text = with_alloc_c.read_text(encoding="utf-8")
    if "malloc(" not in c_text:
        raise RuntimeError("Expected heap boxing `malloc(` in emitted C for captured sink closure with using (Alloc)")
    with_alloc_bin = d / f"with_alloc{exe_suffix}"
    run_cmd([cc, *C23_FLAGS, str(with_alloc_c), "-o", str(with_alloc_bin)], cwd=root, env=env)
    proc = run_cmd([str(with_alloc_bin)], cwd=root, env=env, expect_success=False)
    if proc.returncode != 0:
        raise RuntimeError(f"with_alloc runtime failed with rc={proc.returncode}: {proc.stdout}{proc.stderr}")

    # 4. `sink` parameter / local Drop capabilities must be declared by the enclosing function.
    for name, body in (
        (
            "sink_drop_param_missing",
            'module t;\nstruct Res { v: i64 }\nimpl Drop for Res {\n    fn drop(sink self: Res) using (IO) {}\n}\n'
            "fn take(sink r: Res) -> i64 { return r.v; }\nfn main() -> i32 { return 0; }\n",
        ),
        (
            "local_drop_missing",
            'module t;\nstruct Res { v: i64 }\nimpl Drop for Res {\n    fn drop(sink self: Res) using (IO) {}\n}\n'
            "fn make_local() -> i64 { let r: Res = Res.{ v: 1 }; return r.v; }\nfn main() -> i32 { return 0; }\n",
        ),
    ):
        nf = d / f"{name}.fmx"
        nf.write_text(body, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(nf)], cwd=root, env=env, expect_success=False)
        out = proc.stdout + proc.stderr
        if proc.returncode == 0 or "E2001" not in out or "IO" not in out:
            raise RuntimeError(f"Expected E2001 Drop capability failure for {name}, got rc={proc.returncode}: {out}")

    drop_ok = d / "drop_cap_ok.fmx"
    drop_ok.write_text(
        """module t;
struct Res { v: i64 }
impl Drop for Res {
    fn drop(sink self: Res) using (IO) {}
}
fn take(sink r: Res) -> i64 using (IO) { return r.v; }
fn make_local() -> i64 using (IO) { let r: Res = Res.{ v: 1 }; return r.v; }
fn main() -> i32 { return 0; }
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(drop_ok)], cwd=root, env=env)

    # 5. Closure-level `using(...)` must stay within the enclosing function's capabilities.
    smuggle = d / "closure_using_smuggle.fmx"
    smuggle.write_text(
        """module smuggle;

fn make(x: i64) -> sink fn(i64) -> i64 using (Alloc) {
    return sink [x] fn(y: i64) -> i64 using (FFI) { return x + y; };
}

fn main() -> i32 { return 0; }
""",
        encoding="utf-8",
    )
    proc = run_cmd([str(stage1), "check", str(smuggle)], cwd=root, env=env, expect_success=False)
    out = proc.stdout + proc.stderr
    if proc.returncode == 0 or "E2001" not in out or "FFI" not in out:
        raise RuntimeError(f"Expected E2001 for closure using(...) smuggling, got rc={proc.returncode}: {out}")

    # 6. Generic impl method capabilities must be covered contravariantly by interface or dyn using(...).
    dyn_bad = d / "dyn_generic_bad.fmx"
    dyn_bad.write_text(
        """module dyn_generic_bad;

interface Pure {
    fn compute(self: Self, x: i64) -> i64;
}

struct Wrap[T] {
    v: T,
}

impl[T] Pure for Wrap[T] {
    fn compute(self: Wrap[T], x: i64) -> i64 using (IO) { return x; }
}

fn call_it(p: dyn Pure, x: i64) -> i64 { return p.compute(x); }

fn main() -> i32 { return 0; }
""",
        encoding="utf-8",
    )
    proc = run_cmd([str(stage1), "check", str(dyn_bad)], cwd=root, env=env, expect_success=False)
    out = proc.stdout + proc.stderr
    if proc.returncode == 0 or "E2001" not in out:
        raise RuntimeError(f"Expected E2001 for generic impl capability mismatch, got rc={proc.returncode}: {out}")

    dyn_ok = d / "dyn_generic_using_ok.fmx"
    dyn_ok.write_text(
        """module dyn_generic_using_ok;

interface Pure {
    fn compute(self: Self, x: i64) -> i64;
}

struct Wrap[T] {
    v: T,
}

impl[T] Pure for Wrap[T] {
    fn compute(self: Wrap[T], x: i64) -> i64 using (IO) { return x; }
}

fn call_it(p: dyn Pure using (IO), x: i64) -> i64 using (IO) { return p.compute(x); }

fn main() -> i32 { return 0; }
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(dyn_ok)], cwd=root, env=env)

    print("[PASS] closure/Drop/dyn capability contracts (Alloc gate, freestanding fail-closed, contravariant using)")

