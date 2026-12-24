#!/usr/bin/env python3
"""Verify runnable Fermix code blocks embedded in onboarding documentation.

Extracts fenced ```fermix blocks from README.md, README.zh-CN.md, and
docs/getting-started/quickstart.md and type-checks each block with the
Stage-1 `fermix check` command.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOCUMENTS: tuple[str, ...] = (
    "README.md",
    "README.zh-CN.md",
    "docs/getting-started/quickstart.md",
)
FENCED_FERMIX_BLOCK_RE = re.compile(
    r"^[ \t]*```fermix[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*\r?$",
    re.MULTILINE | re.DOTALL,
)


def extract_fermix_blocks(markdown_text: str) -> list[str]:
    """Return the bodies of all fenced `fermix` code blocks in document order."""
    return [match.group(1) for match in FENCED_FERMIX_BLOCK_RE.finditer(markdown_text)]


def detect_c23_std_flag(cc: str) -> str:
    """Detect whether `cc` accepts `-std=c23` or falls back to `-std=c2x` (e.g. GCC 13 / Clang 17)."""
    for flag in ("-std=c23", "-std=c2x"):
        proc = subprocess.run(
            [cc, flag, "-x", "c", "-fsyntax-only", "-"],
            input="int main(void) { return 0; }\n",
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return flag
    raise RuntimeError(f"Compiler {cc} supports neither -std=c23 nor -std=c2x")


def _stage1_build_flags(std_flag: str = "-std=c23") -> list[str]:
    flags = [
        std_flag,
        "-O2",
        "-DFMX_SINGLE_THREADED",
        "-fno-asynchronous-unwind-tables",
        "-ffunction-sections",
        "-fdata-sections",
    ]
    if sys.platform == "darwin":
        flags.append("-Wl,-dead_strip")
    elif os.name != "nt":
        flags.append("-Wl,--gc-sections")
    return flags


def _c_compiler_candidates() -> list[str]:
    candidates: list[str] = []
    env_cc = os.environ.get("CC", "").strip()
    if env_cc:
        candidates.append(env_cc)
    candidates.extend(("gcc", "clang"))
    return candidates


def build_stage1_compiler(root: Path, build_dir: Path) -> Path:
    """Compile the C23 seed into a temporary Stage-1 `fermix` binary."""
    seed = root / "bootstrap" / "seed" / "fermix1.c"
    runtime_dir = root / "runtime"
    std_c = runtime_dir / "fermix_std.c"
    for required in (seed, std_c):
        if not required.is_file():
            raise RuntimeError(f"Missing required seed bootstrap input: {required}")

    exe = ".exe" if os.name == "nt" else ""
    output = build_dir / f"fermix1{exe}"
    failures: list[str] = []
    for candidate in _c_compiler_candidates():
        resolved = shutil.which(candidate)
        if resolved is None:
            continue
        try:
            std_flag = detect_c23_std_flag(resolved)
        except RuntimeError as exc:
            failures.append(f"{candidate}: {exc}")
            continue
        proc = subprocess.run(
            [
                resolved,
                *_stage1_build_flags(std_flag=std_flag),
                str(seed),
                str(std_c),
                f"-I{runtime_dir}",
                "-o",
                str(output),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return output
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        failures.append(f"{candidate}: {detail[0] if detail else f'exit {proc.returncode}'}")

    raise RuntimeError(
        "Unable to build the Stage-1 compiler from `bootstrap/seed/fermix1.c` "
        f"with any C23 compiler ({'; '.join(failures) or 'no CC/gcc/clang found'}). "
        "Pass `--compiler <path_to_fermix>` to reuse an existing binary."
    )


def resolve_compiler(explicit: Path | None, root: Path, build_dir: Path) -> Path:
    """Resolve the Stage-1 compiler from CLI, environment, or the C23 seed."""
    if explicit is not None:
        compiler = explicit.resolve()
        if not compiler.is_file():
            raise RuntimeError(f"Stage-1 compiler not found: {compiler}")
        return compiler
    for env_name in ("FERMIX_STAGE1_BIN", "FERMIX_BIN"):
        env_bin = os.environ.get(env_name, "").strip()
        if env_bin and Path(env_bin).is_file():
            return Path(env_bin).resolve()
    return build_stage1_compiler(root, build_dir)


def verify_documents(
    root: Path,
    compiler: Path,
    documents: Sequence[str] = DEFAULT_DOCUMENTS,
) -> tuple[int, list[str]]:
    """Type-check every fenced `fermix` block in the given documents.

    Returns the number of checked blocks and a list of human-readable failures.
    """
    errors: list[str] = []
    checked = 0
    with tempfile.TemporaryDirectory(prefix="fermix_doc_examples_") as tmp:
        work = Path(tmp)
        for rel in documents:
            doc_path = root / rel
            if not doc_path.is_file():
                errors.append(f"{rel}: documentation file not found")
                continue
            blocks = extract_fermix_blocks(doc_path.read_text(encoding="utf-8"))
            if not blocks:
                errors.append(f"{rel}: no fenced ```fermix code blocks found")
                continue
            stem = re.sub(r"[^A-Za-z0-9_]+", "_", doc_path.stem)
            for index, block in enumerate(blocks, start=1):
                checked += 1
                source = work / f"{stem}_{index}.fmx"
                source.write_text(block, encoding="utf-8")
                proc = subprocess.run(
                    [str(compiler), "check", str(source)],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    details = (proc.stdout + proc.stderr).strip()
                    errors.append(
                        f"{rel} block {index} failed `fermix check`:\n{details}"
                    )
    return checked, errors


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Extract and type-check fenced ```fermix code blocks from onboarding "
            "documentation with the Stage-1 compiler."
        )
    )
    parser.add_argument(
        "--compiler",
        "--stage1",
        dest="compiler",
        type=Path,
        default=None,
        help=(
            "Path to an existing Stage-1 fermix binary (defaults to "
            "FERMIX_STAGE1_BIN/FERMIX_BIN, then builds the C23 seed)."
        ),
    )
    parser.add_argument(
        "--doc",
        dest="documents",
        action="append",
        default=None,
        help="Document to verify, relative to repository root (repeatable).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    documents = tuple(args.documents) if args.documents else DEFAULT_DOCUMENTS
    try:
        with tempfile.TemporaryDirectory(prefix="fermix_examples_build_") as build_tmp:
            compiler = resolve_compiler(args.compiler, ROOT, Path(build_tmp))
            checked, errors = verify_documents(ROOT, compiler, documents)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if errors:
        print("DOCUMENTATION EXAMPLE CHECK FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"DOCUMENTATION EXAMPLE CHECK PASSED: {checked} fenced ```fermix block(s) "
        f"verified across {len(documents)} document(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
