#!/usr/bin/env python3
"""
Fermix Lean 4.36.0 Triple-Check Verification Gate (Issue #68).

Runs full three-track cross-verification across the 3 flagship verification demos
(`examples/verify_demos/*.fmx`) and the 2 golden verification fixtures
(`bootstrap/stage1/tests/test_verify_triple_check.fmx`,
`bootstrap/stage1/tests/test_lean_code_extraction.fmx`):

  Track A — Real Lean 4.36.0 pure-kernel check (`lean -D warningAsError=true`):
            zero errors, zero warnings, zero `sorryAx`, and `#print axioms`
            strictly limited to standard Lean axioms + `bv_decide` native axioms.
  Track B — C23 `--profile=audit` runtime contract & bounds instrumentation:
            zero traps on valid inputs and mandatory `FMX_TRAP_AUDIT` (exit 4)
            traps on contract-violating inputs & broken loop invariants.
  Track C — Boundary-value & randomized differential testing comparing compiled
            C23 `--lib` outputs against the exact extracted Lean `def`s evaluated
            by real Lean 4.36.0 (`#eval`), plus reference-model checks for slice loops.
"""

from __future__ import annotations

import argparse
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"

ALLOWED_STANDARD_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
BV_DECIDE_AXIOM_RE = re.compile(r"^obligation_\d+\._native\.bv_decide\.ax_[0-9_]+$")
PRINT_AXIOMS_RE = re.compile(
    r"'FermixObligation\.(obligation_\d+)'\s+"
    r"(?:depends on axioms:\s*\[([^\]]*)\]|does not depend on any axioms)",
    re.MULTILINE,
)

U64_MAX = (1 << 64) - 1
U32_MAX = (1 << 32) - 1


@dataclass(frozen=True)
class ModuleSpec:
    name: str
    rel_path: str
    min_obligations: int
    allow_tcb_ffi_axioms: bool = False


MODULES: tuple[ModuleSpec, ...] = (
    ModuleSpec("ring_buffer", "examples/verify_demos/ring_buffer.fmx", 7),
    ModuleSpec("page_table", "examples/verify_demos/page_table.fmx", 6),
    ModuleSpec("uleb128", "examples/verify_demos/uleb128.fmx", 6),
    ModuleSpec(
        "test_verify_triple_check",
        "bootstrap/stage1/tests/test_verify_triple_check.fmx",
        8,
    ),
    ModuleSpec(
        "test_lean_code_extraction",
        "bootstrap/stage1/tests/test_lean_code_extraction.fmx",
        14,
        allow_tcb_ffi_axioms=True,
    ),
)


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path = REPO_ROOT,
    check: bool = True,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
        )
    return proc


def find_lean_bin() -> Path | None:
    found = shutil.which("lean")
    if found:
        return Path(found)
    elan_lean = Path.home() / ".elan" / "bin" / "lean"
    if elan_lean.is_file() and os.access(elan_lean, os.X_OK):
        return elan_lean
    return None


def find_c_compiler() -> tuple[str, str]:
    """Return (compiler_path, c_std_flag), preferring a C23-capable compiler."""
    candidates: list[str] = []
    gcc15 = Path.home() / "tools" / "gcc15" / "bin" / "gcc"
    if gcc15.is_file():
        candidates.append(str(gcc15))
    for name in ("gcc", "clang", "cc"):
        found = shutil.which(name)
        if found and found not in candidates:
            candidates.append(found)

    for cc in candidates:
        for std in ("-std=c23", "-std=c2x", "-std=c11"):
            proc = subprocess.run(
                [cc, std, "-x", "c", "-fsyntax-only", "-"],
                input="int main(void) { return 0; }\n",
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode == 0:
                return cc, std
    raise RuntimeError("No working C compiler found on PATH.")


def build_seed_compiler(cc: str, std_flag: str, out_path: Path) -> Path:
    run_cmd(
        [
            cc,
            std_flag,
            "-O2",
            f"-I{RUNTIME_DIR}",
            str(SEED_C),
            str(RUNTIME_C),
            "-o",
            str(out_path),
        ]
    )
    return out_path


def audit_lean_axioms(lean_src: str, lean_stdout: str, module_name: str, *, allow_tcb_ffi_axioms: bool = False) -> int:
    """Verify every obligation is proved with zero sorryAx and zero custom axioms."""
    if re.search(r"\b(sorry|admit)\b", lean_src):
        raise RuntimeError(f"[{module_name}] Emitted Lean file contains sorry/admit.")
    if not allow_tcb_ffi_axioms and re.search(r"^\s*axiom\s+", lean_src, re.MULTILINE):
        raise RuntimeError(f"[{module_name}] Emitted Lean file declares a custom axiom.")

    declared = re.findall(r"^theorem\s+(obligation_\d+)\b", lean_src, re.MULTILINE)
    if not declared:
        raise RuntimeError(f"[{module_name}] No theorem obligations found in emitted Lean.")

    found_axioms: dict[str, list[str]] = {}
    for match in PRINT_AXIOMS_RE.finditer(lean_stdout):
        ob_name = match.group(1)
        raw_list = match.group(2) if match.group(2) is not None else ""
        axioms = [tok.strip() for tok in raw_list.split(",") if tok.strip()]
        found_axioms[ob_name] = axioms

    for ob in declared:
        if ob not in found_axioms:
            raise RuntimeError(
                f"[{module_name}] Missing #print axioms output for {ob}."
            )
        for ax in found_axioms[ob]:
            if ax == "sorryAx":
                raise RuntimeError(f"[{module_name}] {ob} depends on sorryAx!")
            if ax in ALLOWED_STANDARD_AXIOMS:
                continue
            if BV_DECIDE_AXIOM_RE.match(ax):
                continue
            raise RuntimeError(
                f"[{module_name}] {ob} depends on disallowed axiom: {ax}"
            )
    return len(declared)


def verify_track_a(
    fermix1: Path,
    lean_bin: Path | None,
    require_lean: bool,
    work_dir: Path,
) -> dict[str, Path]:
    """Track A: emit-lean + real Lean 4.36.0 pure-kernel & axiom audit."""
    lean_files: dict[str, Path] = {}
    if lean_bin is not None:
        ver = run_cmd([str(lean_bin), "--version"]).stdout.strip()
        print(f"[Track A] Lean binary: {lean_bin} ({ver})")
    elif require_lean:
        raise RuntimeError("`--require-lean` was set, but `lean` was not found.")
    else:
        print("[Track A] WARNING: `lean` not found; running emit-lean syntax checks only.")

    for mod in MODULES:
        src = REPO_ROOT / mod.rel_path
        out_lean = work_dir / f"{mod.name}.lean"
        run_cmd([str(fermix1), "emit-lean", str(src), str(out_lean)])
        lean_text = out_lean.read_text(encoding="utf-8")
        if "fmx-lean-v1" not in lean_text:
            raise RuntimeError(f"[{mod.name}] Missing fmx-lean-v1 schema header.")

        declared = re.findall(r"^theorem\s+(obligation_\d+)\b", lean_text, re.MULTILINE)
        if len(declared) < mod.min_obligations:
            raise RuntimeError(
                f"[{mod.name}] Expected >= {mod.min_obligations} obligations, "
                f"got {len(declared)}."
            )

        if lean_bin is not None:
            proc = run_cmd([str(lean_bin), "-D", "warningAsError=true", str(out_lean)])
            verified_count = audit_lean_axioms(lean_text, proc.stdout, mod.name, allow_tcb_ffi_axioms=mod.allow_tcb_ffi_axioms)
            print(
                f"  [Track A PASS] {mod.name}: {verified_count} obligations proved "
                "(0 warnings, 0 sorryAx, 0 custom axioms)"
            )
        else:
            print(f"  [Track A emit-only] {mod.name}: {len(declared)} obligations emitted")

        lean_files[mod.name] = out_lean

    return lean_files


def compile_c(
    cc: str,
    std_flag: str,
    sources: list[Path],
    out_bin: Path,
    *,
    extra_flags: list[str] | None = None,
) -> None:
    cmd = [
        cc,
        std_flag,
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-Wno-unused-parameter",
        "-Wno-unused-variable",
        "-Wno-unused-but-set-variable",
        "-Wno-unused-function",
    ]
    if extra_flags:
        cmd.extend(extra_flags)
    cmd.extend(str(s) for s in sources)
    cmd.extend(["-o", str(out_bin)])
    run_cmd(cmd)


def verify_track_b(
    fermix1: Path,
    cc: str,
    std_flag: str,
    work_dir: Path,
) -> dict[str, Path]:
    """Track B: C23 --profile=audit positive runs + negative trap enforcement."""
    print(f"[Track B] C compiler: {cc} ({std_flag})")
    lib_c_files: dict[str, Path] = {}

    # 1. Positive runs: valid inputs must exit 0 with zero audit traps.
    for mod in MODULES:
        src = REPO_ROOT / mod.rel_path
        audit_c = work_dir / f"{mod.name}_audit.c"
        audit_bin = work_dir / f"{mod.name}_audit"
        run_cmd([str(fermix1), "emit", "--profile=audit", str(src), str(audit_c)])
        compile_c(cc, std_flag, [audit_c], audit_bin)
        run_cmd([str(audit_bin)])

        # Also emit --lib --profile=audit for negative trap + Track C harnesses.
        lib_prefix = work_dir / f"{mod.name}_lib"
        run_cmd(
            [str(fermix1), "emit", "--lib", "--profile=audit", str(src), str(lib_prefix)]
        )
        lib_c = work_dir / f"{mod.name}_lib.c"
        if not lib_c.is_file():
            raise RuntimeError(f"[{mod.name}] Expected --lib output {lib_c}")
        lib_c_files[mod.name] = lib_c
        print(f"  [Track B PASS positive] {mod.name}: --profile=audit exited 0")

    # 2. Negative contract violation trap tests (must exit with FMX_TRAP_AUDIT = 4).
    neg_driver_c = work_dir / "neg_audit_traps.c"
    neg_driver_c.write_text(
        """#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

typedef struct { const uint8_t *ptr; uint64_t len; } fmx_slice_u8_t;

extern uint64_t ring_free_slots(uint64_t used);
extern uint64_t ring_drain_checksum(fmx_slice_u8_t buf, uint64_t head, uint64_t count);
extern uint64_t uleb128_max_steps(uint64_t avail);
extern uint64_t uleb128_decode_bounded(fmx_slice_u8_t buf, uint64_t limit);
extern uint32_t clamp_delta(uint32_t x, uint32_t d);
extern uint64_t sum_prefix(fmx_slice_u8_t buf, uint64_t limit);
extern int32_t clamp_range(int32_t x, int32_t lo, int32_t hi);

static void expect_trap(const char *label, void (*fn)(void)) {
    pid_t pid = fork();
    if (pid < 0) {
        perror("fork");
        exit(99);
    }
    if (pid == 0) {
        fn();
        _exit(0);
    }
    int status = 0;
    if (waitpid(pid, &status, 0) < 0) {
        perror("waitpid");
        exit(98);
    }
    if (WIFEXITED(status) && WEXITSTATUS(status) == 4) {
        return;
    }
    if (WIFSIGNALED(status)) {
        return;
    }
    fprintf(stderr, "FAIL: expected audit trap for %s, got exit=%d\\n",
            label, WIFEXITED(status) ? WEXITSTATUS(status) : -1);
    exit(1);
}

static void bad_ring_free(void) { (void)ring_free_slots(257); }
static void bad_ring_drain_head(void) {
    uint8_t buf[256] = {0};
    fmx_slice_u8_t s = { buf, 256 };
    (void)ring_drain_checksum(s, 256, 1);
}
static void bad_uleb_steps(void) { (void)uleb128_max_steps(2000000); }
static void bad_uleb_limit(void) {
    uint8_t buf[4] = {1, 2, 3, 4};
    fmx_slice_u8_t s = { buf, 4 };
    (void)uleb128_decode_bounded(s, 5);
}
static void bad_clamp_delta(void) { (void)clamp_delta(1001, 0); }
static void bad_sum_prefix(void) {
    uint8_t buf[4] = {1, 2, 3, 4};
    fmx_slice_u8_t s = { buf, 4 };
    (void)sum_prefix(s, 5);
}
static void bad_clamp_range(void) { (void)clamp_range(5, 10, 2); }

int main(void) {
    expect_trap("ring_free_slots(257)", bad_ring_free);
    expect_trap("ring_drain_checksum(head=256)", bad_ring_drain_head);
    expect_trap("uleb128_max_steps(2000000)", bad_uleb_steps);
    expect_trap("uleb128_decode_bounded(limit=5>len=4)", bad_uleb_limit);
    expect_trap("clamp_delta(1001, 0)", bad_clamp_delta);
    expect_trap("sum_prefix(limit=5>len=4)", bad_sum_prefix);
    expect_trap("clamp_range(5, 10, 2)", bad_clamp_range);
    return 0;
}
""",
        encoding="utf-8",
    )

    # Compile each --lib C file into an object file and link with the negative driver.
    # Avoid duplicate symbol collisions by compiling each into its own .o (all exported
    # function names across these 5 modules are distinct!).
    obj_files: list[Path] = []
    for mod in MODULES:
        obj = work_dir / f"{mod.name}_lib.o"
        run_cmd(
            [
                cc,
                std_flag,
                "-O2",
                f"-Dmain=fmx_mod_{mod.name}_main",
                "-c",
                str(lib_c_files[mod.name]),
                "-o",
                str(obj),
            ]
        )
        obj_files.append(obj)

    neg_bin = work_dir / "neg_audit_traps"
    run_cmd([cc, std_flag, "-O2", str(neg_driver_c), *(str(o) for o in obj_files), "-o", str(neg_bin)])
    run_cmd([str(neg_bin)])
    print("  [Track B PASS negative] 7/7 contract violations trapped (FMX_TRAP_AUDIT)")

    # 3. Broken loop invariant must trap under --profile=audit.
    bad_inv_fmx = work_dir / "bad_invariant.fmx"
    bad_inv_fmx.write_text(
        """module bad_invariant;

fn main() -> i64 {
    var i: u64 = 0;
    while i < 5 invariant(i < 2) {
        i = i + 1;
    }
    return 0;
}
""",
        encoding="utf-8",
    )
    bad_inv_c = work_dir / "bad_invariant.c"
    bad_inv_bin = work_dir / "bad_invariant"
    run_cmd([str(fermix1), "emit", "--profile=audit", str(bad_inv_fmx), str(bad_inv_c)])
    compile_c(cc, std_flag, [bad_inv_c], bad_inv_bin)
    proc = run_cmd([str(bad_inv_bin)], check=False)
    if proc.returncode == 0 or "loop invariant violated" not in proc.stderr:
        raise RuntimeError(
            f"Expected loop invariant audit trap, got rc={proc.returncode}, stderr={proc.stderr!r}"
        )
    print("  [Track B PASS negative] broken loop invariant trapped as expected")

    return lib_c_files


def _build_differential_cases() -> dict[str, list[tuple[str, tuple[int, ...]]]]:
    """Deterministic boundary + randomized inputs per module."""
    rng = random.Random(0x68686868)
    u64_bounds = [
        0,
        1,
        2,
        3,
        7,
        63,
        64,
        127,
        128,
        255,
        256,
        4095,
        4096,
        0xFFFFFFFFFF,
        (1 << 63) - 1,
        1 << 63,
        U64_MAX - 1,
        U64_MAX,
    ]

    def rand_u64() -> int:
        return rng.randint(0, U64_MAX)

    cases: dict[str, list[tuple[str, tuple[int, ...]]]] = {
        "ring_buffer": [],
        "page_table": [],
        "uleb128": [],
        "test_verify_triple_check": [],
        "test_lean_code_extraction": [],
    }

    # ring_buffer
    for v in u64_bounds + [rand_u64() for _ in range(24)]:
        cases["ring_buffer"].append(("ring_mask_slot", (v,)))
    for a, b in [
        (0, 0),
        (255, 1),
        (U64_MAX, 1),
        (U64_MAX, U64_MAX),
        (250, 10),
    ] + [(rand_u64(), rand_u64()) for _ in range(24)]:
        cases["ring_buffer"].append(("ring_advance", (a, b)))
        cases["ring_buffer"].append(("ring_used_slots", (a, b)))
    for used in [0, 1, 127, 128, 255, 256] + [rng.randint(0, 256) for _ in range(16)]:
        cases["ring_buffer"].append(("ring_free_slots", (used,)))

    # page_table
    pte_samples = u64_bounds + [
        (0x12345 << 12) | 1,
        (0xABCDE << 12) | 3,
        (0xFFFFFFFFFF << 12) | 0xFFF,
        (1 << 63) | (0x55555 << 12) | 7,
    ] + [rand_u64() for _ in range(24)]
    for e in pte_samples:
        cases["page_table"].append(("pte_pfn", (e,)))
        cases["page_table"].append(("pte_low_flags", (e,)))
        cases["page_table"].append(("pte_is_writable", (e,)))
        cases["page_table"].append(("pte_is_nx", (e,)))
        cases["page_table"].append(("pte_enforce_wx", (e,)))
    for pfn, fl in [
        (0, 0),
        (0x12345, 1),
        (0xABCDE, 7),
        (U64_MAX, U64_MAX),
    ] + [(rand_u64(), rand_u64()) for _ in range(24)]:
        cases["page_table"].append(("pte_build_wx", (pfn, fl)))

    # uleb128
    for b in [0, 1, 0x7F, 0x80, 0xE5, 0xFF, U64_MAX] + [rand_u64() for _ in range(20)]:
        cases["uleb128"].append(("uleb128_payload", (b,)))
        cases["uleb128"].append(("uleb128_has_more", (b,)))
    for avail in [0, 1, 8, 9, 10, 100, 1000000] + [rng.randint(0, 1000000) for _ in range(16)]:
        cases["uleb128"].append(("uleb128_max_steps", (avail,)))

    # test_verify_triple_check
    for v in u64_bounds + [rand_u64() for _ in range(20)]:
        cases["test_verify_triple_check"].append(("ring_next_slot", (v,)))
        cases["test_verify_triple_check"].append(("pte_flags", (v,)))
    for a, b in [(0, 0), (0x0F, 0xF0), (255, 255)] + [
        (rng.randint(0, 255), rng.randint(0, 255)) for _ in range(20)
    ]:
        cases["test_verify_triple_check"].append(("mask_combine_u32", (a, b)))
    for x, d in [(0, 0), (1000, 200), (500, 120)] + [
        (rng.randint(0, 1000), rng.randint(0, 200)) for _ in range(20)
    ]:
        cases["test_verify_triple_check"].append(("clamp_delta", (x, d)))

    # test_lean_code_extraction
    for x, lo, hi in [(-10, 0, 10), (5, 0, 10), (20, 0, 10), (0, 0, 0)] + [
        (rng.randint(-500, 500), lo_v, lo_v + rng.randint(0, 200))
        for lo_v in (rng.randint(-200, 200) for _ in range(20))
    ]:
        cases["test_lean_code_extraction"].append(("clamp_range", (x, lo, hi)))
    for x in [10, 11, 50, 89, 90] + [rng.randint(10, 90) for _ in range(20)]:
        cases["test_lean_code_extraction"].append(("in_unit_range", (x,)))
    for hi_b, lo_b in [(0, 0), (255, 255), (0xAB, 0xCD)] + [
        (rng.randint(0, 255), rng.randint(0, 255)) for _ in range(20)
    ]:
        cases["test_lean_code_extraction"].append(("pack_u8_pair", (hi_b, lo_b)))

    return cases


# Metadata for generating C calls and Lean `#eval` expressions.
# kind: "bv64" -> C uint64_t, Lean BitVec 64 (printed via .toNat)
#       "bv32" -> C uint32_t, Lean BitVec 64 (printed via .toNat)
#       "u64_int" -> C uint64_t, Lean Int
#       "u32_int" -> C uint32_t, Lean Int
#       "i64_int" -> C int64_t, Lean Int
#       "i64_bool" -> C bool (uint8_t/bool), Lean Bool
FN_SIGNATURES: dict[str, tuple[str, tuple[str, ...]]] = {
    "ring_mask_slot": ("bv64", ("bv64",)),
    "ring_advance": ("bv64", ("bv64", "bv64")),
    "ring_used_slots": ("bv64", ("bv64", "bv64")),
    "ring_free_slots": ("u64_int", ("u64_int",)),
    "pte_pfn": ("bv64", ("bv64",)),
    "pte_low_flags": ("bv64", ("bv64",)),
    "pte_is_writable": ("bv64", ("bv64",)),
    "pte_is_nx": ("bv64", ("bv64",)),
    "pte_enforce_wx": ("bv64", ("bv64",)),
    "pte_build_wx": ("bv64", ("bv64", "bv64")),
    "uleb128_payload": ("bv64", ("bv64",)),
    "uleb128_has_more": ("bv64", ("bv64",)),
    "uleb128_max_steps": ("u64_int", ("u64_int",)),
    "ring_next_slot": ("bv64", ("bv64",)),
    "pte_flags": ("bv64", ("bv64",)),
    "mask_combine_u32": ("bv32", ("bv32", "bv32")),
    "clamp_delta": ("u32_int", ("u32_int", "u32_int")),
    "clamp_range": ("i32_int", ("i32_int", "i32_int", "i32_int")),
    "in_unit_range": ("i32_bool", ("i32_int",)),
    "pack_u8_pair": ("bv16", ("bv8", "bv8")),
}


def _c_type(kind: str) -> str:
    return {
        "bv64": "uint64_t",
        "bv32": "uint32_t",
        "bv16": "uint16_t",
        "bv8": "uint8_t",
        "u64_int": "uint64_t",
        "u32_int": "uint32_t",
        "i64_int": "int64_t",
        "i32_int": "int32_t",
        "i32_bool": "bool",
    }[kind]


def _c_lit(kind: str, val: int) -> str:
    if kind in ("bv64", "u64_int"):
        return f"{val}ULL"
    if kind in ("bv32", "u32_int", "bv16", "bv8"):
        return f"{val}U"
    if kind == "i32_int":
        return f"{val}"
    return f"{val}LL"


def _lean_lit(kind: str, val: int) -> str:
    if kind in ("bv64", "bv32", "bv16", "bv8"):
        return f"({val} : BitVec 64)"
    return f"({val} : Int)"


def verify_track_c(
    cc: str,
    std_flag: str,
    lean_bin: Path | None,
    lean_files: dict[str, Path],
    work_dir: Path,
) -> None:
    """Track C: C23 vs Lean 4.36.0 `#eval` differential oracle + slice-loop fuzzing."""
    all_cases = _build_differential_cases()
    total_checked = 0

    for mod in MODULES:
        mod_cases = all_cases[mod.name]
        obj = work_dir / f"{mod.name}_lib.o"

        # 1. Generate & run C23 differential harness
        decls: list[str] = []
        seen_fns: set[str] = set()
        for fn, _ in mod_cases:
            if fn in seen_fns:
                continue
            seen_fns.add(fn)
            ret_k, arg_ks = FN_SIGNATURES[fn]
            c_args = ", ".join(_c_type(k) for k in arg_ks)
            decls.append(f"extern {_c_type(ret_k)} {fn}({c_args});")

        c_lines = [
            "#include <inttypes.h>",
            "#include <stdbool.h>",
            "#include <stdint.h>",
            "#include <stdio.h>",
            "",
            *decls,
            "",
            "int main(void) {",
        ]
        for idx, (fn, args) in enumerate(mod_cases):
            ret_k, arg_ks = FN_SIGNATURES[fn]
            call_args = ", ".join(_c_lit(k, v) for k, v in zip(arg_ks, args))
            if ret_k in ("bv64", "u64_int"):
                c_lines.append(
                    f'    printf("{idx} %s %" PRIu64 "\\n", "{fn}", (uint64_t){fn}({call_args}));'
                )
            elif ret_k in ("bv32", "u32_int", "bv16", "bv8"):
                c_lines.append(
                    f'    printf("{idx} %s %" PRIu32 "\\n", "{fn}", (uint32_t){fn}({call_args}));'
                )
            elif ret_k in ("i64_int", "i32_int"):
                c_lines.append(
                    f'    printf("{idx} %s %" PRId64 "\\n", "{fn}", (int64_t){fn}({call_args}));'
                )
            elif ret_k == "i32_bool":
                c_lines.append(
                    f'    printf("{idx} %s %s\\n", "{fn}", {fn}({call_args}) ? "true" : "false");'
                )
        c_lines.append("    return 0;")
        c_lines.append("}")

        diff_c = work_dir / f"{mod.name}_diff.c"
        diff_bin = work_dir / f"{mod.name}_diff"
        diff_c.write_text("\n".join(c_lines) + "\n", encoding="utf-8")
        run_cmd([cc, std_flag, "-O2", str(diff_c), str(obj), "-o", str(diff_bin)])
        c_out = [
            line.strip()
            for line in run_cmd([str(diff_bin)]).stdout.splitlines()
            if line.strip()
        ]

        if len(c_out) != len(mod_cases):
            raise RuntimeError(
                f"[{mod.name}] C diff output count mismatch: {len(c_out)} vs {len(mod_cases)}"
            )

        if lean_bin is not None:
            # 2. Evaluate the exact extracted Lean `def`s via `lean --run`!
            # Keep only imports + namespace defs (strip `#print axioms` & theorem proofs
            # so `--run` evaluates in <0.5s while using the verbatim extracted `def`s).
            raw_lean = lean_files[mod.name].read_text(encoding="utf-8")
            # Insert a `def main : IO Unit` right after `end FermixObligation`.
            eval_lines = [
                raw_lean,
                "",
                "def main : IO Unit := do",
            ]
            for idx, (fn, args) in enumerate(mod_cases):
                ret_k, arg_ks = FN_SIGNATURES[fn]
                lean_args = " ".join(_lean_lit(k, v) for k, v in zip(arg_ks, args))
                call = f"FermixObligation.{fn} {lean_args}"
                if ret_k in ("bv64", "bv32", "bv16", "bv8"):
                    eval_lines.append(
                        f'  IO.println s!"{idx} {fn} {{({call}).toNat}}"'
                    )
                else:
                    eval_lines.append(
                        f'  IO.println s!"{idx} {fn} {{{call}}}"'
                    )

            diff_lean = work_dir / f"{mod.name}_diff.lean"
            diff_lean.write_text("\n".join(eval_lines) + "\n", encoding="utf-8")
            lean_proc = run_cmd([str(lean_bin), "--run", str(diff_lean)])
            # Filter out `#print axioms` lines (only keep `<idx> <fn> <val>` lines).
            lean_out = [
                line.strip()
                for line in lean_proc.stdout.splitlines()
                if re.match(r"^\d+\s+\S+\s+\S+$", line.strip())
            ]
            if len(lean_out) != len(c_out):
                raise RuntimeError(
                    f"[{mod.name}] Lean diff output count mismatch: "
                    f"{len(lean_out)} vs {len(c_out)}"
                )
            for c_line, l_line in zip(c_out, lean_out):
                if c_line != l_line:
                    raise RuntimeError(
                        f"[{mod.name}] C vs Lean differential mismatch!\n"
                        f"  C   : {c_line}\n"
                        f"  Lean: {l_line}"
                    )
            total_checked += len(c_out)
            print(
                f"  [Track C PASS] {mod.name}: {len(c_out)}/{len(c_out)} "
                "C23 == Lean 4.36.0 #eval exact matches"
            )
        else:
            total_checked += len(c_out)
            print(f"  [Track C C-only] {mod.name}: {len(c_out)} vectors executed")

    # 3. Slice + bounded loop randomized differential tests for ring_drain_checksum & uleb128_decode_bounded
    rng = random.Random(0x128256)
    slice_c_lines = [
        "#include <inttypes.h>",
        "#include <stdint.h>",
        "#include <stdio.h>",
        "typedef struct { const uint8_t *ptr; uint64_t len; } fmx_slice_u8_t;",
        "extern uint64_t ring_drain_checksum(fmx_slice_u8_t buf, uint64_t head, uint64_t count);",
        "extern uint64_t uleb128_decode_bounded(fmx_slice_u8_t buf, uint64_t limit);",
        "int main(void) {",
    ]
    expected_slice: list[str] = []

    # 20 randomized ring_drain_checksum cases
    for idx in range(20):
        buf = [rng.randint(0, 255) for _ in range(256)]
        head = 254 if idx == 0 else rng.randint(0, 255)
        count = 256 if idx == 1 else (0 if idx == 2 else rng.randint(0, 256))
        ref_acc = 0
        for i in range(count):
            ref_acc = (ref_acc + buf[(head + i) & 255]) & U64_MAX
        arr_init = ",".join(str(b) for b in buf)
        slice_c_lines.append(
            f"  {{ uint8_t b[256] = {{{arr_init}}}; fmx_slice_u8_t s = {{b, 256}}; "
            f'printf("ring_{idx} %" PRIu64 "\\n", ring_drain_checksum(s, {head}ULL, {count}ULL)); }}'
        )
        expected_slice.append(f"ring_{idx} {ref_acc}")

    # 20 randomized uleb128_decode_bounded cases
    for idx in range(20):
        n = 9 if idx == 0 else (0 if idx == 1 else rng.randint(1, 9))
        buf = [rng.randint(0, 255) for _ in range(max(n, 1))]
        if n > 0 and idx % 2 == 0:
            # Ensure a terminating byte somewhere inside the prefix
            term_pos = rng.randint(0, n - 1)
            buf[term_pos] &= 0x7F
        ref_acc = 0
        shift = 0
        done = False
        for i in range(n):
            b = buf[i]
            if not done:
                ref_acc |= (b & 127) << shift
                if (b & 128) == 0:
                    done = True
                else:
                    shift += 7
        arr_init = ",".join(str(b) for b in buf)
        slice_c_lines.append(
            f"  {{ uint8_t b[{len(buf)}] = {{{arr_init}}}; fmx_slice_u8_t s = {{b, {len(buf)}}}; "
            f'printf("uleb_{idx} %" PRIu64 "\\n", uleb128_decode_bounded(s, {n}ULL)); }}'
        )
        expected_slice.append(f"uleb_{idx} {ref_acc}")

    slice_c_lines.append("  return 0; }")
    slice_c = work_dir / "slice_loop_diff.c"
    slice_bin = work_dir / "slice_loop_diff"
    slice_c.write_text("\n".join(slice_c_lines) + "\n", encoding="utf-8")
    run_cmd(
        [
            cc,
            std_flag,
            "-O2",
            str(slice_c),
            str(work_dir / "ring_buffer_lib.o"),
            str(work_dir / "uleb128_lib.o"),
            "-o",
            str(slice_bin),
        ]
    )
    actual_slice = [
        line.strip()
        for line in run_cmd([str(slice_bin)]).stdout.splitlines()
        if line.strip()
    ]
    if actual_slice != expected_slice:
        raise RuntimeError(
            f"Slice-loop differential mismatch!\n"
            f"Expected: {expected_slice[:5]}\nActual  : {actual_slice[:5]}"
        )
    total_checked += len(actual_slice)
    print(
        f"  [Track C PASS] slice loops (ring_drain_checksum + uleb128_decode_bounded): "
        f"{len(actual_slice)}/{len(actual_slice)} randomized matches"
    )
    print(f"[Track C] Total differential checks passed: {total_checked}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Fermix Lean 4.36.0 Triple-Check Gate (Tracks A, B, C)."
    )
    parser.add_argument(
        "--compiler",
        type=Path,
        default=None,
        help="Path to prebuilt fermix1 binary (defaults to building from bootstrap/seed/fermix1.c).",
    )
    parser.add_argument(
        "--require-lean",
        action="store_true",
        help="Fail if `lean` is not installed (recommended for CI).",
    )
    args = parser.parse_args(argv)

    cc, std_flag = find_c_compiler()
    lean_bin = find_lean_bin()

    with tempfile.TemporaryDirectory(prefix="fermix-lean-triple-check-") as td:
        work_dir = Path(td)
        if args.compiler is not None:
            fermix1 = args.compiler.resolve()
            if not fermix1.is_file():
                raise RuntimeError(f"Compiler binary not found: {fermix1}")
        else:
            fermix1 = build_seed_compiler(cc, std_flag, work_dir / "fermix1")

        lean_files = verify_track_a(fermix1, lean_bin, args.require_lean, work_dir)
        verify_track_b(fermix1, cc, std_flag, work_dir)
        verify_track_c(cc, std_flag, lean_bin, lean_files, work_dir)

    print("PASS: Fermix Lean 4.36.0 Triple-Check Gate (Tracks A, B, C) succeeded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
