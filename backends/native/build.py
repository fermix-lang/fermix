#!/usr/bin/env python3
"""Deterministic builder for the pure-Fermix native backend binaries.

Builds:
  * `fermix-native`         (canonical direct ELF64 backend)
  * `fcore_to_x86_64`       (x86_64 SysV assembly backend, shares native_core)

The Stage-1 compiler is resolved in this order:
  1. `--stage1 <path>` / `FERMIX1` environment variable
  2. `fermix1` on PATH
  3. bootstrapped from `bootstrap/seed/fermix1.c` with the local C compiler

No Rust toolchain or external assembler/linker is required to build or run the
produced `fermix-native` executable.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NATIVE_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = ROOT / "runtime"
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
STD_C = RUNTIME_DIR / "fermix_std.c"

FINAL_SRC = NATIVE_DIR / "fermix_native.fmx"
N1_SRC = NATIVE_DIR / "fcore_to_x86_64.fmx"
DEFAULT_OUT = NATIVE_DIR / "fermix-native"
DEFAULT_N1_OUT = NATIVE_DIR / "fcore_to_x86_64"


def _cc_candidates() -> list[str]:
    out: list[str] = []
    env_cc = os.environ.get("CC")
    if env_cc:
        out.append(env_cc)
    for cand in ("gcc", "clang", "zig"):
        if shutil.which(cand) and cand not in out:
            out.append(cand)
    return out


def find_cc() -> str:
    cands = _cc_candidates()
    if not cands:
        raise RuntimeError("No C compiler (CC/clang/gcc) found on PATH")
    return cands[0]


WIN_STACK_BYTES = 16 * 1024 * 1024


def _exe_path(path: Path) -> Path:
    if os.name == "nt" and path.suffix.lower() != ".exe":
        return path.with_name(path.name + ".exe")
    return path


def _windows_cc_flags(cc: str, args: list[str]) -> tuple[list[str], list[str]]:
    """Return (prefix_flags, suffix_flags) for Windows MSVC-target toolchains.

    Returns empty lists on non-Windows hosts so Linux/POSIX commands stay untouched.
    """
    if os.name != "nt":
        return [], []
    stem = Path(cc).stem.lower()
    is_clang_cl = stem == "clang-cl"
    is_clang_or_zig = (stem.startswith("clang") and not is_clang_cl) or stem == "zig"
    if not (is_clang_cl or is_clang_or_zig):
        return [], []
    has_c_input = any(a.lower().endswith(".c") for a in args)
    is_linking = not any(a in ("-c", "-E", "-S", "/c", "/E", "/P") for a in args)
    prefix: list[str] = []
    suffix: list[str] = []
    if has_c_input:
        if "-D_CRT_SECURE_NO_WARNINGS" not in args and "/D_CRT_SECURE_NO_WARNINGS" not in args:
            prefix.append("/D_CRT_SECURE_NO_WARNINGS" if is_clang_cl else "-D_CRT_SECURE_NO_WARNINGS")
        # Place after args so it overrides -Wall (which re-enables -Wparentheses-equality).
        if "-Wno-parentheses-equality" not in args:
            suffix.append("-Wno-parentheses-equality")
    if is_linking:
        if is_clang_cl:
            suffix.extend(["/link", f"/STACK:{WIN_STACK_BYTES}"])
        else:
            prefix.append(f"-Wl,/stack:{WIN_STACK_BYTES}")
    return prefix, suffix


def _run_cc(cc: str, args: list[str], *, cwd: Path = ROOT) -> None:
    win_prefix, win_suffix = _windows_cc_flags(cc, args)
    cmd = [cc, "-std=c23", *win_prefix, *args, *win_suffix]
    proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=False)
    if proc.returncode == 0:
        return
    stderr = proc.stderr
    # GCC 13 only accepts -std=c2x; gracefully fall back for host toolchains
    # without breaking C23-capable clang/gcc installations.
    if "c23" in stderr and ("unrecognized command-line option" in stderr or "invalid argument" in stderr):
        cmd2 = [cc, "-std=c2x", *win_prefix, *args, *win_suffix]
        proc2 = subprocess.run(cmd2, cwd=cwd, text=True, capture_output=True, check=False)
        if proc2.returncode == 0:
            return
        raise RuntimeError(
            "C compiler failed:\n" + " ".join(cmd2) + f"\nSTDOUT:\n{proc2.stdout}\nSTDERR:\n{proc2.stderr}"
        )
    raise RuntimeError("C compiler failed:\n" + " ".join(cmd) + f"\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


def build_stage1(cc: str | None = None, out: Path | None = None) -> Path:
    cc_bin = cc or find_cc()
    if out is None:
        tmp = Path(tempfile.mkdtemp(prefix="fermix_native_stage1_"))
        out = tmp / ("stage1.exe" if os.name == "nt" else "stage1")
    out = _exe_path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    _run_cc(
        cc_bin,
        [
            "-O2",
            "-fno-asynchronous-unwind-tables",
            "-ffunction-sections",
            "-fdata-sections",
            "-Wall",
            "-Wextra",
            "-Werror",
            str(SEED_C),
            str(STD_C),
            f"-I{RUNTIME_DIR}",
            *([] if os.name == "nt" else ["-pthread"]),
            "-o",
            str(out),
        ],
    )
    return out


def resolve_stage1(explicit: str | None = None, cc: str | None = None, work: Path | None = None) -> Path:
    cand = (
        explicit
        or os.environ.get("FERMIX1_BIN")
        or os.environ.get("FERMIX_STAGE1_BIN")
        or os.environ.get("FERMIX1")
        or shutil.which("fermix1")
    )
    if cand and Path(cand).is_file():
        return Path(cand)
    if work is not None:
        name = "fermix1_stage1.exe" if os.name == "nt" else "fermix1_stage1"
        return build_stage1(cc=cc, out=work / name)
    return build_stage1(cc=cc)


def _stage_emit_arg(path: Path) -> str:
    """Use a repo-relative ASCII path on Windows when possible (narrow ACP fopen)."""
    if os.name == "nt":
        try:
            return path.resolve().relative_to(ROOT.resolve()).as_posix()
        except ValueError:
            pass
    return str(path)


def emit_and_build(
    stage1: Path,
    fmx_src: Path,
    out_bin: Path,
    *,
    cc: str | None = None,
    work: Path | None = None,
    opt_flag: str = "-O2",
) -> Path:
    cc_bin = cc or find_cc()
    out_bin = _exe_path(out_bin)
    autodir = None
    if work is None:
        autodir = tempfile.TemporaryDirectory(prefix="fermix_native_build_")
        work = Path(autodir.name)
    win_rel_c: Path | None = None
    try:
        out_c = work / (out_bin.name + ".c")
        if os.name == "nt":
            # Stage a relative ASCII output file under ROOT so fermix1's narrow
            # fopen succeeds even when %TEMP% or the repo root has non-ASCII chars.
            win_rel_c = ROOT / f"_tmp_fmx_emit_{os.getpid()}_{uuid.uuid4().hex[:8]}.c"
            emit_src = _stage_emit_arg(fmx_src)
            emit_dst = win_rel_c.name
        else:
            emit_src = str(fmx_src)
            emit_dst = str(out_c)
        proc = subprocess.run(
            [str(stage1), "emit", emit_src, emit_dst],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"stage1 emit failed for {fmx_src}:\n{proc.stdout}\n{proc.stderr}")
        if win_rel_c is not None:
            out_c.write_bytes(win_rel_c.read_bytes())
        out_bin.parent.mkdir(parents=True, exist_ok=True)
        _run_cc(
            cc_bin,
            [
                opt_flag,
                "-Wall",
                "-Wextra",
                "-Werror",
                str(out_c),
                str(STD_C),
                f"-I{RUNTIME_DIR}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(out_bin),
            ],
        )
        return out_bin
    finally:
        if win_rel_c is not None and win_rel_c.exists():
            win_rel_c.unlink()
        if autodir is not None:
            autodir.cleanup()


def resolve_native_bin(
    env_var: str,
    stage1: Path,
    fmx_src: Path,
    out_bin: Path,
    *,
    cc: str | None = None,
    work: Path | None = None,
    opt_flag: str = "-O2",
) -> Path:
    """Reuse a pre-built native backend binary from `env_var` when present, else build it."""
    cand = os.environ.get(env_var)
    if cand and Path(cand).is_file():
        return Path(cand)
    return emit_and_build(stage1, fmx_src, out_bin, cc=cc, work=work, opt_flag=opt_flag)


def build_native_tools(
    *,
    stage1: Path | None = None,
    cc: str | None = None,
    out: Path | None = None,
    n1_out: Path | None = None,
    build_n1: bool = True,
) -> dict[str, Path]:
    cc_bin = cc or find_cc()
    workspace_ctx = None
    if stage1 is None:
        workspace_ctx = tempfile.TemporaryDirectory(prefix="fermix_native_tools_")
        work = Path(workspace_ctx.name)
        stage1 = resolve_stage1(cc=cc_bin, work=work)
    else:
        workspace_ctx = tempfile.TemporaryDirectory(prefix="fermix_native_tools_")
        work = Path(workspace_ctx.name)
    try:
        native_out = out or DEFAULT_OUT
        result = {
            "fermix-native": emit_and_build(stage1, FINAL_SRC, native_out, cc=cc_bin, work=work),
        }
        if build_n1:
            n1_path = n1_out or DEFAULT_N1_OUT
            result["fcore_to_x86_64"] = emit_and_build(stage1, N1_SRC, n1_path, cc=cc_bin, work=work)
        return result
    finally:
        if workspace_ctx is not None:
            workspace_ctx.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build pure-Fermix native backend binaries")
    parser.add_argument("--stage1", help="Path to the Stage-1 fermix compiler")
    parser.add_argument("--cc", help="C compiler used to build the backend host binaries")
    parser.add_argument("--out", help="Output path for fermix-native")
    parser.add_argument("--n1-out", help="Output path for fcore_to_x86_64")
    parser.add_argument("--skip-n1", action="store_true", help="Only build fermix-native")
    args = parser.parse_args(argv)
    result = build_native_tools(
        stage1=Path(args.stage1) if args.stage1 else None,
        cc=args.cc,
        out=Path(args.out) if args.out else None,
        n1_out=Path(args.n1_out) if args.n1_out else None,
        build_n1=not args.skip_n1,
    )
    for name, path in result.items():
        print(f"built {name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
