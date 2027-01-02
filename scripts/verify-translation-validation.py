#!/usr/bin/env python3
"""End-to-end Lean 4 Translation Validation Gate for Fermix Stage-1 (`fmx-tv-v1` & `fmx-tv-v2`, Issue #106).

Runs `fermix1 emit-tv` over a corpus of Fermix programs exercising:
  - `fmx-tv-v1` (default): `defer`, `errdefer`, nested LIFO unwinding (`retOk` and `retErr`),
    `inout` take-and-reinit (`sink`), `if` branches, and `@print` / `@assert` builtins,
    verified with Lean 4 `lake exe fmx-tv --check <witness.json>` + 2 negative mutations.
  - `fmx-tv-v2` (`--mode=drop` and `--mode=bce`): automatic `_fmx_drop_<x>` drop-flag
    lowering and interval-guarded BCE lowering witnesses, validated structurally and
    verified end-to-end with Lean 4 `lake exe fmx-tv --check` + 2 negative v2 mutations
    by default (pass `--no-check-v2` to run structural validation only).
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"

FERMIX_FORMAL_REPO = "https://github.com/fermix-lang/fermix-formal.git"
FERMIX_FORMAL_SHA = "3de5d600cbc2287ca0b230f016ac37fa67ba603e"

DISALLOWED_CORE_OPS = frozenset({"block", "defer", "errdefer"})

V2_DROP_SURFACE_OPS = frozenset({"nop", "varDecl", "sinkMove", "overwrite", "seq", "branch"})
V2_DROP_CORE_OPS = frozenset({"nop", "flagSet", "flagClear", "ifFlagDrop", "seq", "branch"})

V2_BCE_SURFACE_OPS = frozenset({"nop", "checkedIdx", "guardedLoop", "seq"})
V2_BCE_CORE_OPS = frozenset(
    {"nop", "checkedIdx", "uncheckedIdx", "guardedUncheckedLoop", "uncheckedLoop", "seq"}
)

V2_CURSOR_BCE_ACCESS_OPS = frozenset(
    {"idx", "load_u16_le", "load_u32_le", "load_u64_le", "copy_8", "copy_16"}
)

V3_CFG_TERMINATORS = frozenset(
    {"jump", "branch", "switch", "return", "break", "continue", "unreachable"}
)
V3_CFG_OPS = frozenset({"decl", "move", "assign", "use", "buf_fill", "buf_read"})
V3_CORE_IR_PASSES = frozenset({"match_enum", "try_catch", "closure_env", "monomorph", "anf_seq"})
V3_C23_VALID_ALIGNS = frozenset({1, 2, 4, 8, 16})
V3_C23_OP_KINDS = frozenset({"arith_wrapv", "memcpy_fixed", "bounds_access", "stack_read"})
V3_C23_UB_COUNTERS = (
    "rawUnalignedDerefCount",
    "signedOverflowUbCount",
    "uninitReadCount",
    "danglingEscapeCount",
)
V3_FLATTEN_VALID_ESCAPES = frozenset({"NoEscape", "ArgEscape", "GlobalEscape"})



@dataclass(frozen=True)
class TvCorpusCase:
    name: str
    source: str
    expected_fn: str = "main"
    mode: str = "defer"


CORPUS: tuple[TvCorpusCase, ...] = (
    TvCorpusCase(
        name="inline_defer_print",
        source=(
            "module tv_inline_defer;\n"
            "fn main() -> i32 {\n"
            "    defer @print(42);\n"
            "    @print(1);\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="block_defer_print",
        source=(
            "module tv_block_defer;\n"
            "fn main() -> i32 {\n"
            "    defer {\n"
            "        @print(42);\n"
            "    }\n"
            "    @print(1);\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="nested_lifo_defer_errdefer_ret_err",
        source=(
            "module tv_nested_lifo_err;\n"
            "fn main() -> i32 {\n"
            "    {\n"
            "        defer @print(10);\n"
            "        errdefer @print(20);\n"
            "        {\n"
            "            defer @print(30);\n"
            "            errdefer @print(40);\n"
            "            fail 7;\n"
            "        }\n"
            "    }\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="nested_lifo_defer_errdefer_ret_ok",
        source=(
            "module tv_nested_lifo_ok;\n"
            "fn main() -> i32 {\n"
            "    {\n"
            "        defer @print(10);\n"
            "        errdefer @print(20);\n"
            "        {\n"
            "            defer @print(30);\n"
            "            errdefer @print(40);\n"
            "            return 0;\n"
            "        }\n"
            "    }\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="inout_sink_reinit_with_defer",
        source=(
            "module tv_sink_reinit;\n"
            "fn replace_and_log(inout w: i64) -> i64 {\n"
            "    defer @print(99);\n"
            "    let owned: i64 = sink w;\n"
            "    w = 77;\n"
            "    @print(5);\n"
            "    return 0;\n"
            "}\n"
        ),
        expected_fn="replace_and_log",
    ),
    TvCorpusCase(
        name="if_branch_assert_and_defer",
        source=(
            "module tv_if_assert_defer;\n"
            "fn main() -> i32 {\n"
            "    defer @print(100);\n"
            "    if 1 < 2 {\n"
            "        defer @print(50);\n"
            "        @assert(true);\n"
            "        @print(10);\n"
            "    } else {\n"
            "        @print(999);\n"
            "    }\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
)

V2_DROP_CORPUS: tuple[TvCorpusCase, ...] = (
    TvCorpusCase(
        name="v2_drop_cond_move_and_overwrite",
        mode="drop",
        source=(
            "module tv_drop_cond;\n"
            "fn main() -> i32 {\n"
            "    var x: i64 = 10;\n"
            "    var y: i64 = 20;\n"
            "    if true {\n"
            "        sink x;\n"
            "    } else {\n"
            "        sink y;\n"
            "    }\n"
            "    x = 30;\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="v2_drop_let_sink_lifo",
        mode="drop",
        source=(
            "module tv_drop_lifo;\n"
            "fn transfer() -> i32 {\n"
            "    let a: i64 = 1;\n"
            "    let b: i64 = sink a;\n"
            "    return 0;\n"
            "}\n"
        ),
        expected_fn="transfer",
    ),
)

V2_BCE_CORPUS: tuple[TvCorpusCase, ...] = (
    TvCorpusCase(
        name="v2_bce_guarded_loop_and_inbounds_idx",
        mode="bce",
        source=(
            "module tv_bce_guarded;\n"
            "fn main() -> i32 {\n"
            "    let arr: [i64; 8] = [0; 8];\n"
            "    let bound: i64 = 5;\n"
            "    let len: i64 = 8;\n"
            "    if bound <= len {\n"
            "        for i in 0..bound {\n"
            "            let v: i64 = arr[i];\n"
            "        }\n"
            "    }\n"
            "    let x: i64 = arr[3];\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
    TvCorpusCase(
        name="v2_bce_oob_stays_checked",
        mode="bce",
        source=(
            "module tv_bce_oob;\n"
            "fn main() -> i32 {\n"
            "    let arr: [i64; 4] = [0; 4];\n"
            "    let x: i64 = arr[5];\n"
            "    return 0;\n"
            "}\n"
        ),
    ),
)


def find_c_compiler() -> str:
    for candidate in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (CC/gcc/clang/cc) found on PATH")


def find_lake_bin() -> Path:
    found = shutil.which("lake")
    if found:
        return Path(found)
    elan_lake = Path.home() / ".elan" / "bin" / "lake"
    if elan_lake.is_file() and os.access(elan_lake, os.X_OK):
        return elan_lake
    raise RuntimeError("Lean 4 `lake` binary not found on PATH or in ~/.elan/bin/lake")


def build_stage1_from_seed(work: Path) -> Path:
    cc = find_c_compiler()
    exe = ".exe" if os.name == "nt" else ""
    stage1_bin = work / f"fermix1_tv{exe}"
    cmd = [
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
        str(stage1_bin),
    ]
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)
    return stage1_bin


def lean_env(lake_bin: Path) -> dict[str, str]:
    env = os.environ.copy()
    lake_dir = str(lake_bin.parent)
    current_path = env.get("PATH", "")
    if lake_dir not in current_path.split(os.pathsep):
        env["PATH"] = f"{lake_dir}{os.pathsep}{current_path}"
    return env


def prepare_formal_repo(formal_dir_arg: Path | None, work: Path, lake_bin: Path) -> Path:
    env = lean_env(lake_bin)
    if formal_dir_arg is not None:
        formal_dir = formal_dir_arg.resolve()
        if not formal_dir.is_dir():
            raise RuntimeError(f"--formal-dir does not exist: {formal_dir}")
        built_exe = formal_dir / ".lake" / "build" / "bin" / "fmx-tv"
        if not built_exe.is_file():
            subprocess.run([str(lake_bin), "build", "fmx-tv"], cwd=formal_dir, env=env, check=True)
        return formal_dir

    formal_dir = work / "fermix-formal"
    formal_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=formal_dir, check=True)
    subprocess.run(["git", "remote", "add", "origin", FERMIX_FORMAL_REPO], cwd=formal_dir, check=True)
    subprocess.run(
        ["git", "fetch", "--depth", "1", "origin", FERMIX_FORMAL_SHA],
        cwd=formal_dir,
        check=True,
    )
    subprocess.run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=formal_dir, check=True)
    subprocess.run([str(lake_bin), "build", "fmx-tv"], cwd=formal_dir, env=env, check=True)
    return formal_dir


def collect_ops(node: dict[str, Any]) -> set[str]:
    ops: set[str] = set()
    op = node.get("op")
    if isinstance(op, str):
        ops.add(op)
    for key in ("s1", "s2", "body", "tBranch", "fBranch", "t", "e"):
        child = node.get(key)
        if isinstance(child, dict):
            ops.update(collect_ops(child))
    return ops


def validate_v2_witness_structure(witness: dict[str, Any], expected_kind: str, expected_fn: str) -> None:
    """Validate structural well-formedness of an `fmx-tv-v2` (`drop` or `bce`) JSON witness."""
    if witness.get("schema") != "fmx-tv-v2":
        raise RuntimeError(f"expected schema 'fmx-tv-v2', got {witness.get('schema')!r}")
    if witness.get("kind") != expected_kind:
        raise RuntimeError(f"expected kind {expected_kind!r}, got {witness.get('kind')!r}")
    if witness.get("name") != expected_fn:
        raise RuntimeError(f"expected fn name {expected_fn!r}, got {witness.get('name')!r}")
    if expected_kind == "cursor-bce":
        guard = witness.get("guard")
        accesses = witness.get("accesses")
        if not isinstance(guard, dict) or not isinstance(accesses, list):
            raise RuntimeError("cursor-bce witness missing 'guard' object or 'accesses' list")
        for key in ("pos", "margin", "len"):
            val = guard.get(key)
            if not isinstance(val, int) or isinstance(val, bool) or val < 0:
                raise RuntimeError(f"cursor-bce guard.{key} must be a non-negative integer")
        if guard["pos"] + guard["margin"] > guard["len"]:
            raise RuntimeError("cursor-bce guard invariant pos + margin <= len violated")
        for acc in accesses:
            if not isinstance(acc, dict):
                raise TypeError("cursor-bce access entry must be an object")
            if acc.get("op") not in V2_CURSOR_BCE_ACCESS_OPS:
                raise RuntimeError(f"cursor-bce invalid access op: {acc.get('op')!r}")
            off = acc.get("offset")
            width = acc.get("width")
            elided = acc.get("elided")
            if not isinstance(off, int) or isinstance(off, bool) or off < 0:
                raise RuntimeError("cursor-bce access.offset must be a non-negative integer")
            if not isinstance(width, int) or isinstance(width, bool) or width <= 0:
                raise RuntimeError("cursor-bce access.width must be a positive integer")
            if not isinstance(elided, bool):
                raise TypeError("cursor-bce access.elided must be a boolean")
            if elided and off + width > guard["margin"]:
                raise RuntimeError(
                    f"cursor-bce unsound elision: offset({off}) + width({width}) > margin({guard['margin']})"
                )
        return
    surface = witness.get("surface")
    lowered = witness.get("lowered")
    if not isinstance(surface, dict) or not isinstance(lowered, dict):
        raise TypeError("fmx-tv-v2 witness missing 'surface' or 'lowered' object")

    surf_ops = collect_ops(surface)
    core_ops = collect_ops(lowered)

    if expected_kind == "drop":
        bad_surf = surf_ops - V2_DROP_SURFACE_OPS
        bad_core = core_ops - V2_DROP_CORE_OPS
        if bad_surf:
            raise RuntimeError(f"drop surface IR has invalid ops: {sorted(bad_surf)}")
        if bad_core:
            raise RuntimeError(f"drop lowered IR has invalid ops: {sorted(bad_core)}")
    elif expected_kind == "bce":
        bad_surf = surf_ops - V2_BCE_SURFACE_OPS
        bad_core = core_ops - V2_BCE_CORE_OPS
        if bad_surf:
            raise RuntimeError(f"bce surface IR has invalid ops: {sorted(bad_surf)}")
        if bad_core:
            raise RuntimeError(f"bce lowered IR has invalid ops: {sorted(bad_core)}")
    else:
        raise RuntimeError(f"unsupported fmx-tv-v2 kind: {expected_kind!r}")


def fmx_tv_supports_source_crosscheck(lake_bin: Path, formal_dir: Path) -> bool:
    """Return True when `lake exe fmx-tv --help` advertises `--source` cross-checking."""
    env = lean_env(lake_bin)
    proc = subprocess.run(
        [str(lake_bin), "exe", "fmx-tv", "--help"],
        cwd=formal_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        stdout_snippet = (proc.stdout or "")[:400].strip()
        stderr_snippet = (proc.stderr or "")[:400].strip()
        raise RuntimeError(
            f"fmx-tv --help probe failed (rc={proc.returncode}); "
            f"stdout={stdout_snippet!r}; stderr={stderr_snippet!r}"
        )
    combined = f"{proc.stdout}\n{proc.stderr}"
    return "--source" in combined


def build_fmx_tv_check_cmd(
    lake_bin: Path,
    witness_path: Path,
    *,
    source_path: Path | None = None,
    c_out_path: Path | None = None,
) -> list[str]:
    cmd = [str(lake_bin), "exe", "fmx-tv", "--check", str(witness_path)]
    if source_path is not None:
        cmd.extend(["--source", str(source_path)])
    if c_out_path is not None:
        cmd.extend(["--c-out", str(c_out_path)])
    return cmd


def run_fmx_tv_check(
    lake_bin: Path,
    formal_dir: Path,
    witness_path: Path,
    *,
    source_path: Path | None = None,
    c_out_path: Path | None = None,
) -> tuple[int, dict[str, Any], str]:
    env = lean_env(lake_bin)
    cmd = build_fmx_tv_check_cmd(
        lake_bin, witness_path, source_path=source_path, c_out_path=c_out_path
    )
    proc = subprocess.run(
        cmd,
        cwd=formal_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    raw = proc.stdout.strip() or proc.stderr.strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"fmx-tv did not return valid JSON (rc={proc.returncode}): {raw}\nstderr: {proc.stderr}"
        ) from exc
    return proc.returncode, parsed, raw


def tamper_c_inject_idx_check(c_text: str, fn_name: str) -> str:
    """Inject a synthetic `fmx_idx_check(0, 1)` call inside `fn_name`'s C body."""
    needle = f" {fn_name}("
    idx = c_text.find(needle)
    if idx < 0:
        raise ValueError(f"Function {fn_name!r} not found in emitted C output")
    brace = c_text.find("{", idx)
    if brace < 0:
        raise ValueError(f"Opening brace for {fn_name!r} not found in emitted C output")
    return c_text[: brace + 1] + "\n    (void)fmx_idx_check(0, 1);" + c_text[brace + 1 :]


def tamper_c_inject_define_evasion(c_text: str) -> str:
    """Prepend a preprocessor `#define` alias attempting to disguise `fmx_idx_check`/`fermix_trap`."""
    return "#define fmx_evade_trap fermix_trap\n#define fmx_evade_idx fmx_idx_check\n" + c_text


def tamper_source_add_omitted_flatten(
    fmx_text: str, extra_fn_name: str = "omitted_flatten_fn"
) -> str:
    """Append an extra `@flatten` function to `.fmx` source that is absent from the JSON witness."""
    return (
        fmx_text.rstrip()
        + f"\n\n@flatten\nfn {extra_fn_name}() -> i64 {{\n    return 0;\n}}\n"
    )


def run_source_crosscheck_suite(
    lake_bin: Path,
    formal_dir: Path,
    stage1_bin: Path,
    work: Path,
    fmx_src: Path,
    witness_json: Path,
    target_fn: str,
) -> None:
    """Run positive `--source`/`--c-out` cross-check plus 3 adversarial tamper negative checks."""
    c_out_path = work / f"{fmx_src.stem}.crosscheck.c"
    subprocess.run(
        [str(stage1_bin), "emit", str(fmx_src), str(c_out_path)],
        cwd=REPO_ROOT,
        check=True,
    )
    rc_pos, verdict_pos, raw_pos = run_fmx_tv_check(
        lake_bin,
        formal_dir,
        witness_json,
        source_path=fmx_src,
        c_out_path=c_out_path,
    )
    if rc_pos != 0 or verdict_pos.get("status") != "PASS":
        raise RuntimeError(
            f"POSITIVE --source/--c-out CROSS-CHECK FAILED for {fmx_src.name} (rc={rc_pos}): {raw_pos}"
        )
    print(f"[PASS] {fmx_src.stem} (--source/--c-out cross-check) -> fmx-tv PASS")

    c_text = c_out_path.read_text(encoding="utf-8")
    fmx_text = fmx_src.read_text(encoding="utf-8")

    tampered_idx_c = work / f"{fmx_src.stem}.tamper_idx_check.c"
    tampered_idx_c.write_text(tamper_c_inject_idx_check(c_text, target_fn), encoding="utf-8")

    tampered_def_c = work / f"{fmx_src.stem}.tamper_define_evasion.c"
    tampered_def_c.write_text(tamper_c_inject_define_evasion(c_text), encoding="utf-8")

    tampered_omit_fmx = work / f"{fmx_src.stem}.tamper_omitted_flatten.fmx"
    tampered_omit_fmx.write_text(tamper_source_add_omitted_flatten(fmx_text), encoding="utf-8")

    adversarial_cases = (
        ("negative_crosscheck_tampered_idx_check", fmx_src, tampered_idx_c),
        ("negative_crosscheck_define_evasion", fmx_src, tampered_def_c),
        ("negative_crosscheck_omitted_flatten", tampered_omit_fmx, c_out_path),
    )
    for neg_name, src_arg, c_arg in adversarial_cases:
        rc_neg, verdict_neg, raw_neg = run_fmx_tv_check(
            lake_bin,
            formal_dir,
            witness_json,
            source_path=src_arg,
            c_out_path=c_arg,
        )
        if rc_neg == 0 or verdict_neg.get("status") != "FAIL":
            raise RuntimeError(
                f"ADVERSARIAL CROSS-CHECK ({neg_name}) UNEXPECTEDLY PASSED (rc={rc_neg}): {raw_neg}"
            )
        print(f"[PASS] {neg_name} -> fmx-tv rejected (rc={rc_neg}, FAIL)")


def mutate_drop_builtin_print(node: dict[str, Any], target_val: int) -> bool:
    """Replace the first `builtinPrint` with `val == target_val` by `skip`."""
    if node.get("op") == "builtinPrint" and node.get("val") == target_val:
        node.clear()
        node["op"] = "skip"
        return True
    for key in ("s1", "s2", "body", "tBranch", "fBranch"):
        child = node.get(key)
        if isinstance(child, dict) and mutate_drop_builtin_print(child, target_val):
            return True
    return False


def mutate_swap_print_vals(node: dict[str, Any], val_a: int, val_b: int) -> int:
    """Swap two `builtinPrint` payload values in-place to simulate broken LIFO ordering."""
    swapped = 0
    if node.get("op") == "builtinPrint":
        if node.get("val") == val_a:
            node["val"] = val_b
            swapped += 1
        elif node.get("val") == val_b:
            node["val"] = val_a
            swapped += 1
    for key in ("s1", "s2", "body", "tBranch", "fBranch"):
        child = node.get(key)
        if isinstance(child, dict):
            swapped += mutate_swap_print_vals(child, val_a, val_b)
    return swapped


def mutate_v2_drop_clear_to_nop(node: dict[str, Any]) -> bool:
    """Replace the first `flagClear` op with `nop` to simulate a double-drop bug."""
    if node.get("op") == "flagClear":
        node.clear()
        node["op"] = "nop"
        return True
    for key in ("s1", "s2", "t", "e"):
        child = node.get(key)
        if isinstance(child, dict) and mutate_v2_drop_clear_to_nop(child):
            return True
    return False


def mutate_v2_bce_oob_to_unchecked(node: dict[str, Any]) -> bool:
    """Replace the first `checkedIdx` with `uncheckedIdx` to simulate unsound OOB BCE."""
    if node.get("op") == "checkedIdx":
        idx = node["idx"]
        node.clear()
        node["op"] = "uncheckedIdx"
        node["idx"] = idx
        return True
    for key in ("s1", "s2"):
        child = node.get(key)
        if isinstance(child, dict) and mutate_v2_bce_oob_to_unchecked(child):
            return True
    return False



def _v3_init_leq(a: int, b: int) -> bool:
    """Lattice order for UninitBuf init state: 0 (Unreached) < 3 (Init) < 2 (MaybeInit) < 1 (Uninit)."""
    rank = {0: 0, 3: 1, 2: 2, 1: 3}
    return a in rank and b in rank and rank[a] <= rank[b]


def _v3_step_cfg_block(
    symbols: list[dict[str, Any]],
    move_in: list[int],
    init_in: list[int],
    ops: list[dict[str, Any]],
) -> tuple[list[int], list[int]]:
    mv = list(move_in)
    ini = list(init_in)
    for op in ops:
        if not isinstance(op, dict):
            raise TypeError(f"v3 cfg op is not an object: {op!r}")
        kind = op.get("op")
        sym = op.get("sym")
        if kind not in V3_CFG_OPS:
            raise RuntimeError(f"v3 cfg unknown op {kind!r}")
        if not isinstance(sym, int) or sym < 0 or sym >= len(symbols):
            raise RuntimeError(f"v3 cfg op sym out of range: {sym!r}")
        if kind == "decl":
            mv[sym] = 1
            if symbols[sym]["isUninitBuf"] and symbols[sym]["bufLen"] > 0:
                ini[sym] = 1
            else:
                ini[sym] = 3
        elif kind == "move":
            if (mv[sym] & 2) == 0:
                mv[sym] = 2
        elif kind == "assign":
            mv[sym] = 1
        elif kind == "buf_fill":
            ini[sym] = 3
    return mv, ini


def validate_v3_cfg_witness(witness: dict[str, Any]) -> None:
    """Validate `fmx-tv-v3` (`kind == 'cfg'`) schema, block stepping, and edge monotonicity."""
    if witness.get("schema") != "fmx-tv-v3" or witness.get("kind") != "cfg":
        raise RuntimeError(f"v3 cfg header mismatch: {witness.get('schema')!r}/{witness.get('kind')!r}")
    if not isinstance(witness.get("source"), str) or not witness["source"]:
        raise RuntimeError("v3 cfg witness missing non-empty source")
    fns = witness.get("functions")
    if not isinstance(fns, list) or not fns:
        raise RuntimeError("v3 cfg witness missing non-empty functions list")

    for fn in fns:
        fname = fn.get("name")
        if not isinstance(fname, str) or not fname:
            raise RuntimeError(f"v3 cfg function missing name: {fn!r}")
        if fn.get("entry") != 0:
            raise RuntimeError(f"v3 cfg function {fname}: expected entry=0, got {fn.get('entry')!r}")
        syms = fn.get("symbols")
        blocks = fn.get("blocks")
        if not isinstance(syms, list) or not isinstance(blocks, list) or not blocks:
            raise RuntimeError(f"v3 cfg function {fname}: invalid symbols/blocks")
        for idx, sym in enumerate(syms):
            if sym.get("id") != idx:
                raise RuntimeError(f"v3 cfg {fname}: symbol id mismatch at {idx}: {sym!r}")
            if not isinstance(sym.get("name"), str) or not isinstance(sym.get("isDrop"), bool):
                raise TypeError(f"v3 cfg {fname}: malformed symbol {sym!r}")
            if not isinstance(sym.get("isUninitBuf"), bool) or not isinstance(sym.get("bufLen"), int) or sym["bufLen"] < 0:
                raise RuntimeError(f"v3 cfg {fname}: invalid buf metadata {sym!r}")

        by_id: dict[int, dict[str, Any]] = {}
        for idx, blk in enumerate(blocks):
            if blk.get("id") != idx:
                raise RuntimeError(f"v3 cfg {fname}: block id mismatch at {idx}: {blk.get('id')!r}")
            by_id[idx] = blk
            if not isinstance(blk.get("reachable"), bool):
                raise TypeError(f"v3 cfg {fname} bb {idx}: reachable must be bool")
            if blk.get("terminator") not in V3_CFG_TERMINATORS:
                raise RuntimeError(f"v3 cfg {fname} bb {idx}: invalid terminator {blk.get('terminator')!r}")
            for field in ("moveIn", "moveOut", "initIn", "initOut"):
                vec = blk.get(field)
                if not isinstance(vec, list) or len(vec) != len(syms):
                    raise RuntimeError(f"v3 cfg {fname} bb {idx}: {field} length mismatch")
                if any(not isinstance(v, int) or v < 0 or v > 3 for v in vec):
                    raise RuntimeError(f"v3 cfg {fname} bb {idx}: {field} values out of 0..3: {vec!r}")
            ops = blk.get("ops")
            if not isinstance(ops, list):
                raise TypeError(f"v3 cfg {fname} bb {idx}: ops must be list")

        for blk in blocks:
            bid = blk["id"]
            if blk["reachable"]:
                for si, sym in enumerate(syms):
                    if not sym["isUninitBuf"] and (blk["initIn"][si] != 3 or blk["initOut"][si] != 3):
                        raise RuntimeError(
                            f"v3 cfg {fname} bb {bid} sym {si}: non-UninitBuf must have init=3 when reached"
                        )
                step_mv, step_ini = _v3_step_cfg_block(syms, blk["moveIn"], blk["initIn"], blk["ops"])
                if step_mv != blk["moveOut"]:
                    raise RuntimeError(
                        f"v3 cfg {fname} bb {bid}: move step mismatch {step_mv} != {blk['moveOut']}"
                    )
                if step_ini != blk["initOut"]:
                    raise RuntimeError(
                        f"v3 cfg {fname} bb {bid}: init step mismatch {step_ini} != {blk['initOut']}"
                    )
                for succ_id in blk.get("succs", []):
                    if succ_id not in by_id:
                        raise RuntimeError(f"v3 cfg {fname} bb {bid}: unknown succ {succ_id}")
                    sb = by_id[succ_id]
                    if not sb["reachable"]:
                        raise RuntimeError(f"v3 cfg {fname} edge {bid}->{succ_id}: succ not reachable")
                    for si in range(len(syms)):
                        if (blk["moveOut"][si] | sb["moveIn"][si]) != sb["moveIn"][si]:
                            raise RuntimeError(
                                f"v3 cfg {fname} edge {bid}->{succ_id} sym {si}: "
                                f"moveOut {blk['moveOut'][si]} !<= moveIn {sb['moveIn'][si]}"
                            )
                        if not _v3_init_leq(blk["initOut"][si], sb["initIn"][si]):
                            raise RuntimeError(
                                f"v3 cfg {fname} edge {bid}->{succ_id} sym {si}: "
                                f"initOut {blk['initOut'][si]} !<= initIn {sb['initIn'][si]}"
                            )
            else:
                for field in ("moveIn", "moveOut", "initIn", "initOut"):
                    if any(v != 0 for v in blk[field]):
                        raise RuntimeError(f"v3 cfg {fname} unreachable bb {bid}: non-zero {field}")


def validate_v3_core_ir_witness(witness: dict[str, Any]) -> None:
    """Validate `fmx-tv-v3` (`kind == 'core-ir'`) schema and lowering step invariants."""
    if witness.get("schema") != "fmx-tv-v3" or witness.get("kind") != "core-ir":
        raise RuntimeError(f"v3 core-ir header mismatch: {witness.get('schema')!r}/{witness.get('kind')!r}")
    if not isinstance(witness.get("source"), str) or not witness["source"]:
        raise RuntimeError("v3 core-ir witness missing non-empty source")
    fns = witness.get("functions")
    if not isinstance(fns, list) or not fns:
        raise RuntimeError("v3 core-ir witness missing non-empty functions list")

    for fn in fns:
        fname = fn.get("name")
        if not isinstance(fname, str) or not fname:
            raise RuntimeError(f"v3 core-ir function missing name: {fn!r}")
        if not isinstance(fn.get("isGenericInstance"), bool):
            raise TypeError(f"v3 core-ir {fname}: isGenericInstance must be bool")
        if not isinstance(fn.get("mangledName"), str) or not fn["mangledName"]:
            raise RuntimeError(f"v3 core-ir {fname}: mangledName missing")
        if not isinstance(fn.get("surfaceOpCount"), int) or fn["surfaceOpCount"] < 0:
            raise RuntimeError(f"v3 core-ir {fname}: invalid surfaceOpCount")
        if not isinstance(fn.get("coreOpCount"), int) or fn["coreOpCount"] < 0:
            raise RuntimeError(f"v3 core-ir {fname}: invalid coreOpCount")
        steps = fn.get("loweringSteps")
        if not isinstance(steps, list):
            raise TypeError(f"v3 core-ir {fname}: loweringSteps must be list")
        for step in steps:
            pkind = step.get("pass")
            if pkind not in V3_CORE_IR_PASSES:
                raise RuntimeError(f"v3 core-ir {fname}: unknown lowering pass {pkind!r}")
            if pkind == "match_enum":
                vc = step.get("variantCount")
                cv = step.get("coveredVariants")
                hw = step.get("hasWildcard")
                ex = step.get("exhaustive")
                if not isinstance(step.get("enumName"), str) or not step["enumName"]:
                    raise RuntimeError(f"v3 core-ir {fname}: match_enum missing enumName")
                if not isinstance(vc, int) or vc <= 0 or not isinstance(cv, int) or cv < 0:
                    raise RuntimeError(f"v3 core-ir {fname}: match_enum invalid counts {step!r}")
                if not isinstance(hw, bool) or not isinstance(ex, bool):
                    raise RuntimeError(f"v3 core-ir {fname}: match_enum booleans invalid")
                if not ex or not (hw or cv >= vc):
                    raise RuntimeError(f"v3 core-ir {fname}: non-exhaustive match_enum {step!r}")
            elif pkind == "try_catch":
                for k in ("fallibleCalls", "catchHandlers", "errPropagations"):
                    if not isinstance(step.get(k), int) or step[k] < 0:
                        raise RuntimeError(f"v3 core-ir {fname}: try_catch invalid {k}: {step!r}")
                if step.get("errDefersRunBeforeReturn") is not True:
                    raise RuntimeError(f"v3 core-ir {fname}: try_catch errDefersRunBeforeReturn must be true")
            elif pkind == "closure_env":
                caps = step.get("capturedSyms")
                fields = step.get("envStructFields")
                if not isinstance(step.get("closureName"), str) or not step["closureName"]:
                    raise RuntimeError(f"v3 core-ir {fname}: closure_env missing closureName")
                if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
                    raise RuntimeError(f"v3 core-ir {fname}: closure_env invalid capturedSyms")
                if step.get("escaping") is not False:
                    raise RuntimeError(f"v3 core-ir {fname}: escaping closure rejected: {step!r}")
                if not isinstance(fields, int) or fields != len(caps):
                    raise RuntimeError(f"v3 core-ir {fname}: envStructFields {fields} != len(capturedSyms) {len(caps)}")
            elif pkind == "monomorph":
                targs = step.get("typeArgs")
                if not isinstance(step.get("templateName"), str) or not step["templateName"]:
                    raise RuntimeError(f"v3 core-ir {fname}: monomorph missing templateName")
                if not isinstance(targs, list) or not targs or not all(isinstance(t, str) for t in targs):
                    raise RuntimeError(f"v3 core-ir {fname}: monomorph invalid typeArgs")
                if not isinstance(step.get("instanceName"), str) or not step["instanceName"]:
                    raise RuntimeError(f"v3 core-ir {fname}: monomorph missing instanceName")
                if not isinstance(step.get("topoOrderIndex"), int) or step["topoOrderIndex"] < 0:
                    raise RuntimeError(f"v3 core-ir {fname}: monomorph invalid topoOrderIndex")
            elif pkind == "anf_seq":
                if step.get("evalOrder") != "left-to-right":
                    raise RuntimeError(
                        f"v3 core-ir {fname}: anf_seq evalOrder must be 'left-to-right', got {step.get('evalOrder')!r}"
                    )
                bcount = step.get("bindingCount")
                if not isinstance(bcount, int) or isinstance(bcount, bool) or bcount < 1:
                    raise RuntimeError(
                        f"v3 core-ir {fname}: anf_seq bindingCount must be a positive int, got {bcount!r}"
                    )


def mutate_v3_cfg_edge_violation(witness: dict[str, Any]) -> bool:
    """Negative mutation: break moveOut[u] <= moveIn[v] on the first live CFG edge."""
    for fn in witness.get("functions", []):
        blocks = {b["id"]: b for b in fn.get("blocks", [])}
        for b in fn.get("blocks", []):
            if b.get("reachable") and b.get("succs") and b.get("moveOut"):
                sb = blocks[b["succs"][0]]
                for i in range(len(b["moveOut"])):
                    if b["moveOut"][i] != 0:
                        sb["moveIn"][i] = 0
                        return True
    return False


def mutate_v3_cfg_step_mismatch(witness: dict[str, Any]) -> bool:
    """Negative mutation: corrupt moveOut of the first reachable block with symbols."""
    for fn in witness.get("functions", []):
        for b in fn.get("blocks", []):
            if b.get("reachable") and b.get("moveOut"):
                b["moveOut"][0] = (b["moveOut"][0] + 1) % 4
                return True
    return False


def mutate_v3_core_ir_nonexhaustive(witness: dict[str, Any]) -> bool:
    """Negative mutation: mark first match_enum lowering step non-exhaustive."""
    for fn in witness.get("functions", []):
        for step in fn.get("loweringSteps", []):
            if step.get("pass") == "match_enum":
                step["coveredVariants"] = 0
                step["hasWildcard"] = False
                step["exhaustive"] = False
                return True
    return False


def mutate_v3_core_ir_escaping_closure(witness: dict[str, Any]) -> bool:
    """Negative mutation: mark first closure_env lowering step as escaping."""
    for fn in witness.get("functions", []):
        for step in fn.get("loweringSteps", []):
            if step.get("pass") == "closure_env":
                step["escaping"] = True
                return True
    return False


def mutate_v3_core_ir_errdefer_skipped(witness: dict[str, Any]) -> bool:
    """Negative mutation: mark first try_catch lowering step as skipping errdefer before return."""
    for fn in witness.get("functions", []):
        for step in fn.get("loweringSteps", []):
            if step.get("pass") == "try_catch":
                step["errDefersRunBeforeReturn"] = False
                return True
    return False


def validate_v3_c23_refinement_witness(witness: dict[str, Any]) -> None:
    """Validate `fmx-tv-v3` (`kind == 'c23-refinement'`) schema and C23 UB-freedom invariants."""
    if witness.get("schema") != "fmx-tv-v3" or witness.get("kind") != "c23-refinement":
        raise RuntimeError(
            f"v3 c23-refinement header mismatch: {witness.get('schema')!r}/{witness.get('kind')!r}"
        )
    if not isinstance(witness.get("source"), str) or not witness["source"]:
        raise RuntimeError("v3 c23-refinement witness missing non-empty source")
    flags = witness.get("compilerFlags")
    if not isinstance(flags, list) or "-std=c23" not in flags or "-fwrapv" not in flags:
        raise RuntimeError(f"v3 c23-refinement compilerFlags must contain -std=c23 and -fwrapv: {flags!r}")
    fns = witness.get("functions")
    if not isinstance(fns, list) or not fns:
        raise RuntimeError("v3 c23-refinement witness missing non-empty functions list")

    for fn in fns:
        fname = fn.get("name")
        if not isinstance(fname, str) or not fname:
            raise RuntimeError(f"v3 c23-refinement function missing name: {fn!r}")
        if fn.get("wrapvEnabled") is not True:
            raise RuntimeError(f"v3 c23-refinement {fname}: wrapvEnabled must be true")
        for counter in V3_C23_UB_COUNTERS:
            val = fn.get(counter)
            if not isinstance(val, int) or isinstance(val, bool) or val != 0:
                raise RuntimeError(f"v3 c23-refinement {fname}: {counter} must be 0, got {val!r}")

        frames = fn.get("stackFrames")
        if not isinstance(frames, list):
            raise TypeError(f"v3 c23-refinement {fname}: stackFrames must be list")
        frame_slots: dict[str, dict[str, Any]] = {}
        for sf in frames:
            if not isinstance(sf, dict):
                raise TypeError(f"v3 c23-refinement {fname}: stackFrame must be object")
            slot = sf.get("slot")
            sz = sf.get("sizeBytes")
            al = sf.get("alignBytes")
            if not isinstance(slot, str) or not slot:
                raise RuntimeError(f"v3 c23-refinement {fname}: stackFrame missing slot: {sf!r}")
            if not isinstance(sz, int) or isinstance(sz, bool) or sz <= 0:
                raise RuntimeError(f"v3 c23-refinement {fname}: stackFrame {slot} invalid sizeBytes: {sz!r}")
            if not isinstance(al, int) or isinstance(al, bool) or al not in V3_C23_VALID_ALIGNS:
                raise RuntimeError(f"v3 c23-refinement {fname}: stackFrame {slot} invalid alignBytes: {al!r}")
            if sf.get("initBeforeRead") is not True:
                raise RuntimeError(f"v3 c23-refinement {fname}: stackFrame {slot} initBeforeRead must be true")
            if sf.get("escapesFrame") is not False:
                raise RuntimeError(f"v3 c23-refinement {fname}: stackFrame {slot} escapesFrame must be false")
            frame_slots[slot] = sf

        ops = fn.get("ops")
        if not isinstance(ops, list):
            raise TypeError(f"v3 c23-refinement {fname}: ops must be list")
        for op in ops:
            if not isinstance(op, dict):
                raise TypeError(f"v3 c23-refinement {fname}: op must be object")
            okind = op.get("kind")
            if okind not in V3_C23_OP_KINDS:
                raise RuntimeError(f"v3 c23-refinement {fname}: unknown op kind {okind!r}")
            if okind == "arith_wrapv":
                if not isinstance(op.get("coreOp"), str) or not op["coreOp"]:
                    raise RuntimeError(f"v3 c23-refinement {fname}: arith_wrapv missing coreOp")
                if not isinstance(op.get("c23Expr"), str) or not op["c23Expr"]:
                    raise RuntimeError(f"v3 c23-refinement {fname}: arith_wrapv missing c23Expr")
                if op.get("signedWrapDefined") is not True:
                    raise RuntimeError(f"v3 c23-refinement {fname}: arith_wrapv signedWrapDefined must be true")
            elif okind == "memcpy_fixed":
                wb = op.get("widthBytes")
                if not isinstance(wb, int) or isinstance(wb, bool) or wb not in (2, 4, 8, 16):
                    raise RuntimeError(f"v3 c23-refinement {fname}: memcpy_fixed invalid widthBytes: {wb!r}")
                if op.get("alignedRequired") is not False:
                    raise RuntimeError(f"v3 c23-refinement {fname}: memcpy_fixed alignedRequired must be false")
                if op.get("boundsGuarded") is not True or op.get("nonOverlapping") is not True:
                    raise RuntimeError(f"v3 c23-refinement {fname}: memcpy_fixed must be boundsGuarded & nonOverlapping")
            elif okind == "bounds_access":
                if op.get("checkedOrElided") is not True or op.get("oobTraps") is not True:
                    raise RuntimeError(f"v3 c23-refinement {fname}: bounds_access must be checkedOrElided & oobTraps")
            elif okind == "stack_read":
                rslot = op.get("slot")
                if not isinstance(rslot, str) or rslot not in frame_slots:
                    raise RuntimeError(f"v3 c23-refinement {fname}: stack_read slot {rslot!r} not in stackFrames")
                if op.get("initialized") is not True:
                    raise RuntimeError(f"v3 c23-refinement {fname}: stack_read slot {rslot!r} not initialized")


def mutate_v3_c23_missing_wrapv(witness: dict[str, Any]) -> bool:
    """Negative mutation: disable -fwrapv on the witness."""
    flags = witness.get("compilerFlags")
    if isinstance(flags, list) and "-fwrapv" in flags:
        flags.remove("-fwrapv")
        return True
    return False


def mutate_v3_c23_unaligned_deref(witness: dict[str, Any]) -> bool:
    """Negative mutation: inject a non-zero rawUnalignedDerefCount."""
    for fn in witness.get("functions", []):
        fn["rawUnalignedDerefCount"] = 1
        return True
    return False


def mutate_v3_c23_uninit_stack_read(witness: dict[str, Any]) -> bool:
    """Negative mutation: mark first stack_read as uninitialized."""
    for fn in witness.get("functions", []):
        for op in fn.get("ops", []):
            if op.get("kind") == "stack_read":
                op["initialized"] = False
                return True
    return False


def mutate_v3_c23_dangling_escape(witness: dict[str, Any]) -> bool:
    """Negative mutation: mark first stackFrame as escaping its frame."""
    for fn in witness.get("functions", []):
        for sf in fn.get("stackFrames", []):
            sf["escapesFrame"] = True
            return True
    return False




def validate_v3_flatten_audit_witness(witness: dict[str, Any]) -> None:
    """Validate `fmx-tv-v3` (`kind == 'flatten-audit'`) schema and `@flatten` invariants."""
    if witness.get("schema") != "fmx-tv-v3" or witness.get("kind") != "flatten-audit":
        raise RuntimeError(
            f"v3 flatten-audit header mismatch: {witness.get('schema')!r}/{witness.get('kind')!r}"
        )
    if not isinstance(witness.get("source"), str) or not witness["source"]:
        raise RuntimeError("v3 flatten-audit witness missing non-empty source")
    fns = witness.get("functions")
    if not isinstance(fns, list) or not fns:
        raise RuntimeError("v3 flatten-audit witness missing non-empty functions list")

    flatten_count = 0
    for fn in fns:
        if not isinstance(fn, dict):
            raise TypeError(f"v3 flatten-audit function must be object: {fn!r}")
        fname = fn.get("name")
        if not isinstance(fname, str) or not fname:
            raise RuntimeError(f"v3 flatten-audit function missing name: {fn!r}")
        is_flat = fn.get("flattenAnnotated")
        if not isinstance(is_flat, bool):
            raise TypeError(f"v3 flatten-audit {fname}: flattenAnnotated must be bool")
        esc_max = fn.get("escapeMax")
        if esc_max not in V3_FLATTEN_VALID_ESCAPES:
            raise RuntimeError(f"v3 flatten-audit {fname}: invalid escapeMax {esc_max!r}")
        disjoint = fn.get("aliasingDisjoint")
        if not isinstance(disjoint, bool):
            raise TypeError(f"v3 flatten-audit {fname}: aliasingDisjoint must be bool")
        for counter in ("indirectCallCount", "topIntervalCount", "residualAssertCount", "effectMask"):
            val = fn.get(counter)
            if not isinstance(val, int) or isinstance(val, bool) or val < 0:
                raise RuntimeError(f"v3 flatten-audit {fname}: {counter} must be non-negative int, got {val!r}")
        syms = fn.get("symbols")
        if not isinstance(syms, list):
            raise TypeError(f"v3 flatten-audit {fname}: symbols must be list")
        for sym in syms:
            if not isinstance(sym, dict) or not isinstance(sym.get("name"), str) or not sym["name"]:
                raise RuntimeError(f"v3 flatten-audit {fname}: malformed symbol {sym!r}")
            if sym.get("escape") not in V3_FLATTEN_VALID_ESCAPES:
                raise RuntimeError(f"v3 flatten-audit {fname}: invalid symbol escape {sym!r}")
        if is_flat:
            flatten_count += 1
            if esc_max != "NoEscape":
                raise RuntimeError(f"v3 flatten-audit {fname}: @flatten escapeMax must be NoEscape, got {esc_max!r}")
            if not disjoint:
                raise RuntimeError(f"v3 flatten-audit {fname}: @flatten aliasingDisjoint must be true")
            for counter in ("indirectCallCount", "topIntervalCount", "residualAssertCount", "effectMask"):
                if fn[counter] != 0:
                    raise RuntimeError(f"v3 flatten-audit {fname}: @flatten {counter} must be 0, got {fn[counter]!r}")

    if flatten_count == 0:
        raise RuntimeError("v3 flatten-audit witness has zero @flatten-annotated functions")


def _mutate_first_flatten_fn(witness: dict[str, Any], field: str, value: Any) -> bool:
    for fn in witness.get("functions", []):
        if fn.get("flattenAnnotated") is True:
            fn[field] = value
            return True
    return False


def mutate_v3_flatten_escape_arg(witness: dict[str, Any]) -> bool:
    """Negative mutation: set first @flatten function escapeMax to ArgEscape."""
    return _mutate_first_flatten_fn(witness, "escapeMax", "ArgEscape")


def mutate_v3_flatten_aliasing_false(witness: dict[str, Any]) -> bool:
    """Negative mutation: set first @flatten function aliasingDisjoint to False."""
    return _mutate_first_flatten_fn(witness, "aliasingDisjoint", False)


def mutate_v3_flatten_indirect_call(witness: dict[str, Any]) -> bool:
    """Negative mutation: set first @flatten function indirectCallCount to 1."""
    return _mutate_first_flatten_fn(witness, "indirectCallCount", 1)


def mutate_v3_flatten_top_interval(witness: dict[str, Any]) -> bool:
    """Negative mutation: set first @flatten function topIntervalCount to 1."""
    return _mutate_first_flatten_fn(witness, "topIntervalCount", 1)


def mutate_v3_flatten_effect_mask(witness: dict[str, Any]) -> bool:
    """Negative mutation: set first @flatten function effectMask to 1."""
    return _mutate_first_flatten_fn(witness, "effectMask", 1)


def mutate_v3_flatten_residual_assert(witness: dict[str, Any]) -> bool:
    """Negative mutation: set first @flatten function residualAssertCount to 1."""
    return _mutate_first_flatten_fn(witness, "residualAssertCount", 1)


def _is_nonneg_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _spans_disjoint(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return (a["offset"] + a["size"] <= b["offset"]) or (b["offset"] + b["size"] <= a["offset"])


def validate_v3_native_ret_slot_witness(witness: dict[str, Any]) -> None:
    """Validate `fmx-tv-v3` (`kind == 'native-ret-slot'`) schema, liveness, and disjointness."""
    if witness.get("schema") != "fmx-tv-v3" or witness.get("kind") != "native-ret-slot":
        raise RuntimeError(
            f"v3 native-ret-slot header mismatch: {witness.get('schema')!r}/{witness.get('kind')!r}"
        )
    fns = witness.get("functions")
    if not isinstance(fns, list) or not fns:
        raise RuntimeError("v3 native-ret-slot witness missing non-empty functions list")
    for fn in fns:
        if not isinstance(fn, dict):
            raise TypeError(f"v3 native-ret-slot function must be object: {fn!r}")
        fname = fn.get("name")
        if not isinstance(fname, str) or not fname:
            raise RuntimeError(f"v3 native-ret-slot function missing name: {fn!r}")
        ret_slot = fn.get("retSlot")
        arg_slots = fn.get("argSlots")
        sub_slots = fn.get("subsequentSlots")
        temp_after = fn.get("tempBytesAfterRestore")
        max_temp = fn.get("maxTempBytes")
        if not isinstance(ret_slot, dict) or not _is_nonneg_int(ret_slot.get("offset")) or not _is_nonneg_int(ret_slot.get("size")):
            raise RuntimeError(f"v3 native-ret-slot {fname}: invalid retSlot {ret_slot!r}")
        if ret_slot["size"] == 0:
            raise RuntimeError(f"v3 native-ret-slot {fname}: zero-size retSlot")
        if not _is_nonneg_int(temp_after) or not _is_nonneg_int(max_temp):
            raise RuntimeError(f"v3 native-ret-slot {fname}: invalid tempBytesAfterRestore/maxTempBytes")
        ret_end = ret_slot["offset"] + ret_slot["size"]
        if not (ret_end <= temp_after <= max_temp):
            raise RuntimeError(
                f"v3 native-ret-slot {fname}: ret_slot not live after restore "
                f"(retEnd={ret_end}, tempBytesAfterRestore={temp_after}, maxTempBytes={max_temp})"
            )
        if not isinstance(arg_slots, list) or not isinstance(sub_slots, list):
            raise TypeError(f"v3 native-ret-slot {fname}: argSlots/subsequentSlots must be lists")
        for role, spans in (("argSlot", arg_slots), ("subsequentSlot", sub_slots)):
            for sp in spans:
                if not isinstance(sp, dict) or not _is_nonneg_int(sp.get("offset")) or not _is_nonneg_int(sp.get("size")):
                    raise RuntimeError(f"v3 native-ret-slot {fname}: invalid {role} {sp!r}")
                if sp["size"] == 0:
                    raise RuntimeError(f"v3 native-ret-slot {fname}: zero-size {role}")
                if sp["offset"] + sp["size"] > max_temp:
                    raise RuntimeError(f"v3 native-ret-slot {fname}: {role} exceeds maxTempBytes={max_temp}")
                if not _spans_disjoint(ret_slot, sp):
                    raise RuntimeError(
                        f"v3 native-ret-slot {fname}: retSlot {ret_slot} overlaps {role} {sp}"
                    )


def _check_eff_expr_scope(current_sig: int | None, expr: dict[str, Any]) -> bool:
    if not isinstance(expr, dict):
        return False
    op = expr.get("op")
    if op in ("unit", "val"):
        return True
    if op == "retOk":
        return _check_eff_expr_scope(current_sig, expr["inner"])
    if op in ("retErr", "tryProp"):
        err_ty = expr.get("errTy")
        return (
            _is_nonneg_int(err_ty)
            and current_sig == err_ty
            and _check_eff_expr_scope(current_sig, expr["inner"])
        )
    if op == "catchExpr":
        handled = expr.get("handledErr")
        return (
            _is_nonneg_int(handled)
            and _check_eff_expr_scope(handled, expr["body"])
            and _check_eff_expr_scope(current_sig, expr["handler"])
        )
    if op == "closureLit":
        cl_sig = expr.get("clErrTy")
        if cl_sig is not None and not _is_nonneg_int(cl_sig):
            return False
        if expr.get("bodyKind") not in ("block", "expr"):
            return False
        return _check_eff_expr_scope(cl_sig, expr["body"])
    if op == "callClosure":
        return (
            _check_eff_expr_scope(current_sig, expr["callee"])
            and _check_eff_expr_scope(current_sig, expr["arg"])
        )
    if op == "seq":
        return (
            _check_eff_expr_scope(current_sig, expr["first"])
            and _check_eff_expr_scope(current_sig, expr["rest"])
        )
    return False


def validate_v3_closure_effect_scope_witness(witness: dict[str, Any]) -> None:
    """Validate `fmx-tv-v3` (`kind == 'closure-effect-scope'`) lexical effect-boundary isolation."""
    if witness.get("schema") != "fmx-tv-v3" or witness.get("kind") != "closure-effect-scope":
        raise RuntimeError(
            f"v3 closure-effect-scope header mismatch: {witness.get('schema')!r}/{witness.get('kind')!r}"
        )
    fns = witness.get("functions")
    if not isinstance(fns, list) or not fns:
        raise RuntimeError("v3 closure-effect-scope witness missing non-empty functions list")
    for fn in fns:
        if not isinstance(fn, dict):
            raise TypeError(f"v3 closure-effect-scope function must be object: {fn!r}")
        fname = fn.get("name")
        if not isinstance(fname, str) or not fname:
            raise RuntimeError(f"v3 closure-effect-scope function missing name: {fn!r}")
        enc_sig = fn.get("enclosingErrTy")
        if enc_sig is not None and not _is_nonneg_int(enc_sig):
            raise RuntimeError(f"v3 closure-effect-scope {fname}: invalid enclosingErrTy {enc_sig!r}")
        expr = fn.get("expr")
        if not isinstance(expr, dict) or not _check_eff_expr_scope(enc_sig, expr):
            raise RuntimeError(
                f"v3 closure-effect-scope {fname}: effect-scope violation under enclosingErrTy={enc_sig!r}"
            )


def _vsetvl_u64(rem: int, max_vl: int) -> int:
    if rem == 0 or max_vl == 0:
        return 0
    return min(max_vl, rem)


def validate_v3_subk_bce_witness(witness: dict[str, Any]) -> None:
    """Validate `fmx-tv-v3` (`kind == 'subk-bce'`) window underflow guards and `vsetvlU64`."""
    if witness.get("schema") != "fmx-tv-v3" or witness.get("kind") != "subk-bce":
        raise RuntimeError(
            f"v3 subk-bce header mismatch: {witness.get('schema')!r}/{witness.get('kind')!r}"
        )
    wchecks = witness.get("windowChecks", [])
    vchecks = witness.get("vsetvlChecks", [])
    if not isinstance(wchecks, list) or not isinstance(vchecks, list):
        raise TypeError("v3 subk-bce windowChecks/vsetvlChecks must be lists")
    if not wchecks and not vchecks:
        raise RuntimeError("v3 subk-bce witness has no windowChecks or vsetvlChecks")
    for wc in wchecks:
        if not isinstance(wc, dict) or not isinstance(wc.get("name"), str) or not wc["name"]:
            raise RuntimeError(f"v3 subk-bce malformed windowCheck: {wc!r}")
        for key in ("idx", "len", "k"):
            if not _is_nonneg_int(wc.get(key)):
                raise RuntimeError(f"v3 subk-bce {wc['name']}: invalid {key}")
        if not isinstance(wc.get("strict"), bool) or not isinstance(wc.get("elided"), bool):
            raise TypeError(f"v3 subk-bce {wc['name']}: strict/elided must be bool")
        if wc["elided"]:
            if wc["len"] < wc["k"]:
                raise RuntimeError(
                    f"v3 subk-bce {wc['name']}: unsigned underflow len({wc['len']}) < k({wc['k']})"
                )
            bound_ok = wc["idx"] < (wc["len"] - wc["k"]) if wc["strict"] else wc["idx"] <= (wc["len"] - wc["k"])
            if not bound_ok:
                raise RuntimeError(
                    f"v3 subk-bce {wc['name']}: out-of-bounds window access "
                    f"(idx={wc['idx']}, len={wc['len']}, k={wc['k']}, strict={wc['strict']})"
                )
    for vc in vchecks:
        if not isinstance(vc, dict) or not isinstance(vc.get("name"), str) or not vc["name"]:
            raise RuntimeError(f"v3 subk-bce malformed vsetvlCheck: {vc!r}")
        for key in ("rem", "maxVl", "emittedVl"):
            if not _is_nonneg_int(vc.get(key)):
                raise RuntimeError(f"v3 subk-bce {vc['name']}: invalid {key}")
        expected = _vsetvl_u64(vc["rem"], vc["maxVl"])
        if vc["emittedVl"] != expected:
            raise RuntimeError(
                f"v3 subk-bce {vc['name']}: vsetvlU64 mismatch expected={expected}, got={vc['emittedVl']}"
            )


def mutate_v3_native_ret_slot_restore_overlap(witness: dict[str, Any]) -> bool:
    """Negative mutation: shrink tempBytesAfterRestore to 0 and overlap subsequent slot with retSlot."""
    for fn in witness.get("functions", []):
        ret_slot = fn.get("retSlot")
        if isinstance(ret_slot, dict):
            fn["tempBytesAfterRestore"] = 0
            fn["subsequentSlots"] = [{"offset": ret_slot["offset"], "size": ret_slot["size"]}]
            return True
    return False


def mutate_v3_closure_effect_boundary(witness: dict[str, Any]) -> bool:
    """Negative mutation: clear clErrTy on the first fallible closureLit containing a `?` effect."""
    def _walk(node: dict[str, Any]) -> bool:
        if node.get("op") == "closureLit" and node.get("clErrTy") is not None:
            node["clErrTy"] = None
            return True
        for key in ("inner", "body", "handler", "callee", "arg", "first", "rest"):
            child = node.get(key)
            if isinstance(child, dict) and _walk(child):
                return True
        return False

    for fn in witness.get("functions", []):
        expr = fn.get("expr")
        if isinstance(expr, dict) and _walk(expr):
            return True
    return False


def mutate_v3_subk_underflow_guard(witness: dict[str, Any]) -> bool:
    """Negative mutation: force an elided sub-K window check with len < k (unsigned underflow)."""
    for wc in witness.get("windowChecks", []):
        wc["k"] = max(wc.get("k", 1), 1)
        wc["len"] = 0
        wc["idx"] = 0
        wc["elided"] = True
        return True
    return False


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Fermix Stage-1 `emit-tv` JSON witnesses with Lean 4 `lake exe fmx-tv --check`."
    )
    parser.add_argument(
        "--stage1",
        type=Path,
        default=None,
        help="Path to prebuilt `fermix1` binary (defaults to compiling `bootstrap/seed/fermix1.c`).",
    )
    parser.add_argument(
        "--formal-dir",
        type=Path,
        default=None,
        help=(
            "Path to local `fermix-formal` checkout (defaults to cloning "
            f"{FERMIX_FORMAL_REPO}@{FERMIX_FORMAL_SHA[:12]} into a temp directory)."
        ),
    )
    parser.add_argument(
        "--check-v2",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Feed emitted `fmx-tv-v2` (`--mode=drop`, `--mode=bce`) witnesses and v2 "
            "negative mutations to `lake exe fmx-tv --check` (enabled by default; use "
            "`--no-check-v2` for structural validation only)."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    lake_bin = find_lake_bin()

    with tempfile.TemporaryDirectory(prefix="fermix_tv_gate_") as tmp:
        work = Path(tmp)
        stage1_bin = args.stage1.resolve() if args.stage1 is not None else build_stage1_from_seed(work)
        if not stage1_bin.is_file():
            raise RuntimeError(f"Stage-1 binary not found: {stage1_bin}")

        formal_dir = prepare_formal_repo(args.formal_dir, work, lake_bin)

        emitted_witnesses: dict[str, dict[str, Any]] = {}

        # 1. Positive fmx-tv-v1 corpus checks: emit-tv -> Lean 4 fmx-tv --check == PASS (rc 0)
        for idx, case in enumerate(CORPUS):
            fmx_path = work / f"{case.name}.fmx"
            json_path = work / f"{case.name}.json"
            fmx_path.write_text(case.source, encoding="utf-8")

            if idx == 0:
                proc_stdout = subprocess.run(
                    [str(stage1_bin), "emit-tv", str(fmx_path)],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                stdout_witness = json.loads(proc_stdout.stdout)
                json_path.write_text(json.dumps(stdout_witness) + "\n", encoding="utf-8")
            else:
                subprocess.run(
                    [str(stage1_bin), "emit-tv", str(fmx_path), str(json_path)],
                    cwd=REPO_ROOT,
                    check=True,
                )

            witness = json.loads(json_path.read_text(encoding="utf-8"))
            if witness.get("schema") != "fmx-tv-v1":
                raise RuntimeError(f"{case.name}: unexpected schema {witness.get('schema')!r}")
            if witness.get("name") != case.expected_fn:
                raise RuntimeError(
                    f"{case.name}: expected fn name {case.expected_fn!r}, got {witness.get('name')!r}"
                )

            lowered_ops = collect_ops(witness["lowered"])
            forbidden = lowered_ops & DISALLOWED_CORE_OPS
            if forbidden:
                raise RuntimeError(
                    f"{case.name}: lowered Core IR is not defer-free; found {sorted(forbidden)}"
                )

            rc, verdict, raw = run_fmx_tv_check(lake_bin, formal_dir, json_path)
            if rc != 0 or verdict.get("status") != "PASS":
                raise RuntimeError(
                    f"POSITIVE TV CHECK FAILED for {case.name} (rc={rc}): {raw}"
                )
            print(f"[PASS] {case.name} -> fmx-tv PASS (fn={case.expected_fn})")
            emitted_witnesses[case.name] = witness

        # 2. Negative mutation check A: drop `@print(42)` from lowered inline_defer_print
        neg_drop = copy.deepcopy(emitted_witnesses["inline_defer_print"])
        if not mutate_drop_builtin_print(neg_drop["lowered"], 42):
            raise RuntimeError("Failed to mutate inline_defer_print lowered IR (builtinPrint 42 not found)")
        neg_drop_path = work / "neg_drop_builtin_print.json"
        neg_drop_path.write_text(json.dumps(neg_drop) + "\n", encoding="utf-8")
        rc_drop, verdict_drop, raw_drop = run_fmx_tv_check(lake_bin, formal_dir, neg_drop_path)
        if rc_drop != 1 or verdict_drop.get("status") != "FAIL":
            raise RuntimeError(
                f"NEGATIVE MUTATION CHECK (drop builtinPrint) UNEXPECTEDLY PASSED (rc={rc_drop}): {raw_drop}"
            )
        print("[PASS] negative_mutation_drop_builtin_print -> fmx-tv rejected (rc=1, FAIL)")

        # 3. Negative mutation check B: swap LIFO unwind order (40 <-> 30) in nested_lifo_defer_errdefer_ret_err
        neg_lifo = copy.deepcopy(emitted_witnesses["nested_lifo_defer_errdefer_ret_err"])
        swapped_count = mutate_swap_print_vals(neg_lifo["lowered"], 40, 30)
        if swapped_count < 2:
            raise RuntimeError(
                f"Failed to mutate nested LIFO witness (expected >= 2 swaps, got {swapped_count})"
            )
        neg_lifo_path = work / "neg_swap_lifo_order.json"
        neg_lifo_path.write_text(json.dumps(neg_lifo) + "\n", encoding="utf-8")
        rc_lifo, verdict_lifo, raw_lifo = run_fmx_tv_check(lake_bin, formal_dir, neg_lifo_path)
        if rc_lifo != 1 or verdict_lifo.get("status") != "FAIL":
            raise RuntimeError(
                f"NEGATIVE MUTATION CHECK (swap LIFO order) UNEXPECTEDLY PASSED (rc={rc_lifo}): {raw_lifo}"
            )
        print("[PASS] negative_mutation_swap_lifo_order -> fmx-tv rejected (rc=1, FAIL)")

        # 4. fmx-tv-v2 structural validation (`--mode=drop` and `--mode=bce`) + optional `--check-v2` Lean checks
        v2_witnesses: dict[str, dict[str, Any]] = {}
        for case in (*V2_DROP_CORPUS, *V2_BCE_CORPUS):
            fmx_path = work / f"{case.name}.fmx"
            json_path = work / f"{case.name}.json"
            fmx_path.write_text(case.source, encoding="utf-8")
            subprocess.run(
                [str(stage1_bin), "emit-tv", f"--mode={case.mode}", str(fmx_path), str(json_path)],
                cwd=REPO_ROOT,
                check=True,
            )
            witness = json.loads(json_path.read_text(encoding="utf-8"))
            validate_v2_witness_structure(witness, case.mode, case.expected_fn)
            v2_witnesses[case.name] = witness

            if args.check_v2:
                rc_v2, verdict_v2, raw_v2 = run_fmx_tv_check(lake_bin, formal_dir, json_path)
                if rc_v2 != 0 or verdict_v2.get("status") != "PASS":
                    raise RuntimeError(
                        f"POSITIVE v2 TV CHECK FAILED for {case.name} (rc={rc_v2}): {raw_v2}"
                    )
                print(f"[PASS] {case.name} (fmx-tv-v2/{case.mode}) -> fmx-tv PASS")
            else:
                print(f"[PASS] {case.name} (fmx-tv-v2/{case.mode}) -> structural validation PASS")

        # Verify key lowering invariants on emitted v2 witnesses
        if "guardedUncheckedLoop" not in collect_ops(
            v2_witnesses["v2_bce_guarded_loop_and_inbounds_idx"]["lowered"]
        ):
            raise RuntimeError("v2_bce_guarded_loop_and_inbounds_idx: expected guardedUncheckedLoop in lowered IR")
        if "checkedIdx" not in collect_ops(v2_witnesses["v2_bce_oob_stays_checked"]["lowered"]):
            raise RuntimeError("v2_bce_oob_stays_checked: OOB checkedIdx was unsoundly elided")

        # 5. Live fmx-tv-v2 `--mode=cursor-bce` check on stress case 17
        cursor_bce_src = REPO_ROOT / "tests" / "stress" / "17_lz4_cursor_bce_wildcopy.fmx"
        cursor_bce_json = work / "17_lz4_cursor_bce_wildcopy.cursor_bce.json"
        subprocess.run(
            [str(stage1_bin), "emit-tv", "--mode=cursor-bce", str(cursor_bce_src), str(cursor_bce_json)],
            cwd=REPO_ROOT,
            check=True,
        )
        cursor_bce_witness = json.loads(cursor_bce_json.read_text(encoding="utf-8"))
        validate_v2_witness_structure(cursor_bce_witness, "cursor-bce", "main")
        if args.check_v2:
            rc_cb, verdict_cb, raw_cb = run_fmx_tv_check(lake_bin, formal_dir, cursor_bce_json)
            if rc_cb != 0 or verdict_cb.get("status") != "PASS":
                raise RuntimeError(
                    f"POSITIVE v2 CURSOR-BCE TV CHECK FAILED (rc={rc_cb}): {raw_cb}"
                )
            print("[PASS] 17_lz4_cursor_bce_wildcopy (fmx-tv-v2/cursor-bce) -> fmx-tv PASS")
        else:
            print("[PASS] 17_lz4_cursor_bce_wildcopy (fmx-tv-v2/cursor-bce) -> structural validation PASS")

        if args.check_v2:
            neg_v2_drop = copy.deepcopy(v2_witnesses["v2_drop_cond_move_and_overwrite"])
            if not mutate_v2_drop_clear_to_nop(neg_v2_drop["lowered"]):
                raise RuntimeError("Failed to mutate v2 drop witness (flagClear not found)")
            neg_v2_drop_path = work / "neg_v2_drop_double_drop.json"
            neg_v2_drop_path.write_text(json.dumps(neg_v2_drop) + "\n", encoding="utf-8")
            rc_nd, verdict_nd, raw_nd = run_fmx_tv_check(lake_bin, formal_dir, neg_v2_drop_path)
            if rc_nd != 1 or verdict_nd.get("status") != "FAIL":
                raise RuntimeError(
                    f"NEGATIVE v2 DROP CHECK UNEXPECTEDLY PASSED (rc={rc_nd}): {raw_nd}"
                )
            print("[PASS] negative_v2_drop_double_drop -> fmx-tv rejected (rc=1, FAIL)")

            neg_v2_bce = copy.deepcopy(v2_witnesses["v2_bce_oob_stays_checked"])
            if not mutate_v2_bce_oob_to_unchecked(neg_v2_bce["lowered"]):
                raise RuntimeError("Failed to mutate v2 bce witness (checkedIdx not found)")
            neg_v2_bce_path = work / "neg_v2_bce_unsound_oob.json"
            neg_v2_bce_path.write_text(json.dumps(neg_v2_bce) + "\n", encoding="utf-8")
            rc_nb, verdict_nb, raw_nb = run_fmx_tv_check(lake_bin, formal_dir, neg_v2_bce_path)
            if rc_nb != 1 or verdict_nb.get("status") != "FAIL":
                raise RuntimeError(
                    f"NEGATIVE v2 BCE CHECK UNEXPECTEDLY PASSED (rc={rc_nb}): {raw_nb}"
                )
            print("[PASS] negative_v2_bce_unsound_oob -> fmx-tv rejected (rc=1, FAIL)")

        # 6. Live fmx-tv-v3 `--mode=cfg` check on stress case 18 + 2 negative mutations
        v3_cfg_src = REPO_ROOT / "tests" / "stress" / "18_hir_cfg_dataflow.fmx"
        v3_cfg_json = work / "18_hir_cfg_dataflow.cfg.json"
        subprocess.run(
            [str(stage1_bin), "emit-tv", "--mode=cfg", str(v3_cfg_src), str(v3_cfg_json)],
            cwd=REPO_ROOT,
            check=True,
        )
        v3_cfg_witness = json.loads(v3_cfg_json.read_text(encoding="utf-8"))
        validate_v3_cfg_witness(v3_cfg_witness)
        rc_cfg, verdict_cfg, raw_cfg = run_fmx_tv_check(lake_bin, formal_dir, v3_cfg_json)
        if rc_cfg != 0 or verdict_cfg.get("status") != "PASS":
            raise RuntimeError(f"POSITIVE v3 CFG TV CHECK FAILED (rc={rc_cfg}): {raw_cfg}")
        print("[PASS] 18_hir_cfg_dataflow (fmx-tv-v3/cfg) -> fmx-tv PASS")

        neg_v3_cfg_edge = copy.deepcopy(v3_cfg_witness)
        if not mutate_v3_cfg_edge_violation(neg_v3_cfg_edge):
            raise RuntimeError("Failed to mutate v3 cfg witness (no live edge found)")
        neg_v3_cfg_edge_path = work / "neg_v3_cfg_edge_violation.json"
        neg_v3_cfg_edge_path.write_text(json.dumps(neg_v3_cfg_edge) + "\n", encoding="utf-8")
        rc_ce, verdict_ce, raw_ce = run_fmx_tv_check(lake_bin, formal_dir, neg_v3_cfg_edge_path)
        if rc_ce != 1 or verdict_ce.get("status") != "FAIL":
            raise RuntimeError(
                f"NEGATIVE v3 CFG EDGE CHECK UNEXPECTEDLY PASSED (rc={rc_ce}): {raw_ce}"
            )
        print("[PASS] negative_v3_cfg_edge_violation -> fmx-tv rejected (rc=1, FAIL)")

        neg_v3_cfg_step = copy.deepcopy(v3_cfg_witness)
        if not mutate_v3_cfg_step_mismatch(neg_v3_cfg_step):
            raise RuntimeError("Failed to mutate v3 cfg witness (no reachable block with moveOut)")
        neg_v3_cfg_step_path = work / "neg_v3_cfg_step_mismatch.json"
        neg_v3_cfg_step_path.write_text(json.dumps(neg_v3_cfg_step) + "\n", encoding="utf-8")
        rc_cs, verdict_cs, raw_cs = run_fmx_tv_check(lake_bin, formal_dir, neg_v3_cfg_step_path)
        if rc_cs != 1 or verdict_cs.get("status") != "FAIL":
            raise RuntimeError(
                f"NEGATIVE v3 CFG STEP CHECK UNEXPECTEDLY PASSED (rc={rc_cs}): {raw_cs}"
            )
        print("[PASS] negative_v3_cfg_step_mismatch -> fmx-tv rejected (rc=1, FAIL)")

        # 7. Live fmx-tv-v3 `--mode=core-ir` checks on enum_match + test_exhaustive_match_and_catch + 2 negative mutations
        v3_core_targets = (
            ("enum_match", REPO_ROOT / "examples" / "enum_match.fmx"),
            (
                "test_exhaustive_match_and_catch",
                REPO_ROOT / "bootstrap" / "stage1" / "tests" / "test_exhaustive_match_and_catch.fmx",
            ),
        )
        v3_core_witnesses: dict[str, dict[str, Any]] = {}
        for cname, csrc in v3_core_targets:
            cjson = work / f"{cname}.core_ir.json"
            subprocess.run(
                [str(stage1_bin), "emit-tv", "--mode=core-ir", str(csrc), str(cjson)],
                cwd=REPO_ROOT,
                check=True,
            )
            cw = json.loads(cjson.read_text(encoding="utf-8"))
            validate_v3_core_ir_witness(cw)
            rc_ci, verdict_ci, raw_ci = run_fmx_tv_check(lake_bin, formal_dir, cjson)
            if rc_ci != 0 or verdict_ci.get("status") != "PASS":
                raise RuntimeError(f"POSITIVE v3 CORE-IR TV CHECK FAILED for {cname} (rc={rc_ci}): {raw_ci}")
            print(f"[PASS] {cname} (fmx-tv-v3/core-ir) -> fmx-tv PASS")
            v3_core_witnesses[cname] = cw

        neg_v3_core_exh = copy.deepcopy(v3_core_witnesses["enum_match"])
        if not mutate_v3_core_ir_nonexhaustive(neg_v3_core_exh):
            raise RuntimeError("Failed to mutate v3 core-ir witness (match_enum not found)")
        neg_v3_core_exh_path = work / "neg_v3_core_ir_nonexhaustive.json"
        neg_v3_core_exh_path.write_text(json.dumps(neg_v3_core_exh) + "\n", encoding="utf-8")
        rc_ne, verdict_ne, raw_ne = run_fmx_tv_check(lake_bin, formal_dir, neg_v3_core_exh_path)
        if rc_ne != 1 or verdict_ne.get("status") != "FAIL":
            raise RuntimeError(
                f"NEGATIVE v3 CORE-IR NONEXHAUSTIVE CHECK UNEXPECTEDLY PASSED (rc={rc_ne}): {raw_ne}"
            )
        print("[PASS] negative_v3_core_ir_nonexhaustive -> fmx-tv rejected (rc=1, FAIL)")

        neg_v3_core_err = copy.deepcopy(v3_core_witnesses["test_exhaustive_match_and_catch"])
        if not mutate_v3_core_ir_errdefer_skipped(neg_v3_core_err):
            raise RuntimeError("Failed to mutate v3 core-ir witness (try_catch not found)")
        neg_v3_core_err_path = work / "neg_v3_core_ir_errdefer_skipped.json"
        neg_v3_core_err_path.write_text(json.dumps(neg_v3_core_err) + "\n", encoding="utf-8")
        rc_ner, verdict_ner, raw_ner = run_fmx_tv_check(lake_bin, formal_dir, neg_v3_core_err_path)
        if rc_ner != 1 or verdict_ner.get("status") != "FAIL":
            raise RuntimeError(
                f"NEGATIVE v3 CORE-IR ERRDEFER CHECK UNEXPECTEDLY PASSED (rc={rc_ner}): {raw_ner}"
            )
        print("[PASS] negative_v3_core_ir_errdefer_skipped -> fmx-tv rejected (rc=1, FAIL)")

        # 8. Live fmx-tv-v3 `--mode=c23-refinement` checks on stress cases 17 & 18 + 3 negative mutations
        v3_c23_targets = (
            ("17_lz4_cursor_bce_wildcopy", REPO_ROOT / "tests" / "stress" / "17_lz4_cursor_bce_wildcopy.fmx"),
            ("18_hir_cfg_dataflow", REPO_ROOT / "tests" / "stress" / "18_hir_cfg_dataflow.fmx"),
        )
        v3_c23_witnesses: dict[str, dict[str, Any]] = {}
        for cname, csrc in v3_c23_targets:
            cjson = work / f"{cname}.c23_refinement.json"
            subprocess.run(
                [str(stage1_bin), "emit-tv", "--mode=c23-refinement", str(csrc), str(cjson)],
                cwd=REPO_ROOT,
                check=True,
            )
            cw = json.loads(cjson.read_text(encoding="utf-8"))
            if "-fwrapv" not in (cw.get("compilerFlags") or []):
                subprocess.run(
                    [str(stage1_bin), "emit-tv", "--mode=c23-refinement", "--wrapv", str(csrc), str(cjson)],
                    cwd=REPO_ROOT,
                    check=True,
                )
                cw = json.loads(cjson.read_text(encoding="utf-8"))
            validate_v3_c23_refinement_witness(cw)
            rc_c23, verdict_c23, raw_c23 = run_fmx_tv_check(lake_bin, formal_dir, cjson)
            if rc_c23 != 0 or verdict_c23.get("status") != "PASS":
                raise RuntimeError(
                    f"POSITIVE v3 C23-REFINEMENT TV CHECK FAILED for {cname} (rc={rc_c23}): {raw_c23}"
                )
            print(f"[PASS] {cname} (fmx-tv-v3/c23-refinement) -> fmx-tv PASS")
            v3_c23_witnesses[cname] = cw

        v3_c23_neg_cases = (
            ("negative_v3_c23_missing_wrapv", "17_lz4_cursor_bce_wildcopy", mutate_v3_c23_missing_wrapv),
            ("negative_v3_c23_unaligned_deref", "17_lz4_cursor_bce_wildcopy", mutate_v3_c23_unaligned_deref),
            ("negative_v3_c23_dangling_escape", "18_hir_cfg_dataflow", mutate_v3_c23_dangling_escape),
        )
        for neg_name, base_name, mutator in v3_c23_neg_cases:
            neg_w = copy.deepcopy(v3_c23_witnesses[base_name])
            if not mutator(neg_w):
                raise RuntimeError(f"Failed to apply {neg_name} mutation on {base_name}")
            neg_path = work / f"{neg_name}.json"
            neg_path.write_text(json.dumps(neg_w) + "\n", encoding="utf-8")
            rc_neg, verdict_neg, raw_neg = run_fmx_tv_check(lake_bin, formal_dir, neg_path)
            if rc_neg == 0 or verdict_neg.get("status") != "FAIL":
                raise RuntimeError(
                    f"NEGATIVE v3 C23-REFINEMENT CHECK ({neg_name}) UNEXPECTEDLY PASSED (rc={rc_neg}): {raw_neg}"
                )
            print(f"[PASS] {neg_name} -> fmx-tv rejected (rc={rc_neg}, FAIL)")

        # 9. Live fmx-tv-v3 `--mode=flatten-audit` check on stress case 19 + 6 negative mutations
        v3_flat_src = REPO_ROOT / "tests" / "stress" / "19_flatten_zero_overhead.fmx"
        v3_flat_json = work / "19_flatten_zero_overhead.flatten_audit.json"
        subprocess.run(
            [str(stage1_bin), "emit-tv", "--mode=flatten-audit", str(v3_flat_src), str(v3_flat_json)],
            cwd=REPO_ROOT,
            check=True,
        )
        v3_flat_witness = json.loads(v3_flat_json.read_text(encoding="utf-8"))
        validate_v3_flatten_audit_witness(v3_flat_witness)
        if args.check_v2:
            rc_fl, verdict_fl, raw_fl = run_fmx_tv_check(lake_bin, formal_dir, v3_flat_json)
            if rc_fl != 0 or verdict_fl.get("status") != "PASS":
                raise RuntimeError(
                    f"POSITIVE v3 FLATTEN-AUDIT TV CHECK FAILED (rc={rc_fl}): {raw_fl}"
                )
            print("[PASS] 19_flatten_zero_overhead (fmx-tv-v3/flatten-audit) -> fmx-tv PASS")

            v3_flat_neg_cases = (
                ("negative_v3_flatten_escape_arg", mutate_v3_flatten_escape_arg),
                ("negative_v3_flatten_aliasing_false", mutate_v3_flatten_aliasing_false),
                ("negative_v3_flatten_indirect_call", mutate_v3_flatten_indirect_call),
                ("negative_v3_flatten_top_interval", mutate_v3_flatten_top_interval),
                ("negative_v3_flatten_effect_mask", mutate_v3_flatten_effect_mask),
                ("negative_v3_flatten_residual_assert", mutate_v3_flatten_residual_assert),
            )
            for neg_name, mutator in v3_flat_neg_cases:
                neg_w = copy.deepcopy(v3_flat_witness)
                if not mutator(neg_w):
                    raise RuntimeError(f"Failed to apply {neg_name} mutation on 19_flatten_zero_overhead")
                neg_path = work / f"{neg_name}.json"
                neg_path.write_text(json.dumps(neg_w) + "\n", encoding="utf-8")
                rc_neg, verdict_neg, raw_neg = run_fmx_tv_check(lake_bin, formal_dir, neg_path)
                if rc_neg == 0 or verdict_neg.get("status") != "FAIL":
                    raise RuntimeError(
                        f"NEGATIVE v3 FLATTEN-AUDIT CHECK ({neg_name}) UNEXPECTEDLY PASSED (rc={rc_neg}): {raw_neg}"
                    )
                print(f"[PASS] {neg_name} -> fmx-tv rejected (rc={rc_neg}, FAIL)")

            if fmx_tv_supports_source_crosscheck(lake_bin, formal_dir):
                run_source_crosscheck_suite(
                    lake_bin,
                    formal_dir,
                    stage1_bin,
                    work,
                    v3_flat_src,
                    v3_flat_json,
                    "flatten_sum_guarded",
                )
            else:
                print(
                    "[INFO] fmx-tv --help does not advertise --source; "
                    "skipping --source/--c-out cross-check hook for pinned formal SHA"
                )
        else:
            print("[PASS] 19_flatten_zero_overhead (fmx-tv-v3/flatten-audit) -> structural validation PASS")

        # 10. Live fmx-tv-v3 backend witnesses (`native-ret-slot`, `closure-effect-scope`, `subk-bce`)
        backend_v3_cases: tuple[tuple[str, str, str, Any, str], ...] = (
            (
                "v3_native_ret_slot_chained",
                "native-ret-slot",
                (
                    "struct Triple { a: i64, b: i64, c: i64 }\n"
                    "fn make_t(x: i64) -> Triple { return Triple.{ a: x, b: x + 1, c: x + 2 }; }\n"
                    "fn add_t(p: Triple, q: Triple) -> i64 { return p.a + q.a; }\n"
                    "fn main() -> i32 { return add_t(make_t(1), make_t(10)) as i32; }\n"
                ),
                validate_v3_native_ret_slot_witness,
                "native_ret_slot",
            ),
            (
                "v3_closure_effect_scope_isolated",
                "closure-effect-scope",
                (
                    "enum MyErr { Bad }\n"
                    "fn helper(x: i64) -> i64 ! MyErr { return x; }\n"
                    "fn main() -> i64 {\n"
                    "    let step = fn(v: i64) -> i64 ! MyErr => helper(v)? + 1;\n"
                    "    return step(41) catch 0;\n"
                    "}\n"
                ),
                validate_v3_closure_effect_scope_witness,
                "closure_effect_scope",
            ),
            (
                "v3_subk_bce_and_vsetvl_u64",
                "subk-bce",
                (
                    "fn scan_win(in buf: Slice[u8]) -> u64 using (Simd) {\n"
                    "    if buf.len < 8 { return 0; }\n"
                    "    var off: usize = 0;\n"
                    "    var acc: u64 = 0;\n"
                    "    while off <= buf.len - 8 {\n"
                    "        acc += buf[off] as u64;\n"
                    "        off += vsetvl(8u64);\n"
                    "    }\n"
                    "    return acc;\n"
                    "}\n"
                ),
                validate_v3_subk_bce_witness,
                "subk_bce",
            ),
        )
        backend_v3_witnesses: dict[str, dict[str, Any]] = {}
        for bname, bmode, bsrc, bvalidator, bkey in backend_v3_cases:
            bfmx = work / f"{bname}.fmx"
            bjson = work / f"{bname}.json"
            bfmx.write_text(bsrc, encoding="utf-8")
            subprocess.run(
                [str(stage1_bin), "emit-tv", f"--mode={bmode}", str(bfmx), str(bjson)],
                cwd=REPO_ROOT,
                check=True,
            )
            bw = json.loads(bjson.read_text(encoding="utf-8"))
            bvalidator(bw)
            backend_v3_witnesses[bkey] = bw
            if args.check_v2:
                rc_b, verdict_b, raw_b = run_fmx_tv_check(lake_bin, formal_dir, bjson)
                if rc_b != 0 or verdict_b.get("status") != "PASS":
                    raise RuntimeError(
                        f"POSITIVE v3 {bmode.upper()} TV CHECK FAILED (rc={rc_b}): {raw_b}"
                    )
                print(f"[PASS] {bname} (fmx-tv-v3/{bmode}) -> fmx-tv PASS")
            else:
                print(f"[PASS] {bname} (fmx-tv-v3/{bmode}) -> structural validation PASS")

        backend_neg_cases = (
            (
                "negative_v3_native_ret_slot_restore_overlap",
                "native_ret_slot",
                mutate_v3_native_ret_slot_restore_overlap,
                validate_v3_native_ret_slot_witness,
            ),
            (
                "negative_v3_closure_effect_boundary",
                "closure_effect_scope",
                mutate_v3_closure_effect_boundary,
                validate_v3_closure_effect_scope_witness,
            ),
            (
                "negative_v3_subk_underflow_guard",
                "subk_bce",
                mutate_v3_subk_underflow_guard,
                validate_v3_subk_bce_witness,
            ),
        )
        for neg_name, bkey, mutator, bvalidator in backend_neg_cases:
            neg_w = copy.deepcopy(backend_v3_witnesses[bkey])
            if not mutator(neg_w):
                raise RuntimeError(f"Failed to apply {neg_name} mutation on {bkey}")
            rejected_struct = False
            try:
                bvalidator(neg_w)
            except (RuntimeError, TypeError):
                rejected_struct = True
            if not rejected_struct:
                raise RuntimeError(f"Structural validator unexpectedly accepted {neg_name}")
            if args.check_v2:
                neg_path = work / f"{neg_name}.json"
                neg_path.write_text(json.dumps(neg_w) + "\n", encoding="utf-8")
                rc_neg, verdict_neg, raw_neg = run_fmx_tv_check(lake_bin, formal_dir, neg_path)
                if rc_neg == 0 or verdict_neg.get("status") != "FAIL":
                    raise RuntimeError(
                        f"NEGATIVE v3 {bkey.upper()} CHECK ({neg_name}) UNEXPECTEDLY PASSED "
                        f"(rc={rc_neg}): {raw_neg}"
                    )
                print(f"[PASS] {neg_name} -> structural + fmx-tv rejected (rc={rc_neg}, FAIL)")
            else:
                print(f"[PASS] {neg_name} -> structural validator rejected")

    v2_count = len(V2_DROP_CORPUS) + len(V2_BCE_CORPUS) + 1
    v2_note = (
        f" + {v2_count}/{v2_count} v2 witnesses verified & 2/2 v2 negative mutations rejected"
        if args.check_v2
        else f" + {v2_count}/{v2_count} v2 witnesses structurally validated"
    )
    v3_note = (
        "9/9 live v3 (cfg, core-ir, c23-refinement, flatten-audit, native-ret-slot, closure-effect-scope & subk-bce) witnesses verified & 16/16 v3 negative mutations rejected."
        if args.check_v2
        else "5/5 live v3 (cfg, core-ir & c23-refinement) + 4/4 structural v3 witnesses verified & 10/10 v3 negative mutations rejected."
    )
    print(
        f"TRANSLATION VALIDATION GATE PASSED: {len(CORPUS)}/{len(CORPUS)} positive v1 witnesses verified + "
        f"2/2 negative v1 mutations rejected{v2_note} + "
        f"{v3_note}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
