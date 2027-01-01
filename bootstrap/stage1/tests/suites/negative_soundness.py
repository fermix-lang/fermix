"""Unified Negative Soundness Suite (raw(Mem), CLI pass unification, HIR CFG limits)."""

from __future__ import annotations

import subprocess
from pathlib import Path

NEGATIVE_CASES: tuple[tuple[str, str, str], ...] = (
    (
        "raw_mem_ptr_var_index",
        "E2007",
        "module ns_ptr_var_index;\n"
        "fn bad(p: *var i64) -> i64 {\n"
        "    return p[0];\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "raw_mem_ptr_ro_index",
        "E2007",
        "module ns_ptr_ro_index;\n"
        "fn bad(p: *i64) -> i64 {\n"
        "    return p[0];\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "raw_mem_unary_deref",
        "E2007",
        "module ns_unary_deref;\n"
        "fn bad(p: *var i64) -> i64 {\n"
        "    return *p;\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "raw_mem_int_to_ptr",
        "E2007",
        "module ns_int_to_ptr;\n"
        "fn bad(addr: usize) -> usize {\n"
        "    let p: *u8 = @int_to_ptr.[u8](addr);\n"
        "    return @ptr_to_int(p);\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "raw_mem_volatile_read",
        "E2007",
        "module ns_volatile_read;\n"
        "fn bad(addr: usize) -> u64 {\n"
        "    let p: *u64 = @int_to_ptr.[u64](addr);\n"
        "    return @volatile_read.[u64](p);\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "raw_mem_volatile_write",
        "E2007",
        "module ns_volatile_write;\n"
        "fn bad(addr: usize) {\n"
        "    let p: *var u64 = @int_to_ptr.[u64](addr) as *var u64;\n"
        "    @volatile_write.[u64](p, 1);\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "raw_mem_ptr_of",
        "E2007",
        "module ns_ptr_of;\n"
        "fn bad() -> usize {\n"
        "    var x: i64 = 1;\n"
        "    return @ptr_to_int(@ptr_of(x));\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "raw_mem_ptr_mut",
        "E2007",
        "module ns_ptr_mut;\n"
        "fn bad() -> i64 {\n"
        "    var x: i64 = 1;\n"
        "    let p: *var i64 = @ptr_mut(x);\n"
        "    return *p;\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "hir_cfg_max_blocks",
        "E3003",
        "module ns_cfg_blocks;\n"
        "fn big(cond: bool) -> i64 {\n"
        "    var x: i64 = 0;\n"
        + "".join("    if cond { x += 1; }\n" for _ in range(1100))
        + "    return x;\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "hir_cfg_max_move_words",
        "E3003",
        "module ns_cfg_symbols;\n"
        "fn many() -> i64 {\n"
        + "".join(f"    let s{i}: i64 = {i};\n" for i in range(1000))
        + "    return s0;\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "hir_cfg_max_bufs",
        "E3003",
        "module ns_cfg_bufs;\n"
        "fn manybufs() -> i64 {\n"
        + "".join(
            f"    var b{i}: UninitBuf[i64, 2] = uninit_buf();\n" for i in range(40)
        )
        + "    buf_fill(b0, 1);\n"
        "    return buf_read(b0, 0);\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "simd_chunks_generic_no_cap",
        "E2007",
        "module ns_simd_chunks_generic;\n"
        "fn bad(s: Slice[f32]) -> i64 {\n"
        "    return simd_chunks.[f32](s, 4);\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "extern_c_capturing_closure_via_local",
        "E1006",
        "module ns_extern_c_cap_local;\n"
        "fn main() -> i32 {\n"
        "    let k: i32 = 42;\n"
        "    let c = fn(x: i32) -> i32 => x + k;\n"
        '    let p: extern "C" fn(i32) -> i32 = c;\n'
        "    return 0;\n"
        "}\n",
    ),
    (
        "extern_c_capturing_closure_via_local_copy",
        "E1006",
        "module ns_extern_c_cap_local_copy;\n"
        "fn main() -> i32 {\n"
        "    let k: i32 = 42;\n"
        "    let c = fn(x: i32) -> i32 => x + k;\n"
        "    let c2 = c;\n"
        '    let p: extern "C" fn(i32) -> i32 = c2;\n'
        "    return 0;\n"
        "}\n",
    ),
)

POSITIVE_CASE = (
    "raw_mem_scoped_pointer_ops",
    "module ns_raw_positive;\n"
    "fn ok(inout p: *var i64) -> i64 using (Mem) {\n"
    "    var out: i64 = 0;\n"
    "    raw(Mem) {\n"
    "        p[0] = 41;\n"
    "        out = p[0] + 1;\n"
    "    }\n"
    "    return out;\n"
    "}\n"
    "fn main() -> i32 { return 0; }\n",
)

EXTRA_POSITIVE_CASES: tuple[tuple[str, str], ...] = (
    (
        "simd_chunks_generic_with_cap",
        "module ns_simd_chunks_generic_pos;\n"
        "fn ok(s: Slice[f32]) -> i64 using (Simd) {\n"
        "    return simd_chunks.[f32](s, 4);\n"
        "}\n"
        "fn main() -> i32 { return 0; }\n",
    ),
    (
        "extern_c_noncapturing_closure_via_local",
        "module ns_extern_c_noncap_local;\n"
        "fn main() -> i32 {\n"
        "    let c = fn(x: i32) -> i32 => x + 1;\n"
        '    let p: extern "C" fn(i32) -> i32 = c;\n'
        "    return 0;\n"
        "}\n",
    ),
)


def verify_negative_soundness_suite(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
    cc: str,
    exe_suffix: str,
) -> None:
    """Assert every soundness counterexample is rejected by check, emit, and build."""
    d = work / "negative_soundness"
    d.mkdir(parents=True, exist_ok=True)

    for name, expected_code, source in NEGATIVE_CASES:
        src_path = d / f"{name}.fmx"
        c_path = d / f"{name}.c"
        bin_path = d / f"{name}{exe_suffix}"
        for stale in (c_path, bin_path):
            if stale.exists():
                stale.unlink()
        src_path.write_text(source, encoding="utf-8")

        invocations: tuple[tuple[str, list[str], Path | None], ...] = (
            ("check", ["check", str(src_path)], None),
            ("emit", ["emit", str(src_path), str(c_path)], c_path),
            ("build", ["build", str(src_path), "-o", str(bin_path)], bin_path),
        )
        for cmd_label, args, artifact in invocations:
            proc = subprocess.run(
                [str(stage1), *args],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            combined = proc.stdout + proc.stderr
            if proc.returncode == 0:
                raise RuntimeError(
                    f"[{name}:{cmd_label}] unexpectedly accepted invalid program:\n{combined}"
                )
            if expected_code not in combined:
                raise RuntimeError(
                    f"[{name}:{cmd_label}] expected diagnostic {expected_code}, got:\n{combined}"
                )
            if artifact is not None and artifact.exists():
                raise RuntimeError(
                    f"[{name}:{cmd_label}] must not emit artifact for invalid program: {artifact}"
                )

    pos_name, pos_source = POSITIVE_CASE
    pos_path = d / f"{pos_name}.fmx"
    pos_path.write_text(pos_source, encoding="utf-8")
    pos_proc = subprocess.run(
        [str(stage1), "check", str(pos_path)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if pos_proc.returncode != 0:
        raise RuntimeError(
            f"[{pos_name}] raw(Mem)-scoped pointer ops must pass check:\n"
            f"{pos_proc.stdout}\n{pos_proc.stderr}"
        )

    for extra_name, extra_source in EXTRA_POSITIVE_CASES:
        extra_path = d / f"{extra_name}.fmx"
        extra_path.write_text(extra_source, encoding="utf-8")
        extra_proc = subprocess.run(
            [str(stage1), "check", str(extra_path)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if extra_proc.returncode != 0:
            raise RuntimeError(
                f"[{extra_name}] positive soundness case must pass check:\n"
                f"{extra_proc.stdout}\n{extra_proc.stderr}"
            )

    print(
        f"[PASS] Negative Soundness Suite ({len(NEGATIVE_CASES)} negative cases x check/emit/build "
        f"+ {1 + len(EXTRA_POSITIVE_CASES)} positive cases verified)"
    )
