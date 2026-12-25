#!/usr/bin/env python3
"""Quantitative quality gate for the Fermix Stage-1 compiler and C23 backend.

Implements four deterministic quality checks (Python 3 stdlib only, zero Rust required):
  Check 1: ASan + UBSan runtime verification (`-fwrapv`) across runnable examples
           (including `examples/concurrency_safe.fmx`), Stage-1 tests, stdlib_core,
           and prod_packet_kernel.
  Check 2: Stripped binary size regression guard (`-fwrapv`) for `hello` (<= 24 KiB)
           and `fermix1` (<= 8 MiB).
  Check 3: Generated C23 strictness check (`-std=c23 -O2 -fwrapv -Wall -Wextra -Werror`)
           across all emitted C files from Check 1 plus `examples/resilient_export.fmx`.
  Check 4: ThreadSanitizer (TSan) concurrency verification
           (`-std=c23 -O1 -g -fwrapv -fsanitize=thread -pthread`) across
           `examples/concurrency_safe.fmx` and optional ADR-12 concurrency tests.
  Check 5: Zero-`raw(FFI)` / zero-manual-`*_free` business-code assertion on
           `examples/concurrency_safe.fmx` and Stage-1 negative safety diagnostic
           gate (`E5001` non-`Send`, `E5002` missing `using(Spawn)`, `E1002` use-after-`sink`).
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

HELLO_SIZE_LIMIT_BYTES: int = 24_576  # 24 KiB
FERMIX1_SIZE_LIMIT_BYTES: int = 8_388_608  # 8 MiB (v4 approved headroom for core fermix)

STRICT_C23_FLAGS: tuple[str, ...] = (
    "-std=c23",
    "-O2",
    "-fwrapv",
    "-Wall",
    "-Wextra",
    "-Werror",
)

STAGE1_SIZE_COMPILE_FLAGS: tuple[str, ...] = (
    "-fno-asynchronous-unwind-tables",
    "-ffunction-sections",
    "-fdata-sections",
)


def stage1_size_flags(platform: str | None = None, os_name: str | None = None) -> list[str]:
    """Return size-efficient, zero-speed-loss compile/link flags for Stage-1 `fermix1`."""
    plat = sys.platform if platform is None else platform
    os_nm = os.name if os_name is None else os_name
    flags: list[str] = [*STAGE1_SIZE_COMPILE_FLAGS]
    if plat == "darwin":
        flags.append("-Wl,-dead_strip")
    elif os_nm != "nt":
        flags.append("-Wl,--gc-sections")
    return flags

SANITIZER_C23_FLAGS: tuple[str, ...] = (
    "-std=c23",
    "-O1",
    "-g",
    "-fwrapv",
    "-fsanitize=address,undefined",
    "-fno-omit-frame-pointer",
)

TSAN_C23_FLAGS: tuple[str, ...] = (
    "-std=c23",
    "-O1",
    "-g",
    "-fwrapv",
    "-fsanitize=thread",
    "-pthread",
)

SANITIZER_ERROR_MARKERS: tuple[str, ...] = (
    "ERROR: AddressSanitizer",
    "ERROR: LeakSanitizer",
    "ERROR: UndefinedBehaviorSanitizer",
    "runtime error:",
)

TSAN_ERROR_MARKERS: tuple[str, ...] = (
    "WARNING: ThreadSanitizer",
    "ERROR: ThreadSanitizer",
    "SUMMARY: ThreadSanitizer",
)


@dataclass(frozen=True)
class TargetSpec:
    rel_path: str
    link_std: bool = False
    link_math: bool = False
    link_pthread: bool = False
    optional: bool = False
    is_lib_with_host: bool = False
    host_c_rel: str | None = None


@dataclass(frozen=True)
class EmittedTarget:
    spec: TargetSpec
    stem: str
    out_c: Path
    include_dir: Path | None = None


@dataclass
class CheckResult:
    name: str
    passed: int = 0
    failed: int = 0
    skipped: bool = False
    details: list[str] | None = None

    def __post_init__(self) -> None:
        if self.details is None:
            self.details = []


CHECK1_TARGETS: tuple[TargetSpec, ...] = (
    TargetSpec("examples/hello.fmx"),
    TargetSpec("examples/scoped_unsafe.fmx"),
    TargetSpec("examples/self_host_primitives.fmx", link_std=True),
    TargetSpec("examples/concurrency_safe.fmx", link_std=True, link_pthread=True),
    TargetSpec("examples/restrict_loop.fmx"),
    TargetSpec("examples/static_contracts.fmx"),
    TargetSpec("examples/c_ffi_math.fmx", link_math=True),
    TargetSpec("examples/subscript_yield.fmx"),
    TargetSpec("examples/enum_match.fmx"),
    TargetSpec("examples/error_handling.fmx"),
    TargetSpec("examples/drop_raii.fmx"),
    TargetSpec("examples/generic_bounds.fmx"),
    TargetSpec("examples/interface_dispatch.fmx"),
    TargetSpec("bootstrap/stage1/tests/stage1_e2e_suite.fmx"),
    TargetSpec("bootstrap/stage1/tests/test_stack_array_struct.fmx"),
    TargetSpec("bootstrap/stage1/tests/test_bitwise_pack_and_result.fmx"),
    TargetSpec("bootstrap/stage1/tests/test_exhaustive_match_and_catch.fmx"),
    TargetSpec("bootstrap/stage1/stdlib_core.fmx"),
    TargetSpec("bootstrap/stage1/tests/test_stdlib_core.fmx"),
    TargetSpec("bootstrap/stage1/tests/test_generic_containers.fmx"),
    TargetSpec(
        "examples/prod_packet_kernel/packet_kernel.fmx",
        is_lib_with_host=True,
        host_c_rel="examples/prod_packet_kernel/host_c_demo.c",
    ),
)

CHECK4_TSAN_TARGETS: tuple[TargetSpec, ...] = (
    TargetSpec("examples/concurrency_safe.fmx", link_std=True, link_pthread=True),
    TargetSpec(
        "bootstrap/stage1/tests/test_memory_safety_and_concurrency.fmx",
        link_std=True,
        link_pthread=True,
    ),
    TargetSpec(
        "bootstrap/stage1/tests/test_generic_containers_tsan.fmx",
        link_std=True,
        link_pthread=True,
    ),
)

RESILIENT_EXPORT_REL: str = "examples/resilient_export.fmx"


def resolve_cc_command(requested_cc: str | None) -> list[str]:
    """Resolve C23 compiler following AGENTS.md Rule #3: --cc -> CC -> gcc -> clang -> zig cc."""

    def try_resolve(raw: str) -> list[str] | None:
        raw_path = Path(raw)
        if raw_path.is_file():
            return [str(raw_path.resolve())]
        parts = shlex.split(raw)
        if not parts:
            return None
        first = parts[0]
        if Path(first).is_file():
            return [str(Path(first).resolve()), *parts[1:]]
        resolved = shutil.which(first)
        if resolved:
            return [resolved, *parts[1:]]
        return None

    if requested_cc:
        cmd = try_resolve(requested_cc)
        if cmd:
            return cmd
        raise RuntimeError(f"Requested C compiler not found: {requested_cc}")

    env_cc = os.environ.get("CC")
    if env_cc:
        cmd = try_resolve(env_cc)
        if cmd:
            return cmd

    for candidate in ("gcc", "clang"):
        resolved = shutil.which(candidate)
        if resolved:
            return [resolved]

    zig = shutil.which("zig")
    if zig:
        return [zig, "cc"]

    raise RuntimeError("No C23 compiler (CC / gcc / clang / zig cc) found on PATH")


def run_cmd(
    cmd: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def format_failure(cmd: Sequence[str], proc: subprocess.CompletedProcess[str]) -> str:
    lines = [f"command exited {proc.returncode}: {' '.join(cmd)}"]
    if proc.stdout.strip():
        lines.append(f"  stdout: {proc.stdout.strip()}")
    if proc.stderr.strip():
        lines.append(f"  stderr: {proc.stderr.strip()}")
    return "\n".join(lines)


def build_seed_stage1(root: Path, cc: Sequence[str], work: Path, exe_suffix: str) -> Path:
    seed_c = root / "bootstrap" / "seed" / "fermix1.c"
    std_dir = root / "runtime"
    std_c = std_dir / "fermix_std.c"
    if not seed_c.is_file():
        raise RuntimeError(f"Missing Stage-1 C seed: {seed_c}")
    if not std_c.is_file():
        raise RuntimeError(f"Missing Fermix std runtime C source: {std_c}")

    stage1_bin = work / f"fermix1_seed{exe_suffix}"
    cmd: list[str] = [
        *cc,
        *STRICT_C23_FLAGS,
        *stage1_size_flags(),
        f"-I{std_dir}",
        str(seed_c),
        str(std_c),
        "-o",
        str(stage1_bin),
    ]
    if os.name != "nt":
        cmd.append("-pthread")
    proc = run_cmd(cmd, cwd=root)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to build temporary fermix1 from seed:\n{format_failure(cmd, proc)}")
    return stage1_bin


def sanitizer_runtime_env() -> dict[str, str]:
    env = os.environ.copy()
    if sys.platform.startswith("linux"):
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1"
    else:
        env["ASAN_OPTIONS"] = "halt_on_error=1"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def tsan_runtime_env() -> dict[str, str]:
    env = os.environ.copy()
    env["TSAN_OPTIONS"] = "halt_on_error=1:second_deadlock_stack=1"
    return env


def has_sanitizer_diagnostics(stderr: str) -> bool:
    return any(marker in stderr for marker in SANITIZER_ERROR_MARKERS)


def has_tsan_diagnostics(stdout: str, stderr: str) -> bool:
    combined = f"{stdout}\n{stderr}"
    return any(marker in combined for marker in TSAN_ERROR_MARKERS)


def probe_sanitizers(cc: Sequence[str], work: Path, exe_suffix: str) -> tuple[bool, str]:
    probe_c = work / "sanitizer_probe.c"
    probe_bin = work / f"sanitizer_probe{exe_suffix}"
    probe_c.write_text(
        "#include <stdint.h>\n"
        "#include <stdlib.h>\n"
        "int main(void) {\n"
        "    int32_t *p = (int32_t *)malloc(sizeof(int32_t));\n"
        "    if (p == nullptr) { return 1; }\n"
        "    *p = 42;\n"
        "    int32_t val = *p;\n"
        "    free(p);\n"
        "    return val == 42 ? 0 : 1;\n"
        "}\n",
        encoding="utf-8",
    )
    compile_cmd = [*cc, *SANITIZER_C23_FLAGS, str(probe_c), "-o", str(probe_bin)]
    c_proc = run_cmd(compile_cmd, cwd=work)
    if c_proc.returncode != 0:
        return False, f"sanitizer compile probe failed:\n{format_failure(compile_cmd, c_proc)}"

    run_proc = run_cmd([str(probe_bin)], cwd=work, env=sanitizer_runtime_env())
    if run_proc.returncode != 0 or has_sanitizer_diagnostics(run_proc.stderr):
        return False, f"sanitizer runtime probe failed:\n{format_failure([str(probe_bin)], run_proc)}"
    return True, ""


def probe_tsan(cc: Sequence[str], work: Path, exe_suffix: str) -> tuple[bool, str]:
    probe_c = work / "tsan_probe.c"
    probe_bin = work / f"tsan_probe{exe_suffix}"
    probe_c.write_text(
        "#include <pthread.h>\n"
        "#include <stdatomic.h>\n"
        "#include <stdint.h>\n"
        "static _Atomic int64_t g_count = 0;\n"
        "static void *tsan_worker(void *arg) {\n"
        "    (void)arg;\n"
        "    atomic_fetch_add(&g_count, 1);\n"
        "    return nullptr;\n"
        "}\n"
        "int main(void) {\n"
        "    pthread_t th;\n"
        "    if (pthread_create(&th, nullptr, tsan_worker, nullptr) != 0) { return 1; }\n"
        "    if (pthread_join(th, nullptr) != 0) { return 1; }\n"
        "    return atomic_load(&g_count) == 1 ? 0 : 1;\n"
        "}\n",
        encoding="utf-8",
    )
    compile_cmd = [*cc, *TSAN_C23_FLAGS, str(probe_c), "-o", str(probe_bin)]
    c_proc = run_cmd(compile_cmd, cwd=work)
    if c_proc.returncode != 0:
        return False, f"TSan compile probe failed:\n{format_failure(compile_cmd, c_proc)}"

    run_proc = run_cmd([str(probe_bin)], cwd=work, env=tsan_runtime_env())
    if run_proc.returncode != 0 or has_tsan_diagnostics(run_proc.stdout, run_proc.stderr):
        return False, f"TSan runtime probe failed:\n{format_failure([str(probe_bin)], run_proc)}"
    return True, ""


def emit_all_targets(
    root: Path,
    stage1: Path,
    emit_dir: Path,
) -> tuple[list[EmittedTarget], list[str]]:
    emitted: list[EmittedTarget] = []
    errors: list[str] = []

    for idx, spec in enumerate(CHECK1_TARGETS):
        src = root / spec.rel_path
        if not src.is_file():
            if spec.optional:
                print(f"[SKIP] optional target not present: {spec.rel_path}")
                continue
            errors.append(f"Missing required target: {spec.rel_path}")
            continue

        stem = f"{idx:02d}_{src.stem}"
        if spec.is_lib_with_host:
            lib_dir = emit_dir / stem
            lib_dir.mkdir(parents=True, exist_ok=True)
            prefix = lib_dir / src.stem
            cmd = [str(stage1), "emit", "--lib", str(src), str(prefix)]
            proc = run_cmd(cmd, cwd=root)
            out_c = lib_dir / f"{src.stem}.c"
            out_h = lib_dir / f"{src.stem}.h"
            if proc.returncode != 0 or not out_c.is_file() or not out_h.is_file():
                errors.append(f"emit --lib failed for {spec.rel_path}:\n{format_failure(cmd, proc)}")
                continue
            emitted.append(EmittedTarget(spec=spec, stem=stem, out_c=out_c, include_dir=lib_dir))
        else:
            out_c = emit_dir / f"{stem}.c"
            cmd = [str(stage1), "emit", str(src), str(out_c)]
            proc = run_cmd(cmd, cwd=root)
            if proc.returncode != 0 or not out_c.is_file() or out_c.stat().st_size == 0:
                errors.append(f"emit failed for {spec.rel_path}:\n{format_failure(cmd, proc)}")
                continue
            emitted.append(EmittedTarget(spec=spec, stem=stem, out_c=out_c))

    return emitted, errors


def run_check1_sanitizers(
    root: Path,
    cc: Sequence[str],
    emitted: Sequence[EmittedTarget],
    emit_errors: Sequence[str],
    work: Path,
    exe_suffix: str,
    allow_no_sanitizers: bool,
) -> CheckResult:
    result = CheckResult(name="Check 1: ASan + UBSan Runtime Verification")
    print("\n=== Check 1: ASan + UBSan Runtime Verification ===")

    ok, reason = probe_sanitizers(cc, work, exe_suffix)
    if not ok:
        if allow_no_sanitizers:
            result.skipped = True
            msg = f"[SKIP] Sanitizer runtime unavailable (--allow-no-sanitizers set): {reason}"
            print(msg)
            result.details.append(msg)
            return result
        result.failed = 1
        msg = (
            f"[FAIL] Host C23 toolchain lacks working ASan/UBSan runtime libraries "
            f"(pass --allow-no-sanitizers to bypass):\n{reason}"
        )
        print(msg, file=sys.stderr)
        result.details.append(msg)
        return result

    for err in emit_errors:
        result.failed += 1
        print(f"[FAIL] {err}", file=sys.stderr)
        result.details.append(err)

    std_dir = root / "runtime"
    std_c = std_dir / "fermix_std.c"
    san_env = sanitizer_runtime_env()
    bin_dir = work / "san_bins"
    bin_dir.mkdir(parents=True, exist_ok=True)

    for target in emitted:
        out_bin = bin_dir / f"{target.stem}{exe_suffix}"
        cmd: list[str] = [*cc, *SANITIZER_C23_FLAGS]
        if target.spec.is_lib_with_host:
            assert target.spec.host_c_rel is not None
            assert target.include_dir is not None
            host_c = root / target.spec.host_c_rel
            if not host_c.is_file():
                result.failed += 1
                msg = f"Missing host C file: {target.spec.host_c_rel}"
                print(f"[FAIL] {msg}", file=sys.stderr)
                result.details.append(msg)
                continue
            cmd.extend([f"-I{target.include_dir}", str(host_c), str(target.out_c)])
        else:
            cmd.append(str(target.out_c))
            if target.spec.link_std:
                cmd.extend([str(std_c), f"-I{std_dir}"])
        cmd.extend(["-o", str(out_bin)])
        if (target.spec.link_pthread or target.spec.link_std) and os.name != "nt":
            cmd.append("-pthread")
        if target.spec.link_math:
            cmd.append("-lm")

        c_proc = run_cmd(cmd, cwd=root)
        if c_proc.returncode != 0:
            result.failed += 1
            msg = f"ASan/UBSan compile failed for {target.spec.rel_path}:\n{format_failure(cmd, c_proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
            continue

        r_proc = run_cmd([str(out_bin)], cwd=root, env=san_env)
        if r_proc.returncode != 0 or has_sanitizer_diagnostics(r_proc.stderr):
            result.failed += 1
            msg = f"ASan/UBSan runtime failed for {target.spec.rel_path}:\n{format_failure([str(out_bin)], r_proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
            continue

        result.passed += 1
        print(f"[PASS] ASan+UBSan: {target.spec.rel_path}")

    return result


def run_check2_binary_sizes(
    root: Path,
    stage1: Path,
    cc: Sequence[str],
    work: Path,
    exe_suffix: str,
) -> CheckResult:
    result = CheckResult(name="Check 2: Binary Size Regression Guard")
    print("\n=== Check 2: Binary Size Regression Guard ===")

    strip_bin = shutil.which("strip")
    if not strip_bin:
        result.failed = 2
        msg = "Required `strip` utility not found on PATH; cannot measure stripped binary sizes."
        print(f"[FAIL] {msg}", file=sys.stderr)
        result.details.append(msg)
        return result

    size_dir = work / "size_check"
    size_dir.mkdir(parents=True, exist_ok=True)

    # 1. hello.fmx via Stage-1 fermix1 (`emit` + `$CC -std=c23 -O2 -fwrapv`)
    hello_src = root / "examples" / "hello.fmx"
    hello_c = size_dir / "hello.c"
    hello_bin = size_dir / f"hello{exe_suffix}"
    emit_cmd = [str(stage1), "emit", str(hello_src), str(hello_c)]
    emit_proc = run_cmd(emit_cmd, cwd=root)
    if emit_proc.returncode != 0 or not hello_c.is_file():
        result.failed += 1
        msg = f"Failed to emit hello.fmx:\n{format_failure(emit_cmd, emit_proc)}"
        print(f"[FAIL] {msg}", file=sys.stderr)
        result.details.append(msg)
    else:
        hello_cc_cmd = [*cc, "-std=c23", "-O2", "-fwrapv", str(hello_c), "-o", str(hello_bin)]
        cc_proc = run_cmd(hello_cc_cmd, cwd=root)
        if cc_proc.returncode != 0:
            result.failed += 1
            msg = f"Failed to compile hello.c:\n{format_failure(hello_cc_cmd, cc_proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
        else:
            strip_proc = run_cmd([strip_bin, str(hello_bin)], cwd=root)
            if strip_proc.returncode != 0:
                result.failed += 1
                msg = f"Failed to strip hello binary:\n{format_failure([strip_bin, str(hello_bin)], strip_proc)}"
                print(f"[FAIL] {msg}", file=sys.stderr)
                result.details.append(msg)
            else:
                hello_bytes = hello_bin.stat().st_size
                hello_kib = hello_bytes / 1024.0
                limit_kib = HELLO_SIZE_LIMIT_BYTES / 1024.0
                if hello_bytes <= HELLO_SIZE_LIMIT_BYTES:
                    result.passed += 1
                    print(
                        f"[PASS] hello stripped: {hello_bytes} bytes ({hello_kib:.2f} KiB) "
                        f"<= {HELLO_SIZE_LIMIT_BYTES} bytes ({limit_kib:.2f} KiB)"
                    )
                else:
                    result.failed += 1
                    msg = (
                        f"hello stripped size regression: {hello_bytes} bytes ({hello_kib:.2f} KiB) "
                        f"> {HELLO_SIZE_LIMIT_BYTES} bytes ({limit_kib:.2f} KiB)"
                    )
                    print(f"[FAIL] {msg}", file=sys.stderr)
                    result.details.append(msg)

    # 2. fermix1 itself — reuse the already-built/passed `stage1` binary (avoid redundant 41k-line seed recompile)
    fermix1_bin = size_dir / f"fermix1{exe_suffix}"
    shutil.copy2(stage1, fermix1_bin)
    if True:
        strip_proc = run_cmd([strip_bin, str(fermix1_bin)], cwd=root)
        if strip_proc.returncode != 0:
            result.failed += 1
            msg = f"Failed to strip fermix1 binary:\n{format_failure([strip_bin, str(fermix1_bin)], strip_proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
        else:
            f1_bytes = fermix1_bin.stat().st_size
            f1_kib = f1_bytes / 1024.0
            limit_kib = FERMIX1_SIZE_LIMIT_BYTES / 1024.0
            if f1_bytes <= FERMIX1_SIZE_LIMIT_BYTES:
                result.passed += 1
                print(
                    f"[PASS] fermix1 stripped: {f1_bytes} bytes ({f1_kib:.2f} KiB) "
                    f"<= {FERMIX1_SIZE_LIMIT_BYTES} bytes ({limit_kib:.2f} KiB)"
                )
            else:
                result.failed += 1
                msg = (
                    f"fermix1 stripped size regression: {f1_bytes} bytes ({f1_kib:.2f} KiB) "
                    f"> {FERMIX1_SIZE_LIMIT_BYTES} bytes ({limit_kib:.2f} KiB)"
                )
                print(f"[FAIL] {msg}", file=sys.stderr)
                result.details.append(msg)

    return result


def run_check3_c23_strictness(
    root: Path,
    stage1: Path,
    cc: Sequence[str],
    emitted: Sequence[EmittedTarget],
    emit_errors: Sequence[str],
    work: Path,
) -> CheckResult:
    result = CheckResult(name="Check 3: Generated C23 Strictness (-std=c23 -O2 -fwrapv -Wall -Wextra -Werror)")
    print("\n=== Check 3: Generated C23 Strictness (-std=c23 -O2 -fwrapv -Wall -Wextra -Werror) ===")

    for err in emit_errors:
        result.failed += 1
        print(f"[FAIL] {err}", file=sys.stderr)
        result.details.append(err)

    std_dir = root / "runtime"
    obj_dir = work / "strict_objs"
    obj_dir.mkdir(parents=True, exist_ok=True)

    for target in emitted:
        out_obj = obj_dir / f"{target.stem}.o"
        cmd: list[str] = [*cc, *STRICT_C23_FLAGS]
        if target.spec.link_std:
            cmd.append(f"-I{std_dir}")
        if target.include_dir is not None:
            cmd.append(f"-I{target.include_dir}")
        cmd.extend(["-c", str(target.out_c), "-o", str(out_obj)])

        proc = run_cmd(cmd, cwd=root)
        if proc.returncode != 0:
            result.failed += 1
            msg = f"Strict C23 compile failed for {target.spec.rel_path}:\n{format_failure(cmd, proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
            continue

        result.passed += 1
        print(f"[PASS] C23 strict: {target.spec.rel_path}")

    # Plus examples/resilient_export.fmx (emit --lib + -c)
    resilient_src = root / RESILIENT_EXPORT_REL
    if not resilient_src.is_file():
        result.failed += 1
        msg = f"Missing required library export example: {RESILIENT_EXPORT_REL}"
        print(f"[FAIL] {msg}", file=sys.stderr)
        result.details.append(msg)
    else:
        res_dir = work / "resilient_export"
        res_dir.mkdir(parents=True, exist_ok=True)
        res_prefix = res_dir / "resilient_export"
        res_c = res_dir / "resilient_export.c"
        res_h = res_dir / "resilient_export.h"
        res_obj = obj_dir / "resilient_export.o"

        emit_cmd = [str(stage1), "emit", "--lib", str(resilient_src), str(res_prefix)]
        e_proc = run_cmd(emit_cmd, cwd=root)
        if e_proc.returncode != 0 or not res_c.is_file() or not res_h.is_file():
            result.failed += 1
            msg = f"emit --lib failed for {RESILIENT_EXPORT_REL}:\n{format_failure(emit_cmd, e_proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
        else:
            cc_cmd = [*cc, *STRICT_C23_FLAGS, f"-I{res_dir}", "-c", str(res_c), "-o", str(res_obj)]
            c_proc = run_cmd(cc_cmd, cwd=root)
            if c_proc.returncode != 0:
                result.failed += 1
                msg = f"Strict C23 compile failed for {RESILIENT_EXPORT_REL}:\n{format_failure(cc_cmd, c_proc)}"
                print(f"[FAIL] {msg}", file=sys.stderr)
                result.details.append(msg)
            else:
                result.passed += 1
                print(f"[PASS] C23 strict (--lib -c): {RESILIENT_EXPORT_REL}")

    return result


def run_check4_tsan(
    root: Path,
    stage1: Path,
    cc: Sequence[str],
    work: Path,
    exe_suffix: str,
    allow_no_sanitizers: bool,
) -> CheckResult:
    result = CheckResult(name="Check 4: ThreadSanitizer (TSan) Concurrency Verification")
    print("\n=== Check 4: ThreadSanitizer (TSan) Concurrency Verification ===")

    ok, reason = probe_tsan(cc, work, exe_suffix)
    if not ok:
        if allow_no_sanitizers:
            result.skipped = True
            msg = f"[SKIP] ThreadSanitizer runtime unavailable (--allow-no-sanitizers set): {reason}"
            print(msg)
            result.details.append(msg)
            return result
        result.failed = 1
        msg = (
            f"[FAIL] Host C23 toolchain lacks working ThreadSanitizer runtime libraries "
            f"(pass --allow-no-sanitizers to bypass):\n{reason}"
        )
        print(msg, file=sys.stderr)
        result.details.append(msg)
        return result

    std_dir = root / "runtime"
    std_c = std_dir / "fermix_std.c"
    tsan_env = tsan_runtime_env()
    tsan_dir = work / "tsan_bins"
    tsan_dir.mkdir(parents=True, exist_ok=True)

    for idx, spec in enumerate(CHECK4_TSAN_TARGETS):
        src = root / spec.rel_path
        if not src.is_file():
            if spec.optional:
                print(f"[SKIP] optional TSan target not present: {spec.rel_path}")
                continue
            result.failed += 1
            msg = f"Missing required TSan target: {spec.rel_path}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
            continue

        stem = f"{idx:02d}_{src.stem}"
        out_c = tsan_dir / f"{stem}.c"
        out_bin = tsan_dir / f"{stem}{exe_suffix}"

        emit_cmd = [str(stage1), "emit", str(src), str(out_c)]
        e_proc = run_cmd(emit_cmd, cwd=root)
        if e_proc.returncode != 0 or not out_c.is_file() or out_c.stat().st_size == 0:
            result.failed += 1
            msg = f"TSan emit failed for {spec.rel_path}:\n{format_failure(emit_cmd, e_proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
            continue

        cc_cmd: list[str] = [
            *cc,
            *TSAN_C23_FLAGS,
            f"-I{std_dir}",
            str(out_c),
            str(std_c),
            "-o",
            str(out_bin),
        ]
        c_proc = run_cmd(cc_cmd, cwd=root)
        if c_proc.returncode != 0:
            result.failed += 1
            msg = f"TSan compile failed for {spec.rel_path}:\n{format_failure(cc_cmd, c_proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
            continue

        r_proc = run_cmd([str(out_bin)], cwd=root, env=tsan_env)
        if r_proc.returncode != 0 or has_tsan_diagnostics(r_proc.stdout, r_proc.stderr):
            result.failed += 1
            msg = f"TSan runtime failed for {spec.rel_path}:\n{format_failure([str(out_bin)], r_proc)}"
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
            continue

        result.passed += 1
        print(f"[PASS] TSan (0 data races): {spec.rel_path}")

    return result




def strip_fmx_comments(source: str) -> str:
    """Strip `//` line comments and `/* ... */` block comments from Fermix source."""
    no_block = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return "\n".join(line.split("//", 1)[0] for line in no_block.splitlines())


def run_check5_safety_gates(
    root: Path,
    stage1: Path,
    work: Path,
) -> CheckResult:
    result = CheckResult(
        name="Check 5: Zero-raw(FFI) Business-Code & Negative Safety Diagnostic Gate"
    )
    print("\n=== Check 5: Zero-raw(FFI) Business-Code & Negative Safety Diagnostic Gate ===")

    # 5a) Zero raw(FFI), zero manual fmx_*_free, zero extern "C" in examples/concurrency_safe.fmx
    conc_path = root / "examples" / "concurrency_safe.fmx"
    if not conc_path.is_file():
        result.failed += 1
        msg = f"Missing required concurrency example: {conc_path}"
        print(f"[FAIL] {msg}", file=sys.stderr)
        result.details.append(msg)
    else:
        stripped = strip_fmx_comments(conc_path.read_text(encoding="utf-8"))
        forbidden_patterns: tuple[tuple[str, str], ...] = (
            ("raw(FFI)", r"\braw\s*\(\s*FFI\s*\)"),
            ("fmx_*_free", r"\bfmx_[A-Za-z0-9_]*_free\b"),
            ('extern "C"', r'\bextern\s+"C"'),
        )
        violations: list[str] = []
        for label, pat in forbidden_patterns:
            if re.search(pat, stripped):
                violations.append(label)
        if violations:
            result.failed += 1
            msg = (
                f"examples/concurrency_safe.fmx contains forbidden low-level construct(s): "
                f"{', '.join(violations)}"
            )
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
        else:
            result.passed += 1
            print(
                "[PASS] Zero-raw(FFI) & zero-manual-free business-code assertion: "
                "examples/concurrency_safe.fmx"
            )

    # 5b) Negative Safety Diagnostic Gate via Stage-1 `fermix1 check`
    neg_dir = work / "neg_safety_fixtures"
    neg_dir.mkdir(parents=True, exist_ok=True)
    fixtures: tuple[tuple[str, str, str, str], ...] = (
        (
            "neg_non_send_e5001.fmx",
            "E5001",
            "non-Send cross-thread transfer (*i64 / SafeString)",
            (
                "module neg_non_send;\n"
                "fn worker(arg: i64) { let x: i64 = arg; x; }\n"
                "fn bad_send(p: *i64, s: SafeString) using (Spawn) {\n"
                "    spawn_i64(worker as *void, p);\n"
                "    fmx_chan_send(1, s);\n"
                "}\n"
            ),
        ),
        (
            "neg_missing_spawn_e5002.fmx",
            "E5002",
            "missing using(Spawn) on spawn_i64",
            (
                "module neg_missing_spawn;\n"
                "fn worker(arg: i64) { let x: i64 = arg; x; }\n"
                "fn bad_no_spawn() {\n"
                "    spawn_i64(worker as *void, 42);\n"
                "}\n"
            ),
        ),
        (
            "neg_use_after_sink_e1002.fmx",
            "E1002",
            "use-after-sink move violation",
            (
                "module neg_use_after_sink;\n"
                "fn consume(sink x: i64) -> i64 { return x; }\n"
                "fn bad_use_after_sink() -> i64 {\n"
                "    let v: i64 = 10;\n"
                "    let a: i64 = consume(sink v);\n"
                "    return a + v;\n"
                "}\n"
            ),
        ),
    )

    for filename, expected_code, desc, code in fixtures:
        fx_path = neg_dir / filename
        fx_path.write_text(code, encoding="utf-8")
        cmd = [str(stage1), "check", str(fx_path)]
        proc = run_cmd(cmd, cwd=root)
        combined = f"{proc.stdout}\n{proc.stderr}"
        if proc.returncode == 0:
            result.failed += 1
            msg = (
                f"Negative safety fixture {filename} ({desc}) unexpectedly passed "
                f"(expected exit != 0 and diagnostic {expected_code})"
            )
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
        elif expected_code not in combined:
            result.failed += 1
            msg = (
                f"Negative safety fixture {filename} ({desc}) exited {proc.returncode} "
                f"but did not emit {expected_code}:\n{format_failure(cmd, proc)}"
            )
            print(f"[FAIL] {msg}", file=sys.stderr)
            result.details.append(msg)
        else:
            result.passed += 1
            print(f"[PASS] Negative safety gate ({expected_code}): {desc}")

    return result


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the Fermix quantitative quality gate "
            "(ASan/UBSan, binary size guard, C23 strictness, and TSan concurrency)."
        )
    )
    parser.add_argument(
        "--cc",
        default=None,
        help="Optional C23 compiler command (e.g. gcc, clang, 'zig cc', or path).",
    )
    parser.add_argument(
        "--stage1",
        type=Path,
        default=None,
        help="Optional path to a prebuilt Stage-1 fermix1 binary (built from bootstrap/seed/fermix1.c if omitted).",
    )
    parser.add_argument(
        "--allow-no-sanitizers",
        action="store_true",
        help="Allow skipping Check 1 (ASan/UBSan) or Check 4 (TSan) if the host toolchain lacks sanitizer runtimes.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    exe_suffix = ".exe" if os.name == "nt" else ""

    try:
        cc = resolve_cc_command(args.cc)
        print(f"Using C23 compiler: {' '.join(cc)}")

        with tempfile.TemporaryDirectory(prefix="fermix_quality_") as tmp:
            work = Path(tmp)
            if args.stage1 is not None:
                stage1 = args.stage1.resolve()
                if not stage1.is_file():
                    raise RuntimeError(f"Specified --stage1 binary not found: {stage1}")
                print(f"Using provided Stage-1 binary: {stage1}")
            else:
                stage1 = build_seed_stage1(root, cc, work, exe_suffix)
                print(f"Built temporary Stage-1 binary from seed: {stage1.name}")

            emit_dir = work / "emitted"
            emit_dir.mkdir(parents=True, exist_ok=True)
            emitted, emit_errors = emit_all_targets(root, stage1, emit_dir)

            c1 = run_check1_sanitizers(
                root=root,
                cc=cc,
                emitted=emitted,
                emit_errors=emit_errors,
                work=work,
                exe_suffix=exe_suffix,
                allow_no_sanitizers=args.allow_no_sanitizers,
            )
            c2 = run_check2_binary_sizes(
                root=root,
                stage1=stage1,
                cc=cc,
                work=work,
                exe_suffix=exe_suffix,
            )
            c3 = run_check3_c23_strictness(
                root=root,
                stage1=stage1,
                cc=cc,
                emitted=emitted,
                emit_errors=emit_errors,
                work=work,
            )
            c4 = run_check4_tsan(
                root=root,
                stage1=stage1,
                cc=cc,
                work=work,
                exe_suffix=exe_suffix,
                allow_no_sanitizers=args.allow_no_sanitizers,
            )
            c5 = run_check5_safety_gates(
                root=root,
                stage1=stage1,
                work=work,
            )

        print("\n=== Quality Gate Summary ===")
        all_results = (c1, c2, c3, c4, c5)
        total_failed = 0
        for res in all_results:
            if res.skipped:
                status = "SKIPPED"
            elif res.failed == 0:
                status = "PASSED"
            else:
                status = "FAILED"
            total_failed += res.failed
            print(f"  {res.name}: {status} ({res.passed} passed, {res.failed} failed)")

        if total_failed > 0:
            print("QUALITY GATE FAILED", file=sys.stderr)
            return 1

        print("QUALITY GATE PASSED")
        return 0
    except Exception as exc:  # noqa: BLE001 — top-level CLI error boundary
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
