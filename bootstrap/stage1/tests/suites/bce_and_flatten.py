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

def verify_slice_views_and_bounds_elim(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    src = root / "bootstrap/stage1/tests/test_slice_views.fmx"
    if not src.is_file():
        raise RuntimeError(f"Missing slice views test fixture: {src}")

    lib_prefix = work / "slice_views_lib"
    run_cmd(
        [str(stage1), "emit", "--lib", str(src), str(lib_prefix)],
        cwd=root,
        env=env,
    )
    h_path = work / "slice_views_lib.h"
    c_path = work / "slice_views_lib.c"
    if not h_path.is_file() or not c_path.is_file():
        raise RuntimeError("Stage-1 emit --lib did not produce slice_views_lib.{h,c}")

    h_text = h_path.read_text(encoding="utf-8")
    c_text = c_path.read_text(encoding="utf-8")

    expected_header_sigs = (
        "uint8_t xor_checksum(const uint8_t * FMX_RESTRICT buf, size_t buf_len);",
        "void transform_xor_inplace(uint8_t * FMX_RESTRICT buf, size_t buf_len, uint8_t mask);",
        "uint32_t parse_frame_hdr(const uint8_t * FMX_RESTRICT buf, size_t buf_len);",
        "uint8_t read_at_proven(const uint8_t * FMX_RESTRICT buf, size_t buf_len, size_t idx);",
        "uint32_t sum_u16_slice(const uint16_t * FMX_RESTRICT vals, size_t vals_len);",
        "uint8_t read_at_unchecked_dynamic(const uint8_t * FMX_RESTRICT buf, size_t buf_len, size_t idx);",
        "uint8_t scale_and_sum(uint8_t * FMX_RESTRICT buf, size_t buf_len, uint8_t mask);",
    )
    for sig in expected_header_sigs:
        if sig not in h_text:
            raise RuntimeError(f"Stage-1 slice header missing expected C23 ABI signature `{sig}`:\n{h_text}")

    proven_fns = (
        "xor_checksum",
        "transform_xor_inplace",
        "parse_frame_hdr",
        "read_at_proven",
        "sum_u16_slice",
        "xor_copy_early_fail",
        "xor_copy_early_return",
        "xor_copy_for_early_return",
        "xor_copy_where_eq",
        "scan_frames_window8",
        "scan_frames_signed_early_window",
    )
    for fn_name in proven_fns:
        body = _extract_c_fn_body(c_text, fn_name)
        if "fmx_idx_check" in body:
            raise RuntimeError(f"Proven slice function `{fn_name}` unexpectedly retained fmx_idx_check:\n{body}")
        for banned in ("memcpy(", "malloc(", "calloc("):
            if banned in body:
                raise RuntimeError(f"Zero-copy slice function `{fn_name}` unexpectedly called `{banned}`:\n{body}")

    unchecked_body = _extract_c_fn_body(c_text, "read_at_unchecked_dynamic")
    if unchecked_body.count("fmx_idx_check(") != 1:
        raise RuntimeError(
            f"Unproven dynamic slice function `read_at_unchecked_dynamic` expected 1 fmx_idx_check, got:\n{unchecked_body}"
        )

    unguarded_body = _extract_c_fn_body(c_text, "xor_copy_unguarded_keeps_check")
    if unguarded_body.count("fmx_idx_check(") != 1:
        raise RuntimeError(
            f"Unguarded slice copy `xor_copy_unguarded_keeps_check` must retain 1 fmx_idx_check on dst[i], got:\n{unguarded_body}"
        )

    for neg_fn in (
        "scan_window_oob_keeps_check",
    ):
        neg_body = _extract_c_fn_body(c_text, neg_fn)
        if neg_body.count("fmx_idx_check(") != 1:
            raise RuntimeError(
                f"Negative control `{neg_fn}` expected 1 fmx_idx_check, got:\n{neg_body}"
            )

    narrow_src = root / "bootstrap/stage1/tests/test_narrow_idx_bce.fmx"
    narrow_c = work / "narrow_idx_bce.c"
    narrow_bin = work / f"narrow_idx_bce{exe_suffix}"
    run_cmd([str(stage1), "emit", str(narrow_src), str(narrow_c)], cwd=root, env=env)
    narrow_c_text = narrow_c.read_text(encoding="utf-8")
    for fn_name in ("lookup_u8_lut_256", "lookup_ring_bitmask_64"):
        body = _extract_c_fn_body(narrow_c_text, fn_name)
        if "fmx_idx_check" in body:
            raise RuntimeError(f"Narrow-index proven function `{fn_name}` unexpectedly retained fmx_idx_check:\n{body}")
    for neg_fn in ("lookup_u16_small_array_checked", "lookup_usize_small_array_checked"):
        neg_body = _extract_c_fn_body(narrow_c_text, neg_fn)
        if neg_body.count("fmx_idx_check(") != 1:
            raise RuntimeError(f"Narrow-index negative control `{neg_fn}` expected 1 fmx_idx_check, got:\n{neg_body}")
    narrow_san = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd([cc, "-std=c23", "-O2", "-fwrapv", "-Werror", *narrow_san, str(narrow_c), "-o", str(narrow_bin)], cwd=root, env=env)
    run_cmd([str(narrow_bin)], cwd=root, env=env)

    if "size_t fmx_idx_check(int64_t idx, int64_t len)" not in c_text or "len <= 0 || idx < 0 || idx >= len" not in c_text:
        raise RuntimeError(
            "Expected VRP-safe fmx_idx_check (`size_t` return and `len <= 0 || idx < 0 || idx >= len`) in emitted C"
        )

    host_c = work / "slice_views_host.c"
    host_c.write_text(
        r"""#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include "slice_views_lib.h"

int main(void) {
    const uint8_t ro_frame[4] = {0x12u, 0x34u, 0x56u, 0x78u};
    uint32_t hdr = parse_frame_hdr(ro_frame, sizeof(ro_frame));
    if (hdr != 0x12345678u) {
        fprintf(stderr, "unexpected hdr=0x%08x\n", hdr);
        return 1;
    }
    uint8_t chk = xor_checksum(ro_frame, sizeof(ro_frame));
    if (chk != 0x08u) {
        fprintf(stderr, "unexpected chk=0x%02x\n", chk);
        return 2;
    }
    if (read_at_proven(ro_frame, sizeof(ro_frame), 2u) != 0x56u) {
        fprintf(stderr, "unexpected read_at_proven\n");
        return 3;
    }
    if (read_at_unchecked_dynamic(ro_frame, sizeof(ro_frame), 3u) != 0x78u) {
        fprintf(stderr, "unexpected read_at_unchecked_dynamic\n");
        return 4;
    }
    uint8_t mut_buf[4] = {0x12u, 0x34u, 0x56u, 0x78u};
    transform_xor_inplace(mut_buf, sizeof(mut_buf), 0xFFu);
    if (mut_buf[0] != 0xEDu || mut_buf[1] != 0xCBu || mut_buf[2] != 0xA9u || mut_buf[3] != 0x87u) {
        fprintf(stderr, "unexpected mut_buf after transform_xor_inplace\n");
        return 5;
    }
    uint8_t chk2 = scale_and_sum(mut_buf, sizeof(mut_buf), 0xFFu);
    if (chk2 != 0x08u || mut_buf[0] != 0x12u || mut_buf[3] != 0x78u) {
        fprintf(stderr, "unexpected scale_and_sum result\n");
        return 6;
    }
    const uint16_t u16_vals[4] = {10u, 20u, 300u, 65000u};
    if (sum_u16_slice(u16_vals, 4u) != 65330u) {
        fprintf(stderr, "unexpected sum_u16_slice\n");
        return 7;
    }
    return 0;
}
""",
        encoding="utf-8",
    )
    lib_obj = work / "slice_views_lib.o"
    host_bin = work / f"slice_views_host{exe_suffix}"
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd(
        [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-Dmain=fermix_test_main", "-I", str(work), *san_flags, "-c", str(c_path), "-o", str(lib_obj)],
        cwd=root,
        env=env,
    )
    run_cmd(
        [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(work), *san_flags, str(host_c), str(lib_obj), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 slice views C23 ABI host & bounds-elimination audit (0 traps on proven, 1 on dynamic, ASan+UBSan)")

    neg_cases = (
        (
            "slice_ro_const_idx_mutate",
            "module s1; fn bad(buf: [u8]) where requires(buf.len >= 1) { buf[0] = 1; }\n",
        ),
        (
            "slice_ro_dyn_idx_mutate",
            "module s2; fn bad(buf: [u8], i: usize) where requires(i < buf.len) { buf[i] = 1; }\n",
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
        if proc.returncode == 0 or "E1008" not in diag_text:
            raise RuntimeError(
                f"Negative read-only slice mutation `{name}` failed: expected non-zero + E1008, "
                f"got rc={proc.returncode}, diag={diag_text!r}"
            )
    print(f"[PASS] stage1 read-only slice E1008 checks ({len(neg_cases)} negative cases verified)")
    _verify_fixed_window_packet_header_bce(stage1, cc, root, work, env, exe_suffix)


def _verify_fixed_window_packet_header_bce(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify fixed-window `buf[pos + c]` BCE under `pos + K <= n` (`n <= buf.len`),
    remaining-length subtraction guards, negative soundness controls, and `-O3 -S` disassembly."""
    wdir = work / "fixed_window_bce"
    wdir.mkdir(parents=True, exist_ok=True)
    fmx_path = wdir / "fixed_window_pkt.fmx"
    c_path = wdir / "fixed_window_pkt.c"
    asm_path = wdir / "fixed_window_pkt.s"
    exe_path = wdir / f"fixed_window_pkt{exe_suffix}"

    fmx_path.write_text(
        """module fixed_window_pkt;

export "C" fn parse_pkt_header12(buf: [u8]) -> u64 {
    let n: u64 = buf.len;
    var pos: u64 = 0;
    var acc: u64 = 0;
    while pos + 12 <= n {
        let b0: u64 = buf[pos] as u64;
        let b1: u64 = buf[pos + 1] as u64;
        let b2: u64 = buf[pos + 2] as u64;
        let b3: u64 = buf[pos + 3] as u64;
        let b4: u64 = buf[pos + 4] as u64;
        let b5: u64 = buf[pos + 5] as u64;
        let b6: u64 = buf[pos + 6] as u64;
        let b7: u64 = buf[pos + 7] as u64;
        let b8: u64 = buf[pos + 8] as u64;
        let b9: u64 = buf[pos + 9] as u64;
        let b10: u64 = buf[pos + 10] as u64;
        let b11: u64 = buf[11 + pos] as u64;
        acc = acc ^ (b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)) ^ (b4 + b5 + b6 + b7 + b8 + b9 + b10 + b11);
        pos += 12;
    }
    return acc;
}

export "C" fn fixed_window_commutative_and_sub(buf: [u8], pos: u64) -> u64 {
    let n: u64 = buf.len;
    var acc: u64 = 0;
    if 4 + pos <= n {
        acc = acc + (buf[pos] as u64) + (buf[3 + pos] as u64);
    }
    if n >= (pos + 4) {
        acc = acc + (buf[pos + 2] as u64);
    }
    if (pos + 4) <= n {
        acc = acc + (buf[pos + 1] as u64);
    }
    if pos <= n && n - pos >= 4 {
        acc = acc + (buf[pos + 1] as u64);
    }
    if pos <= n && 4 <= n - pos {
        acc = acc + (buf[pos + 2] as u64);
    }
    if pos <= buf.len && 4 <= buf.len - pos {
        acc = acc + (buf[pos + 3] as u64);
    }
    if pos <= buf.len && buf.len - pos >= 4 {
        acc = acc + (buf[pos] as u64);
    }
    return acc;
}

export "C" fn fixed_window_oob_keeps_check(buf: [u8]) -> u8 {
    let n: u64 = buf.len;
    var pos: u64 = 0;
    while pos + 12 <= n {
        return buf[pos + 12];
    }
    return 0;
}

export "C" fn fixed_window_mut_before_access_keeps_check(buf: [u8]) -> u8 {
    let n: u64 = buf.len;
    var pos: u64 = 0;
    while pos + 12 <= n {
        pos += 1;
        return buf[pos + 11];
    }
    return 0;
}

export "C" fn fixed_window_unproven_n_keeps_check(buf: [u8], n: u64) -> u8 {
    var pos: u64 = 0;
    while pos + 12 <= n {
        return buf[pos];
    }
    return 0;
}

export "C" fn fixed_window_mutated_n_keeps_check(buf: [u8]) -> u8 {
    var n: u64 = buf.len;
    var pos: u64 = 0;
    while pos + 12 <= n {
        n = n + 1;
        return buf[pos];
    }
    return 0;
}

export "C" fn fixed_window_sub_underflow_buf_keeps_check(buf: [u8], pos: u64) -> u8 {
    if buf.len - pos >= 12 {
        return buf[pos];
    }
    return 0;
}

export "C" fn fixed_window_sub_underflow_n_keeps_check(buf: [u8], pos: u64) -> u8 {
    let n: u64 = buf.len;
    if n - pos >= 12 {
        return buf[pos];
    }
    return 0;
}

export "C" fn fixed_window_wrap_add_keeps_check(buf: [u8], pos: u64) -> u8 {
    let n: u64 = buf.len;
    if @wrap_add.[u64](pos, 12) <= n {
        return buf[pos];
    }
    return 0;
}

export "C" fn fixed_window_signed_unguarded_keeps_check(buf: [u8], pos: i64) -> u8 {
    let n: i64 = buf.len as i64;
    if pos + 12 <= n {
        return buf[pos];
    }
    return 0;
}

fn main() -> i32 {
    var pkt: [u8; 24] = [0; 24];
    for i in 0..24 {
        pkt[i] = (i + 1) as u8;
    }
    let h: u64 = parse_pkt_header12(pkt);
    let c: u64 = fixed_window_commutative_and_sub(pkt, 0);
    if h == 0 || c == 0 {
        return 1;
    }
    return 0;
}
""",
        encoding="utf-8",
    )

    run_cmd([str(stage1), "emit", str(fmx_path), str(c_path)], cwd=root, env=env)
    c_text = c_path.read_text(encoding="utf-8")

    for fn_name in ("parse_pkt_header12", "fixed_window_commutative_and_sub"):
        body = _extract_c_fn_body(c_text, fn_name)
        if "fmx_idx_check" in body:
            raise RuntimeError(f"Fixed-window proven function `{fn_name}` retained fmx_idx_check:\n{body}")

    for neg_fn in (
        "fixed_window_oob_keeps_check",
        "fixed_window_mut_before_access_keeps_check",
        "fixed_window_unproven_n_keeps_check",
        "fixed_window_mutated_n_keeps_check",
        "fixed_window_sub_underflow_buf_keeps_check",
        "fixed_window_sub_underflow_n_keeps_check",
        "fixed_window_wrap_add_keeps_check",
        "fixed_window_signed_unguarded_keeps_check",
    ):
        neg_body = _extract_c_fn_body(c_text, neg_fn)
        if neg_body.count("fmx_idx_check(") != 1:
            raise RuntimeError(
                f"Fixed-window negative control `{neg_fn}` expected 1 fmx_idx_check, got:\n{neg_body}"
            )

    run_cmd([cc, "-std=c23", "-O3", "-S", str(c_path), "-o", str(asm_path)], cwd=root, env=env)
    asm_text = asm_path.read_text(encoding="utf-8")
    m = re.search(r"parse_pkt_header12:\n(.*?)(?:\.size\s+parse_pkt_header12|\n[A-Za-z_][A-Za-z0-9_]*:\n|\Z)", asm_text, re.S)
    if not m:
        raise RuntimeError("Missing `parse_pkt_header12` symbol in `-O3 -S` disassembly")
    hdr_asm = m.group(1)
    for forbidden in ("fermix_trap", "fmx_idx_check"):
        if forbidden in hdr_asm:
            raise RuntimeError(f"`parse_pkt_header12` `-O3 -S` disassembly retained `{forbidden}`:\n{hdr_asm}")

    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", *san_flags, str(c_path), "-o", str(exe_path)], cwd=root, env=env)
    run_cmd([str(exe_path)], cwd=root, env=env)
    print("[PASS] stage1 fixed-window packet-header BCE & -O3 -S disassembly audit (12 reads zero-check, 8 negative controls retained)")


def verify_cli_ux_bitmask_bce_and_comptime_fuel(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    # 1. Global & subcommand --help / -h / help -> exit 0 with usage text on stdout
    for cmd in (
        [str(stage1), "--help"],
        [str(stage1), "-h"],
        [str(stage1), "help"],
        [str(stage1), "help", "emit"],
        [str(stage1), "emit", "--help"],
        [str(stage1), "check", "--help"],
        [str(stage1), "build", "--help"],
        [str(stage1), "run", "--help"],
        [str(stage1), "test", "--help"],
        [str(stage1), "export-h", "--help"],
        [str(stage1), "bindgen-rust", "--help"],
        [str(stage1), "cache", "--help"],
        [str(stage1), "version", "--help"],
        [str(stage1), "emit-lean", "--help"],
    ):
        proc = run_cmd(cmd, cwd=root, env=env, expect_success=True)
        if "Usage:" not in proc.stdout:
            raise RuntimeError(f"Expected 'Usage:' in stdout for {cmd}: {proc.stdout!r}")
    help_all = run_cmd([str(stage1), "--help"], cwd=root, env=env, expect_success=True).stdout
    if "--comptime-fuel" not in help_all:
        raise RuntimeError(f"Expected '--comptime-fuel' in global --help output:\n{help_all}")

    # 2. Missing args, unknown global flags, unknown subcommands, and non-.fmx 2-arg calls -> exit 2 + stderr hint
    bad_global_cases = (
        [str(stage1)],
        [str(stage1), "--bogus-flag"],
        [str(stage1), "unknown-subcmd"],
        [str(stage1), "foo", "bar"],
        [str(stage1), "help", "unknown-subcmd"],
    )
    for cmd in bad_global_cases:
        proc = run_cmd(cmd, cwd=root, env=env, expect_success=False)
        if proc.returncode != 2:
            raise RuntimeError(f"Expected exit 2 for {cmd}, got {proc.returncode}")
        if "Run 'fermix --help' for usage." not in proc.stderr:
            raise RuntimeError(f"Expected usage hint on stderr for {cmd}, got: {proc.stderr!r}")

    # 3. Subcommand unknown flag rejection -> exit 2 + stderr error
    hello_src = str(root / "examples" / "hello.fmx")
    bad_sub_cases = (
        [str(stage1), "check", "--bogus", hello_src],
        [str(stage1), "emit", "--bogus", hello_src, str(work / "ignored.c")],
        [str(stage1), "build", "--bogus", hello_src, "-o", str(work / "ignored_bin")],
        [str(stage1), "run", "--bogus", hello_src],
        [str(stage1), "test", "--bogus", hello_src],
        [str(stage1), "export-h", "--bogus", hello_src],
        [str(stage1), "bindgen-rust", "--bogus", hello_src],
        [str(stage1), "cache", "--bogus"],
        [str(stage1), "version", "--bogus"],
        [str(stage1), "emit-lean", "--bogus", hello_src, str(work / "ignored.lean")],
    )
    for cmd in bad_sub_cases:
        proc = run_cmd(cmd, cwd=root, env=env, expect_success=False)
        if proc.returncode != 2:
            raise RuntimeError(f"Expected exit 2 for unknown flag {cmd}, got {proc.returncode}")
        if "error:" not in proc.stderr:
            raise RuntimeError(f"Expected stderr diagnostic for {cmd}, got: {proc.stderr!r}")

    # 4. `cache status --format=json` returns valid JSON
    cache_env = dict(env)
    cache_env["FERMIX_CACHE_DIR"] = str(work / "cli_cache_dir")
    cproc = run_cmd(
        [str(stage1), "cache", "status", "--format=json"],
        cwd=root,
        env=cache_env,
        expect_success=True,
    )
    cdata = json.loads(cproc.stdout)
    if (
        cdata.get("dir") != str(work / "cli_cache_dir")
        or cdata.get("entries") != 0
        or cdata.get("exists") is not False
    ):
        raise RuntimeError(f"Unexpected JSON from `cache status --format=json`: {cdata!r}")

    # 5. Relaxed pure-expression bitmask BCE: `buf[(i + 13) & 255]` eliminates `fmx_idx_check`,
    #    while out-of-range mask, lower-precedence `|`, and impure call retain `fmx_idx_check`.
    bce_dir = work / "bitmask_bce"
    bce_dir.mkdir(parents=True, exist_ok=True)
    bce_clean = bce_dir / "pure_mask.fmx"
    bce_clean_c = bce_dir / "pure_mask.c"
    bce_clean_bin = bce_dir / f"pure_mask{exe_suffix}"
    bce_clean.write_text(
        "module pure_mask;\n\n"
        "fn ring_sum(i: i64) -> i64 {\n"
        "    var buf: [u8; 256] = [0; 256];\n"
        "    buf[(i + 13) & 255] = 7 as u8;\n"
        "    buf[255 & (i + 29)] = 11 as u8;\n"
        "    buf[((i ^ 5) + 1) & 0xff] = 19 as u8;\n"
        "    let a: i64 = buf[(i + 13) & 255] as i64;\n"
        "    let b: i64 = buf[255 & (i + 29)] as i64;\n"
        "    let c: i64 = buf[((i ^ 5) + 1) & 0xff] as i64;\n"
        "    return a + b + c;\n"
        "}\n\n"
        "fn main() -> i32 {\n"
        "    if ring_sum(42) != 37 { return 1; }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit", str(bce_clean), str(bce_clean_c)], cwd=root, env=env, expect_success=True)
    emitted_c = bce_clean_c.read_text(encoding="utf-8")
    # Only the static inline helper definition may contain `fmx_idx_check`; zero call sites in `ring_sum`.
    fn_idx = emitted_c.find("ring_sum(")
    if fn_idx < 0:
        raise RuntimeError("Missing ring_sum in emitted C for bitmask BCE test")
    if "fmx_idx_check(" in emitted_c[fn_idx:]:
        raise RuntimeError(
            "Expected zero fmx_idx_check calls in pure bitmask BCE function:\n"
            + emitted_c[fn_idx:]
        )
    run_cmd([cc, *C23_FLAGS, str(bce_clean_c), "-o", str(bce_clean_bin)], cwd=root, env=env, expect_success=True)
    run_cmd([str(bce_clean_bin)], cwd=root, env=env, expect_success=True)

    bce_guard = bce_dir / "guarded_mask.fmx"
    bce_guard_c = bce_dir / "guarded_mask.c"
    bce_guard.write_text(
        "module guarded_mask;\n\n"
        "fn next_idx(x: i64) -> i64 { return x + 1; }\n\n"
        "fn must_check(i: i64) -> u8 {\n"
        "    var buf: [u8; 256] = [0; 256];\n"
        "    let a: u8 = buf[(i + 13) & 256];\n"
        "    let b: u8 = buf[i & 255 | 1];\n"
        "    let c: u8 = buf[next_idx(i) & 255];\n"
        "    return a + b + c;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit", str(bce_guard), str(bce_guard_c)], cwd=root, env=env, expect_success=True)
    guard_c = bce_guard_c.read_text(encoding="utf-8")
    m_idx = guard_c.find("must_check(")
    if guard_c[m_idx:].count("fmx_idx_check(") != 3:
        raise RuntimeError(
            "Expected all 3 non-eligible bitmask expressions to keep fmx_idx_check:\n"
            + guard_c[m_idx:]
        )

    # 5b. Slice bitmask BCE (`where requires(arr.len == 256)` / `>= 256`) inline and across `let` bindings,
    #     plus fixed-size array function parameters `[u8; 256]` and `inout [u8; 256]`.
    slice_bce = bce_dir / "slice_let_bce.fmx"
    slice_bce_c = bce_dir / "slice_let_bce.c"
    slice_bce_bin = bce_dir / f"slice_let_bce{exe_suffix}"
    slice_bce.write_text(
        "module slice_let_bce;\n\n"
        "fn sum_inline(arr: [u8], base: usize, i: usize) -> u8\n"
        "    where requires(arr.len == 256)\n"
        "{\n"
        "    return arr[(base + i + 13) & 255];\n"
        "}\n\n"
        "fn sum_let(arr: [u8], base: usize, i: usize) -> u8\n"
        "    where requires(arr.len >= 256)\n"
        "{\n"
        "    let idx: usize = (base + i + 13) & 255;\n"
        "    return arr[idx];\n"
        "}\n\n"
        "fn sum_let_chained(arr: [u8], base: usize, i: usize) -> u8\n"
        "    where requires(arr.len >= 256)\n"
        "{\n"
        "    let m: usize = (base + i + 13) & 255;\n"
        "    let idx: usize = m;\n"
        "    return arr[idx];\n"
        "}\n\n"
        "fn sum_fixed(arr: [u8; 256], n: usize) -> u64 {\n"
        "    var acc: u64 = 0;\n"
        "    var i: usize = 0;\n"
        "    while i < n && i < 256 {\n"
        "        acc = acc + (arr[i] as u64);\n"
        "        i = i + 1;\n"
        "    }\n"
        "    return acc;\n"
        "}\n\n"
        "fn bump_fixed(inout arr: [u8; 256], idx: usize, delta: u8) {\n"
        "    let safe_idx: usize = idx & 255;\n"
        "    arr[safe_idx] = arr[safe_idx] + delta;\n"
        "}\n\n"
        "fn main() -> i32 {\n"
        "    var buf: [u8; 256] = [0; 256];\n"
        "    buf[0] = 10;\n"
        "    buf[1] = 20;\n"
        "    buf[17] = 42;\n"
        "    bump_fixed(inout buf, 1, 5);\n"
        "    if sum_fixed(buf, 2) != 35 { return 1; }\n"
        "    if sum_inline(buf, 1, 3) != 42 { return 2; }\n"
        "    if sum_let(buf, 1, 3) != 42 { return 3; }\n"
        "    if sum_let_chained(buf, 1, 3) != 42 { return 4; }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(slice_bce)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), "emit", str(slice_bce), str(slice_bce_c)], cwd=root, env=env, expect_success=True)
    slice_c_text = slice_bce_c.read_text(encoding="utf-8")
    si_idx = slice_c_text.find("sum_inline(")
    if si_idx < 0 or "const uint8_t arr[256]" not in slice_c_text or "uint8_t arr[256]" not in slice_c_text:
        raise RuntimeError("Missing expected slice BCE or fixed-array param C signatures:\n" + slice_c_text)
    sf_idx = slice_c_text.find("sum_fixed(")
    if "fmx_idx_check(" in slice_c_text[si_idx:sf_idx]:
        raise RuntimeError(
            "Expected zero fmx_idx_check calls in slice inline/let bitmask BCE functions:\n"
            + slice_c_text[si_idx:sf_idx]
        )
    run_cmd([cc, *C23_FLAGS, str(slice_bce_c), "-o", str(slice_bce_bin)], cwd=root, env=env, expect_success=True)
    run_cmd([str(slice_bce_bin)], cwd=root, env=env, expect_success=True)

    # 5c. Check-phase F-Core validation rejects unsupported/malformed expressions before GCC
    neg_expr_cases = [
        (
            "neg_pipe_closure.fmx",
            "module neg_pipe_closure;\n"
            "fn apply(x: i64, f: fn(i64) -> i64) -> i64 { return f(x); }\n"
            "fn main() -> i32 { return apply(4, |a| a * 2) as i32; }\n",
            "E1007",
        ),
        (
            "neg_malformed_closure.fmx",
            "module neg_malformed_closure;\n"
            "fn main() -> i32 { let f = fn(a) => a * 2; return 0; }\n",
            "E1007",
        ),
        (
            "neg_malformed_struct.fmx",
            "module neg_malformed_struct;\n"
            "struct Point { x: i64, y: i64 }\n"
            "fn main() -> i32 { let p: Point = Point { 10, 20 }; return p.x as i32; }\n",
            "E1007",
        ),
        (
            "neg_zero_array_param.fmx",
            "module neg_zero_array_param;\n"
            "fn bad(arr: [u8; 0]) -> i32 { return 0; }\n"
            "fn main() -> i32 { return 0; }\n",
            "E1006",
        ),
        (
            "neg_slice_capture.fmx",
            "module neg_slice_capture;\n"
            "fn apply(x: i64, f: fn(i64) -> i64) -> i64 { return f(x); }\n"
            "fn bad(arr: [u8]) -> i64 { return apply(1, fn(a: i64) -> i64 => (arr[0] as i64) + a); }\n",
            "E1004",
        ),
    ]
    for fname, fsrc, expected_code in neg_expr_cases:
        nf = bce_dir / fname
        nf.write_text(fsrc, encoding="utf-8")
        res_neg = run_cmd([str(stage1), "check", str(nf)], cwd=root, env=env, expect_success=False)
        combined = (res_neg.stdout or "") + (res_neg.stderr or "")
        if expected_code not in combined:
            raise RuntimeError(f"Expected {expected_code} for {fname}, got: {combined!r}")

    # 6. Comptime fuel budget: default succeeds, low `--comptime-fuel` emits E0401 (text + JSON + emit),
    #    invalid non-positive values exit 2.
    fuel_src = bce_dir / "fuel_budget.fmx"
    fuel_src.write_text(
        "module fuel_budget;\n"
        "const SUM: i64 = 1 + 2 + 3 + 4 + 5;\n"
        "fn main() -> i32 { return SUM as i32; }\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(fuel_src)], cwd=root, env=env, expect_success=True)
    low_txt = run_cmd(
        [str(stage1), "check", "--comptime-fuel=2", str(fuel_src)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if low_txt.returncode != 1 or "E0401" not in (low_txt.stdout + low_txt.stderr):
        raise RuntimeError(f"Expected exit 1 + E0401 for low fuel text check: {low_txt.returncode} {low_txt.stdout!r}")
    low_json = run_cmd(
        [str(stage1), "check", "--format=json", "--comptime-fuel", "2", str(fuel_src)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if low_json.returncode != 1:
        raise RuntimeError(f"Expected exit 1 for low fuel json check, got {low_json.returncode}")
    jdiags = json.loads(low_json.stdout)
    if not jdiags or jdiags[0].get("code") != "E0401":
        raise RuntimeError(f"Expected E0401 in JSON diagnostics, got: {jdiags!r}")
    low_emit = run_cmd(
        [str(stage1), "emit", "--comptime-fuel=2", str(fuel_src), str(bce_dir / "fuel_out.c")],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if low_emit.returncode != 1 or "E0401" not in low_emit.stderr:
        raise RuntimeError(f"Expected exit 1 + E0401 on stderr for low fuel emit: {low_emit.returncode} {low_emit.stderr!r}")
    for bad_fuel in ("--comptime-fuel=0", "--comptime-fuel=-5", "--comptime-fuel=abc"):
        bf = run_cmd([str(stage1), "check", bad_fuel, str(fuel_src)], cwd=root, env=env, expect_success=False)
        if bf.returncode != 2 or "positive integer" not in bf.stderr:
            raise RuntimeError(f"Expected exit 2 + positive integer error for {bad_fuel}, got {bf.returncode} {bf.stderr!r}")

    print("[PASS] stage1 CLI UX (--help/version/flag validation/cache JSON), pure bitmask BCE, and --comptime-fuel")


def verify_slice_bulk_dominated_bce(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #93: safe bulk slice intrinsics (@copy_slice, @move_slice, @fill_slice)
    and dominated interval-guard BCE (runtime, OOB/overflow traps, BCE audit, freestanding C23/C99/C89, checker E1007/E1008)."""
    d = work / "issue93_slice_bulk_bce"
    d.mkdir(parents=True, exist_ok=True)
    src = root / "bootstrap/stage1/tests/test_slice_bulk_dominated_bce.fmx"

    # 1. Static check must pass cleanly
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env)

    # 2. Emit C23 and run BCE trap-count audit
    out_c = d / "test_slice_bulk_dominated_bce.c"
    run_cmd([str(stage1), "emit", str(src), str(out_c)], cwd=root, env=env)
    c_text = out_c.read_text(encoding="utf-8")

    for guarded_fn in (
        "sum_interval_if_bce",
        "sum_interval_comm_bce",
        "sum_interval_split_bce",
        "sum_interval_early_ret_bce",
        "sum_interval_early_break_bce",
        "sum_interval_while_bce",
    ):
        fn_body = _extract_c_fn_body(c_text, guarded_fn)
        if "fmx_idx_check" in fn_body:
            raise RuntimeError(
                f"Expected 0 runtime bounds checks in `{guarded_fn}`, found fmx_idx_check:\n{fn_body}"
            )

    for unguarded_fn in (
        "sum_interval_unguarded_keeps_check",
        "sum_interval_mutated_base_keeps_check",
        "sum_interval_mutated_n_keeps_check",
        "sum_interval_wrong_slice_keeps_check",
    ):
        fn_body = _extract_c_fn_body(c_text, unguarded_fn)
        if "fmx_idx_check" not in fn_body:
            raise RuntimeError(
                f"Expected >= 1 runtime bounds check in `{unguarded_fn}`, found none:\n{fn_body}"
            )

    # 3. Compile with strict C23 warnings + ASan/UBSan and execute positive runtime tests
    exe = d / f"test_slice_bulk_dominated_bce{exe_suffix}"
    c_flags = [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"]
    if os.name != "nt":
        c_flags += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
    run_cmd(c_flags + [str(out_c), "-o", str(exe)], cwd=root, env=env)
    run_cmd([str(exe)], cwd=root, env=env)

    # 4. Freestanding C23/C99/C89 compilation test + zero hosted libc headers
    fs_modes = [
        ("fs93_c23", ["--profile=freestanding", "--c-std=c23"], ["-std=c23", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("fs93_c99", ["--profile=freestanding", "--c-std=c99"], ["-std=c99", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("fs93_c89", ["--profile=freestanding", "--c-std=c89"], ["-std=c89", "-pedantic", "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror", "-c"]),
    ]
    for prefix, emit_flags, cc_flags in fs_modes:
        run_cmd([str(stage1), "emit", "--lib", *emit_flags, str(src), str(d / prefix)], cwd=root, env=env)
        fc_text = (d / f"{prefix}.c").read_text(encoding="utf-8")
        fh_text = (d / f"{prefix}.h").read_text(encoding="utf-8")
        for banned in ("<stdio.h>", "<stdlib.h>", "<string.h>", "fprintf", "abort"):
            if banned in fc_text or banned in fh_text:
                raise RuntimeError(f"Stage-1 {prefix} unexpectedly contains hosted libc ref `{banned}`")
        run_cmd([cc, *cc_flags, str(d / f"{prefix}.c"), "-o", str(d / f"{prefix}.o")], cwd=root, env=env)

    # 5. Runtime OOB & integer overflow trap test via FMX_TRAP override + setjmp/longjmp
    trap_c = d / "trap_test_issue93.c"
    trap_c.write_text(
        """#include <limits.h>
#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_trap_env;
static int g_last_trap_code = 0;

#define FMX_TRAP(code) do { g_last_trap_code = (int)(code); longjmp(g_trap_env, 1); } while (0)
#define main fermix_issue93_unused_main
#include "fs93_c89.c"
#undef main

int main(void) {
    uint8_t dst[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    uint8_t src[8] = {1, 2, 3, 4, 5, 6, 7, 8};

    /* 1. @copy_slice OOB dst_off */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_copy_u8(dst, 8, 9, src, 8, 0, 1); return 1; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 2;

    /* 2. @copy_slice OOB length */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_copy_u8(dst, 8, 5, src, 8, 0, 4); return 3; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 4;

    /* 3. @copy_slice negative offset */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_copy_u8(dst, 8, -1, src, 8, 0, 2); return 5; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 6;

    /* 4. @copy_slice dst_off + len overflow (INT64_MAX) */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_copy_u8(dst, 8, 4, src, 8, 0, INT64_MAX); return 7; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 8;

    /* 5. @move_slice OOB + overflow */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_move_u8(dst, 8, 2, 4, 5); return 9; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 10;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_move_u8(dst, 8, INT64_MAX, 0, 1); return 11; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 12;

    /* 6. @fill_slice OOB + negative + overflow */
    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_fill_u8(dst, 8, 6, 3, 0xAAu); return 13; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 14;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_fill_u8(dst, 8, 0, -2, 0xAAu); return 15; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 16;

    g_last_trap_code = 0;
    if (setjmp(g_trap_env) == 0) { bulk_fill_u8(dst, 8, 1, INT64_MAX, 0xAAu); return 17; }
    if (g_last_trap_code != FMX_TRAP_OOB) return 18;

    return 0;
}
""",
        encoding="utf-8",
    )
    trap_bin = d / f"trap_test_issue93{exe_suffix}"
    run_cmd(
        [cc, "-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{d}", str(trap_c), "-o", str(trap_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(trap_bin)], cwd=root, env=env)

    # 6. Negative checker diagnostics (E1007 arity / missing inout, E1008 read-only / immutable dst)
    neg_cases = [
        (
            "neg_e1007_copy_arity.fmx",
            "module n1;\nfn f(inout dst: [u8], src: [u8]) {\n    @copy_slice(inout dst, 0, src, 0);\n}\n",
            "E1007",
        ),
        (
            "neg_e1007_fill_arity.fmx",
            "module n2;\nfn f(inout dst: [u8]) {\n    @fill_slice(inout dst, 0, 4);\n}\n",
            "E1007",
        ),
        (
            "neg_e1007_missing_inout.fmx",
            "module n3;\nfn f(inout dst: [u8], src: [u8]) {\n    @copy_slice(dst, 0, src, 0, 4);\n}\n",
            "E1007",
        ),
        (
            "neg_e1007_fill_missing_inout.fmx",
            "module n4;\nfn f(inout dst: [u8]) {\n    @fill_slice(dst, 0, 4, 0);\n}\n",
            "E1007",
        ),
        (
            "neg_e1008_readonly_copy.fmx",
            "module n5;\nfn f(dst: [u8], src: [u8]) {\n    @copy_slice(inout dst, 0, src, 0, 4);\n}\n",
            "E1008",
        ),
        (
            "neg_e1008_readonly_move.fmx",
            "module n6;\nfn f(dst: [u8]) {\n    @move_slice(inout dst, 0, dst, 2, 4);\n}\n",
            "E1008",
        ),
        (
            "neg_e1008_readonly_fill.fmx",
            "module n7;\nfn f(dst: [u8]) {\n    @fill_slice(inout dst, 0, 4, 1);\n}\n",
            "E1008",
        ),
        (
            "neg_e1008_let_arr_fill.fmx",
            "module n8;\nfn f() {\n    let arr: [u8; 8] = zeroed();\n    @fill_slice(inout arr, 0, 4, 1);\n}\n",
            "E1008",
        ),
    ]
    for fname, code, code_id in neg_cases:
        nf = d / fname
        nf.write_text(code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or code_id not in out_all or "line " not in out_all:
            raise RuntimeError(
                f"Expected {code_id} line-numbered failure for {fname}, got rc={proc.returncode}: {out_all}"
            )

    print(
        "[PASS] stage1 #93 bulk slice intrinsics (@copy_slice/@move_slice/@fill_slice + OOB/overflow traps + freestanding C23/C99/C89) & dominated interval BCE (0 traps guarded, >=1 unguarded/mutated)"
    )


def verify_flatten_blocker_audit(stage1: Path, root: Path, work: Path, env: dict[str, str]) -> None:
    """Verify #120 Z2 `@flatten` 5-blocker compile-time audit (`E6001`) and `emit-tv --mode=flatten-audit`."""
    fdir = work / "flatten_audit_120"
    fdir.mkdir(parents=True, exist_ok=True)

    pos_cases = (
        (
            "flatten_pos_pure_struct_and_bce",
            (
                "module t;\n"
                "frozen struct Acc { pub v: i64 }\n"
                "@flatten fn step(inout a: Acc, x: i64) -> i64 { a.v = a.v + x; return a.v; }\n"
                "@flatten export \"C\" fn sum_guarded(buf: [u8], base: usize, n: usize) -> u64 {\n"
                "    var acc: u64 = 0;\n"
                "    if base <= buf.len && n <= buf.len - base {\n"
                "        for i in 0..n { acc += buf[base + i] as u64; }\n"
                "    }\n"
                "    return acc;\n"
                "}\n"
                "@flatten fn fixed_mask(arr: [i64; 4], idx: i64) -> i64 {\n"
                "    ghost assert idx >= 0;\n"
                "    return arr[idx & 3];\n"
                "}\n"
            ),
        ),
    )

    for name, code in pos_cases:
        fmx = fdir / f"{name}.fmx"
        diag = fdir / f"{name}.diag"
        wit = fdir / f"{name}.json"
        fmx.write_text(code, encoding="utf-8")
        run_cmd([str(stage1), "check", str(fmx), str(diag)], cwd=root, env=env)
        run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(fmx), str(wit)], cwd=root, env=env)
        data = json.loads(wit.read_text(encoding="utf-8"))
        if data.get("schema") != "fmx-tv-v3" or data.get("kind") != "flatten-audit":
            raise RuntimeError(f"flatten-audit positive `{name}` unexpected schema/kind: {data}")
        for fn in data.get("functions", []):
            if not fn.get("flattenAnnotated"):
                raise RuntimeError(f"flatten-audit positive `{name}` expected flattenAnnotated=true: {fn}")
            if (
                fn.get("escapeMax") != "NoEscape"
                or fn.get("aliasingDisjoint") is not True
                or fn.get("indirectCallCount") != 0
                or fn.get("topIntervalCount") != 0
                or fn.get("residualAssertCount") != 0
                or fn.get("effectMask") != 0
            ):
                raise RuntimeError(f"flatten-audit positive `{name}` unexpected blocker in witness: {fn}")

    neg_cases = (
        (
            "flatten_neg_blocker1_escape",
            "E6001",
            "module t; @flatten fn bad_esc(x: i64) -> *i64 using (Mem) { return raw(Mem) { @ptr_of(x) }; }\n",
            lambda fn: fn["escapeMax"] in ("ArgEscape", "GlobalEscape"),
        ),
        (
            "flatten_neg_blocker2_aliasing",
            "E6001",
            "module t; @flatten fn bad_alias(p: *i64) -> i64 { return *p; }\n",
            lambda fn: fn["aliasingDisjoint"] is False,
        ),
        (
            "flatten_neg_blocker3_indirect_call",
            "E6001",
            "module t; @flatten fn bad_indir(f: fn(i64) -> i64, x: i64) -> i64 { return f(x); }\n",
            lambda fn: fn["indirectCallCount"] >= 1,
        ),
        (
            "flatten_neg_blocker4_unguarded_slice",
            "E6001",
            "module t; @flatten fn bad_slice(buf: [u8], k: usize) -> u8 { return buf[k]; }\n",
            lambda fn: fn["topIntervalCount"] >= 1,
        ),
        (
            "flatten_neg_blocker4_wrap_index",
            "E6001",
            "module t; @flatten fn bad_wrap(buf: [u8], a: usize, b: usize) -> u8 { let idx: usize = @wrap_add.[usize](a, b); if idx < buf.len { return buf[idx]; } return 0; }\n",
            lambda fn: fn["topIntervalCount"] >= 1,
        ),
        (
            "flatten_neg_blocker5_effect_ffi",
            "E6001",
            "module t; extern \"C\" fn ext_ping() -> i64; @flatten fn bad_ffi() -> i64 using (FFI) { return ext_ping(); }\n",
            lambda fn: fn["effectMask"] != 0,
        ),
        (
            "flatten_neg_blocker5_residual_assert",
            "E6001",
            "module t; @flatten fn bad_assert(x: i64) -> i64 { @assert(x > 0); return x; }\n",
            lambda fn: fn["residualAssertCount"] >= 1,
        ),
        (
            "flatten_neg_attr_on_struct",
            "E1006",
            "module t; @flatten struct NotAFn { x: i64 }\n",
            None,
        ),
        (
            "flatten_neg_attr_with_arg",
            "E1006",
            "module t; @flatten(1) fn bad_arg() -> i64 { return 0; }\n",
            None,
        ),
    )

    for name, expected_code, code, witness_pred in neg_cases:
        fmx = fdir / f"{name}.fmx"
        diag = fdir / f"{name}.diag"
        fmx.write_text(code, encoding="utf-8")
        proc = run_cmd([str(stage1), "check", str(fmx), str(diag)], cwd=root, env=env, expect_success=False)
        diag_txt = diag.read_text(encoding="utf-8") if diag.is_file() else ""
        if proc.returncode == 0 or expected_code not in diag_txt:
            raise RuntimeError(
                f"flatten-audit negative `{name}` expected `{expected_code}`, got exit={proc.returncode}:\n{diag_txt}"
            )
        if witness_pred is not None:
            wit = fdir / f"{name}.json"
            run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(fmx), str(wit)], cwd=root, env=env)
            data = json.loads(wit.read_text(encoding="utf-8"))
            fns = data.get("functions", [])
            if not fns or not witness_pred(fns[0]):
                raise RuntimeError(f"flatten-audit witness predicate failed for `{name}`: {data}")

    print(
        f"[PASS] stage1 #120 Z2 @flatten 5-blocker audit + emit-tv --mode=flatten-audit "
        f"({len(pos_cases)} positive + {len(neg_cases)} negative cases verified)"
    )


def verify_in_readonly_borrow_and_flatten(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #124 A1: explicit `in` read-only borrow, MVS aliasing, C23 zero-copy, and @flatten >64B audit."""
    fdir = work / "in_borrow_124"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive E2E test: valid `in` borrow, forwarding `in -> in`, shared aliasing `in x, in x`,
    #    `@flatten` with >64B struct via `in` (and <=64B by value), and C23 `const ... * FMX_RESTRICT`.
    pos_fmx = fdir / "pos_in_borrow.fmx"
    pos_c = fdir / "pos_in_borrow.c"
    pos_exe = fdir / f"pos_in_borrow{exe_suffix}"
    pos_fmx.write_text(
        "module pos_in_borrow;\n"
        "struct BigBuf { pub data: [u8; 128], pub tag: i64 }\n"
        "struct SmallPair { pub a: i64, pub b: i64 }\n"
        "@flatten fn read_at(in b: BigBuf, idx: usize) -> i64 {\n"
        "    return (b.data[idx & 127] as i64) + b.tag;\n"
        "}\n"
        "@flatten fn sum_two(in x: BigBuf, in y: BigBuf, i: usize) -> i64 {\n"
        "    return read_at(in x, i) + read_at(in y, i + 1);\n"
        "}\n"
        "@flatten fn small_byval(s: SmallPair) -> i64 { return s.a + s.b; }\n"
        "fn main() -> i32 {\n"
        "    var buf: BigBuf = BigBuf.{ data: [0; 128], tag: 10 };\n"
        "    buf.data[0] = 5;\n"
        "    buf.data[1] = 7;\n"
        "    let v: i64 = sum_two(in buf, in buf, 0);\n"
        "    @assert(v == 32);\n"
        "    let sp: SmallPair = SmallPair.{ a: 3, b: 4 };\n"
        "    @assert(small_byval(sp) == 7);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit", str(pos_fmx), str(pos_c)], cwd=root, env=env)
    c_src = pos_c.read_text(encoding="utf-8")
    if "const BigBuf * FMX_RESTRICT" not in c_src:
        raise RuntimeError(f"Expected `const BigBuf * FMX_RESTRICT` in C23 output of {pos_fmx}")
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", str(pos_c), "-o", str(pos_exe)], cwd=root, env=env)
    run_cmd([str(pos_exe)], cwd=root, env=env)

    # 2. Negative tests
    neg_cases = [
        (
            "in_neg_reassign_param",
            "module t; struct S { pub x: i64 } fn f(in s: S) -> i64 { s = S.{ x: 1 }; return s.x; }\n",
            "E1008",
        ),
        (
            "in_neg_mutate_field",
            "module t; struct S { pub x: i64 } fn f(in s: S) -> i64 { s.x = 2; return s.x; }\n",
            "E1008",
        ),
        (
            "in_neg_mutate_index",
            "module t; struct B { pub arr: [i64; 4] } fn f(in b: B) -> i64 { b.arr[0] = 9; return b.arr[0]; }\n",
            "E1008",
        ),
        (
            "in_neg_forward_to_inout",
            "module t; struct S { pub x: i64 } fn mut_s(inout s: S) -> unit { s.x = 1; } fn f(in s: S) -> unit { mut_s(inout s); }\n",
            "E1008",
        ),
        (
            "in_neg_mvs_inout_in_conflict",
            "module t; struct S { pub x: i64 } fn g(inout a: S, in b: S) -> i64 { a.x = b.x; return a.x; } fn main() -> i32 { var s: S = S.{ x: 1 }; return g(inout s, in s) as i32; }\n",
            "E1003",
        ),
        (
            "in_neg_mvs_in_inout_conflict",
            "module t; struct S { pub x: i64 } fn g(in a: S, inout b: S) -> i64 { b.x = a.x; return b.x; } fn main() -> i32 { var s: S = S.{ x: 1 }; return g(in s, inout s) as i32; }\n",
            "E1003",
        ),
        (
            "in_neg_missing_call_in",
            "module t; struct S { pub x: i64 } fn f(in s: S) -> i64 { return s.x; } fn main() -> i32 { let s: S = S.{ x: 1 }; return f(s) as i32; }\n",
            "E1007",
        ),
        (
            "in_neg_unexpected_call_in",
            "module t; struct S { pub x: i64 } fn f(s: S) -> i64 { return s.x; } fn main() -> i32 { let s: S = S.{ x: 1 }; return f(in s) as i32; }\n",
            "E1007",
        ),
        (
            "flatten_neg_large_struct_export_byval",
            'module t; frozen struct Big { pub data: [u8; 128] } @flatten export "C" fn bad(b: Big) -> u8 { return b.data[0]; }\n',
            "E6001",
        ),
        (
            "flatten_neg_large_struct_pub_byval",
            "module t; frozen struct Big { pub data: [u8; 128] } @flatten pub fn bad(b: Big) -> u8 { return b.data[0]; }\n",
            "E6001",
        ),
        (
            "flatten_neg_large_struct_generic_impl_byval",
            "module t; struct Box[T] { pub v: T } struct Big { pub data: [u8; 128] } impl[T] Box[T] { @flatten fn bad(self, b: Big) -> u8 { return b.data[0]; } }\n",
            "E6001",
        ),
        (
            "flatten_neg_large_struct_generic_byval",
            "module t; struct Big { pub data: [u8; 128] } @flatten fn bad[T](b: Big, x: T) -> T { let _u: u8 = b.data[0]; return x; }\n",
            "E6001",
        ),
        (
            "flatten_neg_large_struct_var_byval",
            "module t; struct Big { pub data: [u8; 128] } @flatten fn bad(var b: Big) -> u8 { return b.data[0]; }\n",
            "E6001",
        ),
        (
            "flatten_neg_large_struct_sink_byval",
            "module t; struct Big { pub data: [u8; 128] } @flatten fn bad(sink b: Big) -> u8 { return b.data[0]; }\n",
            "E6001",
        ),
        (
            "flatten_neg_large_array_byval",
            "module t; @flatten fn bad_arr(a: [u64; 16]) -> u64 { return a[0]; }\n",
            "E6001",
        ),
    ]

    for name, src, expected_code in neg_cases:
        fmx = fdir / f"{name}.fmx"
        fmx.write_text(src, encoding="utf-8")
        proc = subprocess.run(
            [str(stage1), "check", str(fmx)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        diag_txt = (proc.stderr or "") + (proc.stdout or "")
        if proc.returncode == 0 or expected_code not in diag_txt:
            raise RuntimeError(
                f"in-borrow negative `{name}` expected `{expected_code}`, got exit={proc.returncode}:\n{diag_txt}"
            )

    print(f"[PASS] stage1 #124 A1 `in` read-only borrow + @flatten >64B audit (1 positive + {len(neg_cases)} negative cases verified)")


def verify_slice_views_and_flat_branch(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #124 A2 (non-escaping slice views + sub-slicing) & A3 Step 1 (flattened CORE_BRANCH + CORE_BIND)."""
    fdir = work / "slice_views_flat_branch_124"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive E2E: `in [u8]` / `inout [u8]`, zero-copy sub-slicing from `[u8; N]` and `[u8]`,
    #    local slice views, and `@flatten` cursor-BCE (0 traps).
    pos_fmx = fdir / "pos_slice_views.fmx"
    pos_c = fdir / "pos_slice_views.c"
    pos_exe = fdir / f"pos_slice_views{exe_suffix}"
    pos_fmx.write_text(
        "module pos_slice_views;\n"
        "@flatten fn sum_in(in s: [u8]) -> u64 {\n"
        "    var acc: u64 = 0;\n"
        "    var i: usize = 0;\n"
        "    while i < s.len { acc = acc + (s[i] as u64); i += 1; }\n"
        "    return acc;\n"
        "}\n"
        "@flatten fn xor_mut(inout dst: [u8], in src: [u8], k: u8) -> usize {\n"
        "    var p: usize = 0;\n"
        "    while p + 4 <= dst.len && p + 4 <= src.len {\n"
        "        dst[p] = src[p] ^ k;\n"
        "        dst[p + 1] = src[p + 1] ^ k;\n"
        "        dst[p + 2] = src[p + 2] ^ k;\n"
        "        dst[p + 3] = src[p + 3] ^ k;\n"
        "        p += 4;\n"
        "    }\n"
        "    return p;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    var a: [u8; 32] = [0; 32];\n"
        "    var b: [u8; 32] = [0; 32];\n"
        "    for i in 0..16 { a[i] = (i + 1) as u8; }\n"
        "    let n: usize = xor_mut(inout b[4..12], in a[0..8], 0xFF);\n"
        "    @assert(n == 8);\n"
        "    @assert(b[4] == (1 ^ 0xFF));\n"
        "    let v: [u8] = a[0..8];\n"
        "    let sub: [u8] = v[2..6];\n"
        "    @assert(sum_in(in sub) == (3 + 4 + 5 + 6));\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit", str(pos_fmx), str(pos_c)], cwd=root, env=env)
    c_src = pos_c.read_text(encoding="utf-8")
    if "const uint8_t * FMX_RESTRICT s, size_t s_len" not in c_src:
        raise RuntimeError(f"Expected zero-copy `const uint8_t * FMX_RESTRICT s, size_t s_len` in {pos_c}")
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", str(pos_c), "-o", str(pos_exe)], cwd=root, env=env)
    run_cmd([str(pos_exe)], cwd=root, env=env)

    # 2. Negative tests: `in [u8]` element mutation (`E1008`), mutable view from immutable binding (`E1008`),
    #    and slice view escape via return type / return sub-slice / struct field (`E1004`).
    neg_cases = [
        (
            "slice_in_elem_write_e1008",
            "module t; fn bad(in s: [u8]) { if s.len > 0 { s[0] = 1; } }\n",
            "E1008",
        ),
        (
            "slice_var_view_of_in_e1008",
            "module t; fn bad(in s: [u8]) { var m: [u8] = s[0..2]; m[0] = 1; }\n",
            "E1008",
        ),
        (
            "slice_return_type_escape_e1004",
            "module t; fn bad() -> [u8] { var a: [u8; 4] = [1, 2, 3, 4]; return a[0..2]; }\n",
            "E1004",
        ),
        (
            "slice_return_subslice_escape_e1004",
            "module t; fn bad() -> i64 { var a: [u8; 4] = [1, 2, 3, 4]; return a[0..2]; }\n",
            "E1004",
        ),
        (
            "slice_struct_field_escape_e1004",
            "module t; struct Holder { pub view: [u8] }\n",
            "E1004",
        ),
    ]
    for name, code, expected_code in neg_cases:
        nf = fdir / f"{name}.fmx"
        nf.write_text(code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or expected_code not in out_all:
            raise RuntimeError(f"Expected {expected_code} for {name}, got rc={proc.returncode} output={out_all!r}")

    # 3. Flattened CORE_BRANCH + CORE_BIND verification on payload-enum `match` and `catch =>`
    flat_fmx = fdir / "flat_branch.fmx"
    flat_core = fdir / "flat_branch.fcore"
    flat_fmx.write_text(
        "module flat_branch;\n"
        "enum Ev { Empty, Val(i64) }\n"
        "fn may_fail(x: i64) -> i64 ! i64 { if x < 0 { fail 9; } return x; }\n"
        "fn test_all(ev: Ev, x: i64) -> i64 {\n"
        "    var acc: i64 = may_fail(x) catch e => e;\n"
        "    match ev {\n"
        "        Ev.Empty => { acc += 1; }\n"
        "        Ev.Val(v) => { acc += v; }\n"
        "    }\n"
        "    return acc;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-core", str(flat_fmx), str(flat_core)], cwd=root, env=env)
    core_txt = flat_core.read_text(encoding="utf-8")
    for tok in ("; F-Core IR v2", "; verifier: ok", "CORE_BRANCH ", "CORE_LET[mut] acc"):
        if tok not in core_txt:
            raise RuntimeError(f"Expected `{tok}` in F-Core v2 dump, got:\n{core_txt}")
    for bad in ("CORE_BRANCH[if]", "CORE_BRANCH[match]", "CORE_BRANCH[catch]"):
        if bad in core_txt:
            raise RuntimeError(f"Unexpected legacy `{bad}` in flattened F-Core dump")

    print("[PASS] stage1 #124 A2+A3: non-escaping slice views, sub-slicing BCE, E1008/E1004, and flattened CORE_BRANCH + CORE_BIND")


def verify_cursor_flatten_sync_and_expr_if_match(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify DynamicCursorBce `@flatten` Pass 2 sync and first-class `if`/`match` RHS value expressions."""
    fdir = work / "cursor_flatten_and_expr_if_match"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive: `@flatten` dual-slice `while pos + 4 <= src.len && pos + 4 <= dst.len`
    #    passes `check`, `emit-tv --mode=flatten-audit` (topIntervalCount == 0, residualAssertCount == 0),
    #    and strict `-std=c23 -pedantic` compilation + execution.
    pos_cursor = fdir / "pos_cursor_flatten.fmx"
    pos_cursor_tv = fdir / "pos_cursor_flatten.tv.json"
    pos_cursor_c = fdir / "pos_cursor_flatten.c"
    pos_cursor_exe = fdir / f"pos_cursor_flatten{exe_suffix}"
    pos_cursor.write_text(
        "module pos_cursor_flatten;\n"
        "@flatten\n"
        "export \"C\" fn dual_copy4(inout dst: [u8], src: [u8]) -> u64 {\n"
        "    var pos: usize = 0;\n"
        "    var acc: u64 = 0;\n"
        "    while pos + 4 <= src.len && pos + 4 <= dst.len {\n"
        "        dst[pos] = src[pos];\n"
        "        dst[pos + 1] = src[pos + 1];\n"
        "        dst[pos + 2] = src[pos + 2];\n"
        "        dst[pos + 3] = src[pos + 3];\n"
        "        acc = acc + (src[pos] as u64) + (src[pos + 3] as u64);\n"
        "        pos = pos + 4;\n"
        "    }\n"
        "    return acc;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    var src: [u8; 8] = [0; 8];\n"
        "    var dst: [u8; 8] = [0; 8];\n"
        "    for i in 0..8 { src[i] = (i + 1) as u8; }\n"
        "    let s: u64 = dual_copy4(inout dst, src);\n"
        "    @assert(s == (1 + 4 + 5 + 8));\n"
        "    @assert(dst[7] == 8);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_cursor)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(pos_cursor), str(pos_cursor_tv)], cwd=root, env=env)
    tv_data = json.loads(pos_cursor_tv.read_text(encoding="utf-8"))
    flat_fn = next(f for f in tv_data["functions"] if f["name"] == "dual_copy4")
    if not flat_fn["flattenAnnotated"] or flat_fn["topIntervalCount"] != 0 or flat_fn["residualAssertCount"] != 0:
        raise RuntimeError(f"Expected clean flatten-audit for dual_copy4, got: {flat_fn}")
    run_cmd([str(stage1), "emit", str(pos_cursor), str(pos_cursor_c)], cwd=root, env=env)
    run_cmd(
        [cc, "-std=c23", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror",
         str(pos_cursor_c), str(root / "runtime/fermix_std.c"),
         "-I", str(root / "runtime"),
         *(["-pthread"] if os.name != "nt" else []),
         "-o", str(pos_cursor_exe)],
        cwd=root,
        env=env,
    )
    run_cmd([str(pos_cursor_exe)], cwd=root, env=env)

    # 2. Negative: `@flatten` out-of-range `src[pos + 4]` under `pos + 4 <= src.len` rejected with E6001
    neg_oob = fdir / "neg_cursor_oob.fmx"
    neg_oob.write_text(
        "module neg_cursor_oob;\n"
        "@flatten\n"
        "fn bad_oob(src: [u8]) -> u64 {\n"
        "    var pos: usize = 0;\n"
        "    var acc: u64 = 0;\n"
        "    while pos + 4 <= src.len {\n"
        "        acc = acc + (src[pos + 4] as u64);\n"
        "        pos += 4;\n"
        "    }\n"
        "    return acc;\n"
        "}\n",
        encoding="utf-8",
    )
    p_oob = subprocess.run([str(stage1), "check", str(neg_oob)], cwd=root, env=env, text=True, capture_output=True)
    if p_oob.returncode == 0 or "E6001" not in (p_oob.stdout + p_oob.stderr):
        raise RuntimeError(f"Expected E6001 for out-of-range cursor access, got rc={p_oob.returncode}: {p_oob.stdout}{p_oob.stderr}")

    # 3. Negative: `@flatten` signed cursor without `pos >= 0` rejected with E6001
    neg_signed = fdir / "neg_cursor_signed.fmx"
    neg_signed.write_text(
        "module neg_cursor_signed;\n"
        "@flatten\n"
        "fn bad_signed(src: [u8], pos: i64) -> u64 {\n"
        "    if pos + 4 <= src.len {\n"
        "        return src[pos + 3] as u64;\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    p_signed = subprocess.run([str(stage1), "check", str(neg_signed)], cwd=root, env=env, text=True, capture_output=True)
    if p_signed.returncode == 0 or "E6001" not in (p_signed.stdout + p_signed.stderr):
        raise RuntimeError(f"Expected E6001 for unproven non-negative signed cursor, got rc={p_signed.returncode}: {p_signed.stdout}{p_signed.stderr}")

    # 4. Positive: `let x = if ... else ...` & `let y = match pkt { ... }` (payload enum + block arms),
    #    strict portable C23 (zero GNU `({...})`), and `emit-core` CORE_BRANCH + CORE_BIND.
    pos_expr = fdir / "pos_expr_if_match.fmx"
    pos_expr_c = fdir / "pos_expr_if_match.c"
    pos_expr_core = fdir / "pos_expr_if_match.core"
    pos_expr_exe = fdir / f"pos_expr_if_match{exe_suffix}"
    pos_expr.write_text(
        "module pos_expr_if_match;\n"
        "enum Ev { None, Val(u64), Pair(u64, u64) }\n"
        "fn eval_ev(e: Ev, flag: bool) -> u64 {\n"
        "    let base: u64 = match e {\n"
        "        Ev.None => 0,\n"
        "        Ev.Val(v) => v + 1,\n"
        "        Ev.Pair(a, b) => { let s: u64 = a + b; s * 2 },\n"
        "    };\n"
        "    let adj: u64 = if flag { let k: u64 = base + 3; k } else if base > 5 { base - 1 } else { 1 };\n"
        "    var res: u64 = 0;\n"
        "    res = match e { Ev.None => adj, Ev.Val(v) => adj + v, Ev.Pair(a, b) => adj + a + b };\n"
        "    return if res > 20 { res } else { res + 10 };\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    @assert(eval_ev(Ev.None, false) == 11);\n"
        "    @assert(eval_ev(Ev.Val(5), true) == 24);\n"
        "    @assert(eval_ev(Ev.Pair(3, 4), false) == 30);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_expr)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-core", str(pos_expr), str(pos_expr_core)], cwd=root, env=env)
    core_txt = pos_expr_core.read_text(encoding="utf-8")
    if "; F-Core IR v2" not in core_txt or "; verifier: ok" not in core_txt:
        raise RuntimeError(f"Expected F-Core IR v2 and verifier ok in emit-core output")
    run_cmd([str(stage1), "emit", str(pos_expr), str(pos_expr_c)], cwd=root, env=env)
    c_txt = pos_expr_c.read_text(encoding="utf-8")
    if "({" in c_txt:
        raise RuntimeError("Found forbidden GNU statement expression `({` in emitted C23!")
    run_cmd(
        [cc, "-std=c23", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror",
         str(pos_expr_c), str(root / "runtime/fermix_std.c"),
         "-I", str(root / "runtime"),
         *(["-pthread"] if os.name != "nt" else []),
         "-o", str(pos_expr_exe)],
        cwd=root,
        env=env,
    )
    run_cmd([str(pos_expr_exe)], cwd=root, env=env)

    # 5. Negative: `let x = if cond { 1 };` (missing `else`) rejected with E1006
    neg_if_no_else = fdir / "neg_if_no_else.fmx"
    neg_if_no_else.write_text(
        "module neg_if_no_else;\n"
        "fn f(c: bool) -> i64 {\n"
        "    let x: i64 = if c { 1 };\n"
        "    return x;\n"
        "}\n",
        encoding="utf-8",
    )
    p_no_else = subprocess.run([str(stage1), "check", str(neg_if_no_else)], cwd=root, env=env, text=True, capture_output=True)
    if p_no_else.returncode == 0 or "E1006" not in (p_no_else.stdout + p_no_else.stderr):
        raise RuntimeError(f"Expected E1006 for if-expr missing else, got rc={p_no_else.returncode}: {p_no_else.stdout}{p_no_else.stderr}")

    # 6. Negative: incompatible branch types `let x = if c { true } else { 1 };` rejected with E1006
    neg_if_mismatch = fdir / "neg_if_mismatch.fmx"
    neg_if_mismatch.write_text(
        "module neg_if_mismatch;\n"
        "fn f(c: bool) -> i64 {\n"
        "    let x: i64 = if c { true } else { 1 };\n"
        "    return x;\n"
        "}\n",
        encoding="utf-8",
    )
    p_mm = subprocess.run([str(stage1), "check", str(neg_if_mismatch)], cwd=root, env=env, text=True, capture_output=True)
    if p_mm.returncode == 0 or "E1006" not in (p_mm.stdout + p_mm.stderr):
        raise RuntimeError(f"Expected E1006 for incompatible if-expr branch types, got rc={p_mm.returncode}: {p_mm.stdout}{p_mm.stderr}")

    # 7. Negative: non-exhaustive `let y: u64 = match ...` rejected with E1008
    neg_match_nonexh = fdir / "neg_match_nonexh.fmx"
    neg_match_nonexh.write_text(
        "module neg_match_nonexh;\n"
        "enum Color { Red, Green, Blue }\n"
        "fn f(c: Color) -> u64 {\n"
        "    let y: u64 = match c {\n"
        "        Color.Red => 1,\n"
        "        Color.Green => 2,\n"
        "    };\n"
        "    return y;\n"
        "}\n",
        encoding="utf-8",
    )
    p_nonexh = subprocess.run([str(stage1), "check", str(neg_match_nonexh)], cwd=root, env=env, text=True, capture_output=True)
    if p_nonexh.returncode == 0 or "E3005" not in (p_nonexh.stdout + p_nonexh.stderr):
        raise RuntimeError(f"Expected E3005 for non-exhaustive match-expr, got rc={p_nonexh.returncode}: {p_nonexh.stdout}{p_nonexh.stderr}")

    print("[PASS] cursor_flatten_sync_and_expr_if_match (pos+neg @flatten cursor BCE + portable if/match RHS exprs)")


def verify_dynamic_subslice_flatten_audit(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify dynamic lower-bound zero-copy sub-slices (`wire[17..ct_end]`, `pkt[q_next..pkt.len]`) in `@flatten` Pass 2 & C23 codegen."""
    fdir = work / "dynamic_subslice_flatten"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive: guarded `wire[17..ct_end]`, `pkt[q_next..pkt.len]`, and `buf[lo..hi]`
    #    pass `check`, `emit-tv --mode=flatten-audit` (topIntervalCount == 0, residualAssertCount == 0),
    #    emit 0 `fmx_idx_check`/`fmx_subslice_off`/`fermix_trap` calls in `@flatten` functions,
    #    and compile/execute cleanly under strict `-std=c23 -pedantic`.
    pos_fmx = fdir / "pos_dynamic_subslice.fmx"
    pos_tv = fdir / "pos_dynamic_subslice.tv.json"
    pos_c = fdir / "pos_dynamic_subslice.c"
    pos_exe = fdir / f"pos_dynamic_subslice{exe_suffix}"
    pos_fmx.write_text(
        "module pos_dynamic_subslice;\n"
        "@flatten\n"
        "export \"C\" fn quic_slice_early_exit(in wire: [u8], ct_end: usize) -> u64 {\n"
        "    if wire.len < ct_end || ct_end < 17 { return 0; }\n"
        "    let body: [u8] = wire[17..ct_end];\n"
        "    var acc: u64 = 0;\n"
        "    for i in 0..body.len { acc = @wrap_add.[u64](acc, body[i] as u64); }\n"
        "    return acc;\n"
        "}\n"
        "@flatten\n"
        "export \"C\" fn dns_tail_early_exit(in pkt: [u8], q_next: usize) -> u64 {\n"
        "    if q_next > pkt.len { return 0; }\n"
        "    let rest: [u8] = pkt[q_next..pkt.len];\n"
        "    var pos: usize = 0;\n"
        "    var acc: u64 = 0;\n"
        "    while pos + 4 <= rest.len {\n"
        "        acc = @wrap_add.[u64](acc, (rest[pos] as u64) + (rest[pos + 3] as u64));\n"
        "        pos += 4;\n"
        "    }\n"
        "    return acc;\n"
        "}\n"
        "@flatten\n"
        "export \"C\" fn dyn_lo_hi_pos_if(in buf: [u8], lo: usize, hi: usize) -> u64 {\n"
        "    if lo <= hi && hi <= buf.len {\n"
        "        let sub: [u8] = buf[lo..hi];\n"
        "        var acc: u64 = 0;\n"
        "        for i in 0..sub.len { acc = @wrap_add.[u64](acc, sub[i] as u64); }\n"
        "        return acc;\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    var buf: [u8; 32] = [0; 32];\n"
        "    for i in 0..32 { buf[i] = (i + 1) as u8; }\n"
        "    @assert(quic_slice_early_exit(in buf[0..32], 21) == (18 + 19 + 20 + 21));\n"
        "    @assert(quic_slice_early_exit(in buf[0..32], 10) == 0);\n"
        "    @assert(dns_tail_early_exit(in buf[0..32], 24) == (25 + 28 + 29 + 32));\n"
        "    @assert(dyn_lo_hi_pos_if(in buf[0..32], 2, 5) == (3 + 4 + 5));\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_fmx)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(pos_fmx), str(pos_tv)], cwd=root, env=env)
    tv_data = json.loads(pos_tv.read_text(encoding="utf-8"))
    for fname in ("quic_slice_early_exit", "dns_tail_early_exit", "dyn_lo_hi_pos_if"):
        ff = next(f for f in tv_data["functions"] if f["name"] == fname)
        if not ff["flattenAnnotated"] or ff["topIntervalCount"] != 0 or ff["residualAssertCount"] != 0:
            raise RuntimeError(f"Expected clean flatten-audit for {fname}, got: {ff}")
    run_cmd([str(stage1), "emit", str(pos_fmx), str(pos_c)], cwd=root, env=env)
    c_text = pos_c.read_text(encoding="utf-8")
    for fname in ("quic_slice_early_exit", "dns_tail_early_exit", "dyn_lo_hi_pos_if"):
        idx = c_text.find(f" {fname}(")
        if idx < 0:
            raise RuntimeError(f"Function {fname} not found in emitted C23")
        fn_end = c_text.find("\n}\n", idx)
        body_c = c_text[idx:fn_end]
        for forbidden in ("fmx_idx_check(", "fmx_subslice_off(", "fermix_trap(", "fermix_trap_code("):
            if forbidden in body_c:
                raise RuntimeError(f"Forbidden trap/check {forbidden} emitted in @flatten {fname}")
    run_cmd(
        [cc, "-std=c23", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror",
         str(pos_c), str(root / "runtime/fermix_std.c"),
         "-I", str(root / "runtime"),
         *(["-pthread"] if os.name != "nt" else []),
         "-o", str(pos_exe)],
        cwd=root,
        env=env,
    )
    run_cmd([str(pos_exe)], cwd=root, env=env)

    # 2. Negative cases: unguarded or partially guarded dynamic sub-slices MUST be rejected with E6001
    neg_cases = [
        (
            "neg_missing_lo_guard.fmx",
            "module neg_missing_lo_guard;\n"
            "@flatten\n"
            "fn bad_lo(in wire: [u8], ct_end: usize) -> u64 {\n"
            "    if wire.len < ct_end { return 0; }\n"
            "    let body: [u8] = wire[17..ct_end];\n"
            "    return body.len as u64;\n"
            "}\n",
        ),
        (
            "neg_missing_hi_guard.fmx",
            "module neg_missing_hi_guard;\n"
            "@flatten\n"
            "fn bad_hi(in wire: [u8], ct_end: usize) -> u64 {\n"
            "    if ct_end < 17 { return 0; }\n"
            "    let body: [u8] = wire[17..ct_end];\n"
            "    return body.len as u64;\n"
            "}\n",
        ),
        (
            "neg_dns_unguarded.fmx",
            "module neg_dns_unguarded;\n"
            "@flatten\n"
            "fn bad_dns(in pkt: [u8], q_next: usize) -> u64 {\n"
            "    let rest: [u8] = pkt[q_next..pkt.len];\n"
            "    return rest.len as u64;\n"
            "}\n",
        ),
        (
            "neg_signed_missing_nonneg.fmx",
            "module neg_signed_missing_nonneg;\n"
            "@flatten\n"
            "fn bad_signed(in pkt: [u8], q_next: i64) -> u64 {\n"
            "    if q_next > (pkt.len as i64) { return 0; }\n"
            "    let rest: [u8] = pkt[q_next..pkt.len];\n"
            "    return rest.len as u64;\n"
            "}\n",
        ),
        (
            "neg_wrong_demorgan_and.fmx",
            "module neg_wrong_demorgan_and;\n"
            "@flatten\n"
            "fn bad_demorgan(in wire: [u8], ct_end: usize) -> u64 {\n"
            "    if wire.len < ct_end && ct_end < 17 { return 0; }\n"
            "    let body: [u8] = wire[17..ct_end];\n"
            "    return body.len as u64;\n"
            "}\n",
        ),
    ]
    for fname, src_code in neg_cases:
        nf = fdir / fname
        nf.write_text(src_code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, text=True, capture_output=True)
        if proc.returncode == 0 or "E6001" not in (proc.stdout + proc.stderr):
            raise RuntimeError(
                f"Expected E6001 for {fname}, got rc={proc.returncode}: {proc.stdout}{proc.stderr}"
            )
    print("[PASS] dynamic sub-slice @flatten Pass 2 + C23 BCE positive & 5 E6001 negative tests")


def verify_early_exit_const_idx_and_fcore_funnel(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify Wave 12: early-exit post-dominating constant-index BCE in `@flatten` Pass 2 + `#124` A3 F-Core funnel guard."""
    fdir = work / "wave12_early_exit_fcore"
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Positive: early-exit guards (`pkt.len < 12`, `12 > pkt.len`, `pkt.len <= 11`) discharge `pkt[0]`..`pkt[11]`
    pos_fmx = fdir / "pos_early_exit_const_idx.fmx"
    pos_tv = fdir / "pos_early_exit_const_idx.tv.json"
    pos_c = fdir / "pos_early_exit_const_idx.c"
    pos_exe = fdir / f"pos_early_exit_const_idx{exe_suffix}"
    pos_fmx.write_text(
        "module pos_early_exit_const_idx;\n"
        "enum Tag { Empty, Val(u64) }\n"
        "@flatten\n"
        "export \"C\" fn dns_lt_guard(in pkt: [u8]) -> u64 {\n"
        "    if pkt.len < 12 { return 0; }\n"
        "    return ((pkt[0] as u64) << 8) | (pkt[11] as u64);\n"
        "}\n"
        "@flatten\n"
        "export \"C\" fn dns_gt_swapped_guard(in pkt: [u8]) -> u64 {\n"
        "    if 12 > pkt.len { return 0; }\n"
        "    return ((pkt[0] as u64) << 8) | (pkt[11] as u64);\n"
        "}\n"
        "@flatten\n"
        "export \"C\" fn dns_le_guard(in pkt: [u8]) -> u64 {\n"
        "    if pkt.len <= 11 { return 0; }\n"
        "    return ((pkt[0] as u64) << 8) | (pkt[11] as u64);\n"
        "}\n"
        "fn fcore_match_probe(t: Tag, flag: bool) -> u64 {\n"
        "    let base: u64 = match t {\n"
        "        Tag.Empty => 10,\n"
        "        Tag.Val(v) => v,\n"
        "    };\n"
        "    let bonus: u64 = match flag {\n"
        "        true => 5,\n"
        "        false => 0,\n"
        "    };\n"
        "    return base + bonus;\n"
        "}\n"
        "fn main() -> i32 {\n"
        "    var hdr: [u8; 16] = [0; 16];\n"
        "    hdr[0] = 0xAB;\n"
        "    hdr[11] = 0xCD;\n"
        "    @assert(dns_lt_guard(in hdr[0..16]) == 0xABCD);\n"
        "    @assert(dns_lt_guard(in hdr[0..11]) == 0);\n"
        "    @assert(dns_gt_swapped_guard(in hdr[0..16]) == 0xABCD);\n"
        "    @assert(dns_gt_swapped_guard(in hdr[0..11]) == 0);\n"
        "    @assert(dns_le_guard(in hdr[0..16]) == 0xABCD);\n"
        "    @assert(dns_le_guard(in hdr[0..11]) == 0);\n"
        "    @assert(fcore_match_probe(Tag.Val(37), true) == 42);\n"
        "    @assert(fcore_match_probe(Tag.Empty, false) == 10);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_fmx)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-tv", "--mode=flatten-audit", str(pos_fmx), str(pos_tv)], cwd=root, env=env)
    tv_data = json.loads(pos_tv.read_text(encoding="utf-8"))
    for fname in ("dns_lt_guard", "dns_gt_swapped_guard", "dns_le_guard"):
        ff = next(f for f in tv_data["functions"] if f["name"] == fname)
        if not ff["flattenAnnotated"] or ff["topIntervalCount"] != 0 or ff["residualAssertCount"] != 0:
            raise RuntimeError(f"Expected clean flatten-audit for {fname}, got: {ff}")
    run_cmd([str(stage1), "emit", str(pos_fmx), str(pos_c)], cwd=root, env=env)
    c_text = pos_c.read_text(encoding="utf-8")
    for fname in ("dns_lt_guard", "dns_gt_swapped_guard", "dns_le_guard"):
        idx = c_text.find(f" {fname}(")
        if idx < 0:
            raise RuntimeError(f"Function {fname} not found in emitted C23")
        fn_end = c_text.find("\n}\n", idx)
        body_c = c_text[idx:fn_end]
        for forbidden in ("fmx_idx_check(", "fermix_trap(", "fermix_trap_code("):
            if forbidden in body_c:
                raise RuntimeError(f"Forbidden trap/check {forbidden} emitted in @flatten {fname}")
    run_cmd(
        [cc, "-std=c23", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror",
         str(pos_c), str(root / "runtime/fermix_std.c"),
         "-I", str(root / "runtime"),
         *(["-pthread"] if os.name != "nt" else []),
         "-o", str(pos_exe)],
        cwd=root,
        env=env,
    )
    run_cmd([str(pos_exe)], cwd=root, env=env)

    # 2. Negative cases: out-of-range constant index (`pkt[12]` after `pkt.len < 12`) & unguarded `pkt[0]` MUST fail with E6001
    neg_cases = [
        (
            "neg_early_exit_oob_12.fmx",
            "module neg_early_exit_oob_12;\n"
            "@flatten\n"
            "fn bad_oob(in pkt: [u8]) -> u64 {\n"
            "    if pkt.len < 12 { return 0; }\n"
            "    return pkt[12] as u64;\n"
            "}\n",
        ),
        (
            "neg_unguarded_const_0.fmx",
            "module neg_unguarded_const_0;\n"
            "@flatten\n"
            "fn bad_unguarded(in pkt: [u8]) -> u64 {\n"
            "    return pkt[0] as u64;\n"
            "}\n",
        ),
    ]
    for fname, code in neg_cases:
        nf = fdir / fname
        nf.write_text(code, encoding="utf-8")
        res = subprocess.run(
            [str(stage1), "check", str(nf)],
            cwd=root,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        combined = (res.stdout or "") + (res.stderr or "")
        if res.returncode == 0 or "E6001" not in combined:
            raise RuntimeError(
                f"Expected E6001 rejection for {fname}, got rc={res.returncode}: {combined}"
            )

    # 3. #124 A3 F-Core single-funnel regression guard: retired scanners stay gone
    emit_c23_src = (root / "bootstrap/stage1/src/emit_c23.fmx").read_text(encoding="utf-8")
    emit_expr_src = (root / "bootstrap/stage1/src/emit_expr.fmx").read_text(encoding="utf-8")
    for retired in (
        "fn match_uses_payload_enum(",
        "fn match_uses_bool_pat(",
        "fn collect_where_slice_bounds(",
        "fn collect_cond_slice_bounds(",
        "fn collect_negated_early_exit_bounds(",
        "fn emit_one_lifted_closure(",
    ):
        if retired in emit_c23_src:
            raise RuntimeError(f"Retired #124 A3 scanner reappeared in emit_c23.fmx: {retired}")
    for retired in (
        "fn is_pure_bitmask_idx_expr(",
        "fn skip_closure_expr_end(",
    ):
        if retired in emit_expr_src:
            raise RuntimeError(f"Retired #124 A3 scanner reappeared in emit_expr.fmx: {retired}")
    print("[OK] verify_wave12_early_exit_const_idx_and_fcore_funnel passed")

