#!/usr/bin/env python3
"""Build script for the standalone pure-Fermix `fermix-pkg` binary (#264).

Compiles the freestanding core (`fermix_pkg_core.fmx`) and hosted CLI
(`fermix_pkg.fmx`) via Stage-1 `fermix1` + C23 (`-std=c23 -Werror`),
keeping the core `fermix1` compiler completely untouched.
"""

from __future__ import annotations

import argparse
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parent.parent
CORE_SRC = TOOL_DIR / "fermix_pkg_core.fmx"
CLI_SRC = TOOL_DIR / "fermix_pkg.fmx"
RUNTIME_C = REPO_ROOT / "runtime" / "fermix_std.c"


def find_fermix1(explicit: str | None, *, seed_dir: Path | None = None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    for env_key in ("FERMIX_BIN", "FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        env_bin = os.environ.get(env_key)
        if env_bin:
            candidates.append(Path(env_bin))
    candidates.extend([
        REPO_ROOT / "build" / "fermix1",
        REPO_ROOT / "fermix1",
    ])
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    seed_c = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
    if seed_c.is_file() and RUNTIME_C.is_file():
        cc = find_cc(None)
        if seed_dir is None:
            owned_dir = Path(tempfile.mkdtemp(prefix="fermix_pkg_seed_"))
            atexit.register(shutil.rmtree, owned_dir, True)
            target_dir = owned_dir
        else:
            target_dir = seed_dir
        out_bin = target_dir / "fermix1"
        run([
            cc, "-std=c23", "-O2",
            f"-I{REPO_ROOT / 'runtime'}",
            str(seed_c), str(RUNTIME_C),
            "-o", str(out_bin),
        ])
        if out_bin.is_file() and os.access(out_bin, os.X_OK):
            return out_bin
    raise SystemExit(
        "error: could not locate Stage-1 compiler `fermix1` "
        "(pass --fermix1 or set FERMIX_BIN)"
    )


def find_cc(explicit: str | None) -> str:
    if explicit:
        return explicit
    if os.environ.get("CC"):
        return os.environ["CC"]
    for cand in ("gcc", "clang", "cc"):
        if shutil.which(cand):
            return cand
    raise SystemExit("error: no C23 compiler found (tried gcc, clang, cc)")


def run(cmd: list[str], cwd: Path | None = None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        sys.stderr.write(f"command failed ({proc.returncode}): {' '.join(cmd)}\n")
        if proc.stdout:
            sys.stderr.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        raise SystemExit(proc.returncode)


def build_fermix_pkg(
    output: Path,
    fermix1: Path,
    cc: str,
    sanitize: bool = False,
    check_freestanding: bool = True,
) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fermix_pkg_build_") as tmp:
        tmp_dir = Path(tmp)

        # 1. Verify freestanding core builds cleanly under --profile=freestanding -ffreestanding
        if check_freestanding:
            core_fs_c = tmp_dir / "fermix_pkg_core_fs.c"
            core_fs_o = tmp_dir / "fermix_pkg_core_fs.o"
            run([str(fermix1), "emit", "--profile=freestanding", str(CORE_SRC), str(core_fs_c)])
            run([
                cc, "-std=c23", "-ffreestanding", "-O2",
                "-Wall", "-Wextra", "-Werror",
                "-c", str(core_fs_c), "-o", str(core_fs_o),
            ])

        # 2. Emit hosted C23 for core + CLI and link with runtime/fermix_std.c
        core_c = tmp_dir / "fermix_pkg_core.c"
        core_o = tmp_dir / "fermix_pkg_core.o"
        cli_c = tmp_dir / "fermix_pkg.c"

        run([str(fermix1), "emit", str(CORE_SRC), str(core_c)])
        run([str(fermix1), "emit", str(CLI_SRC), str(cli_c)])

        common_flags = [
            "-std=c23", "-O2",
            "-Wall", "-Wextra", "-Werror",
            "-Wno-unused-function", "-Wno-unused-parameter",
        ]
        if os.name == "nt":
            common_flags.append("-D_CRT_SECURE_NO_WARNINGS")
        if sanitize:
            common_flags.append("-fsanitize=address,undefined")

        run([cc, *common_flags, "-c", str(core_c), "-o", str(core_o)])
        run([
            cc, *common_flags,
            f"-I{REPO_ROOT / 'runtime'}",
            "-DFMX_SINGLE_THREADED",
            str(core_o), str(cli_c), str(RUNTIME_C),
            "-o", str(output),
        ])
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standalone pure-Fermix fermix-pkg")
    parser.add_argument(
        "-o", "--output",
        type=Path,
        default=TOOL_DIR / "build" / "fermix-pkg",
        help="Output binary path",
    )
    parser.add_argument("--fermix1", default=None, help="Path to Stage-1 fermix1 binary")
    parser.add_argument("--cc", default=None, help="C23 compiler (default: gcc/clang)")
    parser.add_argument("--sanitize", action="store_true", help="Enable ASan + UBSan")
    parser.add_argument(
        "--skip-freestanding-check",
        action="store_true",
        help="Skip standalone -ffreestanding verification of fermix_pkg_core.fmx",
    )
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="fermix_pkg_seed_") as seed_tmp:
        fermix1 = find_fermix1(args.fermix1, seed_dir=Path(seed_tmp))
        cc = find_cc(args.cc)
        out = build_fermix_pkg(
            output=args.output,
            fermix1=fermix1,
            cc=cc,
            sanitize=args.sanitize,
            check_freestanding=not args.skip_freestanding_check,
        )
    print(f"built {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
