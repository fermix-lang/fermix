#!/usr/bin/env python3
"""Build helper for the standalone pure-Fermix `fermix-fmt` tool.

Compiles the Stage-1 seed (or uses FERMIX_BIN) and emits/links the tool.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
SOURCE = TOOL_DIR / "fermix_fmt.fmx"


def find_c_compiler() -> tuple[str, str]:
    """Return (compiler_path, std_flag) where std_flag is -std=c23 or -std=c2x."""
    probe = "int main(void) { return 0; }\n"
    with tempfile.TemporaryDirectory(prefix="fermix_cc_probe_") as tmp:
        probe_c = Path(tmp) / "probe.c"
        probe_c.write_text(probe, encoding="utf-8")
        seen: set[str] = set()
        for candidate in (os.environ.get("CC"), "gcc", "clang", "cc"):
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            resolved = shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)
            if not resolved:
                continue
            for std in ("-std=c23", "-std=c2x"):
                proc = subprocess.run(
                    [resolved, std, "-fsyntax-only", str(probe_c)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode == 0:
                    return resolved, std
    raise RuntimeError("No C23/C2x compiler found (set CC or install gcc/clang)")


def build_stage1_compiler(work: Path, cc: str, std: str) -> Path:
    env_bin = os.environ.get("FERMIX_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    out = work / ("fermix1" + (".exe" if os.name == "nt" else ""))
    if out.is_file():
        return out
    subprocess.run(
        [
            cc,
            std,
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DFMX_SINGLE_THREADED",
            *(["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else []),
            str(SEED_C),
            str(RUNTIME_C),
            f"-I{RUNTIME_DIR}",
            "-o",
            str(out),
        ],
        cwd=REPO_ROOT,
        check=True,
    )
    return out


def build_tool(out_bin: Path, work: Path | None = None) -> Path:
    cc, std = find_c_compiler()
    tmp_ctx = None
    if work is None:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="fermix_fmt_build_")
        work = Path(tmp_ctx.name)
    try:
        compiler = build_stage1_compiler(work, cc, std)
        c_path = work / f"{out_bin.stem}.c"
        subprocess.run(
            [str(compiler), "emit", str(SOURCE), str(c_path)],
            cwd=REPO_ROOT,
            check=True,
        )
        out_bin.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                cc,
                std,
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-DFMX_SINGLE_THREADED",
                *(["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else []),
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                "-o",
                str(out_bin),
            ],
            cwd=REPO_ROOT,
            check=True,
        )
        return out_bin
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def main() -> int:
    parser = argparse.ArgumentParser(description="Build fermix-fmt from pure Fermix source")
    parser.add_argument("--out", type=Path, default=TOOL_DIR / "build" / "fermix-fmt")
    args = parser.parse_args()
    bin_path = build_tool(args.out)
    print(bin_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
