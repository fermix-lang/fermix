#!/usr/bin/env python3
"""Backend GCC `-O2` Assembly Backstop Gate for `@flatten` Zero-Cost Abstractions (#120 Z3).

Compiles `tests/stress/19_flatten_zero_overhead.fmx` through Stage-1 `fermix1`:
  1. Verifies `fermix1 check` passes with zero diagnostics.
  2. Verifies `fermix1 emit-tv --mode=flatten-audit` emits a valid `fmx-tv-v3`
     `flatten-audit` JSON witness where every `@flatten` function satisfies all 5
     zero-overhead invariants (`escapeMax == "NoEscape"`, `aliasingDisjoint == True`,
     `indirectCallCount == 0`, `topIntervalCount == 0`, `residualAssertCount == 0`,
     `effectMask == 0`).
  3. Emits ISO C23 via `fermix1 emit`, compiles to assembly with `gcc -std=c23 -O2 -S`,
     and verifies every exported `@flatten` function in the generated assembly has:
       - ZERO indirect `call *` / `jmp *` (or ARM64 `blr`/`br`) instructions;
       - ZERO `fermix_trap` / `fmx_idx_check` / `abort` calls;
       - Bounded stack frame (no unbounded `alloca`/VLA dynamic stack subtraction).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
DEFAULT_FIXTURE = REPO_ROOT / "tests" / "stress" / "19_flatten_zero_overhead.fmx"
DEFAULT_FLATTEN_FNS: tuple[str, ...] = (
    "flatten_sum_guarded",
    "flatten_fsm_scan",
    "flatten_generic_fold",
)

INDIRECT_BRANCH_RE = re.compile(
    r"(?m)^\s*(?:(?:call|jmp)[bwlq]?\s+\*|(?:blr|br)\s+x\d+)"
)
TRAP_CALL_RE = re.compile(
    r"(?m)^\s*(?:(?:call|jmp)[bwlq]?|bl|b)\s+[^\n#;]*\b(?:fermix_trap|fermix_trap_code|fmx_idx_check|abort)\b"
)
UNBOUNDED_STACK_RE = re.compile(
    r"(?m)^\s*(?:"
    r"sub[lq]?\s+%r?[a-z0-9]+,\s*%[re]sp\b|"
    r"sub\s+sp,\s*sp,\s*x\d+\b|"
    r"(?:call[ql]?|bl)\s+[^\n#;]*\b(?:alloca|__builtin_alloca|__chkstk|___chkstk_ms)\b"
    r")"
)
VALID_ESCAPE_LEVELS: frozenset[str] = frozenset({"NoEscape", "ArgEscape", "GlobalEscape"})


def find_c_compiler(override: str | None = None) -> str:
    for cand in (override, os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand and shutil.which(cand):
            return cand
    raise RuntimeError("No C compiler (CC/gcc/clang/cc) found on PATH")


def extract_asm_function(asm_text: str, fn_name: str) -> str | None:
    """Extract the assembly body for `fn_name` from GNU/ELF or Mach-O `.s` output."""
    lines = asm_text.splitlines()
    label_re = re.compile(rf"^_?{re.escape(fn_name)}:\s*(?:#.*|//.*)?$")
    size_re = re.compile(rf"^\s*\.size\s+_?{re.escape(fn_name)}\s*,")
    next_fn_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_$.]*:\s*(?:#.*|//.*)?$")

    start_idx: int | None = None
    for idx, line in enumerate(lines):
        if label_re.match(line):
            start_idx = idx + 1
            break
    if start_idx is None:
        return None

    body_lines: list[str] = []
    for line in lines[start_idx:]:
        if size_re.match(line):
            break
        if next_fn_re.match(line) and not line.startswith("."):
            break
        body_lines.append(line)
    return "\n".join(body_lines)


def audit_asm_function(fn_name: str, body: str) -> list[str]:
    """Verify a flattened function's assembly body meets all Z3 zero-overhead invariants."""
    errors: list[str] = []

    for m in INDIRECT_BRANCH_RE.finditer(body):
        errors.append(
            f"{fn_name}: forbidden indirect call/jump instruction: `{m.group(0).strip()}`"
        )

    for m in TRAP_CALL_RE.finditer(body):
        errors.append(
            f"{fn_name}: forbidden runtime trap/abort call: `{m.group(0).strip()}`"
        )

    for m in UNBOUNDED_STACK_RE.finditer(body):
        errors.append(
            f"{fn_name}: unbounded stack allocation / VLA detected: `{m.group(0).strip()}`"
        )

    return errors


def _is_strict_zero(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value == 0


def validate_flatten_audit_witness(witness: dict[str, Any]) -> list[str]:
    """Validate `fmx-tv-v3` `flatten-audit` JSON witness schema and `@flatten` invariants."""
    errors: list[str] = []
    if witness.get("schema") != "fmx-tv-v3":
        errors.append(f"Expected schema 'fmx-tv-v3', got {witness.get('schema')!r}")
    if witness.get("kind") != "flatten-audit":
        errors.append(f"Expected kind 'flatten-audit', got {witness.get('kind')!r}")
    if not isinstance(witness.get("source"), str) or not witness["source"]:
        errors.append("Missing or non-string 'source' field")
    funcs = witness.get("functions")
    if not isinstance(funcs, list) or not funcs:
        errors.append("Missing or empty 'functions' list")
        return errors

    flatten_count = 0
    for idx, fn in enumerate(funcs):
        if not isinstance(fn, dict):
            errors.append(f"functions[{idx}]: expected object, got {type(fn).__name__}")
            continue
        name = fn.get("name", "<unnamed>")
        esc_max = fn.get("escapeMax")
        if esc_max not in VALID_ESCAPE_LEVELS:
            errors.append(f"{name}: invalid escapeMax {esc_max!r}")
        syms = fn.get("symbols")
        if not isinstance(syms, list):
            errors.append(f"{name}: 'symbols' must be a list")
        else:
            for sym_idx, sym in enumerate(syms):
                if not isinstance(sym, dict):
                    errors.append(
                        f"{name}.symbols[{sym_idx}]: expected object, got {type(sym).__name__}"
                    )
                    continue
                if sym.get("escape") not in VALID_ESCAPE_LEVELS:
                    errors.append(f"{name}.{sym.get('name')}: invalid symbol escape {sym.get('escape')!r}")
        if fn.get("flattenAnnotated") is True:
            flatten_count += 1
            if esc_max != "NoEscape":
                errors.append(f"{name}: @flatten function has escapeMax={esc_max!r} (expected 'NoEscape')")
            if fn.get("aliasingDisjoint") is not True:
                errors.append(f"{name}: @flatten function has aliasingDisjoint={fn.get('aliasingDisjoint')!r}")
            if not _is_strict_zero(fn.get("indirectCallCount")):
                errors.append(f"{name}: @flatten function has indirectCallCount={fn.get('indirectCallCount')!r}")
            if not _is_strict_zero(fn.get("topIntervalCount")):
                errors.append(f"{name}: @flatten function has topIntervalCount={fn.get('topIntervalCount')!r}")
            if not _is_strict_zero(fn.get("residualAssertCount")):
                errors.append(f"{name}: @flatten function has residualAssertCount={fn.get('residualAssertCount')!r}")
            if not _is_strict_zero(fn.get("effectMask")):
                errors.append(f"{name}: @flatten function has effectMask={fn.get('effectMask')!r}")
    if flatten_count == 0:
        errors.append("Expected at least one function with flattenAnnotated=true")
    return errors


def build_stage1_from_seed(cc: str, work: Path) -> Path:
    exe = ".exe" if os.name == "nt" else ""
    stage1 = work / f"fermix1_seed{exe}"
    subprocess.run(
        [
            cc,
            "-std=c23",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            str(SEED_C),
            str(RUNTIME_C),
            f"-I{RUNTIME_DIR}",
            "-o",
            str(stage1),
        ],
        cwd=REPO_ROOT,
        check=True,
    )
    return stage1


def run_flatten_asm_gate(
    stage1: Path | None = None,
    cc_override: str | None = None,
    fixture: Path = DEFAULT_FIXTURE,
    target_fns: tuple[str, ...] = DEFAULT_FLATTEN_FNS,
) -> int:
    cc = find_c_compiler(cc_override)
    with tempfile.TemporaryDirectory(prefix="fermix_flatten_asm_") as tmp:
        work = Path(tmp)
        compiler = stage1.resolve() if stage1 is not None else build_stage1_from_seed(cc, work)

        # 1. Compile-time check
        subprocess.run([str(compiler), "check", str(fixture)], cwd=REPO_ROOT, check=True)

        # 2. Emit & validate `fmx-tv-v3` `flatten-audit` witness
        witness_path = work / "flatten_audit.json"
        subprocess.run(
            [str(compiler), "emit-tv", "--mode=flatten-audit", str(fixture), str(witness_path)],
            cwd=REPO_ROOT,
            check=True,
        )
        witness = json.loads(witness_path.read_text(encoding="utf-8"))
        w_errors = validate_flatten_audit_witness(witness)
        if w_errors:
            print("FLATTEN-AUDIT WITNESS CHECK FAILED:", file=sys.stderr)
            for err in w_errors:
                print(f"  - {err}", file=sys.stderr)
            return 1

        # 3. Emit C23 and compile to `-O2 -S` assembly
        c_path = work / "flatten_target.c"
        s_path = work / "flatten_target.s"
        subprocess.run([str(compiler), "emit", str(fixture), str(c_path)], cwd=REPO_ROOT, check=True)
        subprocess.run(
            [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-S", str(c_path), "-o", str(s_path)],
            cwd=REPO_ROOT,
            check=True,
        )
        asm_text = s_path.read_text(encoding="utf-8")

        # 4. Audit every target `@flatten` function in assembly
        asm_errors: list[str] = []
        audited: list[str] = []
        for fn_name in target_fns:
            body = extract_asm_function(asm_text, fn_name)
            if body is None:
                asm_errors.append(f"{fn_name}: symbol not found in `-O2 -S` assembly output")
                continue
            fn_errs = audit_asm_function(fn_name, body)
            if fn_errs:
                asm_errors.extend(fn_errs)
            else:
                insn_count = sum(
                    1
                    for ln in body.splitlines()
                    if ln.strip() and not ln.strip().startswith(".")
                )
                audited.append(f"{fn_name} ({insn_count} insns, 0 indirect, 0 traps, bounded stack)")

        if asm_errors:
            print("FLATTEN GCC -O2 ASSEMBLY BACKSTOP FAILED:", file=sys.stderr)
            for err in asm_errors:
                print(f"  - {err}", file=sys.stderr)
            return 1

        print(
            f"FLATTEN GCC -O2 ASSEMBLY BACKSTOP PASSED ({len(audited)}/{len(target_fns)} @flatten functions):"
        )
        for item in audited:
            print(f"  [PASS] {item}")
        return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify @flatten zero-overhead assembly backstop under GCC -O2 -S (#120 Z3)."
    )
    parser.add_argument("--stage1", type=Path, default=None, help="Path to prebuilt fermix1 binary")
    parser.add_argument("--cc", type=str, default=None, help="C compiler override (default: gcc)")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE, help="Fermix fixture path")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return run_flatten_asm_gate(stage1=args.stage1, cc_override=args.cc, fixture=args.fixture)


if __name__ == "__main__":
    raise SystemExit(main())
