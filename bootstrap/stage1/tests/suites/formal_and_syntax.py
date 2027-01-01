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

def verify_verify_and_audit_profiles(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 `--profile=verify` (`emit-lean` `fmx-lean-v1`) and `--profile=audit`."""
    fixture = root / "bootstrap/stage1/tests/test_verify_and_audit.fmx"
    va_dir = work / "verify_and_audit"
    va_dir.mkdir(parents=True, exist_ok=True)

    # 1. Verify `--profile=verify` and `emit-lean` parity and `fmx-lean-v1` schema.
    lean_prof = va_dir / "stage1_profile.lean"
    lean_cmd = va_dir / "stage1_subcmd.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(fixture), str(lean_prof)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-lean", str(fixture), str(lean_cmd)], cwd=root, env=env)
    t_prof = lean_prof.read_text(encoding="utf-8")
    t_cmd = lean_cmd.read_text(encoding="utf-8")
    if t_prof != t_cmd:
        raise RuntimeError("Stage-1 `emit --profile=verify` and `emit-lean` outputs diverged")
    for expected in (
        "-- fermix1 emit-lean schema: fmx-lean-v1",
        "namespace FermixObligation",
        "inductive SensorState where",
        "structure Sample where",
        "theorem obligation_0",
        "#print axioms obligation_0",
        "end FermixObligation",
    ):
        if expected not in t_prof:
            raise RuntimeError(f"Stage-1 emit-lean missing `{expected}`:\n{t_prof}")
    if "\nimport " in t_prof or "sorry" in t_prof:
        raise RuntimeError(f"Stage-1 emit-lean must be zero-import and zero-sorry:\n{t_prof}")

    lean_bin = shutil.which("lean")
    if lean_bin:
        run_cmd([lean_bin, "-D", "warningAsError=true", str(lean_prof)], cwd=root, env=env)

    # 2. Verify `--profile=audit` across C23 / C99 / C89 and live FMX_TRAP_AUDIT (4) checks.
    for tag, std_flag, cc_flags in (
        ("audit_c23", "c23", ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("audit_c99", "c99", ["-std=c99", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("audit_c89", "c89", ["-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
    ):
        prefix = va_dir / tag
        run_cmd(
            [str(stage1), "emit", "--lib", "--profile=audit", f"--c-std={std_flag}", str(fixture), str(prefix)],
            cwd=root,
            env=env,
        )
        c_text = (va_dir / f"{tag}.c").read_text(encoding="utf-8")
        for needle in (
            "#define FMX_TRAP_AUDIT 4",
            "audit: null slice pointer for `buf`",
            "audit: invalid enum discriminant for `st`",
            "audit: null pointer for `s`",
            "FMX_TRAP_MSG(FMX_TRAP_AUDIT",
        ):
            if needle not in c_text:
                raise RuntimeError(f"Stage-1 {tag}.c missing audit assertion `{needle}`")
        run_cmd([cc, *cc_flags, str(va_dir / f"{tag}.c"), "-o", str(va_dir / f"{tag}.o")], cwd=root, env=env)

    host_c = va_dir / "host_audit_test.c"
    host_c.write_text(
        """#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_env;
static int g_code = 0;

#define FMX_TRAP(code) do { g_code = (int)(code); longjmp(g_env, 1); } while (0)

#include "audit_c99.c"

int main(void) {
    uint8_t buf[2] = {3, 4};
    Sample s;
    s.temp_c = 25;
    s.state = SensorState_Active;

    if (add_safe(100u, 200u) != 300u) return 1;
    if (always_valid(50u) != 60u) return 2;
    if (check_state(SensorState_Active, buf, 2) != 27u) return 3;
    if (bump_sample(&s, 10) != 35) return 4;

    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)check_state((SensorState)99, buf, 2);
        return 10;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 11;

    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)check_state(SensorState_Idle, NULL, 2);
        return 12;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 13;

    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)bump_sample(NULL, 5);
        return 14;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 15;

    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)add_safe(1001u, 1u);
        return 16;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 17;

    return 0;
}
""",
        encoding="utf-8",
    )
    host_bin = va_dir / f"host_audit_test{exe_suffix}"
    run_cmd(
        [cc, "-std=c99", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{va_dir}", str(host_c), "-o", str(host_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(host_bin)], cwd=root, env=env)
    print("[PASS] stage1 --profile=verify (emit-lean fmx-lean-v1) & --profile=audit (C23/C99/C89 + FMX_TRAP_AUDIT=4)")


def verify_triple_check(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify same-IR golden triple-check (#68): BitVec/bv_decide, loop invariants, slice .len, and audit traps."""
    fixture = root / "bootstrap/stage1/tests/test_verify_triple_check.fmx"
    tc_dir = work / "triple_check"
    tc_dir.mkdir(parents=True, exist_ok=True)
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []

    # (a) Stage-1 C23 compilation + ASan/UBSan execution (default and --profile=audit).
    for profile_tag, extra in (("default", []), ("audit", ["--profile=audit"])):
        out_c = tc_dir / f"triple_{profile_tag}.c"
        out_bin = tc_dir / f"triple_{profile_tag}{exe_suffix}"
        run_cmd([str(stage1), "emit", *extra, str(fixture), str(out_c)], cwd=root, env=env)
        run_cmd([cc, *C23_FLAGS, *san_flags, str(out_c), "-o", str(out_bin)], cwd=root, env=env)
        run_cmd([str(out_bin)], cwd=root, env=env)

    # Also verify --lib --profile=audit compiles cleanly across C23 / C99 / C89.
    for tag, std_flag, cc_flags in (
        ("tc_c23", "c23", ["-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("tc_c99", "c99", ["-std=c99", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
        ("tc_c89", "c89", ["-std=c89", "-pedantic", "-O2", "-Wall", "-Wextra", "-Werror", "-c"]),
    ):
        prefix = tc_dir / tag
        run_cmd(
            [str(stage1), "emit", "--lib", "--profile=audit", f"--c-std={std_flag}", str(fixture), str(prefix)],
            cwd=root,
            env=env,
        )
        c_text = (tc_dir / f"{tag}.c").read_text(encoding="utf-8")
        if "audit: loop invariant violated" not in c_text:
            raise RuntimeError(f"Stage-1 {tag}.c missing loop invariant audit trap")
        run_cmd([cc, *cc_flags, str(tc_dir / f"{tag}.c"), "-o", str(tc_dir / f"{tag}.o")], cwd=root, env=env)

    # (b) Stage-1 emit-lean deterministic fmx-lean-v1 theorem output (BitVec, invariant, slice .len, zero sorry).
    lean_prof = tc_dir / "triple_profile.lean"
    lean_cmd = tc_dir / "triple_subcmd.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(fixture), str(lean_prof)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-lean", str(fixture), str(lean_cmd)], cwd=root, env=env)
    t_prof = lean_prof.read_text(encoding="utf-8")
    t_cmd = lean_cmd.read_text(encoding="utf-8")
    if t_prof != t_cmd:
        raise RuntimeError("Stage-1 `emit --profile=verify` and `emit-lean` diverged on triple-check fixture")
    for expected in (
        "-- fermix1 emit-lean schema: fmx-lean-v1",
        "import Std.Tactic.BVDecide",
        "namespace FermixObligation",
        "(head : BitVec 64)",
        "def ring_next_slot (head : BitVec 64) : BitVec 64 :=",
        "&&& (63 : BitVec 64)",
        "(ring_next_slot (head)) < (64 : BitVec 64)",
        "def pte_flags (desc : BitVec 64) : BitVec 64 :=",
        "((desc) >>> ((12 : BitVec 64)))",
        "bv_decide",
        "(buf_len : Nat)",
        "(Int.ofNat buf_len)",
        "-- loop invariant (entry)",
        "-- loop invariant (preservation)",
        "omega",
        "#print axioms obligation_0",
        "#print axioms obligation_7",
        "end FermixObligation",
    ):
        if expected not in t_prof:
            raise RuntimeError(f"Stage-1 triple-check emit-lean missing `{expected}`:\n{t_prof}")
    if "sorry" in t_prof:
        raise RuntimeError(f"Stage-1 triple-check emit-lean must contain zero sorry:\n{t_prof}")

    lean_bin = shutil.which("lean")
    lean_status = "skipped (lean not on PATH)"
    if lean_bin:
        lproc = run_cmd([lean_bin, "-D", "warningAsError=true", str(lean_prof)], cwd=root, env=env)
        if "sorryAx" in lproc.stdout or "sorryAx" in lproc.stderr:
            raise RuntimeError(f"Lean proof unexpectedly depends on sorryAx:\n{lproc.stdout}")
        lean_status = "PASS (lean -D warningAsError=true)"

    # (c) Negative contract & loop-invariant violation rejection (runtime --profile=audit + Lean).
    neg_fmx = tc_dir / "neg_bad_invariant.fmx"
    neg_fmx.write_text(
        """module neg_bad_invariant;

export "C" fn bad_inv_loop(buf: [u8], limit: u64) -> u64
where requires(limit <= buf.len)
{
    var i: u64 = 0;
    var acc: u64 = 0;
    while i < limit invariant(i < 2) {
        acc = @wrap_add.[u64](acc, buf[i] as u64);
        i = i + 1;
    }
    return acc;
}
""",
        encoding="utf-8",
    )
    neg_prefix = tc_dir / "neg_bad_inv"
    run_cmd(
        [str(stage1), "emit", "--lib", "--profile=audit", "--c-std=c99", str(neg_fmx), str(neg_prefix)],
        cwd=root,
        env=env,
    )
    neg_host = tc_dir / "host_neg_triple.c"
    neg_host.write_text(
        """#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>

static jmp_buf g_env;
static int g_code = 0;

#define FMX_TRAP(code) do { g_code = (int)(code); longjmp(g_env, 1); } while (0)

#include "neg_bad_inv.c"

int main(void) {
    uint8_t buf[4] = {10, 20, 30, 40};

    // Valid call: limit=1 keeps i < 2 on entry (0 < 2) and after step (1 < 2).
    if (bad_inv_loop(buf, 4, 1) != 10u) return 1;

    // Violation 1: requires(limit <= buf.len) fails for limit=5 > 4 -> FMX_TRAP_AUDIT (4).
    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)bad_inv_loop(buf, 4, 5);
        return 2;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 3;

    // Violation 2: loop invariant(i < 2) fails after second iteration (i becomes 2) -> FMX_TRAP_AUDIT (4).
    g_code = 0;
    if (setjmp(g_env) == 0) {
        (void)bad_inv_loop(buf, 4, 3);
        return 4;
    }
    if (g_code != FMX_TRAP_AUDIT || g_code != 4) return 5;

    return 0;
}
""",
        encoding="utf-8",
    )
    neg_bin = tc_dir / f"host_neg_triple{exe_suffix}"
    run_cmd(
        [cc, "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", *san_flags, f"-I{tc_dir}", str(neg_host), "-o", str(neg_bin)],
        cwd=root,
        env=env,
    )
    run_cmd([str(neg_bin)], cwd=root, env=env)

    if lean_bin:
        neg_lean = tc_dir / "neg_bad_inv.lean"
        run_cmd([str(stage1), "emit-lean", str(neg_fmx), str(neg_lean)], cwd=root, env=env)
        neg_lproc = run_cmd([lean_bin, "-D", "warningAsError=true", str(neg_lean)], cwd=root, env=env, expect_success=False)
        if neg_lproc.returncode == 0:
            raise RuntimeError("Lean unexpectedly accepted invalid loop invariant in negative triple-check fixture")

    print(
        f"[PASS] stage1 same-IR golden triple-check (#68: BitVec/bv_decide + loop invariant + slice .len + audit traps, lean={lean_status})"
    )


def verify_lean_code_extraction(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify Stage-1 real Lean 4 code extraction (`def`), contract-to-def binding, and explicit TCB boundary."""
    fixture = root / "bootstrap/stage1/tests/test_lean_code_extraction.fmx"
    ex_dir = work / "lean_code_extraction"
    ex_dir.mkdir(parents=True, exist_ok=True)
    san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if os.name != "nt" else []

    # 1. C23 + ASan/UBSan runtime check
    out_c = ex_dir / "extract.c"
    out_bin = ex_dir / f"extract{exe_suffix}"
    run_cmd([str(stage1), "emit", str(fixture), str(out_c)], cwd=root, env=env)
    run_cmd([cc, *C23_FLAGS, *san_flags, str(out_c), "-o", str(out_bin)], cwd=root, env=env)
    run_cmd([str(out_bin)], cwd=root, env=env)

    # 2. `--profile=verify` and `emit-lean` byte-for-byte parity + structural assertions
    lean_prof = ex_dir / "extract_profile.lean"
    lean_cmd = ex_dir / "extract_subcmd.lean"
    run_cmd([str(stage1), "emit", "--profile=verify", str(fixture), str(lean_prof)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-lean", str(fixture), str(lean_cmd)], cwd=root, env=env)
    t_prof = lean_prof.read_text(encoding="utf-8")
    t_cmd = lean_cmd.read_text(encoding="utf-8")
    if t_prof != t_cmd:
        raise RuntimeError("Stage-1 `emit --profile=verify` and `emit-lean` diverged on code-extraction fixture")

    for expected in (
        "-- fermix1 emit-lean schema: fmx-lean-v1",
        "import Std.Tactic.BVDecide",
        "namespace FermixObligation",
        "inductive PowerMode where",
        "structure Vec2 where",
        "structure BoundingBox where",
        "def mode_budget (m : PowerMode) : Int :=",
        "def clamp_range (x : Int) (lo : Int) (hi : Int) : Int :=",
        "def scaled_power (m : PowerMode) (load : Int) : Int :=",
        "def make_clamped_vec (x : Int) (y : Int) : Vec2 :=",
        "def box_right_edge (b : BoundingBox) : Int :=",
        "def in_unit_range (x : Int) : Bool :=",
        "def pack_u8_pair (hi : BitVec 64) (lo : BitVec 64) : BitVec 64 :=",
        "(mode_budget (m)) >= 10",
        "(clamp_range (x.toInt) (lo.toInt) (hi.toInt)) >= lo.toInt",
        "(scaled_power (m) (load.toInt)) >= 10",
        "(make_clamped_vec (x.toInt) (y.toInt)).x >= 0",
        "(box_right_edge (b)) >= b.origin.x",
        "(in_unit_range (x.toInt)) = true",
        "(pack_u8_pair (hi) (lo)) <= (65535 : BitVec 64)",
        "-- loop invariant (entry)",
        "-- loop invariant (preservation)",
        '-- [TCB Boundary: extern "C" FFI declaration]',
        "opaque hw_read_temp_raw (channel : Int) : Int",
        "-- [TCB Axiom: explicit contract assumed at FFI/hardware boundary]",
        "axiom hw_read_temp_raw_spec_0",
        "-- [TCB Boundary: effectful FFI/raw/hardware function]",
        "opaque hw_sample_reg (addr : Int) : Int",
        "#print axioms obligation_13",
        "end FermixObligation",
    ):
        if expected not in t_prof:
            raise RuntimeError(f"Stage-1 lean code extraction missing `{expected}`:\n{t_prof}")
    if "sorry" in t_prof:
        raise RuntimeError(f"Stage-1 lean code extraction must contain zero sorry:\n{t_prof}")

    # 3. Real Lean 4 kernel typecheck + axiom audit + negative broken-contract rejection
    lean_bin = _find_lean_bin()
    lean_status = "skipped (lean not found)"
    if lean_bin:
        lproc = run_cmd([lean_bin, "-D", "warningAsError=true", str(lean_prof)], cwd=root, env=env)
        combined = (lproc.stdout or "") + "\n" + (lproc.stderr or "")
        if "sorryAx" in combined:
            raise RuntimeError(f"Lean code-extraction proof unexpectedly depends on sorryAx:\n{combined}")
        if "hw_read_temp_raw_spec_0" in combined:
            raise RuntimeError(f"Pure theorems must not be polluted by TCB axiom:\n{combined}")

        # Negative test: broken `ensures` on multi-branch extracted `def` MUST be rejected by Lean 4
        neg_fmx = ex_dir / "neg_broken_def_contract.fmx"
        neg_fmx.write_text(
            """module neg_broken_def_contract;

export "C" fn bad_branch(x: i32) -> i32
where ensures(result <= 50)
{
    if x > 0 {
        let big: i32 = 100;
        return big;
    } else {
        return 10;
    }
}
""",
            encoding="utf-8",
        )
        neg_lean = ex_dir / "neg_broken_def_contract.lean"
        run_cmd([str(stage1), "emit-lean", str(neg_fmx), str(neg_lean)], cwd=root, env=env)
        neg_lproc = run_cmd([lean_bin, "-D", "warningAsError=true", str(neg_lean)], cwd=root, env=env, expect_success=False)
        if neg_lproc.returncode == 0:
            raise RuntimeError("Lean unexpectedly accepted false ensures contract on extracted multi-branch def")
        lean_status = "PASS (lean -D warningAsError=true + negative rejection + zero TCB pollution)"

    print(f"[PASS] stage1 real Lean 4 code extraction (`def` + contract binding + TCB boundary, lean={lean_status})")


def verify_flagship_demos_triple_check(
    stage1: Path,
    root: Path,
    env: dict[str, str],
) -> None:
    """Run full 3-track verification on flagship demos + golden verification fixtures (#68)."""
    script = root / "scripts" / "verify-lean-triple-check.py"
    run_cmd([sys.executable, str(script), "--compiler", str(stage1)], cwd=root, env=env)
    print("[PASS] flagship verify demos + golden fixtures triple-check (Tracks A, B, C)")


def verify_core_ir_lowering(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Verify F-Core IR orthogonal primitives, desugaring, tautological assert elimination, and TCB isolation."""
    fixture = root / "bootstrap/stage1/tests/test_core_ir_lowering.fmx"
    raw_out = work / "core_ir_raw.fcore"
    opt_out1 = work / "core_ir_opt1.fcore"
    opt_out2 = work / "core_ir_opt2.fcore"

    run_cmd([str(stage1), "emit-core", "--no-opt", str(fixture), str(raw_out)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-core", str(fixture), str(opt_out1)], cwd=root, env=env)
    run_cmd([str(stage1), "emit-core", str(fixture), str(opt_out2)], cwd=root, env=env)

    raw_text = raw_out.read_text(encoding="utf-8")
    opt_text = opt_out1.read_text(encoding="utf-8")
    if opt_text != opt_out2.read_text(encoding="utf-8"):
        raise RuntimeError("F-Core IR dump is not deterministic across repeated invocations")

    # Verify F-Core IR v2 schema, tables, orthogonal primitives, and reserved abi_mode header appear
    for token in (
        "; F-Core IR v2 (four-table schema + orthogonal primitives <= 10)",
        "; verifier: ok",
        "; === Table 1: Types & Layouts ===",
        "; === Table 2: Function Signatures ===",
        "; === Table 3: Explicit Expr / Load / Store ===",
        "; === Table 4: Global Data ===",
        "abi_mode=static",
        "CORE_LET",
        "CORE_BRANCH ",
        "CORE_BOUNDED_LOOP[max=unbounded]",
        "CORE_VALUE",
        "CORE_INOUT[assign]",
        "CORE_INOUT[compound]",
        "CORE_DROP[defer]",
        "CORE_ASSERT[contract,unknown] (x >= 0)",
        "CORE_TAGGED_RET[plain]",
    ):
        if token not in opt_text:
            raise RuntimeError(f"Missing expected F-Core IR v2 token `{token}` in emit-core output")

    # Verify TCB boundary isolation in tcb_boundary vs pure functions
    if "fn tcb_boundary(effects=Mem|FFI)" not in opt_text:
        raise RuntimeError("Expected `tcb_boundary(effects=Mem|FFI)` in F-Core IR v2 dump")
    if "fn control_and_match(effects=none)" not in opt_text:
        raise RuntimeError("Expected pure function `control_and_match(effects=none)` in F-Core IR v2 dump")

    # Verify constant folding is active when --no-opt is not passed
    if "CORE_LET folded = const_i64(14)" not in opt_text:
        raise RuntimeError("Expected constant-folded `folded = const_i64(14)` in optimized F-Core IR v2")
    if "CORE_LET folded = const_i64(14)" in raw_text:
        raise RuntimeError("Expected --no-opt to skip constant folding for `folded`")

    for forbidden in ("CORE_BRANCH[if]", "CORE_BRANCH[match]", "CORE_BRANCH[catch]"):
        if forbidden in opt_text or forbidden in raw_text:
            raise RuntimeError(f"Legacy non-flattened branch tag `{forbidden}` still present in F-Core IR output")
    print("[PASS] stage1 F-Core IR v2: four-table schema, verifier ok, orthogonal primitives, const-folding & TCB isolation")


def verify_emit_tv_witness(stage1: Path, root: Path, work: Path, env: dict[str, str]) -> None:
    """Verify `fermix1 emit-tv` emits valid `fmx-tv-v1` JSON with defer-free lowered Core IR."""
    tv_dir = work / "emit_tv_reg"
    tv_dir.mkdir(parents=True, exist_ok=True)
    fmx_path = tv_dir / "tv_sample.fmx"
    json_path = tv_dir / "tv_sample.json"
    fmx_path.write_text(
        """module tv_sample;
fn main() -> i32 using (IO) {
    defer @print(42);
    errdefer @print(99);
    @print(1);
    return 0;
}
""",
        encoding="utf-8",
    )

    run_cmd([str(stage1), "emit-tv", str(fmx_path), str(json_path)], cwd=root, env=env, expect_success=True)
    witness = json.loads(json_path.read_text(encoding="utf-8"))
    if witness.get("schema") != "fmx-tv-v1":
        raise RuntimeError(f"emit-tv schema mismatch: {witness.get('schema')!r}")
    if witness.get("name") != "main":
        raise RuntimeError(f"emit-tv function name mismatch: {witness.get('name')!r}")

    surf_ops = _tv_collect_ops(witness["surface"])
    low_ops = _tv_collect_ops(witness["lowered"])
    if "defer" not in surf_ops or "errdefer" not in surf_ops or "builtinPrint" not in surf_ops:
        raise RuntimeError(f"emit-tv surface IR missing expected ops: {sorted(surf_ops)}")
    forbidden = low_ops & {"defer", "errdefer", "block"}
    if forbidden:
        raise RuntimeError(f"emit-tv lowered IR is not defer-free: {sorted(forbidden)}")
    if "builtinPrint" not in low_ops or "retOk" not in low_ops:
        raise RuntimeError(f"emit-tv lowered IR missing builtinPrint/retOk: {sorted(low_ops)}")

    # Also verify stdout mode when <output.json> is omitted
    stdout_proc = run_cmd([str(stage1), "emit-tv", str(fmx_path)], cwd=root, env=env, expect_success=True)
    stdout_witness = json.loads(stdout_proc.stdout)
    if stdout_witness != witness:
        raise RuntimeError("emit-tv stdout witness differs from file-output witness")

    # Verify `--mode=drop` (`fmx-tv-v2`)
    drop_fmx = tv_dir / "tv_drop.fmx"
    drop_json = tv_dir / "tv_drop.json"
    drop_fmx.write_text(
        """module tv_drop;
fn main() -> i32 {
    var x: i64 = 10;
    var y: i64 = 20;
    if true {
        sink x;
    } else {
        sink y;
    }
    x = 30;
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=drop", str(drop_fmx), str(drop_json)], cwd=root, env=env, expect_success=True)
    drop_w = json.loads(drop_json.read_text(encoding="utf-8"))
    if drop_w.get("schema") != "fmx-tv-v2" or drop_w.get("kind") != "drop" or drop_w.get("name") != "main":
        raise RuntimeError(f"emit-tv --mode=drop header mismatch: {drop_w}")
    drop_surf_ops = _tv_collect_ops(drop_w["surface"])
    drop_low_ops = _tv_collect_ops(drop_w["lowered"])
    if not {"varDecl", "sinkMove", "overwrite", "branch"}.issubset(drop_surf_ops):
        raise RuntimeError(f"emit-tv --mode=drop surface missing ops: {sorted(drop_surf_ops)}")
    if not {"flagSet", "flagClear", "ifFlagDrop", "branch"}.issubset(drop_low_ops):
        raise RuntimeError(f"emit-tv --mode=drop lowered missing ops: {sorted(drop_low_ops)}")
    if drop_low_ops & {"varDecl", "sinkMove", "overwrite"}:
        raise RuntimeError(f"emit-tv --mode=drop lowered leaked surface ops: {sorted(drop_low_ops)}")

    # Verify `--mode=bce` (`fmx-tv-v2`)
    bce_fmx = tv_dir / "tv_bce.fmx"
    bce_json = tv_dir / "tv_bce.json"
    bce_fmx.write_text(
        """module tv_bce;
fn main() -> i32 {
    let arr: [i64; 8] = [0; 8];
    let bound: i64 = 5;
    let len: i64 = 8;
    if bound <= len {
        for i in 0..bound {
            let v: i64 = arr[i];
        }
    }
    let ok_v: i64 = arr[3];
    let oob_v: i64 = arr[9];
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=bce", str(bce_fmx), str(bce_json)], cwd=root, env=env, expect_success=True)
    bce_w = json.loads(bce_json.read_text(encoding="utf-8"))
    if bce_w.get("schema") != "fmx-tv-v2" or bce_w.get("kind") != "bce" or bce_w.get("name") != "main":
        raise RuntimeError(f"emit-tv --mode=bce header mismatch: {bce_w}")
    bce_surf_ops = _tv_collect_ops(bce_w["surface"])
    bce_low_ops = _tv_collect_ops(bce_w["lowered"])
    if not {"guardedLoop", "checkedIdx"}.issubset(bce_surf_ops):
        raise RuntimeError(f"emit-tv --mode=bce surface missing ops: {sorted(bce_surf_ops)}")
    if not {"guardedUncheckedLoop", "uncheckedIdx", "checkedIdx"}.issubset(bce_low_ops):
        raise RuntimeError(f"emit-tv --mode=bce lowered missing ops: {sorted(bce_low_ops)}")
    if "guardedLoop" in bce_low_ops:
        raise RuntimeError("emit-tv --mode=bce lowered leaked surface-only guardedLoop")

    # Verify `--mode=cfg` (`fmx-tv-v3`, F3) on stress/18_hir_cfg_dataflow.fmx & G6 UninitBuf fixture
    cfg_18_json = tv_dir / "tv_cfg_18.json"
    run_cmd(
        [str(stage1), "emit-tv", "--mode=cfg", str(root / "tests" / "stress" / "18_hir_cfg_dataflow.fmx"), str(cfg_18_json)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    cfg_18 = json.loads(cfg_18_json.read_text(encoding="utf-8"))
    if cfg_18.get("schema") != "fmx-tv-v3" or cfg_18.get("kind") != "cfg":
        raise RuntimeError(f"emit-tv --mode=cfg header mismatch: {cfg_18.get('schema')!r}/{cfg_18.get('kind')!r}")
    cfg_fns = {fn["name"]: fn for fn in cfg_18.get("functions", [])}
    for req_fn in ("early_return_sink_ok", "branch_reinit_ok", "match_early_return_sink_ok", "loop_reinit_ok", "loop_break_after_sink_ok"):
        if req_fn not in cfg_fns:
            raise RuntimeError(f"emit-tv --mode=cfg missing function {req_fn!r}")

    def _verify_v3_cfg(w: dict) -> None:
        valid_terms = {"jump", "branch", "switch", "return", "break", "continue", "unreachable"}
        init_rank = {0: 0, 3: 1, 2: 2, 1: 3}
        for fn in w["functions"]:
            syms = fn["symbols"]
            blks = {b["id"]: b for b in fn["blocks"]}
            for b in fn["blocks"]:
                if b["terminator"] not in valid_terms:
                    raise RuntimeError(f"emit-tv --mode=cfg invalid terminator: {b}")
                if b["reachable"]:
                    mv = list(b["moveIn"])
                    ini = list(b["initIn"])
                    for op in b["ops"]:
                        ok, sid = op["op"], op["sym"]
                        if ok == "decl":
                            mv[sid] = 1
                            ini[sid] = 1 if (syms[sid]["isUninitBuf"] and syms[sid]["bufLen"] > 0) else 3
                        elif ok == "move":
                            if (mv[sid] & 2) == 0:
                                mv[sid] = 2
                        elif ok == "assign":
                            mv[sid] = 1
                        elif ok == "buf_fill":
                            ini[sid] = 3
                    if mv != b["moveOut"] or ini != b["initOut"]:
                        raise RuntimeError(f"emit-tv --mode=cfg block step mismatch in {fn['name']} bb {b['id']}")
                    for succ in b["succs"]:
                        sb = blks[succ]
                        if not sb["reachable"]:
                            raise RuntimeError(f"emit-tv --mode=cfg live edge to unreachable bb {succ}")
                        for i in range(len(syms)):
                            if (b["moveOut"][i] | sb["moveIn"][i]) != sb["moveIn"][i]:
                                raise RuntimeError(f"emit-tv --mode=cfg move edge violation {fn['name']} {b['id']}->{succ}")
                            if init_rank[b["initOut"][i]] > init_rank[sb["initIn"][i]]:
                                raise RuntimeError(f"emit-tv --mode=cfg init edge violation {fn['name']} {b['id']}->{succ}")
                else:
                    if any(b["moveIn"]) or any(b["moveOut"]) or any(b["initIn"]) or any(b["initOut"]):
                        raise RuntimeError(f"emit-tv --mode=cfg non-zero state in unreachable bb {b['id']}")

    _verify_v3_cfg(cfg_18)

    # Also verify `--mode=cfg` on a G6 UninitBuf early-return fixture
    cfg_buf_fmx = tv_dir / "tv_cfg_buf.fmx"
    cfg_buf_json = tv_dir / "tv_cfg_buf.json"
    cfg_buf_fmx.write_text(
        """module tv_cfg_buf;
fn ok(cond: bool) -> i64 {
    var b: UninitBuf[i64, 2] = uninit_buf();
    if cond {
        return 0;
    } else {
        buf_fill(b, 7);
    }
    let _s = buf_freeze(b);
    return buf_read(b, 0);
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=cfg", str(cfg_buf_fmx), str(cfg_buf_json)], cwd=root, env=env, expect_success=True)
    cfg_buf = json.loads(cfg_buf_json.read_text(encoding="utf-8"))
    _verify_v3_cfg(cfg_buf)
    buf_syms = [s for s in cfg_buf["functions"][0]["symbols"] if s["isUninitBuf"]]
    if len(buf_syms) != 1 or buf_syms[0]["bufLen"] != 2:
        raise RuntimeError(f"emit-tv --mode=cfg UninitBuf symbol metadata mismatch: {buf_syms}")

    # Verify `--mode=core-ir` (`fmx-tv-v3`, F1) covering match_enum, try_catch, closure_env, monomorph
    core_ir_fmx = tv_dir / "tv_core_ir.fmx"
    core_ir_json = tv_dir / "tv_core_ir.json"
    core_ir_fmx.write_text(
        """module tv_core_ir;
enum Opt {
    None,
    Some(i64),
}
fn id[T](x: T) -> T {
    return x;
}
fn may_fail(v: i64) -> i64!i32 {
    if v < 0 {
        fail 1;
    }
    return v + 1;
}
fn apply_fn(f: fn(i64) -> i64, x: i64) -> i64 {
    return f(x);
}
fn demo(opt: Opt, v: i64) -> i64!i32 using (IO) {
    errdefer @print(99);
    let base: i64 = match opt {
        Opt.None => 0,
        Opt.Some(n) => n,
    };
    let caught: i64 = may_fail(v) catch 0;
    let prop: i64 = may_fail(caught)?;
    let offset: i64 = 10;
    let bumped: i64 = apply_fn(fn(a: i64) -> i64 { return a + offset; }, prop);
    let kept: i64 = id.[i64](base + bumped);
    return kept;
}
fn main() -> i32 {
    let r: i64 = demo(Opt.Some(5), 3) catch 0;
    @assert(r == 20);
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=core-ir", str(core_ir_fmx), str(core_ir_json)], cwd=root, env=env, expect_success=True)
    core_w = json.loads(core_ir_json.read_text(encoding="utf-8"))
    if core_w.get("schema") != "fmx-tv-v3" or core_w.get("kind") != "core-ir":
        raise RuntimeError(f"emit-tv --mode=core-ir header mismatch: {core_w.get('schema')!r}/{core_w.get('kind')!r}")
    core_by_mangled = {fn["mangledName"]: fn for fn in core_w.get("functions", [])}
    if "demo" not in core_by_mangled or "id__i64" not in core_by_mangled:
        raise RuntimeError(f"emit-tv --mode=core-ir missing expected functions: {sorted(core_by_mangled)}")
    demo_steps = {s["pass"]: s for s in core_by_mangled["demo"]["loweringSteps"]}
    if not {"match_enum", "try_catch", "closure_env", "monomorph"}.issubset(demo_steps):
        raise RuntimeError(f"emit-tv --mode=core-ir demo missing lowering passes: {sorted(demo_steps)}")
    if not demo_steps["match_enum"]["exhaustive"] or demo_steps["match_enum"]["variantCount"] != 2:
        raise RuntimeError(f"emit-tv --mode=core-ir match_enum mismatch: {demo_steps['match_enum']}")
    if demo_steps["closure_env"]["escaping"] or demo_steps["closure_env"]["capturedSyms"] != ["offset"]:
        raise RuntimeError(f"emit-tv --mode=core-ir closure_env mismatch: {demo_steps['closure_env']}")
    if demo_steps["monomorph"]["instanceName"] != "id__i64" or not core_by_mangled["id__i64"]["isGenericInstance"]:
        raise RuntimeError(f"emit-tv --mode=core-ir monomorph mismatch: {demo_steps['monomorph']}")

    # Verify `--mode=c23-refinement` (`fmx-tv-v3`, F2) structurally + negative mutations
    c23_fmx = tv_dir / "tv_c23_refinement.fmx"
    c23_json = tv_dir / "tv_c23_refinement.json"
    c23_fmx.write_text(
        """module tv_c23_refinement;
fn sum_and_load(buf: Slice[u8], a: i64, b: i64) -> i64 {
    let x: i64 = a + b;
    let y: u16 = @load_u16_le(buf, 0);
    let z: u8 = buf[0];
    return x + (y as i64) + (z as i64);
}
fn main() -> i32 {
    var arr: [u8; 16] = [0; 16];
    var dst: [u8; 16] = [0; 16];
    @copy_8(inout dst, 0, arr, 0);
    let r: i64 = sum_and_load(arr, 10, 20);
    @assert(r == 30);
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "emit-tv", "--mode=c23-refinement", str(c23_fmx), str(c23_json)], cwd=root, env=env, expect_success=True)
    c23_w = json.loads(c23_json.read_text(encoding="utf-8"))

    def _verify_v3_c23(w: dict) -> None:
        if w.get("schema") != "fmx-tv-v3" or w.get("kind") != "c23-refinement":
            raise RuntimeError(f"emit-tv --mode=c23-refinement header mismatch: {w.get('schema')!r}/{w.get('kind')!r}")
        flags = w.get("compilerFlags", [])
        if "-std=c23" not in flags:
            raise RuntimeError(f"emit-tv --mode=c23-refinement missing required compilerFlags: {flags!r}")
        fns = w.get("functions", [])
        if not fns:
            raise RuntimeError("emit-tv --mode=c23-refinement missing functions")
        for fn in fns:
            if not (fn.get("wrapvEnabled") is True or fn.get("wrappingHelpersEnabled") is True):
                raise RuntimeError(f"emit-tv --mode=c23-refinement neither wrapvEnabled nor wrappingHelpersEnabled in {fn.get('name')}")
            for k in ("rawUnalignedDerefCount", "signedOverflowUbCount", "uninitReadCount", "danglingEscapeCount"):
                if fn.get(k) != 0:
                    raise RuntimeError(f"emit-tv --mode=c23-refinement {k} != 0 in {fn.get('name')}")
            slots = {}
            for sf in fn.get("stackFrames", []):
                if sf.get("sizeBytes", 0) <= 0 or sf.get("alignBytes") not in (1, 2, 4, 8, 16):
                    raise RuntimeError(f"emit-tv --mode=c23-refinement invalid stackFrame: {sf}")
                if sf.get("initBeforeRead") is not True or sf.get("escapesFrame") is not False:
                    raise RuntimeError(f"emit-tv --mode=c23-refinement unsafe stackFrame: {sf}")
                slots[sf["slot"]] = sf
            for op in fn.get("ops", []):
                okind = op.get("kind")
                if okind == "arith_wrapv":
                    if op.get("signedWrapDefined") is not True or not op.get("coreOp") or not op.get("c23Expr"):
                        raise RuntimeError(f"emit-tv --mode=c23-refinement invalid arith_wrapv: {op}")
                elif okind == "memcpy_fixed":
                    if op.get("widthBytes") not in (2, 4, 8, 16) or op.get("alignedRequired") is not False or op.get("boundsGuarded") is not True or op.get("nonOverlapping") is not True:
                        raise RuntimeError(f"emit-tv --mode=c23-refinement invalid memcpy_fixed: {op}")
                elif okind == "bounds_access":
                    if op.get("checkedOrElided") is not True or op.get("oobTraps") is not True:
                        raise RuntimeError(f"emit-tv --mode=c23-refinement invalid bounds_access: {op}")
                elif okind == "stack_read":
                    if op.get("slot") not in slots or op.get("initialized") is not True:
                        raise RuntimeError(f"emit-tv --mode=c23-refinement invalid stack_read: {op}")
                else:
                    raise RuntimeError(f"emit-tv --mode=c23-refinement unknown op kind: {op}")

    _verify_v3_c23(c23_w)
    c23_by_name = {fn["name"]: fn for fn in c23_w["functions"]}
    if "sum_and_load" not in c23_by_name or "main" not in c23_by_name:
        raise RuntimeError(f"emit-tv --mode=c23-refinement missing expected functions: {sorted(c23_by_name)}")
    sal_ops = {op["kind"] for op in c23_by_name["sum_and_load"]["ops"]}
    if not {"arith_wrapv", "memcpy_fixed", "bounds_access", "stack_read"}.issubset(sal_ops):
        raise RuntimeError(f"emit-tv --mode=c23-refinement sum_and_load missing ops: {sorted(sal_ops)}")

    # Negative mutations on c23-refinement witness must be rejected
    import copy as _copy
    neg_c23_1 = _copy.deepcopy(c23_w)
    neg_c23_1["functions"][0]["wrappingHelpersEnabled"] = False
    neg_c23_2 = _copy.deepcopy(c23_w)
    neg_c23_2["functions"][0]["rawUnalignedDerefCount"] = 1
    neg_c23_3 = _copy.deepcopy(c23_w)
    neg_c23_3["functions"][0]["stackFrames"][0]["escapesFrame"] = True
    for idx_n, neg_w in enumerate((neg_c23_1, neg_c23_2, neg_c23_3), 1):
        try:
            _verify_v3_c23(neg_w)
        except RuntimeError:
            pass
        else:
            raise RuntimeError(f"emit-tv --mode=c23-refinement negative mutation #{idx_n} unexpectedly passed")

    # Verify unknown mode rejected
    bad_mode = run_cmd([str(stage1), "emit-tv", "--mode=bogus", str(fmx_path)], cwd=root, env=env, expect_success=False)
    if bad_mode.returncode != 2:
        raise RuntimeError(f"emit-tv --mode=bogus expected rc=2, got {bad_mode.returncode}")

    # Regression check: legacy raw-token `emit_simple_stmt_inline` bypass must stay retired
    stage1_src_dir = root / "bootstrap" / "stage1" / "src"
    for fmx_src in sorted(stage1_src_dir.glob("*.fmx")):
        if "emit_simple_stmt_inline" in fmx_src.read_text(encoding="utf-8"):
            raise RuntimeError(f"retired emit_simple_stmt_inline bypass reappeared in {fmx_src.name}")

    print("[PASS] emit-tv fmx-tv-v1/v2/v3 (defer/drop/bce/cfg/core-ir/c23-refinement) JSON witness emission & retired token bypass guard")


def verify_fcore_resilient_ghost_contracts(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #85: unified F-Core interval/BCE IR, resilient module ABI header, and ghost/observe erasure + JSON contracts."""
    out_dir = work / "issue85"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Unified F-Core Phase 2/3 BCE & emit-lean sharing interval/BCE records
    fcore_src = root / "bootstrap/stage1/tests/test_fcore_p2_p3_unified.fmx"
    fcore_ir = out_dir / "unified.fcore"
    fcore_c = out_dir / "unified.c"
    fcore_lean = out_dir / "unified.lean"
    run_cmd([str(stage1), "emit-core", str(fcore_src), str(fcore_ir)], cwd=root, env=env)
    ir_txt = fcore_ir.read_text(encoding="utf-8")
    for needle in (
        "; F-Core IR v2",
        "; verifier: ok",
        "intervals=",
        "contracts=",
        "intervals=6 contracts=2",
    ):
        if needle not in ir_txt:
            raise RuntimeError(f"Expected `{needle}` in #85 unified F-Core v2 dump:\n{ir_txt}")

    run_cmd([str(stage1), "emit", str(fcore_src), str(fcore_c)], cwd=root, env=env)
    c_txt = fcore_c.read_text(encoding="utf-8")
    if c_txt.count("fmx_idx_check(") > 1:
        raise RuntimeError(f"Expected 0 runtime fmx_idx_check calls in unified BCE C23 output")
    fcore_bin = out_dir / f"unified{exe_suffix}"
    run_cmd([cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror", str(fcore_c), "-o", str(fcore_bin)], cwd=root, env=env)
    run_cmd([str(fcore_bin)], cwd=root, env=env)

    run_cmd([str(stage1), "emit-lean", str(fcore_src), str(fcore_lean)], cwd=root, env=env)
    lean_txt = fcore_lean.read_text(encoding="utf-8")
    for needle in (
        "-- fcore_bce_proof: fn=sum_fixed_and_mask kind=min_len slice=buf len=4",
        "-- fcore_bce_proof: fn=sum_fixed_and_mask kind=bitmask base=idx len=3",
        "-- fcore_bce_proof: fn=sum_loop_and_interval kind=idx_lt slice=buf base=i",
    ):
        if needle not in lean_txt:
            raise RuntimeError(f"Expected unified `{needle}` in emit-lean output")

    # 2. Explicit Resilient Module ABI Header (`export module ... abi("1.0") resilient;`)
    res_src = root / "bootstrap/stage1/tests/test_resilient_module_abi.fmx"
    res_h = out_dir / "ledger.h"
    res_rs = out_dir / "ledger.rs"
    res_ir = out_dir / "ledger.fcore"
    run_cmd([str(stage1), "export-h", str(res_src), "-o", str(res_h)], cwd=root, env=env)
    h_txt = res_h.read_text(encoding="utf-8")
    for needle in (
        "FERMIX_VWT_MAGIC FERMIX_ABI_MAGIC",
        "typedef struct fermix_vwt_t {",
        "typedef struct LedgerAccount LedgerAccount;",
        "typedef struct AuditEntry AuditEntry;",
        "typedef struct FixedPoint {",
    ):
        if needle not in h_txt:
            raise RuntimeError(f"Missing `{needle}` in resilient module C header:\n{h_txt}")
    if "secret_pin" in h_txt or "internal_hash" in h_txt:
        raise RuntimeError("Private fields of default-resilient structs leaked into public header")

    run_cmd([str(stage1), "bindgen-rust", str(res_src), "-o", str(res_rs)], cwd=root, env=env)
    rs_txt = res_rs.read_text(encoding="utf-8")
    if "pub struct LedgerAccount" not in rs_txt or "pub struct FixedPoint" not in rs_txt:
        raise RuntimeError("Resilient module bindgen-rust missing expected structs")

    run_cmd([str(stage1), "emit-core", str(res_src), str(res_ir)], cwd=root, env=env)
    if "abi_mode=resilient" not in res_ir.read_text(encoding="utf-8"):
        raise RuntimeError("Expected `abi_mode=resilient` in F-Core IR for resilient module")

    # Negative check: passing default-resilient struct by value across export "C" must fail with E4001
    res_bad = out_dir / "resilient_mod_bad.fmx"
    res_bad.write_text(
        'export module bad_mod abi("1.0") resilient;\n'
        'pub struct SecretBox { pub id: u64, internal: u32 }\n'
        'export "C" fn bad_by_val(b: SecretBox) -> u64 { return b.id; }\n',
        encoding="utf-8",
    )
    proc_e4001 = subprocess.run([str(stage1), "check", str(res_bad)], cwd=root, env=env, capture_output=True, text=True)
    if proc_e4001.returncode == 0 or "E4001" not in (proc_e4001.stdout + proc_e4001.stderr):
        raise RuntimeError(f"Expected E4001 for default-resilient struct by value, got rc={proc_e4001.returncode}")

    # 3. Ghost / Observe 0-byte C23 erasure, Lean 4 emission, E4002 purity guard, & `--json-contracts`
    ghost_src = root / "bootstrap/stage1/tests/test_ghost_observe_contracts.fmx"
    ghost_c = out_dir / "ghost.c"
    ghost_lean = out_dir / "ghost.lean"
    run_cmd([str(stage1), "emit", str(ghost_src), str(ghost_c)], cwd=root, env=env)
    gc_txt = ghost_c.read_text(encoding="utf-8")
    for forbidden in ("double_bound", "ghost_sentinel_var", "observe", "ghost"):
        if forbidden in gc_txt:
            raise RuntimeError(f"Ghost/observe symbol `{forbidden}` leaked into C23 output (violates 0-byte erasure)")

    run_cmd([str(stage1), "emit-lean", str(ghost_src), str(ghost_lean)], cwd=root, env=env)
    gl_txt = ghost_lean.read_text(encoding="utf-8")
    for needle in ("-- ghost fn (erased in C23): double_bound", "def double_bound", "-- ghost observe", "-- ghost assert"):
        if needle not in gl_txt:
            raise RuntimeError(f"Expected `{needle}` in emit-lean output for ghost/observe")

    # Structured JSON contracts (proven case)
    proc_ok = run_cmd([str(stage1), "check", "--json-contracts", str(ghost_src)], cwd=root, env=env)
    data_ok = json.loads(proc_ok.stdout)
    if data_ok.get("status") != "verified" or data_ok["summary"]["proven"] < 4 or data_ok["summary"]["errors"] != 0:
        raise RuntimeError(f"Unexpected verified JSON contracts output: {data_ok}")

    # Structured JSON contracts (counterexample witness case)
    cex_src = out_dir / "cex_contracts.fmx"
    cex_src.write_text(
        "module cex_contracts;\n"
        "fn needs_pos(x: i64, y: u8) -> i64 where static requires(x >= 10), static requires(y < 50) {\n"
        "    observe x > 100;\n"
        "    return x + (y as i64);\n"
        "}\n",
        encoding="utf-8",
    )
    proc_cex = run_cmd([str(stage1), "check", "--json-contracts", str(cex_src)], cwd=root, env=env)
    data_cex = json.loads(proc_cex.stdout)
    if data_cex.get("status") != "unverified" or data_cex["summary"]["unknown"] < 3:
        raise RuntimeError(f"Expected unverified JSON contracts with witnesses: {data_cex}")
    cex_list = [c.get("counterexample") for c in data_cex["contracts"]]
    if any(w is None or "var" not in w or "value" not in w for w in cex_list):
        raise RuntimeError(f"Missing concrete counterexample witnesses in JSON contracts: {data_cex}")

    # Negative check: ghost runtime mutation & FFI call must fail with E4002
    ghost_bad = out_dir / "ghost_bad.fmx"
    ghost_bad.write_text(
        'module ghost_bad;\n'
        'extern "C" fn puts(s: str) -> i32;\n'
        'ghost fn bad_ffi(x: i64) -> i64 { let _r: i32 = puts("x"); return x; }\n'
        'fn bad_mut(x: i64) -> i64 { var c: i64 = x; ghost { c = 1; } return c; }\n',
        encoding="utf-8",
    )
    proc_e4002 = subprocess.run([str(stage1), "check", str(ghost_bad)], cwd=root, env=env, capture_output=True, text=True)
    if proc_e4002.returncode == 0 or "E4002" not in (proc_e4002.stdout + proc_e4002.stderr):
        raise RuntimeError(f"Expected E4002 for ghost mutation/FFI call, got rc={proc_e4002.returncode}")

    print("[PASS] stage1 #85 unified F-Core BCE/Lean IR, resilient module ABI header, ghost/observe 0-byte erasure & JSON contract witnesses")


def verify_syntax_expressiveness_e2_e4(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify SPEC #35 P1: E2 non-escaping stack closures, E4 capability aliases, and type aliases."""
    ex_dir = work / "syntax_e2_e4"
    ex_dir.mkdir(parents=True, exist_ok=True)

    test_src = root / "bootstrap/stage1/tests/test_syntax_expressiveness_e2_e4.fmx"
    out_c = ex_dir / "test_syntax_expressiveness_e2_e4.c"
    run_cmd([str(stage1), "emit", str(test_src), str(out_c)], cwd=root, env=env, expect_success=True)
    emitted = out_c.read_text(encoding="utf-8")

    for expected in (
        "typedef uint64_t PhysAddr;",
        "typedef struct { uintptr_t fn; void *env; } FmxClosure;",
        "__fmx_cl_",
        "__fmx_cenv_",
        "FmxClosure",
    ):
        if expected not in emitted:
            raise RuntimeError(f"Expected E2/E4 C23 lowering missing: {expected!r}")

    san_flags = (
        ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        if os.name != "nt"
        else []
    )
    run_bin = ex_dir / f"test_syntax_expressiveness_e2_e4{exe_suffix}"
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
    if "syntax_expressiveness_e2_e4_passed" not in proc.stdout:
        raise RuntimeError(f"Unexpected stdout from E2/E4 test: {proc.stdout!r}")

    # Freestanding C99 (with capturing closures) & C89 (zero-capture closure + type/cap aliases)
    fs_c99_fmx = ex_dir / "fs_e2_e4_c99.fmx"
    fs_c99_fmx.write_text(
        "module fs_e2_e4_c99;\n"
        "type PhysAddr = u64;\n"
        "type BareMetal = using(Mem, Asm);\n"
        "fn apply(x: i64, f: fn(i64) -> i64) -> i64 { return f(x); }\n"
        'export "C" fn fs_entry(a: PhysAddr, bias: i64) -> i64 using (BareMetal) {\n'
        '    raw(Mem, Asm) { @asm("nop"); }\n'
        "    return apply((a as i64), fn(v: i64) -> i64 => v + bias);\n"
        "}\n",
        encoding="utf-8",
    )
    fs_c99_c = ex_dir / "fs_e2_e4_c99.c"
    run_cmd(
        [str(stage1), "emit", "--profile=freestanding", "--c-std=c99", str(fs_c99_fmx), str(fs_c99_c)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd(
        [cc, "-std=c99", "-ffreestanding", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(fs_c99_c), "-o", str(ex_dir / "fs_e2_e4_c99.o")],
        cwd=root,
        env=env,
        expect_success=True,
    )

    fs_c89_fmx = ex_dir / "fs_e2_e4_c89.fmx"
    fs_c89_fmx.write_text(
        "module fs_e2_e4_c89;\n"
        "type PhysAddr = u64;\n"
        "type BareMetal = using(Mem, Asm);\n"
        "fn apply(x: i64, f: fn(i64) -> i64) -> i64 { return f(x); }\n"
        'export "C" fn fs_entry89(a: PhysAddr) -> i64 using (BareMetal) {\n'
        '    raw(Mem, Asm) { @asm("nop"); }\n'
        "    return apply((a as i64), fn(v: i64) -> i64 => v + 1);\n"
        "}\n",
        encoding="utf-8",
    )
    fs_c89_c = ex_dir / "fs_e2_e4_c89.c"
    run_cmd(
        [str(stage1), "emit", "--profile=freestanding", "--c-std=c89", str(fs_c89_fmx), str(fs_c89_c)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd(
        [cc, "-std=c89", "-ffreestanding", "-O2", "-Wall", "-Wextra", "-Werror", "-c", str(fs_c89_c), "-o", str(ex_dir / "fs_e2_e4_c89.o")],
        cwd=root,
        env=env,
        expect_success=True,
    )

    # Negative checker tests for E2 non-escaping closures (E1004) and E4 capability alias enforcement (E2007)
    neg_cases: tuple[tuple[str, str, str], ...] = (
        (
            "closure_return_lit",
            "E1004",
            (
                "module neg_cl1;\n"
                "fn bad() {\n"
                "    return fn(x: i64) -> i64 => x + 1;\n"
                "}\n"
            ),
        ),
        (
            "closure_return_type",
            "E1004",
            (
                "module neg_cl2;\n"
                "fn bad(f: fn(i64) -> i64) -> fn(i64) -> i64 {\n"
                "    return f;\n"
                "}\n"
            ),
        ),
        (
            "closure_struct_field",
            "E1004",
            (
                "module neg_cl3;\n"
                "struct BadHolder { cb: fn(i64) -> i64 }\n"
            ),
        ),
        (
            "cap_alias_missing_asm",
            "E2007",
            (
                "module neg_cap1;\n"
                "type OnlyMem = using(Mem);\n"
                "fn bad() using (OnlyMem) {\n"
                '    raw(Asm) { @asm("nop"); }\n'
                "}\n"
            ),
        ),
        (
            "cap_alias_propagation_missing",
            "E2007",
            (
                "module neg_cap2;\n"
                "type BareMetal = using(Mem, Asm);\n"
                "type OnlyMem = using(Mem);\n"
                'fn need_bm() using (BareMetal) { raw(Asm) { @asm("nop"); } }\n'
                "fn caller() using (OnlyMem) { need_bm(); }\n"
            ),
        ),
    )
    for name, expected_code, code in neg_cases:
        nf = ex_dir / f"{name}.fmx"
        df = ex_dir / f"{name}.diag"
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

    print("[PASS] stage1 syntax expressiveness: E2 non-escaping stack closures, E4 capability aliases & type aliases (#35)")


def verify_json_diagnostics_and_hints(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Verify #52 O4 (`--format=json`) and O5 (targeted cross-language `hint:` diagnostics)."""
    # 1. Clean file emits empty JSON array `[]` and exits 0.
    clean_proc = run_cmd(
        [str(stage1), "check", "--format=json", "examples/hello.fmx"],
        cwd=root,
        env=env,
        expect_success=True,
    )
    clean_parsed = json.loads(clean_proc.stdout)
    if clean_parsed != []:
        raise RuntimeError(f"Expected empty JSON array for clean file, got: {clean_parsed!r}")

    # 2. Existing negative checker fixture emits valid JSON with all 6 codes + line/col/function.
    neg_proc = run_cmd(
        [str(stage1), "check", "--format=json", NEGATIVE_CHECKER_REL],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if neg_proc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for test_checker.fmx in --format=json mode")
    neg_items = json.loads(neg_proc.stdout)
    if not isinstance(neg_items, list) or not neg_items:
        raise RuntimeError(f"Expected non-empty JSON diagnostic list, got: {neg_items!r}")
    required_keys = {"file", "severity", "line", "col", "end_col", "code", "function", "message", "hint"}
    for item in neg_items:
        if not isinstance(item, dict) or not required_keys.issubset(item.keys()):
            raise RuntimeError(f"JSON diagnostic missing required keys: {item!r}")
        if not isinstance(item["line"], int) or item["line"] < 1:
            raise RuntimeError(f"Invalid line in JSON diagnostic: {item!r}")
        if not isinstance(item["col"], int) or item["col"] < 1:
            raise RuntimeError(f"Invalid col in JSON diagnostic: {item!r}")
    seen_codes = {item["code"] for item in neg_items}
    missing_codes = [c for c in EXPECTED_DIAG_CODES if c not in seen_codes]
    if missing_codes:
        raise RuntimeError(f"JSON diagnostics missing codes {missing_codes}; got {seen_codes}")

    # 3. Cross-language slips emit targeted `hint:` in both text and JSON modes.
    slips_fmx = work / "neg_o5_slips.fmx"
    slips_fmx.write_text(
        "module neg_o5_slips;\n"
        "fn bad_param(mut y: i64, raw: i64) -> i64 {\n"
        "    return y;\n"
        "}\n"
        "fn bad_body() -> i64 {\n"
        "    let mut x: i64 = 1;\n"
        "    let raw: i64 = 2;\n"
        "    let imm: i64 = 3;\n"
        "    imm = 4;\n"
        "    unsafe {\n"
        "        x = 5;\n"
        "    }\n"
        "    return x;\n"
        "}\n",
        encoding="utf-8",
    )
    slips_txt = work / "neg_o5_slips.txt"
    run_cmd(
        [str(stage1), "check", str(slips_fmx), str(slips_txt)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    txt_out = slips_txt.read_text(encoding="utf-8")
    for needle in ("hint:", "var", "inout", "reserved keyword", "raw(Mem)"):
        if needle not in txt_out:
            raise RuntimeError(f"Text diagnostics missing expected hint fragment `{needle}`:\n{txt_out}")

    slips_json_file = work / "neg_o5_slips.json"
    jproc = run_cmd(
        [str(stage1), "check", "--format", "json", str(slips_fmx), str(slips_json_file)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if jproc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for O5 slips fixture")
    jitems = json.loads(slips_json_file.read_text(encoding="utf-8"))
    if len(jitems) < 5:
        raise RuntimeError(f"Expected >= 5 diagnostics for O5 slips fixture, got {len(jitems)}: {jitems!r}")
    hints_joined = "\n".join(str(it.get("hint") or "") for it in jitems)
    for needle in ("var", "inout", "reserved", "raw(Mem)"):
        if needle not in hints_joined:
            raise RuntimeError(f"JSON hints missing expected fragment `{needle}`:\n{hints_joined}")

    # 4. Contract checks: `using(...)` before `-> Ret` and non-extern C variadic `...` are rejected with E1006,
    # while `extern "C"` trailing `...` is permitted and `extern "C"` parameters named `raw` do NOT trigger E2006 false positives.
    sig_err_fmx = work / "neg_signature_syntax.fmx"
    sig_err_fmx.write_text(
        "module neg_signature_syntax;\n"
        "extern \"C\" fn printf(fmt: str, ...) -> i32;\n"
        "extern \"C\" fn ok_extern_raw(raw: i64) -> i64;\n"
        "fn bad_variadic(fmt: str, ...) -> i32 {\n"
        "    return 0;\n"
        "}\n"
        "fn bad_order() using(FFI) -> i64 {\n"
        "    return 0;\n"
        "}\n"
        "fn main() -> i32 using(FFI) {\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    sig_proc = run_cmd(
        [str(stage1), "check", "--format=json", str(sig_err_fmx)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if sig_proc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for invalid signature syntax fixture")
    sig_items = json.loads(sig_proc.stdout)
    sig_msgs = [(it.get("function"), it.get("code"), it.get("message", "")) for it in sig_items]
    if any(fn == "printf" and code == "E1006" for fn, code, _msg in sig_msgs):
        raise RuntimeError(f"Unexpected E1006 for valid variadic extern C fn `printf`: {sig_msgs!r}")
    if not any(fn == "bad_variadic" and code == "E1006" and "variadic" in msg for fn, code, msg in sig_msgs):
        raise RuntimeError(f"Missing E1006 variadic diagnostic for non-extern fn: {sig_msgs!r}")
    if any(fn == "ok_extern_raw" and code == "E2006" for fn, code, _msg in sig_msgs):
        raise RuntimeError(f"Unexpected E2006 false positive on extern C param `raw`: {sig_msgs!r}")
    if not any(fn == "bad_order" and code == "E1006" and "using" in msg for fn, code, msg in sig_msgs):
        raise RuntimeError(f"Missing E1006 using-order diagnostic for bad_order: {sig_msgs!r}")

    # 5. CLI help text reports fmx-lean-v1 (lean_obligation_schema emitted by emit-lean).
    help_proc = run_cmd([str(stage1), "emit-lean", "--help"], cwd=root, env=env, expect_success=True)
    if "fmx-lean-v1" not in help_proc.stdout:
        raise RuntimeError(f"Expected fmx-lean-v1 in emit-lean --help, got: {help_proc.stdout!r}")

    # 6. Experimental native backend CLI fail-closed checks (Gate A).
    native_ok_fmx = work / "native_cli_ok.fmx"
    native_ok_fmx.write_text(
        "module native_cli_ok;\n"
        "fn main() -> i32 { return 0; }\n",
        encoding="utf-8",
    )
    old_flag = run_cmd(
        [str(stage1), "build", "--backend=native", str(native_ok_fmx), "-o", str(work / "nat_old")],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if old_flag.returncode != 2:
        raise RuntimeError(f"Expected exit 2 for legacy --backend=native, got {old_flag.returncode}")
    for bad_flag in (
        ["--std"],
        ["--static"],
        ["--no-cache"],
        ["--profile=hosted"],
        ["--c-std=c23"],
        ["--comptime-fuel=100"],
        ["--emit-c"],
    ):
        rej = run_cmd(
            [str(stage1), "build", "--backend=experimental-native", *bad_flag, str(native_ok_fmx), "-o", str(work / "nat_rej")],
            cwd=root,
            env=env,
            expect_success=False,
        )
        if rej.returncode != 2:
            raise RuntimeError(f"Expected exit 2 for --backend=experimental-native with {bad_flag}, got {rej.returncode}")

    print(f"[PASS] stage1 --format=json & targeted hint: diagnostics (#52 O4/O5, {len(jitems)} hints verified)")


def verify_unused_binding_resilient_guard(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #83 P0/P1 contracts: let _xxx FMX_MAYBE_UNUSED, E2002, export C resilient guard, --static, and type inference."""
    d = work / "issue83_contracts"
    d.mkdir(parents=True, exist_ok=True)

    # 1. P0-1: `let _xxx` / `var _xxx` emit `FMX_MAYBE_UNUSED` under `-Werror=unused-variable` (incl. `?` unwrap).
    p_under = d / "p0_underscore_unused.fmx"
    p_under.write_text(
        """module p0_underscore_unused;

fn may_fail(x: i64) -> i64 ! i32 {
    if x < 0 {
        fail 1;
    }
    return x + 1;
}

fn check_bindings(x: i64) -> i64 ! i32 {
    let _first: i64 = may_fail(x)?;
    var _second: i64 = 10;
    let _inferred = 99;
    return 42;
}

fn main() -> i32 {
    let r: i64 = check_bindings(5) catch _ => 0;
    if r == 42 {
        return 0;
    }
    return 1;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(p_under)], cwd=root, env=env)
    run_cmd([str(stage1), "run", "--no-cache", str(p_under)], cwd=root, env=env)

    # 2. P0-2: Unhandled fallible `T ! E` call must trigger `E2002` in `check`.
    p_e2002_bad = d / "p0_e2002_bad.fmx"
    p_e2002_bad.write_text(
        """module p0_e2002_bad;

fn inner(x: i64) -> i64 ! i32 {
    if x < 0 {
        fail 1;
    }
    return x;
}

fn outer(x: i64) -> i64 ! i32 {
    return inner(x);
}
""",
        encoding="utf-8",
    )
    r_e2002 = subprocess.run(
        [str(stage1), "check", str(p_e2002_bad)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    out_e2002 = (r_e2002.stdout or "") + (r_e2002.stderr or "")
    if r_e2002.returncode == 0 or "E2002" not in out_e2002:
        raise RuntimeError(f"Expected E2002 diagnostic for unhandled fallible call, got rc={r_e2002.returncode}: {out_e2002!r}")

    # 3. P0-3: `export "C"` by-value `resilient struct` rejected with `E4001`; `inout` allowed.
    p_res_bad = d / "p0_resilient_bad.fmx"
    p_res_bad.write_text(
        """module p0_resilient_bad;

resilient struct OpaqueCfg {
    version: u64,
}

export "C" fn bad_by_val(cfg: OpaqueCfg) -> u64 {
    return cfg.version;
}
""",
        encoding="utf-8",
    )
    r_res = subprocess.run(
        [str(stage1), "check", str(p_res_bad)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    out_res = (r_res.stdout or "") + (r_res.stderr or "")
    if r_res.returncode == 0 or "E4001" not in out_res or "resilient" not in out_res:
        raise RuntimeError(f"Expected E4001 resilient ABI diagnostic, got rc={r_res.returncode}: {out_res!r}")

    p_res_ok = d / "p0_resilient_ok.fmx"
    p_res_ok.write_text(
        """module p0_resilient_ok;

resilient struct OpaqueCfg {
    version: u64,
}

export "C" fn good_by_inout(inout cfg: OpaqueCfg) -> u64 {
    return cfg.version;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(p_res_ok)], cwd=root, env=env)

    # 4. P1-1: `fermix1 build --static` CLI flag + static ELF link on Linux.
    r_help = subprocess.run(
        [str(stage1), "help", "build"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    if "--static" not in (r_help.stdout or ""):
        raise RuntimeError("Expected --static option in `fermix1 help build` output")

    if sys.platform.startswith("linux"):
        p_stat = d / "p1_static_hello.fmx"
        p_stat.write_text(
            """module p1_static_hello;

fn main() -> i32 {
    return 0;
}
""",
            encoding="utf-8",
        )
        out_stat = d / f"p1_static_hello{exe_suffix}"
        run_cmd([str(stage1), "build", "--static", "--no-cache", str(p_stat), "-o", str(out_stat)], cwd=root, env=env)
        run_cmd([str(out_stat)], cwd=root, env=env)

    # 5. P1-2: Local `let i = 0`, closure parameter, and `@sat_*`/`@wrap_*`/`@checked_*` type inference.
    p_infer = d / "p1_type_infer.fmx"
    p_infer.write_text(
        """module p1_type_infer;

fn apply_i64(x: i64, f: fn(i64) -> i64) -> i64 {
    return f(x);
}

fn main() -> i32 {
    let i = 0;
    let a: u64 = 10;
    let b: u64 = 20;
    let s: u64 = @sat_add(a, b);
    let w: u64 = @wrap_add(a, b);
    var c: u64 = 0;
    let ok: bool = @checked_add(a, b, inout c);
    let r: i64 = apply_i64(5, fn(x) => x + 1);
    if i == 0 && s == 30 && w == 30 && ok && c == 30 && r == 6 {
        return 0;
    }
    return 1;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(p_infer)], cwd=root, env=env)
    run_cmd([str(stage1), "run", "--no-cache", str(p_infer)], cwd=root, env=env)

    print("[PASS] stage1 #83 P0/P1 contracts (let _xxx, E2002, export C resilient guard, --static, type inference)")


def verify_match_tuples_for_bce(
    stage1: Path, cc: str, root: Path, work: Path, env: dict[str, str], exe_suffix: str
) -> None:
    """Verify #89 Stage-1 ergonomics: tagged enums (tuple/struct variants + E3005),
    range/slice/array for-loops with BCE proof propagation, struct shorthand, and tuples."""
    d = work / "issue89_ergonomics"
    d.mkdir(parents=True, exist_ok=True)
    src = root / "bootstrap/stage1/tests/test_match_tuples_for_bce.fmx"

    # 1. Static check must pass cleanly
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env)

    # 2. Emit C23 and inspect tagged union, tuple typedefs, and BCE elimination
    out_c = d / "test_match_tuples_for_bce.c"
    run_cmd([str(stage1), "emit", str(src), str(out_c)], cwd=root, env=env)
    c_text = out_c.read_text(encoding="utf-8")

    for snippet in (
        "enum Event_Tag",
        "enum Input_Tag",
        "struct { int32_t x; int32_t y; } Mouse;",
        "typedef struct FmxTuple_i64_i64",
        "typedef struct FmxTuple_i32_i32_bool",
    ):
        if snippet not in c_text:
            raise RuntimeError(f"Missing expected C23 construct `{snippet}` in {out_c}")

    # BCE trap-count audit: every proven for-loop function must emit 0 `fmx_idx_check` traps
    for fn_name in (
        "sum_slice_range_bce",
        "sum_slice_indexed_bce",
        "sum_slice_item_bce",
        "sum_array_inclusive_bce",
        "sum_array_indexed_bce",
    ):
        marker = f"{fn_name}("
        idx = c_text.find(marker)
        if idx < 0:
            raise RuntimeError(f"Could not locate `{fn_name}` in emitted C")
        # Find the function body `{ ... }` (skip prototype ending with `;`)
        semi = c_text.find(";", idx)
        brace = c_text.find("{", idx)
        while semi >= 0 and (brace < 0 or semi < brace):
            idx = c_text.find(marker, semi + 1)
            if idx < 0:
                raise RuntimeError(f"Could not locate definition of `{fn_name}` in emitted C")
            semi = c_text.find(";", idx)
            brace = c_text.find("{", idx)
        depth = 0
        end_pos = brace
        while end_pos < len(c_text):
            ch = c_text[end_pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            end_pos += 1
        fn_body = c_text[brace : end_pos + 1]
        if "fmx_idx_check" in fn_body:
            raise RuntimeError(f"Expected 0 runtime bounds checks in `{fn_name}`, found fmx_idx_check:\n{fn_body}")

    # 3. Compile with strict C23 warnings + ASan/UBSan and execute
    exe = d / f"test_match_tuples_for_bce{exe_suffix}"
    c_flags = [cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Werror"]
    if os.name != "nt":
        c_flags += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
    run_cmd(c_flags + [str(out_c), "-o", str(exe)], cwd=root, env=env)
    run_cmd([str(exe)], cwd=root, env=env)

    # 4. Negative diagnostics: E3005 non-exhaustive match on tagged enums + E1008 immutable tuple destructure
    neg_cases = [
        (
            "neg_e3005_missing_struct_variant.fmx",
            "module n1;\nenum Input { Mouse { x: i32, y: i32 }, Quit }\n"
            "fn f(inp: Input) -> i64 {\n    return match inp {\n        Input::Quit => 0,\n    };\n}\n",
            "E3005",
        ),
        (
            "neg_e3005_missing_unit_variant.fmx",
            "module n2;\nenum Input { Mouse { x: i32, y: i32 }, Quit }\n"
            "fn f(inp: Input) -> i64 {\n    return match inp {\n        Input::Mouse { x, y } => (x + y) as i64,\n    };\n}\n",
            "E3005",
        ),
        (
            "neg_e3005_missing_tuple_variant.fmx",
            "module n3;\nenum Event { Key(u32), Pair(i64, i64), None }\n"
            "fn f(ev: Event) -> i64 {\n    return match ev {\n        Event::Key(k) => k as i64,\n        Event::None => 0,\n    };\n}\n",
            "E3005",
        ),
        (
            "neg_e1008_tuple_let_mut.fmx",
            "module n4;\nfn f() -> i64 {\n    let (a, b) = (1, 2);\n    a = 3;\n    return a + b;\n}\n",
            "E1008",
        ),
    ]
    for fname, code, code_id in neg_cases:
        nf = d / fname
        nf.write_text(code, encoding="utf-8")
        proc = subprocess.run([str(stage1), "check", str(nf)], cwd=root, env=env, capture_output=True, text=True)
        out_all = proc.stdout + proc.stderr
        if proc.returncode == 0 or code_id not in out_all or "line " not in out_all:
            raise RuntimeError(f"Expected {code_id} line-numbered failure for {fname}, got rc={proc.returncode}: {out_all}")

    print("[PASS] stage1 #89 ergonomics (tagged enum struct/tuple match + E3005, for-loop BCE=0 traps, shorthand, tuples, ASan+UBSan)")


def verify_const_bce_if_expr_diag(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify #96: all 8 Stage-1 ergonomics, BCE, C23 codegen, and diagnostics polish items."""
    src = root / "bootstrap/stage1/tests/test_const_bce_if_expr_diag.fmx"
    # 1. Semantic check passes cleanly
    run_cmd([str(stage1), "check", str(src)], cwd=root, env=env, expect_success=True)

    # 2. Emit C23 and audit emitted code (Items 1, 2, 3, 4, 5)
    c_out = work / "test_const_bce_if_expr_diag.c"
    run_cmd([str(stage1), "emit", str(src), str(c_out)], cwd=root, env=env, expect_success=True)
    c_code = c_out.read_text(encoding="utf-8")

    # Item 1: 0-trap BCE audit for `for i in 0..MAX_ENTITIES` and `for i in 0..USIZE_SLOTS`
    for fn_name in ("init_world_const_bce", "fill_tags_usize_const"):
        idx = c_code.find(f" {fn_name}(")
        if idx < 0:
            raise RuntimeError(f"Expected `{fn_name}` in emitted C for #96")
        fn_end = c_code.find("\n}\n", idx)
        fn_body = c_code[idx:fn_end] if fn_end > idx else c_code[idx:]
        if "fmx_idx_check(" in fn_body:
            raise RuntimeError(
                f"Expected 0 fmx_idx_check calls in `{fn_name}` (const-bound BCE), got:\n{fn_body}"
            )

    # Item 2: `for (size_t i = 0; i < USIZE_SLOTS; i++)` and `for (size_t i = 0; i < n; i++)`
    if "for (size_t i = 0; i < USIZE_SLOTS; i++)" not in c_code:
        raise RuntimeError("Expected `for (size_t i = 0; i < USIZE_SLOTS; i++)` for #96 Item 2")
    if "for (size_t i = 0; i < n; i++)" not in c_code:
        raise RuntimeError("Expected `for (size_t i = 0; i < n; i++)` for #96 Item 2")

    # Item 4: `FMX_MAYBE_UNUSED` on `_`-prefixed closure parameters
    if "FMX_MAYBE_UNUSED int32_t _y" not in c_code or "FMX_MAYBE_UNUSED int32_t _ignored" not in c_code:
        raise RuntimeError("Expected `FMX_MAYBE_UNUSED` on `_`-prefixed closure parameters for #96 Item 4")

    # Item 5: Expression-position `if ... else ...` lowered inside the target functions
    for fn_name in ("clamp_with_if_expr", "pick_max_if_expr"):
        fn_body = _extract_c_fn_body(c_code, fn_name)
        has_ternary = " ? " in fn_body and " : " in fn_body
        has_hoisted_if_expr = "__fmx_expr_" in fn_body and "if (" in fn_body and "else" in fn_body
        if not (has_ternary or has_hoisted_if_expr):
            raise RuntimeError(
                f"Expected lowered expression-position `if ... else ...` in `{fn_name}` for #96 Item 5, got:\n{fn_body}"
            )

    # Compile with strict GCC `-std=c23 -Wall -Wextra -Werror` (catches sign-compare & unused-parameter)
    exe_out = work / f"test_const_bce_if_expr_diag{exe_suffix}"
    run_cmd(
        [cc, "-std=c23", "-Wall", "-Wextra", "-Werror", "-O2", str(c_out), "-o", str(exe_out)],
        cwd=root,
        env=env,
        expect_success=True,
    )
    run_cmd([str(exe_out)], cwd=root, env=env, expect_success=True)

    # Item 5 negative check: incomplete expression-position `if` without `else` rejected with E1006
    bad_if = work / "neg_issue96_bad_if_expr.fmx"
    bad_if.write_text(
        "module neg_issue96_bad_if_expr;\n"
        "fn f(x: i32) -> i32 {\n"
        "    let a: i32 = if x > 0 { 1 };\n"
        "    return a;\n"
        "}\n",
        encoding="utf-8",
    )
    bad_if_proc = run_cmd(
        [str(stage1), "check", "--format=json", str(bad_if)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if bad_if_proc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for incomplete expression-position `if`")
    bad_if_items = json.loads(bad_if_proc.stdout)
    if not any(it.get("code") == "E1006" for it in bad_if_items):
        raise RuntimeError(f"Expected E1006 for incomplete if-expr, got: {bad_if_items!r}")

    # Items 6, 7, 8: JSON `severity` + `end_col`, E3005 missing variant names in `hint`, and text `^^^` caret
    bad_match = work / "neg_issue96_e3005.fmx"
    bad_match.write_text(
        "module neg_issue96_e3005;\n"
        "enum Mode { A, B, C }\n"
        "fn classify(m: Mode) -> i32 {\n"
        "    match m {\n"
        "        Mode.A => return 1,\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    jproc = run_cmd(
        [str(stage1), "check", "--format=json", str(bad_match)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if jproc.returncode == 0:
        raise RuntimeError("Expected non-zero exit for non-exhaustive match E3005 fixture")
    jitems = json.loads(jproc.stdout)
    e3005_items = [it for it in jitems if it.get("code") == "E3005"]
    if not e3005_items:
        raise RuntimeError(f"Expected E3005 in JSON diagnostics, got: {jitems!r}")
    e0 = e3005_items[0]
    if e0.get("severity") != "error":
        raise RuntimeError(f"Expected severity='error' in JSON diag, got: {e0!r}")
    if not isinstance(e0.get("end_col"), int) or e0["end_col"] <= e0["col"]:
        raise RuntimeError(f"Expected integer end_col > col in JSON diag, got: {e0!r}")
    # `match` starts at col 5, length 5 -> end_col == 10
    if e0["col"] != 5 or e0["end_col"] != 10:
        raise RuntimeError(f"Expected col=5, end_col=10 for `match`, got: {e0!r}")
    hint = e0.get("hint") or ""
    if "Mode.B" not in hint or "Mode.C" not in hint:
        raise RuntimeError(f"Expected missing variants Mode.B and Mode.C in E3005 hint, got: {hint!r}")
    if "^^^" in jproc.stdout:
        raise RuntimeError("JSON diagnostic output must remain compact without text caret snippet")

    # Item 8: Default text mode renders source line + `^^^^^` caret aligned to col..end_col
    txt_diag = work / "neg_issue96_e3005.diag"
    tproc = run_cmd(
        [str(stage1), "check", str(bad_match), str(txt_diag)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if tproc.returncode == 0:
        raise RuntimeError("Expected non-zero exit in text mode for E3005 fixture")
    ttext = txt_diag.read_text(encoding="utf-8") if txt_diag.is_file() else (tproc.stdout + tproc.stderr)
    if "4 |     match m {" not in ttext or "  |     ^^^^^" not in ttext:
        raise RuntimeError(f"Expected source snippet and `^^^^^` caret in text diag, got:\n{ttext}")
    if "hint: add missing arm(s): Mode.B, Mode.C (or wildcard _)" not in ttext:
        raise RuntimeError(f"Expected concrete E3005 hint in text diag, got:\n{ttext}")

    print("[PASS] stage1 #96 polish (const-bound BCE=0 traps, usize for-var, tri-state field/index infer, closure _param, if-expr, JSON severity/end_col, E3005 hint, text ^^^ caret)")



def verify_syntax_ergonomics_e1_e2(
    stage1: Path,
    cc: str,
    root: Path,
    work: Path,
    env: dict[str, str],
    exe_suffix: str,
) -> None:
    """Verify E1 local/generic inference, E2 `.inout.`/`.sink.` method sugar, and @print/@print_kv arities."""
    d = work / "syntax_ergonomics_e1_e2"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root / "bootstrap" / "stage1" / "stdlib_generic.fmx", d / "stdlib_generic.fmx")

    pos_fmx = d / "ergonomics_pos.fmx"
    pos_fmx.write_text(
        """module ergonomics_pos;
import "stdlib_generic.fmx";

struct Metric { value: i64 }
struct State { metrics: Vec[Metric] }
struct BoxA { items: [Vec[Metric]; 2] }
struct Bag { n: i64 }
struct Counter { n: i64 }

impl Counter {
    fn bump(inout self: Counter, delta: i64) { self.n += delta; }
    fn into(sink self: Counter) -> i64 { return self.n; }
}

fn make_metric(v: i64) -> Metric { return Metric.{ value: v }; }
fn bag_take(sink b: Bag) -> i64 { return b.n; }

fn run(inout st: State, m: Metric) -> i64 using (Mem) {
    vec_push(inout st.metrics, m);
    vec_push(inout st.metrics, make_metric(7));
    let got = vec_pop(inout st.metrics) catch _e => Metric.{ value: -1 };
    let n = vec_len(st.metrics);
    let p = Metric.{ value: 3 };
    let k = 42u64;
    let q = make_metric(2);
    let b = Bag.{ n: 11 };
    let bt = bag_take(sink b);
    var ctr: Counter = Counter.{ n: 1 };
    ctr.inout.bump(2);
    let cv: i64 = ctr.sink.into();
    if k != 42 || p.value != 3 || q.value != 2 || bt != 11 || cv != 3 {
        return -2;
    }
    return got.value + n;
}

fn run_chain(inout a: BoxA, m: Metric) -> i64 using (Mem) {
    vec_push(inout a.items[1], m);
    vec_push(inout a.items[1], Metric.{ value: 9 });
    let got = vec_pop(inout a.items[1]) catch _e => Metric.{ value: -1 };
    return got.value + vec_len(a.items[1]);
}

fn main() -> i32 using (Mem, IO) {
    var st: State = State.{ metrics: vec_new.[Metric]() };
    let r = run(inout st, Metric.{ value: 5 });
    var a: BoxA = BoxA.{ items: [vec_new.[Metric](), vec_new.[Metric]()] };
    let c = run_chain(inout a, Metric.{ value: 3 });
    @print_kv("r", r);
    @print_kv("c", c);
    @print(7);
    if r != 8 || c != 10 {
        return 1;
    }
    return 0;
}
""",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(pos_fmx)], cwd=root, env=env, expect_success=True)
    c_path = d / "ergonomics_pos.c"
    run_cmd([str(stage1), "emit", str(pos_fmx), str(c_path)], cwd=root, env=env, expect_success=True)
    c_text = c_path.read_text(encoding="utf-8")
    for expected in ("vec_push__Metric", "vec_pop__Metric", "bag_take"):
        if expected not in c_text:
            raise RuntimeError(f"Expected E1/E2 lowered symbol `{expected}` missing in emitted C")
    bin_path = d / f"ergonomics_pos{exe_suffix}"
    run_cmd([cc, *C23_FLAGS, str(c_path), "-o", str(bin_path)], cwd=root, env=env, expect_success=True)
    proc = run_cmd([str(bin_path)], cwd=root, env=env, expect_success=True)
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if lines != ["r = 8", "c = 10", "7"]:
        raise RuntimeError(f"Unexpected E1/E2 runtime output: {lines!r}")

    neg_cases = (
        (
            "print_two_args",
            "module p1;\nfn main() -> i32 { @print(\"k\", 1); return 0; }\n",
            "E1007",
            "@print",
        ),
        (
            "print_kv_one_arg",
            "module p2;\nfn main() -> i32 { @print_kv(\"k\"); return 0; }\n",
            "E1007",
            "@print_kv",
        ),
        (
            "missing_inout_mode",
            "module e2a;\nstruct Counter { n: i64 }\n"
            "impl Counter { fn bump(inout self: Counter) { self.n += 1; } }\n"
            "fn bad(c: Counter) { c.bump(); }\n",
            "E1007",
            ".inout.",
        ),
        (
            "missing_sink_mode",
            "module e2b;\nstruct Bag { n: i64 }\n"
            "impl Bag { fn take(sink self: Bag) -> i64 { return self.n; } }\n"
            "fn bad(b: Bag) -> i64 { return b.take(); }\n",
            "E1007",
            ".sink.",
        ),
    )
    for name, src_text, code, needle in neg_cases:
        f = d / f"{name}.fmx"
        f.write_text(src_text, encoding="utf-8")
        check_proc = run_cmd([str(stage1), "check", "--format=json", str(f)], cwd=root, env=env, expect_success=False)
        if check_proc.returncode == 0:
            raise RuntimeError(f"Negative case `{name}` unexpectedly passed check")
        items = json.loads(check_proc.stdout)
        if not any(it.get("code") == code and needle in ((it.get("message") or "") + (it.get("hint") or "")) for it in items):
            raise RuntimeError(f"Negative case `{name}` expected {code} mentioning `{needle}`, got: {items!r}")
        if name.startswith("print_"):
            emit_proc = run_cmd([str(stage1), "emit", str(f), str(d / f"{name}.c")], cwd=root, env=env, expect_success=False)
            if emit_proc.returncode == 0:
                raise RuntimeError(f"Negative case `{name}` unexpectedly emitted C despite arity error")

    print(
        f"[PASS] E1/E2 syntax ergonomics (inferred generic calls, .inout./.sink. chains, @print/@print_kv) "
        f"(1 positive + {len(neg_cases)} negative cases)"
    )


def verify_unused_capability_strict_policy(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Verify strict-always unused-capability E2008 diagnostics and rejection of removed --relaxed flag."""
    d = work / "unused_capability_policy"
    d.mkdir(parents=True, exist_ok=True)

    positive = d / "unused_cap_positive.fmx"
    positive.write_text(
        "module unused_cap_positive;\n"
        'extern "C" fn abs(x: i32) -> i32;\n'
        "type Caps = using(FFI, Mem);\n"
        "fn leaf(x: i64) -> i64 using (Caps) {\n"
        "    let v: i64 = raw(Mem) { x + 1 };\n"
        "    return abs(v as i32) as i64;\n"
        "}\n"
        "fn mid(x: i64) -> i64 using (Caps) {\n"
        "    return leaf(x);\n"
        "}\n"
        "fn main() -> i32 using (Caps) {\n"
        "    let r: i64 = mid(1);\n"
        "    if r == 2 { return 0; }\n"
        "    return 1;\n"
        "}\n",
        encoding="utf-8",
    )
    run_cmd([str(stage1), "check", str(positive)], cwd=root, env=env, expect_success=True)
    run_cmd([str(stage1), "emit", str(positive), str(d / "unused_cap_positive.c")], cwd=root, env=env, expect_success=True)

    negative = d / "unused_cap_negative.fmx"
    negative.write_text(
        "module unused_cap_negative;\n"
        "type AllCaps = using(FFI, Mem, Asm);\n"
        "fn leaf() -> i64 using (AllCaps) {\n"
        "    raw(Mem) { let x: i64 = 1; x }\n"
        "}\n"
        "fn main() -> i32 using (AllCaps) { return leaf() as i32; }\n",
        encoding="utf-8",
    )

    strict_check = run_cmd([str(stage1), "check", str(negative)], cwd=root, env=env, expect_success=False)
    if strict_check.returncode == 0:
        raise RuntimeError("Unused capability fixture unexpectedly passed strict `check`")
    strict_out = strict_check.stdout + strict_check.stderr
    if "E2008" not in strict_out or "`leaf`" not in strict_out:
        raise RuntimeError(f"Strict check missing E2008/function context:\n{strict_out}")
    if "`FFI`" not in strict_out or "`Asm`" not in strict_out:
        raise RuntimeError(f"Strict E2008 hint must list unused expanded alias capabilities:\n{strict_out}")
    if "--relaxed" in strict_out:
        raise RuntimeError(f"E2008 hint must not reference removed --relaxed flag:\n{strict_out}")

    strict_json = run_cmd(
        [str(stage1), "check", "--format=json", str(negative)],
        cwd=root,
        env=env,
        expect_success=False,
    )
    strict_items = json.loads(strict_json.stdout)
    if not any(
        it.get("code") == "E2008"
        and it.get("severity") == "error"
        and it.get("function") == "leaf"
        and "FFI" in (it.get("hint") or "")
        and "Asm" in (it.get("hint") or "")
        and "--relaxed" not in (it.get("hint") or "")
        for it in strict_items
    ):
        raise RuntimeError(f"Strict JSON E2008 diagnostic mismatch: {strict_items!r}")

    strict_emit = run_cmd(
        [str(stage1), "emit", str(negative), str(d / "unused_cap_negative.c")],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if strict_emit.returncode == 0 or "E2008" not in (strict_emit.stdout + strict_emit.stderr):
        raise RuntimeError("Strict `emit` must reject unused capabilities with E2008")

    build_fixture = d / "unused_cap_build.fmx"
    build_fixture.write_text(
        "module unused_cap_build;\n"
        "fn noisy() -> i64 using (FFI) { return 7; }\n"
        "fn main() -> i32 { return noisy() as i32; }\n",
        encoding="utf-8",
    )
    strict_build = run_cmd(
        [str(stage1), "build", "--emit-c", str(build_fixture), "-o", str(d / "unused_cap_build.c")],
        cwd=root,
        env=env,
        expect_success=False,
    )
    if strict_build.returncode == 0 or "E2008" not in (strict_build.stdout + strict_build.stderr):
        raise RuntimeError("Strict `build --emit-c` must reject unused capabilities with E2008")

    # Passing removed `--relaxed` flag must be rejected with non-zero exit code across all subcommands.
    for cmd_args in (
        ["check", "--relaxed", str(positive)],
        ["emit", "--relaxed", str(positive), str(d / "unused_cap_rejected.c")],
        ["build", "--relaxed", "--emit-c", str(positive), "-o", str(d / "unused_cap_rejected.c")],
        ["run", "--relaxed", str(positive)],
        ["test", "--relaxed", str(positive)],
    ):
        rej = run_cmd([str(stage1), *cmd_args], cwd=root, env=env, expect_success=False)
        if rej.returncode == 0:
            raise RuntimeError(f"`fermix {' '.join(cmd_args)}` unexpectedly accepted removed --relaxed flag")
        rej_out = rej.stdout + rej.stderr
        if "unknown option" not in rej_out or "--relaxed" not in rej_out:
            raise RuntimeError(f"`fermix {' '.join(cmd_args)}` missing unknown-option error:\n{rej_out}")

    print("[PASS] strict-always unused-capability E2008 + --relaxed rejection (check/emit/build/run/test, positive+negative+alias)")


def verify_where_requires_and_angle_generics_diag(
    stage1: Path,
    root: Path,
    work: Path,
    env: dict[str, str],
) -> None:
    """Verify malformed `where` clauses fail closed with E1006 and `<...>` generics emit E1005 (not E3001)."""
    d = work / "where_and_angle_diag"
    d.mkdir(parents=True, exist_ok=True)

    # 1. Malformed `where` clauses must fail closed with E1006 + actionable hint.
    malformed_cases = (
        ("where_bare_no_ret.fmx", "fn foo(buf: [u8]) where buf.len <= 10 { }\n"),
        ("where_bare_ret_after.fmx", "fn foo(buf: [u8]) where buf.len <= 10 -> i64 { return buf.len; }\n"),
        ("where_bare_ret_before.fmx", "fn foo(buf: [u8]) -> i64 where buf.len <= 10 { return buf.len; }\n"),
        ("where_trailing_bad.fmx", "fn foo(buf: [u8]) -> i64 where requires(buf.len >= 1), buf.len <= 10 { return buf.len; }\n"),
    )
    for fname, src in malformed_cases:
        p = d / fname
        p.write_text(src, encoding="utf-8")
        res = run_cmd([str(stage1), "check", str(p)], cwd=root, env=env, expect_success=False)
        out = res.stdout + res.stderr
        if res.returncode == 0 or "E1006" not in out or "where requires(...)" not in out:
            raise RuntimeError(f"Expected E1006 + hint for {fname}, got rc={res.returncode}:\n{out}")

    # 2. Valid `where` forms must continue to pass.
    valid_cases = (
        ("valid_where_req.fmx", "fn foo(buf: [u8]) -> i64 where requires(buf.len >= 1) { return buf.len; }\n"),
        ("valid_where_ens.fmx", "fn foo(x: i64) -> i64 where ensures(result >= 0) { return x; }\n"),
        ("valid_where_unparen.fmx", "fn foo(buf: [u8]) -> i64 where requires buf.len >= 1 { return buf.len; }\n"),
        ("valid_where_static.fmx", "fn foo(x: i64) -> i64 where static requires(x >= 0) { return x; }\n"),
        (
            "valid_where_generic.fmx",
            "trait Hash { fn h(self) -> i64; }\n"
            "trait Eq { fn e(self, other: Self) -> bool; }\n"
            "fn foo[T](x: T) -> i64 where T: Hash + Eq { return 0; }\n",
        ),
        ("valid_generic_fn.fmx", "fn id[T](x: T) -> T { return x; }\n"),
    )
    for fname, src in valid_cases:
        p = d / fname
        p.write_text(src, encoding="utf-8")
        run_cmd([str(stage1), "check", str(p)], cwd=root, env=env)

    # 3. Angle-bracket generic declarations must emit E1005 with square-bracket hint and NOT E3001.
    angle_cases = (
        ("angle_fn.fmx", "\nfn id<T>(x: T) -> T { return x; }\n", "fn id[T](...)"),
        ("angle_struct.fmx", "struct Box<T> { x: T }\n", "struct Name[T]"),
        ("angle_enum.fmx", "enum Opt<T> { Some(T), None }\n", "enum Name[T]"),
        ("angle_impl.fmx", "struct Box[T] { x: T }\nimpl Box<T> { fn get(self) -> T { return self.x; } }\n", "impl Name[T]"),
    )
    for fname, src, expected_hint in angle_cases:
        p = d / fname
        p.write_text(src, encoding="utf-8")
        res = run_cmd([str(stage1), "check", str(p)], cwd=root, env=env, expect_success=False)
        out = res.stdout + res.stderr
        if res.returncode == 0 or "E1005" not in out or expected_hint not in out:
            raise RuntimeError(f"Expected E1005 + `{expected_hint}` for {fname}, got rc={res.returncode}:\n{out}")
        if "E3001" in out:
            raise RuntimeError(f"Spurious E3001 emitted for angle-bracket generic {fname}:\n{out}")
        if "in ``" in out:
            raise RuntimeError(f"Empty function name `in `` ` emitted for {fname}:\n{out}")

    print("[PASS] malformed `where` E1006 + angle-bracket generics E1005 (no spurious E3001)")

