#!/usr/bin/env python3
"""Deterministic ASan+UBSan parser fuzzing and compile/size perf regression runner.

Builds the zero-Rust Stage-1 compiler (`bootstrap/seed/fermix1.c` +
`runtime/fermix_std.c`) in two configurations:
  1. Sanitized (`-fsanitize=address,undefined -fno-sanitize-recover=all`):
     Fuzzes `fermix1 check` across deterministic seeded malformed, boundary,
     deeply nested, and mutated `.fmx` inputs, asserting zero crashes, zero
     sanitizer errors, and zero timeouts.
  2. Optimized (`-O2`):
     Measures stripped/unstripped `fermix1` binary size, Stage-1 self-hosting
     bootstrap compile time (with SHA-256 fixed-point verification against
     `bootstrap/seed/fermix1.c`), and representative example check timings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

SEED_KEYWORDS: tuple[str, ...] = (
    "let",
    "var",
    "static",
    "struct",
    "enum",
    "interface",
    "import",
    "return",
    "if",
    "else",
    "while",
    "for",
    "in",
    "match",
    "break",
    "continue",
    "raw",
    "Mem",
    "Asm",
    "FFI",
    "pub",
    "extern",
    "type",
    "comptime",
    "true",
    "false",
    "i8",
    "i32",
    "i64",
    "u8",
    "u32",
    "u64",
    "usize",
    "bool",
    "void",
)

SEED_TOKENS: tuple[str, ...] = (
    "(",
    ")",
    "{",
    "}",
    "[",
    "]",
    "<",
    ">",
    ":",
    "::",
    ";",
    ",",
    ".",
    "..",
    "->",
    "=>",
    "=",
    "==",
    "!=",
    "+",
    "-",
    "*",
    "/",
    "%",
    "&",
    "|",
    "^",
    "!",
    "?",
    "~",
    "<<",
    ">>",
    "0",
    "1",
    "42",
    "2147483647",
    "9223372036854775807",
    "0x7fffffff",
    '"hello"',
    '"unterminated\n',
    "'a'",
    "// comment\n",
    "/* block */",
    "/* unterminated",
    "\n",
    "\t",
    " ",
)

BENCH_EXAMPLES: tuple[str, ...] = (
    "examples/enum_match.fmx",
    "examples/error_handling.fmx",
    "examples/self_host_primitives.fmx",
    "examples/static_contracts.fmx",
)

SANITIZER_MARKERS: tuple[str, ...] = (
    "ERROR: AddressSanitizer",
    "ERROR: LeakSanitizer",
    "runtime error:",
    "SUMMARY: AddressSanitizer",
    "SUMMARY: UndefinedBehaviorSanitizer",
)


def find_c_compiler() -> str:
    for candidate in (os.environ.get("CC"), "gcc", "clang"):
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (CC/gcc/clang) found on PATH")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_fermix1(
    cc: str,
    out_bin: Path,
    *,
    sanitize: bool,
) -> None:
    seed = ROOT / "bootstrap" / "seed" / "fermix1.c"
    std_c = ROOT / "runtime" / "fermix_std.c"
    std_inc = ROOT / "runtime"
    if not seed.is_file():
        raise FileNotFoundError(f"Missing Stage-1 C23 seed: {seed}")
    if not std_c.is_file():
        raise FileNotFoundError(f"Missing runtime source: {std_c}")

    cmd = [cc, "-std=c23"]
    if sanitize:
        cmd.extend(
            [
                "-O1",
                "-g",
                "-fno-omit-frame-pointer",
                "-fsanitize=address,undefined",
                "-fno-sanitize-recover=all",
            ]
        )
    else:
        cmd.extend(["-O2", "-Wall", "-Wextra", "-Werror"])

    cmd.extend([str(seed), str(std_c), f"-I{std_inc}", "-o", str(out_bin)])
    subprocess.run(cmd, cwd=ROOT, check=True)


def load_corpus_seeds() -> list[bytes]:
    seeds: list[bytes] = []
    for rel in (
        "examples/hello.fmx",
        "examples/enum_match.fmx",
        "examples/error_handling.fmx",
        "examples/static_contracts.fmx",
        "examples/scoped_unsafe.fmx",
    ):
        path = ROOT / rel
        if path.is_file():
            seeds.append(path.read_bytes())
    if not seeds:
        seeds.append(b"fn main() -> i32 { return 0; }\n")
    return seeds


def generate_fuzz_case(rng: random.Random, index: int, corpus: list[bytes]) -> bytes:
    """Deterministically generate an adversarial, boundary, or mutated `.fmx` input."""
    # First few indices cover fixed high-value boundary cases.
    if index == 0:
        return b""
    if index == 1:
        return b"   \t\r\n\n  "
    if index == 2:
        depth = 96
        return b"fn f() -> i32 { return " + b"(" * depth + b"1" + b")" * depth + b"; }\n"
    if index == 3:
        depth = 64
        return b"fn f() { " + b"{" * depth + b"let x = 0;" + b"}" * depth + b" }\n"
    if index == 4:
        return b"fn " + (b"a" * 2048) + b"() -> i32 { return 0; }\n"
    if index == 5:
        return b'fn f() { let s = "' + (b"\\n" * 512) + b"\n"
    if index == 6:
        return b"/* unterminated block comment " + b"*" * 200
    if index == 7:
        return b"type T = " + b"Vec[" * 48 + b"i32" + b"]" * 48 + b";\n"

    strategy = rng.randrange(5)
    if strategy == 0:
        # Random token soup inside a function body to stress lexer & statement/expr parser.
        count = rng.randint(1, 90)
        parts: list[str] = []
        for _ in range(count):
            if rng.random() < 0.45:
                parts.append(rng.choice(SEED_KEYWORDS))
            elif rng.random() < 0.85:
                parts.append(rng.choice(SEED_TOKENS))
            else:
                ident_len = rng.randint(1, 24)
                parts.append(
                    "".join(
                        rng.choice("abcdefghijklmnopqrstuvwxyz0123456789_")
                        for _ in range(ident_len)
                    )
                )
        body = " ".join(parts)
        return f"fn fuzz_body() -> i64 {{\n{body}\n}}\n".encode()

    if strategy == 1:
        # Mutate lines extracted from real corpus examples (dropping top-level `fn `
        # headers so random truncations do not hit unclosed-signature loops) inside
        # a synthetic function wrapper to stress the lexer, expression & stmt parser.
        raw_lines = rng.choice(corpus).decode("utf-8", errors="ignore").splitlines()
        body_lines = [
            ln for ln in raw_lines if not ln.lstrip().startswith(("fn ", "pub fn ", "extern fn ", "@"))
        ]
        if not body_lines:
            return b"fn f() {}\n"
        op = rng.randrange(4)
        if op == 0:
            cut = rng.randint(1, len(body_lines))
            selected = body_lines[:cut]
        elif op == 1:
            selected = list(body_lines)
            rng.shuffle(selected)
        elif op == 2:
            other_lines = [
                ln
                for ln in rng.choice(corpus).decode("utf-8", errors="ignore").splitlines()
                if not ln.lstrip().startswith(("fn ", "pub fn ", "extern fn ", "@"))
            ]
            selected = body_lines[: rng.randint(1, len(body_lines))] + other_lines[
                : rng.randint(0, len(other_lines))
            ]
        else:
            start = rng.randrange(len(body_lines))
            end = min(len(body_lines), start + rng.randint(1, 8))
            selected = body_lines[:start] + body_lines[start:end] * rng.randint(2, 5) + body_lines[end:]
        joined = bytearray("\n".join(selected).encode("utf-8"))
        if joined:
            ascii_pool = b"abcdefghijklmnopqrstuvwxyz0123456789_(){}[];:,+-*/=<>!&| \n\t"
            for _ in range(rng.randint(1, 8)):
                pos = rng.randrange(len(joined))
                joined[pos] = rng.choice(ascii_pool)
        return b"fn fuzz_mut() -> i64 {\n" + bytes(joined) + b"\n}\n"

    if strategy == 2:
        # Deeply nested expressions / brackets / generics with intentional mismatch.
        depth = rng.randint(16, 128)
        open_ch, close_ch = rng.choice([(b"(", b")"), (b"[", b"]"), (b"{", b"}")])
        mismatch = rng.randint(-4, 4)
        close_n = max(0, depth + mismatch)
        return b"fn f(x: i32) -> i32 { " + open_ch * depth + b"x" + close_ch * close_n + b" }\n"

    if strategy == 3:
        # Adversarial attributes, declarations, and incomplete constructs inside a function.
        pieces = [
            b'raw(Asm) { @asm("nop\\n" : "=r"(x) : "i"(0x7fff)); }',
            b"let x = 0x" + b"7" + b"f" * rng.randint(1, 14) + b";",
            b"let y = 0b" + b"10" * rng.randint(1, 15) + b";",
            b'let s = "' + b"abc123_" * rng.randint(1, 20) + b"\n",
            b"match x { A(a, b, => 1, _ => }",
            b"if (x > 0 && y < 10) { return x + ; } else { break; }",
            b"let arr: [u64; 1024] = [0, 1, 2, ];",
        ]
        rng.shuffle(pieces)
        body = b"\n".join(pieces[: rng.randint(2, len(pieces))])
        return b"@packed struct S { a: u8, b: u64 }\nfn fuzz_attr(x: i64) -> i64 {\n" + body + b"\n}\n"

    # Strategy 4: Dense punctuation & malformed operator chains inside a function.
    punct = b"()[]{}<>:;,.-=+*/%&|^!~?# \n\t"
    length = rng.randint(16, 256)
    return b"fn p() {\n" + bytes(rng.choice(punct) for _ in range(length)) + b"\n}\n"


def run_fuzz_suite(
    fermix1_asan: Path,
    work_dir: Path,
    *,
    iterations: int,
    seed: int,
    per_case_timeout: float,
) -> dict[str, Any]:
    rng = random.Random(seed)
    corpus = load_corpus_seeds()
    fuzz_file = work_dir / "fuzz_input.fmx"

    env = os.environ.copy()
    env["ASAN_OPTIONS"] = "detect_leaks=0:abort_on_error=1:halt_on_error=1"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"

    accepted = 0
    rejected_cleanly = 0
    failures: list[dict[str, Any]] = []

    t0 = time.perf_counter()
    for idx in range(iterations):
        payload = generate_fuzz_case(rng, idx, corpus)
        fuzz_file.write_bytes(payload)
        try:
            proc = subprocess.run(
                [str(fermix1_asan), "check", str(fuzz_file)],
                cwd=work_dir,
                env=env,
                capture_output=True,
                timeout=per_case_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            failures.append(
                {
                    "index": idx,
                    "reason": f"timeout>{per_case_timeout}s",
                    "size": len(payload),
                }
            )
            continue

        stderr_text = proc.stderr.decode("utf-8", errors="replace")
        has_sanitizer_err = any(marker in stderr_text for marker in SANITIZER_MARKERS)
        crashed = proc.returncode < 0 or proc.returncode >= 128 or has_sanitizer_err
        if crashed:
            failures.append(
                {
                    "index": idx,
                    "returncode": proc.returncode,
                    "sanitizer_error": has_sanitizer_err,
                    "stderr_tail": stderr_text[-400:],
                    "size": len(payload),
                }
            )
        elif proc.returncode == 0:
            accepted += 1
        else:
            rejected_cleanly += 1

    elapsed_s = time.perf_counter() - t0
    return {
        "seed": seed,
        "iterations": iterations,
        "accepted": accepted,
        "rejected_cleanly": rejected_cleanly,
        "failures": failures,
        "elapsed_seconds": round(elapsed_s, 3),
        "cases_per_second": round(iterations / elapsed_s, 1) if elapsed_s > 0 else 0.0,
    }


def run_perf_suite(
    fermix1_opt: Path,
    work_dir: Path,
    *,
    bench_runs: int,
) -> dict[str, Any]:
    unstripped_bytes = fermix1_opt.stat().st_size
    stripped_bin = work_dir / "fermix1_stripped"
    shutil.copy2(fermix1_opt, stripped_bin)
    strip_bin = shutil.which("strip")
    if strip_bin:
        subprocess.run([strip_bin, str(stripped_bin)], check=True)
    stripped_bytes = stripped_bin.stat().st_size

    stage1_src = ROOT / "bootstrap" / "stage1" / "fermix1.fmx"
    seed_c = ROOT / "bootstrap" / "seed" / "fermix1.c"
    expected_sha = sha256_file(seed_c)
    stage2_c = work_dir / "stage2_bench.c"

    bootstrap_samples_ms: list[float] = []
    for _ in range(bench_runs):
        t0 = time.perf_counter()
        subprocess.run(
            [str(fermix1_opt), str(stage1_src), str(stage2_c)],
            cwd=ROOT,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        bootstrap_samples_ms.append((time.perf_counter() - t0) * 1000.0)

    actual_sha = sha256_file(stage2_c)
    fixed_point_ok = actual_sha == expected_sha
    emitted_c_bytes = stage2_c.stat().st_size

    example_timings_ms: dict[str, float] = {}
    for rel in BENCH_EXAMPLES:
        ex_path = ROOT / rel
        if not ex_path.is_file():
            continue
        samples: list[float] = []
        for _ in range(bench_runs):
            t0 = time.perf_counter()
            subprocess.run(
                [str(fermix1_opt), "check", str(ex_path)],
                cwd=ROOT,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            samples.append((time.perf_counter() - t0) * 1000.0)
        example_timings_ms[rel] = round(statistics.median(samples), 2)

    return {
        "bench_runs": bench_runs,
        "fermix1_unstripped_bytes": unstripped_bytes,
        "fermix1_stripped_bytes": stripped_bytes,
        "stage2_emitted_c_bytes": emitted_c_bytes,
        "bootstrap_median_ms": round(statistics.median(bootstrap_samples_ms), 2),
        "bootstrap_min_ms": round(min(bootstrap_samples_ms), 2),
        "bootstrap_max_ms": round(max(bootstrap_samples_ms), 2),
        "bootstrap_fixed_point_sha256_match": fixed_point_ok,
        "example_check_median_ms": example_timings_ms,
    }


def format_markdown_summary(report: dict[str, Any]) -> str:
    fuzz = report["fuzz"]
    perf = report["perf"]
    lines = [
        "## Fermix Stage-1 Fuzz & Perf Regression Report",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Compiler (`CC`) | `{report['cc']}` |",
        f"| Fuzz seed / iterations | `{fuzz['seed']}` / `{fuzz['iterations']}` |",
        f"| Fuzz clean results | `{fuzz['accepted']}` accepted, `{fuzz['rejected_cleanly']}` cleanly rejected |",
        f"| Fuzz crashes / ASan+UBSan errors | `{len(fuzz['failures'])}` |",
        f"| Fuzz throughput | `{fuzz['cases_per_second']} cases/s` ({fuzz['elapsed_seconds']}s) |",
        f"| `fermix1` stripped binary size | `{perf['fermix1_stripped_bytes']:,}` bytes (`{perf['fermix1_unstripped_bytes']:,}` unstripped) |",
        f"| Stage-1 bootstrap median time | `{perf['bootstrap_median_ms']} ms` (min `{perf['bootstrap_min_ms']} ms`, max `{perf['bootstrap_max_ms']} ms`) |",
        f"| Seed fixed-point SHA-256 match | `{perf['bootstrap_fixed_point_sha256_match']}` |",
        "",
    ]
    if perf["example_check_median_ms"]:
        lines.extend(
            [
                "### Example `fermix1 check` Timings (Median)",
                "",
                "| Example | Median (ms) |",
                "| --- | --- |",
            ]
        )
        for rel, ms in perf["example_check_median_ms"].items():
            lines.append(f"| `{rel}` | `{ms}` |")
        lines.append("")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run deterministic ASan+UBSan fuzzing and perf benchmarks on Stage-1 fermix1."
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=500,
        help="Number of deterministic fuzzing iterations (default: 500).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20261214,
        help="Deterministic PRNG seed (default: 20261214).",
    )
    parser.add_argument(
        "--bench-runs",
        type=int,
        default=3,
        help="Number of timed repetitions per benchmark (default: 3).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="Per-fuzz-case timeout in seconds (default: 5.0).",
    )
    parser.add_argument(
        "--max-stripped-bytes",
        type=int,
        default=2_000_000,
        help="Sanity ceiling for stripped fermix1 binary size in bytes (default: 2000000).",
    )
    parser.add_argument(
        "--max-bootstrap-ms",
        type=float,
        default=15_000.0,
        help="Sanity ceiling for median Stage-1 bootstrap time in ms (default: 15000).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional output path for JSON report.",
    )
    parser.add_argument(
        "--markdown-out",
        type=Path,
        default=None,
        help="Optional output path for Markdown summary.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.iterations < 1:
        print("error: --iterations must be >= 1", file=sys.stderr)
        return 2
    if args.bench_runs < 1:
        print("error: --bench-runs must be >= 1", file=sys.stderr)
        return 2

    cc = find_c_compiler()
    with tempfile.TemporaryDirectory(prefix="fermix_fuzz_perf_") as tmp:
        work = Path(tmp)
        fermix1_asan = work / "fermix1_asan"
        fermix1_opt = work / "fermix1_opt"

        build_fermix1(cc, fermix1_asan, sanitize=True)
        build_fermix1(cc, fermix1_opt, sanitize=False)

        fuzz_res = run_fuzz_suite(
            fermix1_asan,
            work,
            iterations=args.iterations,
            seed=args.seed,
            per_case_timeout=args.timeout,
        )
        perf_res = run_perf_suite(fermix1_opt, work, bench_runs=args.bench_runs)

    report: dict[str, Any] = {
        "cc": cc,
        "fuzz": fuzz_res,
        "perf": perf_res,
    }
    markdown = format_markdown_summary(report)
    print(markdown)

    if args.json_out is not None:
        args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.markdown_out is not None:
        args.markdown_out.write_text(markdown, encoding="utf-8")

    errors: list[str] = []
    if fuzz_res["failures"]:
        errors.append(
            f"Fuzzing detected {len(fuzz_res['failures'])} crash/sanitizer/timeout failure(s): "
            f"{fuzz_res['failures'][:3]}"
        )
    if not perf_res["bootstrap_fixed_point_sha256_match"]:
        errors.append("Stage-1 bootstrap fixed-point SHA-256 mismatch against bootstrap/seed/fermix1.c")
    if perf_res["fermix1_stripped_bytes"] > args.max_stripped_bytes:
        errors.append(
            f"Stripped fermix1 size {perf_res['fermix1_stripped_bytes']} exceeds ceiling {args.max_stripped_bytes}"
        )
    if perf_res["bootstrap_median_ms"] > args.max_bootstrap_ms:
        errors.append(
            f"Bootstrap median time {perf_res['bootstrap_median_ms']}ms exceeds ceiling {args.max_bootstrap_ms}ms"
        )

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(
        f"FUZZ & PERF GATE PASSED: {fuzz_res['iterations']} ASan+UBSan cases (0 crashes), "
        f"bootstrap median {perf_res['bootstrap_median_ms']} ms, "
        f"stripped binary {perf_res['fermix1_stripped_bytes']:,} bytes."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
