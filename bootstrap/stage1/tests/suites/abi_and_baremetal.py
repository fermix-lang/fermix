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

def verify_abi_ssot_rust_parity(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """S4 Dual C + Rust (rustc) ABI Parity CI Gate for AbiModule SSOT."""
    abi_dir = work / "abi_ssot_parity"
    abi_dir.mkdir(parents=True, exist_ok=True)
    rustc = shutil.which("rustc")
    if not rustc:
        if env.get("CI"):
            raise RuntimeError("rustc not found on PATH in CI for dual C+Rust ABI parity gate")
        print("[SKIP] rustc not found on PATH; skipping Rust compilation in dual C+Rust parity gate")
        return

    # 1. test_narrow_int_layout.fmx: C23 .o + Stage-1 bindgen-rust + rustc driver
    narrow_src = root / "bootstrap" / "stage1" / "tests" / "test_narrow_int_layout.fmx"
    narrow_lib_stem = abi_dir / "narrow_lib"
    narrow_rs = abi_dir / "narrow_bindings.rs"
    run_cmd([str(stage1), "emit", "--lib", str(narrow_src), str(narrow_lib_stem)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(narrow_src), "-o", str(narrow_rs)], cwd=root, env=env)

    narrow_c = abi_dir / "narrow_lib.c"
    narrow_o = abi_dir / "narrow_lib.o"
    run_cmd(
        [cc, *C23_FLAGS, "-Dmain=fermix_test_main", "-c", str(narrow_c), "-o", str(narrow_o)],
        cwd=root,
        env=env,
    )

    if os.name == "nt":
        run_cmd(
            [rustc, "--edition", "2024", "--crate-type", "lib", str(narrow_rs), "-o", str(abi_dir / "libnarrow.rlib")],
            cwd=root,
            env=env,
        )
    else:
        narrow_driver = abi_dir / "narrow_driver.rs"
        narrow_driver.write_text(
            """mod narrow_bindings;
use narrow_bindings::*;

#[forbid(unsafe_code)]
fn main() {
    assert_eq!(std::mem::size_of::<UartFrame>(), 8, "UartFrame size mismatch");
    assert_eq!(std::mem::align_of::<UartFrame>(), 2, "UartFrame align mismatch");
    assert_eq!(std::mem::size_of::<SensorSample>(), 28, "SensorSample size mismatch");
    assert_eq!(std::mem::align_of::<SensorSample>(), 4, "SensorSample align mismatch");

    let frame = UartFrame {
        magic: 0xAA,
        flags: 0x05,
        payload: [1, 2, 3, 4],
        crc: 0,
    };
    assert_eq!(uart_checksum(frame), 185, "uart_checksum mismatch");
    assert_eq!(
        narrow_roundtrip(-128, -40, -50000, 0xAA, 65535, 100000),
        115537,
        "narrow_roundtrip mismatch"
    );
}
""",
            encoding="utf-8",
        )
        narrow_bin = abi_dir / f"narrow_driver{exe_suffix}"
        run_cmd(
            [
                rustc,
                "--edition",
                "2024",
                str(narrow_driver),
                "-C",
                f"link-arg={narrow_o}",
                "-o",
                str(narrow_bin),
            ],
            cwd=root,
            env=env,
        )
        run_cmd([str(narrow_bin)], cwd=root, env=env)
    print(
        "[PASS] stage1 dual C+Rust (rustc) ABI parity: test_narrow_int_layout "
        "(UartFrame 8B/2B, SensorSample 28B/4B, uart_checksum=185, narrow_roundtrip=115537)"
    )

    # 2. test_unit_enum_match.fmx: C23 .o + Stage-1 bindgen-rust + rustc driver
    enum_src = root / "bootstrap" / "stage1" / "tests" / "test_unit_enum_match.fmx"
    enum_lib_stem = abi_dir / "enum_lib"
    enum_rs = abi_dir / "enum_bindings.rs"
    run_cmd([str(stage1), "emit", "--lib", str(enum_src), str(enum_lib_stem)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(enum_src), "-o", str(enum_rs)], cwd=root, env=env)

    enum_c = abi_dir / "enum_lib.c"
    enum_o = abi_dir / "enum_lib.o"
    run_cmd(
        [cc, *C23_FLAGS, "-Dmain=fermix_test_main", "-c", str(enum_c), "-o", str(enum_o)],
        cwd=root,
        env=env,
    )

    if os.name == "nt":
        run_cmd(
            [rustc, "--edition", "2024", "--crate-type", "lib", str(enum_rs), "-o", str(abi_dir / "libenum.rlib")],
            cwd=root,
            env=env,
        )
    else:
        enum_driver = abi_dir / "enum_driver.rs"
        enum_driver.write_text(
            """mod enum_bindings;
use enum_bindings::*;

#[forbid(unsafe_code)]
fn main() {
    assert_eq!(std::mem::size_of::<MotorState>(), 4, "MotorState size mismatch");
    assert_eq!(std::mem::align_of::<MotorState>(), 4, "MotorState align mismatch");
    assert_eq!(std::mem::size_of::<MotorController>(), 8, "MotorController size mismatch");
    assert_eq!(std::mem::align_of::<MotorController>(), 4, "MotorController align mismatch");

    assert_eq!(motor_state_code(MotorState::Idle), 10);
    assert_eq!(motor_state_code(MotorState::Armed), 20);
    assert_eq!(motor_state_code(MotorState::Running), 30);
    assert_eq!(motor_state_code(MotorState::Fault), 99);

    let ctrl = MotorController {
        state: MotorState::Running,
        rpm: 1800,
        flags: 1,
    };
    assert_eq!(controller_power(ctrl), 1800);
    assert_eq!(bool_to_weight(true), 7);
    assert_eq!(bool_to_weight(false), 3);
    assert_eq!(classify_u8(0), 100);
    assert_eq!(classify_u8(7), 999);
    assert_eq!(classify_i64(2), 20);
    assert_eq!(classify_i64(-5), -1);
}
""",
            encoding="utf-8",
        )
        enum_bin = abi_dir / f"enum_driver{exe_suffix}"
        run_cmd(
            [
                rustc,
                "--edition",
                "2024",
                str(enum_driver),
                "-C",
                f"link-arg={enum_o}",
                "-o",
                str(enum_bin),
            ],
            cwd=root,
            env=env,
        )
        run_cmd([str(enum_bin)], cwd=root, env=env)
    print(
        "[PASS] stage1 dual C+Rust (rustc) ABI parity: test_unit_enum_match "
        "(MotorState 4B/4B, MotorController 8B/4B, motor_state_code & controller_power verified)"
    )

    # 3. examples/resilient_export.fmx: bindgen-rust compiles cleanly with rustc
    res_src = root / LIBRARY_EXAMPLE_REL
    res_rs = abi_dir / "resilient_bindings.rs"
    run_cmd([str(stage1), "bindgen-rust", str(res_src), "-o", str(res_rs)], cwd=root, env=env)
    run_cmd(
        [rustc, "--edition", "2024", "--crate-type", "lib", str(res_rs), "-o", str(abi_dir / "libresilient.rlib")],
        cwd=root,
        env=env,
    )
    print("[PASS] stage1 bindgen-rust resilient_export.fmx compiles cleanly with rustc")

    # 4. Slice [u8] / inout [u8] projection test (export-h + bindgen-rust + rustc)
    slice_fmx = abi_dir / "slice_abi_fixture.fmx"
    slice_fmx.write_text(
        """module slice_abi_fixture;

export "C" fn sum_bytes(data: [u8]) -> u64 {
    return 0;
}

export "C" fn fill_bytes(inout buf: [u8], val: u8) -> i64 {
    return 0;
}
""",
        encoding="utf-8",
    )
    slice_h = abi_dir / "slice_abi_fixture.h"
    slice_rs = abi_dir / "slice_abi_fixture.rs"
    run_cmd([str(stage1), "export-h", str(slice_fmx), "-o", str(slice_h)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(slice_fmx), "-o", str(slice_rs)], cwd=root, env=env)
    h_text = slice_h.read_text(encoding="utf-8")
    rs_text = slice_rs.read_text(encoding="utf-8")
    if "const uint8_t * FMX_RESTRICT data, size_t data_len" not in h_text:
        raise RuntimeError(f"Expected read-only slice C header params, got:\n{h_text}")
    if "uint8_t * FMX_RESTRICT buf, size_t buf_len" not in h_text:
        raise RuntimeError(f"Expected mutable slice C header params, got:\n{h_text}")
    if "data: &[u8]" not in rs_text or "data.as_ptr(), data.len()" not in rs_text:
        raise RuntimeError(f"Expected safe &[u8] wrapper in bindgen-rust, got:\n{rs_text}")
    if "buf: &mut [u8]" not in rs_text or "buf.as_mut_ptr(), buf.len()" not in rs_text:
        raise RuntimeError(f"Expected safe &mut [u8] wrapper in bindgen-rust, got:\n{rs_text}")
    run_cmd(
        [rustc, "--edition", "2024", "--crate-type", "lib", str(slice_rs), "-o", str(abi_dir / "libslice_abi.rlib")],
        cwd=root,
        env=env,
    )
    print("[PASS] stage1 AbiTypeKind::Slice export-h + bindgen-rust (&[u8] / &mut [u8]) compiles cleanly with rustc")


def verify_freestanding_and_c_std(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify Phase 2.1 (--profile=freestanding) and Phase 2.4 (--c-std=c23|c99|c89) + FMX_TRAP + window bounds elim."""
    fs_dir = work / "freestanding_c_std"
    fs_dir.mkdir(parents=True, exist_ok=True)
    fixture = root / "bootstrap/stage1/tests/test_freestanding_c_std.fmx"
    if not fixture.is_file():
        raise RuntimeError(f"Missing freestanding fixture: {fixture}")

    modes = [
        ("fs_c23", ["--profile=freestanding", "--c-std=c23"]),
        ("fs_c99", ["--freestanding", "--c-std=c99"]),
        ("fs_c89", ["--profile", "freestanding", "--c-std", "c89"]),
        ("hosted_c89", ["--profile=hosted", "--c-std=c89"]),
    ]
    for prefix, flags in modes:
        run_cmd(
            [str(stage1), "emit", "--lib", *flags, str(fixture), str(fs_dir / prefix)],
            cwd=root,
            env=env,
        )

    for prefix in ("fs_c23", "fs_c99", "fs_c89"):
        c_text = (fs_dir / f"{prefix}.c").read_text(encoding="utf-8")
        h_text = (fs_dir / f"{prefix}.h").read_text(encoding="utf-8")
        for banned in ("<stdio.h>", "<stdlib.h>", "<string.h>", "fprintf", "abort"):
            if banned in c_text or banned in h_text:
                raise RuntimeError(f"Stage-1 {prefix} unexpectedly contains hosted libc ref `{banned}`")
        if "const uint8_t * FMX_RESTRICT buf, size_t buf_len" not in c_text:
            raise RuntimeError(f"Stage-1 {prefix}.c missing FMX_RESTRICT on read-only slice")
        if "uint8_t * FMX_RESTRICT buf, size_t buf_len" not in c_text:
            raise RuntimeError(f"Stage-1 {prefix}.c missing FMX_RESTRICT on mutable slice")
        for win_fn in ("window_sum_4", "xor_window_4"):
            body = _extract_c_fn_body(c_text, win_fn)
            if "fmx_idx_check" in body or "FMX_TRAP_OOB" in body:
                raise RuntimeError(f"Stage-1 {prefix}.c `{win_fn}` retained bounds trap:\n{body}")

    compile_gates = [
        ("fs_c23", ["-std=c23", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("fs_c99", ["-std=c99", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("fs_c89", ["-std=c89", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("hosted_c89", ["-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
    ]
    for prefix, cflags in compile_gates:
        run_cmd(
            [cc, *cflags, str(fs_dir / f"{prefix}.c"), "-o", str(fs_dir / f"{prefix}.o")],
            cwd=root,
            env=env,
        )

    host_c = fs_dir / "host_trap_test.c"
    host_c.write_text(
        """#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_trap_env;
static int g_last_trap_code = 0;

#define FMX_TRAP(code) do { g_last_trap_code = (int)(code); longjmp(g_trap_env, 1); } while (0)

#include "fs_c89.c"

int main(void) {
    uint8_t buf[8] = {1, 2, 3, 4, 10, 20, 30, 40};
    if (classify_frame(0) != 10u) return 1;
    if (classify_frame(1) != 20u) return 2;
    if (classify_frame(9) != 30u) return 3;
    if (zeroed_header_sum() != 12u) return 4;
    if (window_sum_4(buf, 8) != 110u) return 5;
    xor_window_4(buf, 8, 0xFFu);
    if (buf[0] != 0xFEu || buf[7] != (uint8_t)(40u ^ 0xFFu)) return 6;
    if (checked_add(10u, 20u) != 30u) return 7;
    if (read_byte_checked(buf, 8, 0) != 0xFEu) return 8;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) {
        (void)read_byte_checked(buf, 8, 8);
        return 9;
    }
    if (g_last_trap_code != FMX_TRAP_OOB || g_last_trap_code != 1) return 10;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) {
        (void)checked_add(1000u, 1u);
        return 11;
    }
    if (g_last_trap_code != FMX_TRAP_CONTRACT || g_last_trap_code != 2) return 12;

    return 0;
}
""",
        encoding="utf-8",
    )
    host_bin = fs_dir / f"host_trap_test{exe_suffix}"
    run_cmd(
        [cc, "-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{fs_dir}", str(host_c), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 freestanding + C23/C99/C89 compiler gates, FMX_RESTRICT, window bounds elim & FMX_TRAP override (OOB=1, CONTRACT=2)")


def verify_three_state_arith(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 three-state arithmetic (@sat_*, @wrap_*, @checked_*) across C23/C99/C89, Lean, and negative checks."""
    src = root / "bootstrap/stage1/tests/test_three_state_arith.fmx"
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env)

    # 1. C23 host compile + ASan/UBSan execution (exercises all signed/unsigned overflow traps).
    c23_path = work / "three_state_arith.c"
    exe_path = work / f"three_state_arith{exe_suffix}"
    run_cmd([str(stage1), "emit", str(src), str(c23_path)], cwd=root, env=env)
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", *san_flags, str(c23_path), "-o", str(exe_path)],
        cwd=root,
        env=env,
    )
    run_cmd([str(exe_path)], cwd=root, env=env)

    # 2. Freestanding C99 + C89 strict pedantic compile.
    c99_path = work / "three_state_arith_fs_c99.c"
    obj99 = work / "three_state_arith_fs_c99.o"
    run_cmd(
        [str(stage1), "emit", "--profile=freestanding", "--c-std=c99", str(src), str(c99_path)],
        cwd=root,
        env=env,
    )
    c99_text = c99_path.read_text(encoding="utf-8")
    if "#include <stdio.h>" in c99_text or "fmx_sat_add_i8" not in c99_text or "FMX_DEF_I_ARITH" in c99_text:
        raise RuntimeError("Stage-1 freestanding C99 three-state arith output missing helpers or leaked libc header")
    run_cmd(
        [cc, "-std=c99", "-pedantic", "-ffreestanding", "-fno-builtin", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(c99_path), "-o", str(obj99)],
        cwd=root,
        env=env,
    )

    c89_path = work / "three_state_arith_c89.c"
    obj89 = work / "three_state_arith_c89.o"
    run_cmd(
        [str(stage1), "emit", "--c-std=c89", str(src), str(c89_path)],
        cwd=root,
        env=env,
    )
    run_cmd(
        [cc, "-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(c89_path), "-o", str(obj89)],
        cwd=root,
        env=env,
    )

    # 3. `--profile=verify` Lean 4 projection.
    lean_path = work / "three_state_arith.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(src), str(lean_path)], cwd=root, env=env)
    lean_text = lean_path.read_text(encoding="utf-8")
    for needle in ("theorem obligation_0", "pwm_boost_u8", "pwm_clamp_u8", "wrap_counter_u8"):
        if needle not in lean_text:
            raise RuntimeError(f"Missing `{needle}` in Stage-1 three-state arith Lean output")
    if "sorry" in lean_text:
        raise RuntimeError("Stage-1 three-state arith Lean output must not contain `sorry`")

    # 4. Negative static checks parity (E1006 / E1007 / E1008 / E1003).
    neg_cases = (
        ("arith_e1006", "E1006", "module na1;\nfn bad(a: bool, b: bool) -> bool { return @sat_add.[bool](a, b); }\n"),
        ("arith_e1007_inout", "E1007", "module na2;\nfn bad(a: u8, b: u8) -> bool { var o: u8 = 0; return @checked_add.[u8](a, b, o); }\n"),
        ("arith_e1007_arity", "E1007", "module na3;\nfn bad(a: u8, b: u8) -> u8 { return @sat_clamp.[u8](a, b); }\n"),
        ("arith_e1008", "E1008", "module na4;\nfn bad(a: u8, b: u8) -> bool { let o: u8 = 0; return @checked_add.[u8](a, b, inout o); }\n"),
        ("arith_e1003", "E1003", "module na5;\nfn bad(a: u8) -> bool { var x: u8 = a; return @checked_add.[u8](x, 1, inout x); }\n"),
        ("arith_e1005_sat_alias", "E1005", "module na6;\nfn bad(a: u8, b: u8) -> u8 { let x = @saturating_add.[u8](a, b); return a; }\n"),
        ("arith_e1005_wrap_alias", "E1005", "module na7;\nfn bad(a: u8, b: u8) -> u8 { let x = @wrapping_add.[u8](a, b); return a; }\n"),
    )
    for cname, code, body in neg_cases:
        nf = work / f"{cname}.fmx"
        nf.write_text(body, encoding="utf-8")
        proc = subprocess.run(
            [str(stage1), "check", str(nf)],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
        )
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode == 0 or code not in combined:
            raise RuntimeError(f"Expected Stage-1 `{code}` for {cname}, got rc={proc.returncode}:\n{combined}")

    print("[PASS] stage1 three-state arithmetic (@sat_*/@wrap_*/@checked_* C23 ASan+UBSan, freestanding C99, C89, Lean verify, E1003/E1006/E1007/E1008)")


def verify_bitfield_mmio_and_bounded_loops(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 compact bitfields, typed MMIO, bounded loops, @no_recursion, header budget metadata, and Lean obligations."""
    src = root / "bootstrap/stage1/tests/test_bitfield_mmio_loops.fmx"
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env)

    # 1. C23 host compile + ASan/UBSan execution.
    c23_path = work / "p32_host.c"
    exe_path = work / f"p32_host{exe_suffix}"
    run_cmd([str(stage1), "emit", str(src), str(c23_path)], cwd=root, env=env)
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O1", "-g", "-Wall", "-Wextra", "-Werror", *san_flags, str(c23_path), "-o", str(exe_path)],
        cwd=root,
        env=env,
    )
    run_cmd([str(exe_path)], cwd=root, env=env)

    # 2. Freestanding C99 `--lib` (checks volatile MMIO, bitfield helpers, and `.h` static budget macros).
    lib_prefix = work / "p32_lib_fs_c99"
    run_cmd(
        [str(stage1), "emit", "--lib", "--profile=freestanding", "--c-std=c99", str(src), str(lib_prefix)],
        cwd=root,
        env=env,
    )
    c99_text = (work / "p32_lib_fs_c99.c").read_text(encoding="utf-8")
    h99_text = (work / "p32_lib_fs_c99.h").read_text(encoding="utf-8")
    for tok in ("fmx_bf_get(", "fmx_bf_set("):
        if tok not in c99_text:
            raise RuntimeError(f"Stage-1 freestanding C99 missing `{tok}`")
    if (
        "volatile uint32_t *" not in c99_text
        and "FMX_DEFINE_VOLATILE_RW(u32, uint32_t" not in c99_text
    ):
        raise RuntimeError(
            "Stage-1 freestanding C99 missing guarded volatile uint32_t helper"
        )
    if "fmx_vol_read_u32(" not in c99_text and "volatile uint32_t *" not in c99_text:
        raise RuntimeError("Stage-1 freestanding C99 missing `fmx_vol_read_u32(`")
    if "#include <stdio.h>" in c99_text:
        raise RuntimeError("Stage-1 freestanding C99 leaked <stdio.h>")
    for tok in (
        "FMX_STATIC_BUDGET(bounded_sum_even)",
        "#define FMX_MAX_LOOP_ITERS_bounded_sum_even 16u",
        "#define FMX_EST_STACK_BYTES_bounded_sum_even ",
        "#define FMX_MAX_LOOP_ITERS_bounded_cap_10 10u",
        "#define FMX_MAX_LOOP_ITERS_status_extract_mode 0u",
    ):
        if tok not in h99_text:
            raise RuntimeError(f"Stage-1 `.h` missing static budget metadata `{tok}`:\n{h99_text}")
    run_cmd(
        [cc, "-std=c99", "-pedantic", "-ffreestanding", "-fno-builtin", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(work), "-c", str(work / "p32_lib_fs_c99.c"), "-o", str(work / "p32_lib_fs_c99.o")],
        cwd=root,
        env=env,
    )

    # 3. C89 strict pedantic compile.
    c89_path = work / "p32_c89.c"
    run_cmd([str(stage1), "emit", "--c-std=c89", str(src), str(c89_path)], cwd=root, env=env)
    run_cmd(
        [cc, "-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(c89_path), "-o", str(work / "p32_c89.o")],
        cwd=root,
        env=env,
    )

    # 4. `--profile=verify` Lean 4 projection (bitfield bounds + loop termination).
    lean_path = work / "p32_verify.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(src), str(lean_path)], cwd=root, env=env)
    lean_text = lean_path.read_text(encoding="utf-8")
    for tok in ("status_extract_mode", "bounded_sum_even", "bounded_cap_10", "MotorStatusBits"):
        if tok not in lean_text:
            raise RuntimeError(f"Stage-1 Lean output missing `{tok}`")
    if "sorry" in lean_text:
        raise RuntimeError("Stage-1 Lean output must not contain `sorry`")

    # 5. Negative static checks parity (E1008 RO/WO, E2007 raw(Mem), E3003 bitfield/loop, E3004 @no_recursion).
    neg_cases = (
        ("p32_ro_write", "E1008", "module n1;\n@mmio(0x4000_1000, RO) const SR: u32 = 0;\nfn f() using (Mem) { raw(Mem) { @mmio_write(SR, 1); } }\n"),
        ("p32_wo_read", "E1008", "module n2;\n@mmio(0x4000_1004, WO) const TX: u32 = 0;\nfn f() -> u32 using (Mem) { return raw(Mem) { @mmio_read(TX) }; }\n"),
        ("p32_local_ro", "E1008", "module n3;\nfn f(a: usize) using (Mem) { let r: usize = @mmio.[u32](a, RO); raw(Mem) { @mmio_write.[u32](r, 1); } }\n"),
        ("p32_local_wo", "E1008", "module n4;\nfn f(a: usize) -> u32 using (Mem) { let r: usize = @mmio.[u32](a, WO); return raw(Mem) { @mmio_read.[u32](r) }; }\n"),
        ("p32_no_raw", "E2007", "module n5;\n@mmio(0x4000_1000, RO) const SR: u32 = 0;\nfn f() -> u32 { return @mmio_read(SR); }\n"),
        ("p32_bf_const", "E3003", "module n6;\nfn f(r: u8) -> u8 { return @bf_set.[u8](r, 1, 3, 8); }\n"),
        ("p32_bf_range", "E3003", "module n7;\nfn f(r: u8) -> u8 { return @bf_get.[u8](r, 6, 4); }\n"),
        ("p32_bf_overlap", "E3003", "module n8;\n@bitfield(u8)\nstruct S { @bits(0, 4) a: u8, @bits(3, 4) b: u8 }\n"),
        ("p32_loop_zero", "E3003", "module n9;\nfn f() { loop(max = 0) { break; } }\n"),
        ("p32_rec_direct", "E3004", "module n10;\n@no_recursion\nfn spin(n: i64) -> i64 { if n <= 0 { return 0; } return spin(n - 1); }\n"),
        ("p32_rec_mutual", "E3004", "module n11;\n@no_recursion\nfn ping(n: i64) -> i64 { if n <= 0 { return 0; } return pong(n - 1); }\nfn pong(n: i64) -> i64 { return ping(n); }\n"),
    )
    for cname, code, body in neg_cases:
        nf = work / f"{cname}.fmx"
        nf.write_text(body, encoding="utf-8")
        proc = subprocess.run(
            [str(stage1), "check", str(nf)],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
        )
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode == 0 or code not in combined:
            raise RuntimeError(f"Expected Stage-1 `{code}` for {cname}, got rc={proc.returncode}:\n{combined}")

    print("[PASS] stage1 bitfield/MMIO/loop(max=N)/@no_recursion (C23 ASan+UBSan, freestanding C99+budget .h, C89, Lean verify, 11 negative checks)")


def verify_abi_v1_rc_contracts(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify Stage-1 ABI v1.0 RC contracts: pluggable fermix_trap(uint32_t) & ILP32/LP64 layouts."""
    abi_dir = work / "abi_v1_rc"
    abi_dir.mkdir(parents=True, exist_ok=True)
    fixture = root / "bootstrap/stage1/tests/test_abi_v1_rc_contracts.fmx"
    if not fixture.is_file():
        raise RuntimeError(f"Missing ABI v1.0 RC fixture: {fixture}")

    banned = ("<stdio.h>", "<stdlib.h>", "<string.h>", "fprintf", "abort")
    required_hdr = (
        "void fermix_trap_code(uint32_t trap_code);",
        "#define FMX_TRAP_OOB 1",
        "#define FMX_TRAP_CONTRACT 2",
        "#define FMX_TRAP_UNREACHABLE 3",
        "#define FMX_TRAP_AUDIT 4",
        "#define FMX_TRAP_ARITH 5",
        "size_t offset;",
        "ptrdiff_t delta;",
        "const uint8_t * FMX_RESTRICT data, size_t data_len",
        "uint8_t * FMX_RESTRICT data, size_t data_len",
    )

    # 1. Verify export-h --profile=freestanding across C89, C99, C23.
    for std_name in ("c89", "c99", "c23"):
        h_path = abi_dir / f"abi_rc_{std_name}.h"
        run_cmd(
            [
                str(stage1),
                "export-h",
                "--profile=freestanding",
                f"--c-std={std_name}",
                str(fixture),
                "-o",
                str(h_path),
            ],
            cwd=root,
            env=env,
        )
        h_text = h_path.read_text(encoding="utf-8")
        for tok in banned:
            if tok in h_text:
                raise RuntimeError(f"Stage-1 export-h {std_name} leaked hosted libc token `{tok}`")
        for tok in required_hdr:
            if tok not in h_text:
                raise RuntimeError(f"Stage-1 export-h {std_name} missing `{tok}`")

    # 2. Verify bindgen-rust uses usize/isize and usize slice length.
    rs_path = abi_dir / "abi_rc_bindings.rs"
    run_cmd([str(stage1), "bindgen-rust", str(fixture), "-o", str(rs_path)], cwd=root, env=env)
    rs_text = rs_path.read_text(encoding="utf-8")
    for tok in ("pub offset: usize", "pub delta: isize", "data_len: usize"):
        if tok not in rs_text:
            raise RuntimeError(f"Stage-1 bindgen-rust missing `{tok}`")

    # 3. Emit --lib --profile=freestanding C99 & link-time pluggable fermix_trap(uint32_t) test.
    lib_prefix = abi_dir / "abi_rc_lib_c99"
    run_cmd(
        [
            str(stage1),
            "emit",
            "--lib",
            "--profile=freestanding",
            "--c-std=c99",
            str(fixture),
            str(lib_prefix),
        ],
        cwd=root,
        env=env,
    )
    lib_o = abi_dir / "abi_rc_lib_c99.o"
    run_cmd(
        [
            cc,
            "-std=c99",
            "-pedantic",
            "-ffreestanding",
            "-fno-builtin",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-c",
            f"{lib_prefix}.c",
            "-o",
            str(lib_o),
        ],
        cwd=root,
        env=env,
    )

    host_link_c = abi_dir / "host_link_trap.c"
    host_link_c.write_text(
        """#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>
#include "abi_rc_lib_c99.h"

static jmp_buf g_env;
static uint32_t g_trap_code = 0u;

void fermix_trap_code(uint32_t trap_code) {
    g_trap_code = trap_code;
    longjmp(g_env, 1);
}

int main(void) {
    uint8_t buf[4] = {10u, 20u, 30u, 40u};
    PtrWidthSpan span = { 4u, -2, 1u };
    FixedLayoutFrame frame = { 100u, 2u, 3u, 4u, true, {1u, 2u, 3u, 4u} };

    if (abi_slice_sum(buf, 4u) != 100u) return 1;
    if (abi_slice_xor(buf, 4u, 0xFFu) != 4u) return 2;
    if (buf[0] != (uint8_t)(10u ^ 0xFFu)) return 3;
    if (abi_bump_span(&span, 8u) != AbiStatus_Ok || span.offset != 12u || span.count != 2u) return 4;
    if (abi_frame_lane_sum(frame) != 120u) return 5;
    if (abi_contract_guard(50u) != 100u) return 6;

    g_trap_code = 0u;
    if (setjmp(g_env) == 0) {
        (void)abi_checked_index(buf, 4u, 9u);
        return 10;
    }
    if (g_trap_code != (uint32_t)FMX_TRAP_OOB || g_trap_code != 1u) return 11;

    g_trap_code = 0u;
    if (setjmp(g_env) == 0) {
        (void)abi_contract_guard(101u);
        return 12;
    }
    if (g_trap_code != (uint32_t)FMX_TRAP_CONTRACT || g_trap_code != 2u) return 13;

    return 0;
}
""",
        encoding="utf-8",
    )
    host_bin = abi_dir / f"host_link_trap{exe_suffix}"
    run_cmd(
        [
            cc,
            "-std=c99",
            "-pedantic",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{abi_dir}",
            str(host_link_c),
            str(lib_o),
            "-o",
            str(host_bin),
        ],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)

    # 4. Cross-width ILP32 & LP64 compile-time layout assertions (C99 & C23 freestanding).
    layout_c = abi_dir / "abi_width_asserts.c"
    layout_c.write_text(
        """#include "abi_rc_c99.h"

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
#define FMX_SA(cond, msg) _Static_assert((cond), msg)
#else
#define FMX_SA_JOIN2(a, b) a##b
#define FMX_SA_JOIN(a, b) FMX_SA_JOIN2(a, b)
#define FMX_SA(cond, msg) typedef char FMX_SA_JOIN(fmx_sa_, __LINE__)[(cond) ? 1 : -1]
#endif

FMX_SA(sizeof(int8_t) == 1 && sizeof(uint8_t) == 1, "8-bit width");
FMX_SA(sizeof(int16_t) == 2 && sizeof(uint16_t) == 2, "16-bit width");
FMX_SA(sizeof(int32_t) == 4 && sizeof(uint32_t) == 4, "32-bit width");
FMX_SA(sizeof(int64_t) == 8 && sizeof(uint64_t) == 8, "64-bit width");
FMX_SA(sizeof(float) == 4 && sizeof(double) == 8, "float width");
FMX_SA(sizeof(bool) == 1, "bool width");
FMX_SA(sizeof(size_t) == sizeof(void *), "size_t == void*");
FMX_SA(sizeof(ptrdiff_t) == sizeof(void *), "ptrdiff_t == void*");

FMX_SA(sizeof(FixedLayoutFrame) == 32, "FixedLayoutFrame size == 32");
FMX_SA(offsetof(FixedLayoutFrame, ts_ns) == 0, "ts_ns offset");
FMX_SA(offsetof(FixedLayoutFrame, seq) == 8, "seq offset");
FMX_SA(offsetof(FixedLayoutFrame, flags) == 12, "flags offset");
FMX_SA(offsetof(FixedLayoutFrame, tag) == 14, "tag offset");
FMX_SA(offsetof(FixedLayoutFrame, active) == 15, "active offset");
FMX_SA(offsetof(FixedLayoutFrame, lanes) == 16, "lanes offset");

FMX_SA(
    (sizeof(void *) == 4 && sizeof(PtrWidthSpan) == 12 &&
     offsetof(PtrWidthSpan, delta) == 4 && offsetof(PtrWidthSpan, count) == 8) ||
    (sizeof(void *) == 8 && sizeof(PtrWidthSpan) == 24 &&
     offsetof(PtrWidthSpan, delta) == 8 && offsetof(PtrWidthSpan, count) == 16),
    "PtrWidthSpan ILP32/LP64 layout"
);
""",
        encoding="utf-8",
    )
    run_cmd(
        [
            cc,
            "-std=c99",
            "-pedantic",
            "-ffreestanding",
            "-fno-builtin",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{abi_dir}",
            "-c",
            str(layout_c),
            "-o",
            str(abi_dir / "abi_width_c99.o"),
        ],
        cwd=root,
        env=env,
    )
    run_cmd(
        [
            cc,
            "-std=c23",
            "-ffreestanding",
            "-fno-builtin",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{abi_dir}",
            "-c",
            str(layout_c),
            "-o",
            str(abi_dir / "abi_width_c23.o"),
        ],
        cwd=root,
        env=env,
    )

    m32_status = "skipped"
    m32_res = subprocess.run(
        [
            cc,
            "-m32",
            "-std=c23",
            "-ffreestanding",
            "-fno-builtin",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-I{abi_dir}",
            "-c",
            str(layout_c),
            "-o",
            str(abi_dir / "abi_width_ilp32_c23.o"),
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    if m32_res.returncode == 0:
        m32_status = "PASS (-m32)"
    elif (
        "unrecognized command-line option" not in m32_res.stderr
        and "gnu/stubs-32.h" not in m32_res.stderr
        and "cannot find" not in m32_res.stderr
    ):
        raise RuntimeError(f"Stage-1 ILP32 (-m32) ABI width gate failed:\n{m32_res.stderr}")

    # Monotonic-Prefix PWT contract check (40-byte FmxPwtHeader, freestanding C89/C99/C23, Rust, .fmxi)
    pwt_dir = abi_dir / "pwt_contract"
    pwt_dir.mkdir(parents=True, exist_ok=True)
    pwt_v1_fmx = root / "examples" / "resilient_abi_upgrade" / "meter_pwt_v1.fmx"
    pwt_v1_1_fmx = root / "examples" / "resilient_abi_upgrade" / "meter_pwt_v1_1.fmx"
    pwt_v1_h = pwt_dir / "meter_v1.h"
    pwt_v1_1_h = pwt_dir / "meter_v1_1.h"
    pwt_v1_rs = pwt_dir / "meter_v1.rs"
    pwt_v1_1_rs = pwt_dir / "meter_v1_1.rs"
    pwt_v1_fmxi = pwt_dir / "meter_v1.fmxi"
    pwt_v1_1_fmxi = pwt_dir / "meter_v1_1.fmxi"

    run_cmd([str(stage1), "export-h", "--profile=freestanding", str(pwt_v1_fmx), "-o", str(pwt_v1_h)], cwd=root, env=env)
    run_cmd([str(stage1), "export-h", "--profile=freestanding", str(pwt_v1_1_fmx), "-o", str(pwt_v1_1_h)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(pwt_v1_fmx), "-o", str(pwt_v1_rs)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(pwt_v1_1_fmx), "-o", str(pwt_v1_1_rs)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-fmxi", str(pwt_v1_fmx), "-o", str(pwt_v1_fmxi)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-fmxi", str(pwt_v1_1_fmx), "-o", str(pwt_v1_1_fmxi)], cwd=root, env=env)

    h1_txt = pwt_v1_h.read_text(encoding="utf-8")
    h11_txt = pwt_v1_1_h.read_text(encoding="utf-8")
    for required in (
        "typedef struct FmxPwtHeader",
        "typedef FmxPwtHeader fermix_pwt_header_t;",
        "FMX_PWT_HASH_meter_Meter",
        "fmx_pwt_call_meter_Meter_value",
        "fmx_pwt_meter_Meter_for_Gauge",
    ):
        if required not in h1_txt or required not in h11_txt:
            raise AssertionError(f"PWT header missing {required!r}")
    if "fmx_pwt_default_meter_Meter_bonus" not in h11_txt:
        raise AssertionError("PWT v1.1 header missing default fallback thunk for appended slot")

    # Verify identical interface_hash across v1.0 and v1.1
    m0 = re.search(r"FMX_PWT_HASH_meter_Meter\s+(\{[^}]+\})", h1_txt)
    m1 = re.search(r"FMX_PWT_HASH_meter_Meter\s+(\{[^}]+\})", h11_txt)
    if not m0 or not m1 or m0.group(1) != m1.group(1):
        raise AssertionError(f"PWT interface_hash drift between v1.0 and v1.1: {m0} vs {m1}")

    pwt_check_c = pwt_dir / "pwt_layout_check.c"
    pwt_check_c.write_text('#include "meter_v1_1.h"\nint pwt_ok(void) { return (int)sizeof(FmxPwtHeader); }\n', encoding="utf-8")
    for std_flag in ("-std=c23", "-std=c99", "-std=c89"):
        run_cmd(
            [cc, std_flag, "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror",
             f"-I{pwt_dir}", "-c", str(pwt_check_c), "-o", str(pwt_dir / f"pwt_{std_flag[5:]}.o")],
            cwd=root,
            env=env,
        )
    if m32_status == "PASS (-m32)":
        run_cmd(
            [cc, "-m32", "-std=c23", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror",
             f"-I{pwt_dir}", "-c", str(pwt_check_c), "-o", str(pwt_dir / "pwt_ilp32.o")],
            cwd=root,
            env=env,
        )
    rustc_bin = shutil.which("rustc")
    if rustc_bin:
        run_cmd(
            [rustc_bin, "--edition", "2024", "--crate-type", "lib", "-D", "warnings",
             str(pwt_v1_1_rs), "-o", str(pwt_dir / "libmeter_v1_1.rlib")],
            cwd=root,
            env=env,
        )

    # Explicit @export Resilient Generics via VWT Dictionaries (FmxGenericBufHandle + E6001 @flatten guard)
    gen_dir = abi_dir / "resilient_generics_contract"
    gen_dir.mkdir(parents=True, exist_ok=True)
    gen_fmx = root / "examples" / "resilient_abi_upgrade" / "generic_vec_lib.fmx"
    gen_h = gen_dir / "generic_vec_lib.h"
    gen_rs = gen_dir / "generic_vec_lib.rs"
    gen_fmxi = gen_dir / "generic_vec_lib.fmxi"
    gen_c = gen_dir / "generic_vec_lib.c"

    run_cmd([str(stage1), "check", str(gen_fmx)], cwd=root, env=env)
    run_cmd([str(stage1), "export-h", "--profile=freestanding", str(gen_fmx), "-o", str(gen_h)], cwd=root, env=env)
    run_cmd([str(stage1), "bindgen-rust", str(gen_fmx), "-o", str(gen_rs)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-fmxi", str(gen_fmx), "-o", str(gen_fmxi)], cwd=root, env=env)
    run_cmd([str(stage1), "emit", "--profile=freestanding", str(gen_fmx), str(gen_c)], cwd=root, env=env)

    gh_txt = gen_h.read_text(encoding="utf-8")
    for req in (
        "FERMIX_GENERIC_BUF_HANDLE_DEFINED",
        "typedef FmxGenericBufHandle fermix_generic_buf_t;",
        "fmx_vwt_stride",
        "fmx_gbuf_elem_offset",
        "fmx_gbuf_get",
        "fmx_gbuf_push_take",
        "fmx_gbuf_drop_all",
        "const fermix_vwt_t *T_vwt",
        "#if (defined(__SIZEOF_POINTER__) && __SIZEOF_POINTER__ == 4) || defined(__ILP32__) || defined(_ILP32) || (defined(_WIN32) && !defined(_WIN64))",
        "typedef struct FmxGenericBufHandle { void *ptr; uint32_t _pad; /* ILP32 pad: initialize to 0U */ uint64_t len; uint64_t cap; } FmxGenericBufHandle;",
        "typedef struct FmxGenericBufHandle { void *ptr; uint64_t len; uint64_t cap; } FmxGenericBufHandle;",
        '_Static_assert(sizeof(FmxGenericBufHandle) == 24, "size");',
        '_Static_assert(offsetof(FmxGenericBufHandle, ptr) == 0, "ptr");',
        '_Static_assert(offsetof(FmxGenericBufHandle, len) == 8, "len");',
        '_Static_assert(offsetof(FmxGenericBufHandle, cap) == 16, "cap");',
        '_Static_assert(offsetof(FmxGenericBufHandle, _pad) == 4, "_pad");',
    ):
        if req not in gh_txt:
            raise AssertionError(f"Resilient generic header missing {req!r}")

    gen_rs_txt = gen_rs.read_text(encoding="utf-8")
    if (
        '#[cfg(target_pointer_width = "32")] pub _pad: u32' not in gen_rs_txt
        or "pub struct FmxGenericBufHandle { pub ptr: *mut c_void, "
        not in gen_rs_txt
    ):
        raise AssertionError(f"Resilient generic Rust bindings missing ILP32 _pad cfg:\n{gen_rs_txt}")

    gfmxi_txt = gen_fmxi.read_text(encoding="utf-8")
    if "vwt_dict(T: const fermix_vwt_t *)" not in gfmxi_txt or "vec_elem_stride__u64" in gfmxi_txt:
        raise AssertionError(f"Unexpected resilient generic .fmxi output:\n{gfmxi_txt}")

    gen_chk_c = gen_dir / "gen_layout_check.c"
    gen_chk_c.write_text(
        '#include "generic_vec_lib.h"\n'
        '#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L\n'
        '_Static_assert(sizeof(FmxGenericBufHandle) == 24, "FmxGenericBufHandle size == 24");\n'
        '_Static_assert(offsetof(FmxGenericBufHandle, ptr) == 0, "ptr offset == 0");\n'
        '_Static_assert(offsetof(FmxGenericBufHandle, len) == 8, "len offset == 8");\n'
        '_Static_assert(offsetof(FmxGenericBufHandle, cap) == 16, "cap offset == 16");\n'
        '#if (defined(__SIZEOF_POINTER__) && __SIZEOF_POINTER__ == 4) || defined(__ILP32__) || defined(_ILP32) || (defined(_WIN32) && !defined(_WIN64))\n'
        '_Static_assert(offsetof(FmxGenericBufHandle, _pad) == 4, "_pad offset == 4");\n'
        '#endif\n'
        '#endif\n'
        'int gen_ok(void) { return (int)sizeof(FmxGenericBufHandle); }\n',
        encoding="utf-8",
    )
    for std_flag in ("-std=c23", "-std=c99", "-std=c89"):
        run_cmd(
            [cc, std_flag, "-ffreestanding", "-Wall", "-Wextra", "-Werror",
             f"-I{gen_dir}", "-c", str(gen_chk_c), "-o", str(gen_dir / f"gen_{std_flag[5:]}.o")],
            cwd=root, env=env,
        )
    run_cmd([cc, "-std=c23", "-ffreestanding", "-Wall", "-Wextra", "-Werror", "-c", str(gen_c), "-o", str(gen_dir / "gen_lib.o")], cwd=root, env=env)
    if m32_status.startswith("PASS"):
        run_cmd(
            [cc, "-m32", "-std=c23", "-ffreestanding", "-Wall", "-Wextra", "-Werror",
             f"-I{gen_dir}", "-c", str(gen_chk_c), "-o", str(gen_dir / "gen_ilp32.o")],
            cwd=root, env=env,
        )
    rustc_bin = shutil.which("rustc")
    if rustc_bin:
        run_cmd(
            [rustc_bin, "--edition=2021", "--crate-type=rlib", "-D", "warnings",
             str(gen_rs), "-o", str(gen_dir / "libgeneric_vec_lib.rlib")],
            cwd=root, env=env,
        )

    # Negative @flatten + ABI-erased resilient generic E6001 checks + positive monomorphized @flatten check
    for fname, body in (
        (
            "neg_flatten_export_c_gen.fmx",
            'module nf1;\n@flatten\nexport "C" fn f[T](x: i64) -> i64 { return x + 1; }\n',
        ),
        (
            "neg_flatten_at_export_gen.fmx",
            "module nf2;\n@flatten\n@export\nfn f[T](x: i64) -> i64 { return x + 1; }\n",
        ),
        (
            "neg_flatten_calls_export_gen.fmx",
            'module nf3;\nexport "C" fn exp_g[T](x: i64) -> i64 { return x + 1; }\n@flatten\nfn caller(x: i64) -> i64 { return exp_g.[i64](x); }\n',
        ),
    ):
        nf = gen_dir / fname
        nf.write_text(body, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or "E6001" not in out_all:
            raise AssertionError(f"Expected E6001 for {fname}, got rc={proc.returncode}: {out_all!r}")

    pos_flat_mono = gen_dir / "pos_flatten_mono_gen.fmx"
    pos_flat_mono.write_text(
        "module pf1;\n"
        "fn mono_add[T](x: T, y: T) -> T { return x + y; }\n"
        "@flatten\n"
        "fn caller(a: i64, b: i64) -> i64 { return mono_add.[i64](a, b); }\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_flat_mono)], cwd=root, env=env)

    print(
        f"[PASS] stage1 ABI v1.0 RC + Monotonic-Prefix PWT + Resilient Generics VWT (export-h C89/C99/C23 freestanding, bindgen-rust, .fmxi, E6001 @flatten guard, LP64 + ILP32={m32_status})"
    )


def verify_native_asm_and_bare_metal(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify native @asm under raw(Asm), @section/@align/@interrupt, and @atomic_* (#32)."""
    bm_dir = work / "native_asm_bare_metal"
    bm_dir.mkdir(parents=True, exist_ok=True)

    test_src = root / "bootstrap/stage1/tests/test_native_asm_and_bare_metal.fmx"
    out_c = bm_dir / "test_native_asm_and_bare_metal.c"
    run_cmd([str(stage1), "emit", str(test_src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")

    for expected in (
        '__asm__ __volatile__("nop");',
        '__asm__ __volatile__("pause");',
        '__asm__ __volatile__("add %1, %0"',
        '__asm__ __volatile__("rdtsc"',
        '__attribute__((section(".text.boot")))',
        "__attribute__((aligned(64)))",
        "__attribute__((aligned(32)))",
        "__attribute__((aligned(16)))",
        "FMX_INTERRUPT",
        "__atomic_thread_fence(__ATOMIC_SEQ_CST)",
        "__atomic_store_n(",
        "__ATOMIC_RELEASE",
        "__atomic_fetch_add(",
        "__ATOMIC_ACQ_REL",
        "__atomic_load_n(",
        "__ATOMIC_ACQUIRE",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected bare-metal/asm C23 lowering missing: {expected!r}")

    # Compile & run positive runtime test (ASan+UBSan on POSIX, strict C23 on Windows).
    san_flags = (
        ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        if os.name != "nt"
        else []
    )
    run_bin = bm_dir / f"test_native_asm_and_bare_metal{exe_suffix}"
    run_cmd(
        [
            cc,
            "-std=c23",
            "-O1",
            "-g",
            "-fwrapv",
            *san_flags,
            "-Wall",
            "-Wextra",
            "-Werror",
            str(out_c),
            "-o",
            str(run_bin),
        ],
        cwd=root,
        env=env,
        expect_success=True,
    )
    proc = run_cmd([str(run_bin)], cwd=root, env=env, expect_success=True)
    if "native_asm_and_bare_metal_passed" not in proc.stdout:
        raise RuntimeError(f"Unexpected stdout from native asm/bare-metal test: {proc.stdout!r}")

    # Freestanding C99 & C89 syntax + codegen check (-ffreestanding -c).
    fs_fmx = bm_dir / "freestanding_asm_atomic.fmx"
    fs_fmx.write_text(
        """module freestanding_asm_atomic;

@align(64)
pub struct CpuSlot {
    ticks: u64,
    flags: u64,
}

@section(".text.boot")
@align(16)
export "C" fn fs_boot_tick(inout slot: CpuSlot, delta: u64) -> u64 using (Asm, Mem) {
    var acc: u64 = slot.ticks;
    raw(Asm) {
        @asm("nop");
        @asm("add %1, %0", inout("+r", acc), in("r", delta), clobber("cc"));
    }
    @atomic_fence(SeqCst);
    var prev: u64 = 0;
    var cur: u64 = 0;
    raw(Mem) {
        @atomic_store(@ptr_mut(slot.ticks), acc, Release);
        prev = @atomic_fetch_add(@ptr_mut(slot.flags), 1, AcqRel);
        cur = @atomic_load(@ptr_of(slot.ticks), Acquire);
    }
    return cur + prev;
}

@interrupt
export "C" fn fs_irq_stub() using (Asm) {
    raw(Asm) {
        @asm("nop");
    }
}
""",
        encoding="utf-8",
    )
    for c_std in ("c99", "c89"):
        fs_c = bm_dir / f"fs_asm_{c_std}.c"
        run_cmd(
            [
                str(stage1),
                "emit",
                "--profile=freestanding",
                f"--c-std={c_std}",
                str(fs_fmx),
                str(fs_c),
            ],
            cwd=root,
            env=env,
            expect_success=True,
        )
        run_cmd(
            [
                cc,
                f"-std={c_std}",
                "-pedantic",
                "-ffreestanding",
                "-fno-builtin",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(fs_c),
                "-o",
                str(bm_dir / f"fs_asm_{c_std}.o"),
            ],
            cwd=root,
            env=env,
            expect_success=True,
        )

    # Negative checker tests for @asm, raw(Asm), out() immutability, @align, and @atomic_*.
    neg_cases: tuple[tuple[str, str, str], ...] = (
        (
            "asm_outside_raw",
            "E2007",
            (
                "module neg_asm1;\n"
                "fn bad() using (Asm) {\n"
                '    @asm("nop");\n'
                "}\n"
            ),
        ),
        (
            "raw_asm_without_using",
            "E2007",
            (
                "module neg_asm2;\n"
                "fn bad() {\n"
                "    raw(Asm) {\n"
                '        @asm("nop");\n'
                "    }\n"
                "}\n"
            ),
        ),
        (
            "asm_out_immutable_let",
            "E1008",
            (
                "module neg_asm3;\n"
                "fn bad() using (Asm) {\n"
                "    let dst: u64 = 0;\n"
                "    raw(Asm) {\n"
                '        @asm("xor %0, %0", out("=r", dst));\n'
                "    }\n"
                "}\n"
            ),
        ),
        (
            "align_not_power_of_two",
            "E3003",
            (
                "module neg_align1;\n"
                "@align(3)\n"
                "struct BadAlign { x: u64 }\n"
            ),
        ),
        (
            "atomic_invalid_order",
            "E1006",
            (
                "module neg_atomic1;\n"
                "fn bad() {\n"
                "    @atomic_fence(BogusOrder);\n"
                "}\n"
            ),
        ),
    )
    for name, expected_code, code in neg_cases:
        nf = bm_dir / f"{name}.fmx"
        df = bm_dir / f"{name}.diag"
        nf.write_text(code, encoding="utf-8")
        res = run_cmd(
            [str(stage1), "check", str(nf), str(df)],
            cwd=root,
            env=env,
            expect_success=False,
        )
        if res.returncode == 0:
            raise RuntimeError(f"Expected {expected_code} rejection for {name}, got exit 0")
        diag = df.read_text(encoding="utf-8") if df.is_file() else (res.stdout + res.stderr)
        if expected_code not in diag:
            raise RuntimeError(f"Expected {expected_code} for {name}, got:\n{diag}")

    print("[PASS] stage1 native @asm under raw(Asm), @section/@align/@interrupt, and @atomic_* (#32)")


def verify_os_primitives_p1_and_lib_headers(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify P1 bare-metal OS primitives (#77) and `emit --lib` header fixes."""
    p1_dir = work / "os_primitives_p1"
    p1_dir.mkdir(parents=True, exist_ok=True)

    # 1. Standalone executable (C23, C99, C89)
    src_p1 = root / "bootstrap/stage1/tests/test_os_primitives_p1.fmx"
    run_cmd([str(stage1), "check", str(src_p1)], cwd=root, env=env)
    for c_std in ("c23", "c99", "c89"):
        out_c = p1_dir / f"test_p1_{c_std}.c"
        out_bin = p1_dir / f"test_p1_{c_std}{exe_suffix}"
        run_cmd([str(stage1), "emit", f"--c-std={c_std}", str(src_p1), str(out_c)], cwd=root, env=env)
        cflags = [cc, f"-std={c_std}", "-O2", "-Wall", "-Wextra", str(out_c), "-o", str(out_bin)]
        if c_std != "c89":
            cflags.insert(4, "-Werror")
        run_cmd(cflags, cwd=root, env=env)
        res = run_cmd([str(out_bin)], cwd=root, env=env)
        if "os_primitives_p1_passed" not in res.stdout:
            raise RuntimeError(f"test_os_primitives_p1 ({c_std}) unexpected stdout: {res.stdout!r}")

    # 2. `emit --lib` header + C23 host linking (`FmxClosure`, `type` aliases, `@packed`, `extern "C" static`)
    lib_src = root / "bootstrap/stage1/tests/test_os_primitives_p1_lib.fmx"
    lib_prefix = p1_dir / "p1_lib"
    run_cmd([str(stage1), "check", str(lib_src)], cwd=root, env=env)
    run_cmd([str(stage1), "emit", "--lib", str(lib_src), str(lib_prefix)], cwd=root, env=env)
    lib_h = p1_dir / "p1_lib.h"
    lib_c = p1_dir / "p1_lib.c"
    h_text = lib_h.read_text(encoding="utf-8")
    c_text = lib_c.read_text(encoding="utf-8")
    for expected in (
        "typedef void (*FmxClosureFn)(void);",
        "typedef struct { FmxClosureFn fn; void *env; } FmxClosure;",
        "typedef uint64_t PhysAddr;",
        "typedef FmxClosure TransformFn;",
        "typedef PackedDesc* PackedDescPtr;",
        "FMX_PACKED",
        "extern uint64_t g_lib_ticks;",
    ):
        if expected not in h_text:
            raise RuntimeError(f"p1_lib.h missing expected declaration: {expected!r}")
    if "ScratchBytes" in h_text:
        raise RuntimeError("p1_lib.h leaked unexported type alias 'ScratchBytes'")
    if "typedef uint8_t ScratchBytes[8];" not in c_text:
        raise RuntimeError("p1_lib.c missing internal type alias 'ScratchBytes'")

    host_c = p1_dir / "p1_host.c"
    host_c.write_text(
        r"""#include <stdalign.h>
#include <stdint.h>
#include <stdio.h>
#include "p1_lib.h"

_Static_assert(sizeof(PackedDesc) == 11, "PackedDesc must be 11 bytes");
_Static_assert(alignof(PackedDesc) == 1, "PackedDesc align must be 1");
_Static_assert(offsetof(PackedDesc, addr) == 1, "PackedDesc.addr offset must be 1");
_Static_assert(offsetof(PackedDesc, flags) == 9, "PackedDesc.flags offset must be 9");

uint8_t __test_kernel_start[16] = {0};
uint32_t g_ext_hw_reg = 0;

static int64_t double_cb(void *env, int64_t x) {
    (void)env;
    return x * 2;
}

int main(void) {
    if (lib_packed_layout_ok() != 0) return 1;
    if (lib_touch_statics(21u) != 42u) return 2;
    if (g_ext_hw_reg != 21u || g_lib_ticks != 21u) return 3;
    if (lib_run_lifted_closure(10, 32) != 42) return 4;
    TransformFn cb = { (FmxClosureFn)double_cb, NULL };
    if (lib_apply_direct_cb(21, cb) != 42) return 5;
    PackedDesc d = { 0x7Fu, (PhysAddr)0x1000u, 0x0003u };
    uint16_t old_f = lib_update_desc_flags(&d, 0x00AAu);
    if (old_f != 0x0003u || d.flags != 0x00AAu) return 6;
    PackedDescPtr dp = lib_identity_ptr(&d);
    if (dp != &d) return 7;
    printf("p1_lib_host_passed\n");
    return 0;
}
""",
        encoding="utf-8",
    )
    host_bin = p1_dir / f"p1_host{exe_suffix}"
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{p1_dir}", str(lib_c), str(host_c), "-o", str(host_bin)], cwd=root, env=env)
    host_res = run_cmd([str(host_bin)], cwd=root, env=env)
    if "p1_lib_host_passed" not in host_res.stdout:
        raise RuntimeError(f"p1_host unexpected stdout: {host_res.stdout!r}")

    # 3. Negative diagnostics: `static var` outside `raw(Mem)` -> E2007; `@packed(1)` -> E1006
    bad_sv = p1_dir / "bad_static_var.fmx"
    bad_sv.write_text(
        "module bad_static_var;\nstatic var g_val: u64 = 0;\nfn pure_bad() -> u64 { return g_val; }\n",
        encoding="utf-8",
    )
    sv_res = subprocess.run([str(stage1), "check", str(bad_sv)], cwd=str(root), env=env, capture_output=True, text=True)
    if sv_res.returncode == 0 or "E2007" not in (sv_res.stdout + sv_res.stderr):
        raise RuntimeError(f"expected E2007 for static var outside raw(Mem), got rc={sv_res.returncode}: {sv_res.stderr!r}")

    bad_pk = p1_dir / "bad_packed.fmx"
    bad_pk.write_text(
        "module bad_packed;\n@packed(1)\nstruct Bad { a: u8 }\n",
        encoding="utf-8",
    )
    pk_res = subprocess.run([str(stage1), "check", str(bad_pk)], cwd=str(root), env=env, capture_output=True, text=True)
    if pk_res.returncode == 0 or "E1006" not in (pk_res.stdout + pk_res.stderr):
        raise RuntimeError(f"expected E1006 for @packed(1), got rc={pk_res.returncode}: {pk_res.stderr!r}")

    print("[PASS] stage1 P1 bare-metal OS primitives (static var, extern static, @packed, @offset_of, @alignof) & --lib header fixes")


def verify_naked_global_asm_and_imm(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify #77 P1b + P2a: @naked, @global_asm, multiline \\\\ asm literals, and @asm 'i'/'N' immediates."""
    d = work / "naked_global_asm_imm"
    d.mkdir(parents=True, exist_ok=True)

    # 1. Positive check + freestanding C emit
    src_fmx = root / "bootstrap/stage1/tests/test_naked_global_asm_imm.fmx"
    run_cmd([str(stage1), "check", str(src_fmx)], cwd=root, env=env, expect_success=True)
    out_c = d / "test_naked_global_asm_imm.c"
    run_cmd(
        [str(stage1), "emit", "--profile=freestanding", str(src_fmx), str(out_c)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    emitted = out_c.read_text(encoding="utf-8")
    for expected in (
        "#define FMX_NAKED __attribute__((naked))",
        "FMX_NAKED void fmx_context_switch(",
        "FMX_MAYBE_UNUSED uint64_t* old_rsp",
        '__asm__ __volatile__("mov %rsp, (%rdi)\\nmov %rsi, %rsp\\nret");',
        '__asm__(".text\\n.globl fmx_gasm_nop_stub\\nfmx_gasm_nop_stub:\\nnop\\nret");',
        '__asm__(".text\\n.globl fmx_gasm_raw_stub\\nfmx_gasm_raw_stub:\\nret\\n");',
        '__asm__(".text\\n.globl fmx_gasm_comptime_stub\\nfmx_gasm_comptime_stub:\\nnop\\nret");',
        '"N"(128)',
        '"N"(33)',
        '"i"(19), "i"(4)',
        '"i"(3221225600)',
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected P1b/P2a lowering missing: {expected!r}")

    # 2. On x86_64 hosts, verify GCC -c compilation across C23 (-O2) and C99 (-O0)
    #    plus an end-to-end runtime execution test on POSIX x86_64.
    arch = platform.machine().lower()
    if arch in ("x86_64", "amd64"):
        obj_c23 = d / "test_p1b_c23.o"
        obj_c99 = d / "test_p1b_c99.o"
        run_cmd(
            [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(out_c), "-o", str(obj_c23)],
            cwd=root,
            env=env,
        )
        run_cmd(
            [cc, "-std=c99", "-O0", "-Wall", "-Wextra", "-Werror", "-c", str(out_c), "-o", str(obj_c99)],
            cwd=root,
            env=env,
        )
        if os.name != "nt":
            exec_fmx = d / "exec_p1b.fmx"
            exec_fmx.write_text(
                r"""module exec_p1b;

const BASE_IMM: i64 = 30;
const EXTRA_IMM: i64 = 12;

@global_asm(
    \\.text
    \\.globl fmx_gasm_ret_7
    \\fmx_gasm_ret_7:
    \\mov $7, %eax
    \\ret
);

extern "C" fn fmx_gasm_ret_7() -> i32;

@naked
export "C" fn fmx_naked_ret_35() -> i32 using (Asm) {
    raw(Asm) {
        @asm(
            \\mov $35, %eax
            \\ret
        );
    }
}

fn add_imm(x: i64) -> i64 using (Asm) {
    var acc: i64 = x;
    raw(Asm) {
        @asm(
            \\add %1, %0
            \\add %2, %0
            ,
            inout("+r", acc),
            in("i", BASE_IMM),
            in("i", EXTRA_IMM)
        );
    }
    return acc;
}

fn main() -> i32 using (FFI, Asm, IO) {
    let a: i32 = fmx_gasm_ret_7();
    let b: i32 = fmx_naked_ret_35();
    if a + b != 42 {
        return 1;
    }
    if add_imm(100) != 142 {
        return 2;
    }
    @print("p1b_p2a_exec_passed");
    return 0;
}
""",
                encoding="utf-8",
            )
            exec_c = d / "exec_p1b.c"
            exec_bin = d / f"exec_p1b{exe_suffix}"
            run_cmd([str(stage1), "check", str(exec_fmx)], cwd=root, env=env, expect_success=True)
            run_cmd([str(stage1), "emit", str(exec_fmx), str(exec_c)], cwd=root, env=env, expect_success=True)
            run_cmd(
                [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(exec_c), "-o", str(exec_bin)],
                cwd=root,
                env=env,
            )
            exec_res = run_cmd([str(exec_bin)], cwd=root, env=env)
            if "p1b_p2a_exec_passed" not in exec_res.stdout:
                raise RuntimeError(f"exec_p1b unexpected stdout: {exec_res.stdout!r}")

    # 3. Negative `fermix1 check` diagnostics (including line-numbered checks)
    neg_cases: list[tuple[str, str, str]] = [
        (
            "bad_naked_no_using.fmx",
            "module bad1;\n@naked\nfn f() {\n    raw(Asm) { @asm(\"ret\"); }\n}\n",
            "E2007",
        ),
        (
            "bad_naked_local_var.fmx",
            "module bad2;\n@naked\nfn f() using (Asm) {\n    var x: i64 = 1;\n    raw(Asm) { @asm(\"ret\"); }\n}\n",
            "E1006",
        ),
        (
            "bad_naked_return.fmx",
            "module bad3;\n@naked\nfn f() -> i64 using (Asm) {\n    raw(Asm) { @asm(\"ret\"); }\n    return 0;\n}\n",
            "E1006",
        ),
        (
            "bad_naked_empty.fmx",
            "module bad4;\n@naked\nfn f() using (Asm) {\n}\n",
            "E1006",
        ),
        (
            "bad_naked_arg.fmx",
            "module bad5;\n@naked(1)\nfn f() using (Asm) {\n    raw(Asm) { @asm(\"ret\"); }\n}\n",
            "E1006",
        ),
        (
            "bad_naked_struct.fmx",
            "module bad6;\n@naked\nstruct S { x: u8 }\n",
            "E1006",
        ),
        (
            "bad_global_asm_in_fn.fmx",
            "module bad7;\nfn f() using (Asm) {\n    raw(Asm) { @global_asm(\"nop\"); }\n}\n",
            "E1006",
        ),
        (
            "bad_global_asm_operands.fmx",
            "module bad8;\n@global_asm(\"nop\", clobber(\"memory\"));\n",
            "E1006",
        ),
        (
            "bad_imm_runtime.fmx",
            "module bad9;\nfn f(x: u8) using (Asm) {\n    raw(Asm) { @asm(\"nop\", in(\"i\", x)); }\n}\n",
            "E1006",
        ),
        (
            "bad_imm_n_range.fmx",
            "module bad10;\nconst COM1: u16 = 0x3F8;\nfn f(v: u8) using (Asm) {\n    raw(Asm) { @asm(\"outb %0, %1\", in(\"a\", v), in(\"N\", COM1)); }\n}\n",
            "E3003",
        ),
        (
            "bad_imm_out.fmx",
            "module bad11;\nfn f() using (Asm) {\n    var x: i64 = 0;\n    raw(Asm) { @asm(\"nop\", out(\"i\", x)); }\n}\n",
            "E1006",
        ),
    ]
    for fname, body, expected_code in neg_cases:
        nf = d / fname
        nf.write_text(body, encoding="utf-8")
        res = subprocess.run([str(stage1), "check", str(nf)], cwd=str(root), env=env, capture_output=True, text=True)
        combined = res.stdout + res.stderr
        if res.returncode == 0 or expected_code not in combined:
            raise RuntimeError(f"{fname}: expected {expected_code}, got rc={res.returncode}: {combined!r}")
        if fname in ("bad_naked_local_var.fmx", "bad_naked_return.fmx") and "line " not in combined:
            raise RuntimeError(f"{fname}: expected line-numbered diagnostic, got: {combined!r}")

    print("[PASS] stage1 #77 P1b+P2a (@naked, @global_asm, multiline \\\\ asm literals, @asm 'i'/'N' immediates)")


def verify_bare_metal_errdefer_abi(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify #77 P2b/P3 primitives: errdefer, ms_abi/efiapi, @embed_bytes, @used/@weak/@link_name."""
    d = work / "issue77_p2b_p3"
    d.mkdir(parents=True, exist_ok=True)
    src_fmx = root / "bootstrap/stage1/tests/test_bare_metal_errdefer_abi.fmx"

    # 1. Clean check
    run_cmd([str(stage1), "check", str(src_fmx)], cwd=root, env=env)

    # 2. Emit C23 and inspect emitted macros/attributes/static const uint8_t
    out_c23 = d / "test_bare_metal_errdefer_abi.c"
    run_cmd([str(stage1), "emit", str(src_fmx), str(out_c23)], cwd=root, env=env)
    c_text = out_c23.read_text(encoding="utf-8")
    for expected in [
        "#define FMX_MS_ABI __attribute__((ms_abi))",
        "#define FMX_USED __attribute__((used))",
        "#define FMX_WEAK __attribute__((weak))",
        "#define FMX_LINK_NAME(sym) __asm__(sym)",
        "FMX_MS_ABI int64_t ms_abi_helper(",
        "FMX_MS_ABI int64_t ms_abi_exported(",
        "FMX_MS_ABI int64_t efi_entry_stub(",
        "FMX_USED const uint8_t EMBED_FIXTURE[] = { 70, 77, 88, 0, 222, 173, 190, 239 };",
        "FMX_WEAK int64_t weak_hook_fn(",
        'FMX_LINK_NAME("fmx_custom_linked_fn")',
        'FMX_LINK_NAME("fmx_custom_linked_var")',
    ]:
        if expected not in c_text:
            raise RuntimeError(f"#77 P2b/P3 emitted C missing expected snippet: {expected}")

    # 3. Compile & run C23 with -Wall -Wextra -Werror
    exe = d / f"test_bare_metal_errdefer_abi{exe_suffix}"
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(out_c23), "-o", str(exe)], cwd=root, env=env)
    run_cmd([str(exe)], cwd=root, env=env)

    # 4. Verify linker symbols via nm if available
    nm_bin = shutil.which("nm")
    if nm_bin:
        nm_proc = subprocess.run([nm_bin, str(exe)], cwd=root, env=env, capture_output=True, text=True, check=True)
        nm_out = nm_proc.stdout
        for sym in ["fmx_custom_linked_fn", "fmx_custom_linked_var", "weak_hook_fn", "g_weak_counter", "EMBED_FIXTURE"]:
            if sym not in nm_out:
                raise RuntimeError(f"#77 P2b/P3 nm output missing symbol `{sym}`")

    # 5. Verify C99, C89, and freestanding compilation
    cstd_bin = d / "cstd_fixture.bin"
    cstd_bin.write_bytes(b"\xDE\xAD\xBE\xEF")
    cstd_fmx = d / "cstd_attrs.fmx"
    cstd_fmx.write_text(
        """module cstd_attrs;
@calling_conv("ms_abi")
fn ms_helper(a: i64, b: i64) -> i64 { return a + b; }
@calling_conv("ms_abi")
export "C" fn ms_export(x: i64) -> i64 { return x * 2; }
export "efiapi" fn efi_export(x: i64) -> i64 { return x + 1; }
extern "efiapi" fn efi_ext(x: i64) -> i64;
@used
const EMBED_CSTD: [u8] = @embed_bytes("cstd_fixture.bin");
@weak
fn weak_cstd_fn(x: i64) -> i64 { return x; }
@used
@link_name("fmx_cstd_sym")
fn linked_cstd_fn(x: i64) -> i64 { return ms_helper(x, weak_cstd_fn(x)) + (EMBED_CSTD[0] as i64); }
""",
        encoding="utf-8",
    )
    for c_std in ("c99", "c89"):
        out_std = d / f"test_issue77_{c_std}.c"
        run_cmd([str(stage1), "emit", f"--c-std={c_std}", str(cstd_fmx), str(out_std)], cwd=root, env=env)
        obj_std = d / f"test_issue77_{c_std}.o"
        run_cmd([cc, f"-std={c_std}", "-Wall", "-Wextra", "-Werror", "-c", str(out_std), "-o", str(obj_std)], cwd=root, env=env)

    out_fs = d / "test_issue77_fs.c"
    run_cmd([str(stage1), "emit", "--profile=freestanding", str(src_fmx), str(out_fs)], cwd=root, env=env)
    obj_fs = d / "test_issue77_fs.o"
    run_cmd([cc, "-std=c23", "-ffreestanding", "-Wall", "-Wextra", "-Werror", "-c", str(out_fs), "-o", str(obj_fs)], cwd=root, env=env)

    # 6. Verify `extern "efiapi" fn`, `@calling_conv("ms_abi") extern "C" fn`, and `@link_name` on extern fn
    ext_fmx = d / "ext_abi_link.fmx"
    ext_fmx.write_text(
        """module ext_abi_link;
@calling_conv("ms_abi")
extern "C" fn ext_ms_add(a: i64, b: i64) -> i64;
extern "efiapi" fn ext_efi_xor(a: i64, b: i64) -> i64;
@link_name("c_real_mul")
extern "C" fn fmx_mul_alias(a: i64, b: i64) -> i64;

fn main() -> i32 using (FFI) {
    if ext_ms_add(10, 32) != 42 { return 1; }
    if ext_efi_xor(0xAA, 0x55) != 0xFF { return 2; }
    if fmx_mul_alias(6, 7) != 42 { return 3; }
    return 0;
}
""",
        encoding="utf-8",
    )
    ext_c_helper = d / "ext_helper.c"
    ext_c_helper.write_text(
        """#include <stdint.h>
__attribute__((ms_abi)) int64_t ext_ms_add(int64_t a, int64_t b) { return a + b; }
__attribute__((ms_abi)) int64_t ext_efi_xor(int64_t a, int64_t b) { return a ^ b; }
int64_t c_real_mul(int64_t a, int64_t b) { return a * b; }
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(ext_fmx)], cwd=root, env=env)
    ext_out_c = d / "ext_abi_link.c"
    run_cmd([str(stage1), "emit", str(ext_fmx), str(ext_out_c)], cwd=root, env=env)
    ext_exe = d / f"ext_abi_link{exe_suffix}"
    run_cmd([cc, "-std=c23", "-Wall", "-Wextra", "-Werror", str(ext_out_c), str(ext_c_helper), "-o", str(ext_exe)], cwd=root, env=env)
    run_cmd([str(ext_exe)], cwd=root, env=env)

    # 7. Negative diagnostics (all must fail with line-numbered diagnostics)
    neg_cases = [
        ("neg_errdefer_nonfallible.fmx", "module n1;\nfn f() -> i64 {\n    errdefer { let x: i64 = 1; }\n    return 0;\n}\n", "E1006"),
        ("neg_unknown_cc.fmx", 'module n2;\n@calling_conv("bogus_abi")\nfn f() -> i64 { return 0; }\n', "E1006"),
        ("neg_embed_traversal.fmx", 'module n3;\nconst B: [u8] = @embed_bytes("../escape.bin");\nfn main() -> i32 { return 0; }\n', "E3004"),
        ("neg_embed_abs.fmx", 'module n4;\nconst B: [u8] = @embed_bytes("/etc/passwd");\nfn main() -> i32 { return 0; }\n', "E3004"),
        ("neg_embed_missing.fmx", 'module n5;\nconst B: [u8] = @embed_bytes("definitely_missing_77.bin");\nfn main() -> i32 { return 0; }\n', "E3004"),
        ("neg_used_args.fmx", "module n6;\n@used(1)\nfn f() -> i64 { return 0; }\n", "E1006"),
        ("neg_weak_args.fmx", "module n7;\n@weak(1)\nfn f() -> i64 { return 0; }\n", "E1006"),
        ("neg_link_name_empty.fmx", 'module n8;\n@link_name("")\nfn f() -> i64 { return 0; }\n', "E1006"),
    ]
    for fname, code, code_id in neg_cases:
        nf = d / fname
        nf.write_text(code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or code_id not in out_all or "line " not in out_all:
            raise RuntimeError(f"Expected {code_id} line-numbered failure for {fname}, got rc={proc.returncode}: {out_all}")

    # Also verify emit-c rejects traversal and missing file
    for fname in ("neg_embed_traversal.fmx", "neg_embed_missing.fmx"):
        nf = d / fname
        proc = subprocess.run([str(stage1), "emit", str(nf), str(d / "should_fail.c")], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or "E3004" not in out_all:
            raise RuntimeError(f"Expected emit-c E3004 failure for {fname}, got rc={proc.returncode}: {out_all}")

    print("[PASS] stage1 #77 P2b/P3 primitives (errdefer, ms_abi/efiapi, @embed_bytes, @used/@weak/@link_name, 8 negative checks)")


def verify_import_h_safety_contracts(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify `import-h` fail-closed C layout diagnostics, 64-bit macros, and CLI hardening."""
    if not shutil.which("clang"):
        print("[SKIP] host clang is required for import-h safety contracts")
        return

    d = work / "import_h_safety"
    d.mkdir(parents=True, exist_ok=True)
    tmp_dir = d / "tmp"
    tmp_dir.mkdir(exist_ok=True)
    run_env = dict(env)
    run_env["TMPDIR"] = str(tmp_dir)

    def _import(header: Path, out: Path | None = None, cwd: Path = root) -> subprocess.CompletedProcess[str]:
        cmd = [str(stage1), "import-h", str(header)]
        if out is not None:
            cmd.extend(["-o", str(out)])
        return subprocess.run(cmd, cwd=cwd, env=run_env, capture_output=True, text=True, check=False)

    # 1. 64-bit and unsigned integer macros keep accurate widths and values.
    macros_h = d / "macros64.h"
    macros_h.write_text(
        """#include <stdint.h>
#define SMALL_OFF 3
#define NEG_SMALL -2
#define BIG_DEC 3000000000
#define NEG_BIG -3000000000
#define BIG_HEX 0x100000000ULL
#define U32_MAX 4000000000U
#define U64_MAX 0xFFFFFFFFFFFFFFFFULL
""",
        encoding="utf-8",
    )
    macros_out = d / "macros64.fmx"
    proc = _import(macros_h, macros_out)
    if proc.returncode != 0:
        raise RuntimeError(f"import-h macros64 failed: {proc.stdout}\n{proc.stderr}")
    text = macros_out.read_text(encoding="utf-8")
    for expected in (
        "const SMALL_OFF: i32 = 3;",
        "const NEG_SMALL: i32 = -2;",
        "const BIG_DEC: i64 = 3000000000;",
        "const NEG_BIG: i64 = -3000000000;",
        "const BIG_HEX: u64 = 0x100000000;",
        "const U32_MAX: u32 = 4000000000;",
        "const U64_MAX: u64 = 0xFFFFFFFFFFFFFFFF;",
    ):
        if expected not in text:
            raise RuntimeError(f"Missing expected 64-bit macro declaration `{expected}` in:\n{text}")
    run_cmd([str(stage1), "check", str(macros_out)], cwd=root, env=env)

    # 2. Unsupported layouts / types fail closed with clear diagnostics and no output file.
    neg_headers: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        (
            "bitfield.h",
            "struct Flags { unsigned a : 3; unsigned b : 5; };\n",
            ("bitfield",),
        ),
        (
            "packed_attr.h",
            "struct __attribute__((packed)) Packed { char c; int x; };\n",
            ("packed", "attribute"),
        ),
        (
            "aligned_attr.h",
            "struct __attribute__((aligned(16))) Aligned { int x; };\n",
            ("aligned", "attribute"),
        ),
        (
            "pragma_pack.h",
            "#pragma pack(push, 1)\nstruct PackedPragma { char c; int x; };\n#pragma pack(pop)\n",
            ("packed", "attribute"),
        ),
        (
            "union.h",
            "union Value { int i; long l; };\n",
            ("union",),
        ),
        (
            "anon_nested.h",
            "struct Outer { union { int a; int b; }; };\n",
            ("anonymous", "nested", "union"),
        ),
        (
            "flexible.h",
            "struct Flex { int len; unsigned char data[]; };\n",
            ("flexible array",),
        ),
        (
            "unsupported_fp80.h",
            "struct Wide { long double v; };\n",
            ("unsupported c type",),
        ),
        (
            "unsupported_int128_ptr.h",
            "struct Ptr128 { __int128 *p; };\n",
            ("unsupported c type",),
        ),
    )
    for name, source, needles in neg_headers:
        hdr = d / name
        hdr.write_text(source, encoding="utf-8")
        out = d / f"{name}.fmx"
        proc = _import(hdr, out)
        combined = (proc.stdout + proc.stderr).lower()
        if proc.returncode == 0:
            raise RuntimeError(f"Expected fail-closed import-h rejection for {name}, got success:\n{combined}")
        if not any(n in combined for n in needles):
            raise RuntimeError(f"Expected diagnostic {needles} for {name}, got:\n{combined}")
        if out.exists():
            raise RuntimeError(f"import-h must not write output file on fail-closed error for {name}")

    # 3. Input header path starting with `-` is protected by clang `--`.
    dash_dir = d / "dash_cwd"
    dash_dir.mkdir(exist_ok=True)
    dash_hdr = dash_dir / "-dash_api.h"
    dash_hdr.write_text("struct Dash { int v; };\n", encoding="utf-8")
    proc = subprocess.run(
        [str(stage1), "import-h", "--", "./-dash_api.h"],
        cwd=dash_dir,
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or "frozen struct Dash" not in proc.stdout:
        raise RuntimeError(f"Expected dash-prefixed header import success via `--`, got rc={proc.returncode}: {proc.stdout}\n{proc.stderr}")

    print("[PASS] import-h safety contracts (64-bit macros, fail-closed layouts/types, `--` path hardening)")


def verify_abi_gbuf_packed_atomic_guards(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify W2-4: ABI _Static_asserts, fail-closed fmx_gbuf_ok guards, and @packed atomic rejection."""
    d = work / "w2_4_guards"
    d.mkdir(parents=True, exist_ok=True)

    # 1. ABI _Static_asserts + fmx_gbuf_ok capacity/overflow guards
    abi_src = d / "abi_guards.fmx"
    abi_src.write_text(
        """module abi_guards;

pub interface Counter {
    fn get(self) -> u64;
}

export "C" fn identity[T](inout x: T) -> i64 {
    return 0;
}

export "C" fn str_len_abi(s: str) -> usize {
    return 0;
}
""",
        encoding="utf-8",
    )
    abi_h = d / "abi_guards.h"
    run_cmd([str(stage1), "export-h", str(abi_src), "-o", str(abi_h)], cwd=root, env=env)
    h_text = abi_h.read_text(encoding="utf-8")

    required_asserts = [
        'offsetof(fermix_vwt_t, header) == 0',
        'offsetof(fermix_vwt_t, proof_alg) == 16',
        'offsetof(fermix_vwt_t, size) == 24',
        'offsetof(fermix_vwt_t, align) == 32',
        'offsetof(fermix_vwt_t, stride) == 40',
        'offsetof(fermix_vwt_t, proof_hash) == 48',
        'offsetof(fermix_vwt_t, init_default) == 80',
        'sizeof(fermix_vwt_t) == 80 + 6 * sizeof(void (*)(void)) + 2 * sizeof(uint64_t)',
        '_Alignof(fermix_vwt_t) == _Alignof(uint64_t)',
        'sizeof(FmxPwtHeader) == 64',
        'offsetof(FmxPwtHeader, header) == 0',
        'offsetof(FmxPwtHeader, slot_count) == 16',
        'offsetof(FmxPwtHeader, _pad) == 20',
        'offsetof(FmxPwtHeader, interface_hash) == 24',
        'offsetof(FmxPwtHeader, reserved) == 56',
        '_Alignof(FmxPwtHeader) == _Alignof(uint64_t)',
        'sizeof(fmx_str_t) == 2 * sizeof(size_t)',
        'offsetof(fmx_str_t, ptr) == 0',
        'offsetof(fmx_str_t, len) == sizeof(void *)',
        '_Alignof(fmx_str_t) == _Alignof(void *)',
        '_Alignof(FmxGenericBufHandle) == _Alignof(uint64_t)',
        'i>=b->cap',
        'b->cap>(uint64_t)SIZE_MAX/s',
    ]
    for needle in required_asserts:
        if needle not in h_text:
            raise RuntimeError(f"Missing required ABI guard `{needle}` in generated header:\n{h_text}")

    # Compile and execute C23 runtime harness exercising fmx_gbuf_ok / push_copy positive + negative paths.
    harness_c = d / "gbuf_guard_harness.c"
    harness_bin = d / f"gbuf_guard_harness{exe_suffix}"
    harness_c.write_text(
        f"""#include "{abi_h.name}"
#include <stdint.h>
#include <stddef.h>

int main(void) {{
    uint64_t storage[2] = {{0, 0}};
    fermix_vwt_t vwt = {{0}};
    vwt.header.abi_magic = FERMIX_VWT_MAGIC;
    vwt.header.abi_major = FERMIX_ABI_MAJOR;
    vwt.header.struct_bytes = (uint32_t)sizeof(fermix_vwt_t);
    vwt.header.flags = FERMIX_VWT_FLAG_TRIVIAL | FERMIX_VWT_FLAG_BITWISE_TAKABLE;
    vwt.size = sizeof(uint64_t);
    vwt.align = _Alignof(uint64_t);
    vwt.stride = sizeof(uint64_t);

    size_t off = 999;
    FmxGenericBufHandle buf = {{ .ptr = storage, .len = 0, .cap = 2 }};
    if (!fmx_gbuf_ok(&buf, &vwt, 0, &off) || off != 0) return 1;
    if (!fmx_gbuf_ok(&buf, &vwt, 1, &off) || off != 8) return 2;
    /* Out-of-capacity index must fail closed. */
    if (fmx_gbuf_ok(&buf, &vwt, 2, &off)) return 3;
    if (fmx_gbuf_ok(&buf, &vwt, UINT64_MAX, &off)) return 4;

    /* Positive push_copy up to cap, then fail closed when full. */
    uint64_t val = 42;
    if (!fmx_gbuf_push_copy(&buf, &vwt, &val)) return 5;
    val = 99;
    if (!fmx_gbuf_push_copy(&buf, &vwt, &val)) return 6;
    if (buf.len != 2) return 7;
    if (fmx_gbuf_push_copy(&buf, &vwt, &val) != 0) return 8;
    if (buf.len != 2) return 9;

    /* Zero capacity, len > cap, and capacity multiplication overflow must fail closed. */
    FmxGenericBufHandle zero_cap = {{ .ptr = storage, .len = 0, .cap = 0 }};
    if (fmx_gbuf_ok(&zero_cap, &vwt, 0, &off)) return 10;

    FmxGenericBufHandle bad_len = {{ .ptr = storage, .len = 3, .cap = 2 }};
    if (fmx_gbuf_ok(&bad_len, &vwt, 0, &off)) return 11;

    FmxGenericBufHandle ovf_cap = {{ .ptr = storage, .len = 0, .cap = ((uint64_t)SIZE_MAX / 8U) + 1U }};
    if (fmx_gbuf_ok(&ovf_cap, &vwt, 0, &off)) return 12;

    /* Misaligned pointer must fail closed. */
    FmxGenericBufHandle misaligned = {{ .ptr = ((uint8_t *)storage) + 1, .len = 0, .cap = 1 }};
    if (fmx_gbuf_ok(&misaligned, &vwt, 0, &off)) return 13;

    return 0;
}}
""",
        encoding="utf-8",
    )
    run_cmd([cc, *C23_FLAGS, str(harness_c), "-o", str(harness_bin)], cwd=d, env=env)
    run_cmd([str(harness_bin)], cwd=d, env=env)

    # 2. @packed struct field atomic rejection (negative) + aligned struct / copied local (positive)
    for op_name, expr in [
        ("load", "let v: u64 = @atomic_load(@ptr_of(p.counter), Acquire);"),
        ("store", "@atomic_store(@ptr_mut(p.counter), 1, Release);"),
        ("fetch_add", "let old: u64 = @atomic_fetch_add(@ptr_mut(p.counter), 1, AcqRel);"),
    ]:
        bad_fmx = d / f"bad_packed_atomic_{op_name}.fmx"
        bad_fmx.write_text(
            f"""module bad_packed_atomic_{op_name};

@packed
struct Pkt {{
    tag: u8,
    counter: u64,
}}

fn bad(inout p: Pkt) -> i64 using (Mem) {{
    raw(Mem) {{
        {expr}
    }}
    return 0;
}}
""",
            encoding="utf-8",
        )
        res = subprocess.run(
            [str(stage1), "check", str(bad_fmx)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        combined = res.stdout + res.stderr
        if res.returncode == 0 or "E3003" not in combined or "@packed" not in combined:
            raise RuntimeError(
                f"Expected E3003 @packed atomic rejection for {op_name}, got rc={res.returncode}:\n{combined}"
            )

    ok_aligned = d / "ok_aligned_atomic.fmx"
    ok_aligned.write_text(
        """module ok_aligned_atomic;

struct AlignedPkt {
    tag: u8,
    counter: u64,
}

@packed
struct PackedPkt {
    tag: u8,
    counter: u64,
}

fn ok_aligned(inout p: AlignedPkt) -> u64 using (Mem) {
    var cur: u64 = 0;
    raw(Mem) {
        @atomic_store(@ptr_mut(p.counter), 1, Release);
        cur = @atomic_load(@ptr_of(p.counter), Acquire);
    }
    return cur;
}

fn ok_copy_local(inout p: PackedPkt) -> u64 using (Mem) {
    var tmp: u64 = p.counter;
    raw(Mem) {
        @atomic_store(@ptr_mut(tmp), 2, Release);
    }
    return tmp;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(ok_aligned)], cwd=root, env=env)

    print("[PASS] W2-4 guards (ABI _Static_asserts, fmx_gbuf_ok capacity/overflow, @packed atomic E3003)")


