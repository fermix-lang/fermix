#!/usr/bin/env python3
"""Verify the Fermix Stage-1 self-hosting fixed-point bootstrap chain.

Modes:
  default (and backward-compatible `--from-seed`):
    1. Compile `bootstrap/seed/fermix1.c` + `fermix_std.c` directly with the C23 compiler
       (`-std=c23 -O2 -fno-asynchronous-unwind-tables -ffunction-sections -fdata-sections -Wl,--gc-sections -Wall -Wextra -Werror`, zero Rust required) -> `stage1_seed`.
    2. Assert stripped `stage1_seed` binary size <= 8 MiB (`8,388,608` bytes).
    3. `stage1_seed` compiles `bootstrap/stage1/fermix1.fmx` -> `stage2.c`.
    4. Assert SHA-256(`bootstrap/seed/fermix1.c`) == SHA-256(`stage2.c`) (byte-for-byte fixed point).
    5. Run the unified Stage-1 example & contract test suite (`verify_examples.py`)
       plus `examples/prod_packet_kernel` C + Python hosts using `stage1_seed`.

  --decoupled (alias: `--allow-seed-drift`):
    1. Compile `bootstrap/seed/fermix1.c` + `fermix_std.c` -> `stage1_old`.
    2. `stage1_old` compiles `bootstrap/stage1/fermix1.fmx` -> `stage2.c`, compile -> `stage2`.
    3. `stage2` compiles `bootstrap/stage1/fermix1.fmx` -> `stage3.c`, compile -> `stage3`.
    4. `stage3` compiles `bootstrap/stage1/fermix1.fmx` -> `stage4.c`.
    5. Assert SHA-256(`stage3.c`) == SHA-256(`stage4.c`) (strict self-hosting fixed point
       of the current `.fmx` compiler without requiring `bootstrap/seed/fermix1.c` to match).
    6. Assert stripped `stage3` binary size <= 8 MiB (`8,388,608` bytes).
    7. Run the unified Stage-1 example & contract test suite using `stage3`.

  --refresh-seed:
    1. Run the same multi-pass decoupled self-host (`stage1_old -> stage2 -> stage3 -> stage4.c`),
       asserting SHA-256(`stage3.c`) == SHA-256(`stage4.c`) and `stage3` binary size <= 8 MiB.
    2. Atomically write `stage3.c` to `bootstrap/seed/fermix1.c`.
    3. Re-run `verify_from_seed` to confirm byte-for-byte seed fixed point and full Stage-1 suite.

  --with-stage0 (optional legacy Stage-0 Rust parity audit):
    1. Stage-0 (`fermix build --std`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage1`
    2. Stage-1 (`stage1`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage2.c`
    3. System C23 compiler compiles `stage2.c` + `libfermix_std.a` -> `stage2`
    4. Assert stripped `stage2` binary size <= 8 MiB (`8,388,608` bytes).
    5. Stage-2 (`stage2`) compiles `bootstrap/stage1/fermix1.fmx` -> `stage3.c`
    6. Assert SHA-256(`stage2.c`) == SHA-256(`stage3.c`) (byte-for-byte fixed point).
    7. Run the unified Stage-1 example & contract test suite (`verify_examples.py`)
       plus `examples/prod_packet_kernel` C + Python hosts using `stage2`.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import platform as platform_mod
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

FERMIX1_SIZE_LIMIT_BYTES: int = 8_388_608  # 8 MiB (v4 approved headroom for core fermix)

VALID_OPT_LEVELS: tuple[str, ...] = ("O0", "O1", "O2")

STAGE1_SIZE_COMPILE_FLAGS: tuple[str, ...] = (
    "-fno-asynchronous-unwind-tables",
    "-ffunction-sections",
    "-fdata-sections",
)


def _normalize_opt_level(opt_level: str) -> str:
    norm = opt_level.lstrip("-")
    if norm not in VALID_OPT_LEVELS:
        raise ValueError(f"Unsupported optimization level {opt_level!r}; expected one of {VALID_OPT_LEVELS}")
    return norm


def resolve_opt_level(
    requested: str = "auto",
    *,
    decoupled: bool = False,
    refresh_seed: bool = False,
) -> str:
    """Resolve optimization level: auto uses O1 for --decoupled and O2 for seed/refresh."""
    if requested != "auto":
        return _normalize_opt_level(requested)
    if decoupled and not refresh_seed:
        return "O1"
    return "O2"


def resolve_cached_seed_opt_level(requested: str, resolved: str) -> str:
    """Cached stage1_seed/stage1_old binaries default to -O2 unless `--opt-level` is explicit."""
    if requested == "auto":
        return "O2"
    return _normalize_opt_level(resolved)


def _uses_gcc_or_clang(cc: str | None) -> bool:
    if cc is None:
        return True
    name = Path(cc).name.lower()
    return name not in ("cl", "cl.exe", "msvc", "msvc.exe")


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


def stage1_build_flags(
    platform: str | None = None,
    os_name: str | None = None,
    std_flag: str = "-std=c23",
    cc: str | None = None,
    opt_level: str = "O2",
) -> list[str]:
    """Return size-efficient, zero-speed-loss C23 build flags for Stage-1 `fermix1`."""
    plat = sys.platform if platform is None else platform
    os_nm = os.name if os_name is None else os_name
    resolved_std = detect_c23_std_flag(cc) if cc is not None else std_flag
    norm_opt = _normalize_opt_level(opt_level)
    flags: list[str] = [
        resolved_std,
        f"-{norm_opt}",
        "-DFMX_SINGLE_THREADED",
        *STAGE1_SIZE_COMPILE_FLAGS,
    ]
    if _uses_gcc_or_clang(cc):
        flags.append("-pipe")
    flags.extend([
        "-Wall",
        "-Wextra",
        "-Werror",
    ])
    if plat == "darwin":
        flags.append("-Wl,-dead_strip")
    elif os_nm != "nt":
        flags.append("-Wl,--gc-sections")
    return flags


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_c_compiler() -> str:
    for candidate in [os.environ.get("CC"), "gcc", "clang"]:
        if candidate and shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (CC/gcc/clang) found on PATH")


def find_fermix_bin(root: Path) -> Path:
    exe = ".exe" if os.name == "nt" else ""
    env_bin = os.environ.get("FERMIX_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    target_dir = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    for profile in ("release", "debug"):
        cand = target_dir / profile / f"fermix{exe}"
        if cand.is_file():
            return cand
    subprocess.run(["cargo", "build", "--bin", "fermix"], cwd=root, check=True)
    return target_dir / "debug" / f"fermix{exe}"


def check_binary_size(binary: Path, work: Path, limit_bytes: int = FERMIX1_SIZE_LIMIT_BYTES) -> int:
    """Check stripped (when `strip` is available) binary size against `limit_bytes`."""
    measured = binary
    strip_bin = shutil.which("strip")
    if strip_bin:
        stripped_copy = work / f"{binary.stem}_stripped{binary.suffix}"
        shutil.copy2(binary, stripped_copy)
        proc = subprocess.run([strip_bin, str(stripped_copy)], check=False)
        if proc.returncode == 0:
            measured = stripped_copy

    size_bytes = measured.stat().st_size
    size_kib = size_bytes / 1024.0
    limit_kib = limit_bytes / 1024.0
    if size_bytes > limit_bytes:
        print(
            f"BINARY SIZE CHECK FAILED: {binary.name} is {size_bytes} bytes ({size_kib:.2f} KiB) "
            f"> {limit_bytes} bytes ({limit_kib:.2f} KiB)",
            file=sys.stderr,
        )
        return 1
    print(
        f"BINARY SIZE CHECK PASSED: {binary.name} {size_bytes} bytes ({size_kib:.2f} KiB) "
        f"<= {limit_bytes} bytes ({limit_kib:.2f} KiB)"
    )
    return 0


def default_seed_cache_dir() -> Path:
    """Resolve the local directory used to cache precompiled Stage-1 seed binaries."""
    env_dir = os.environ.get("FERMIX_SEED_CACHE_DIR")
    if env_dir:
        return Path(env_dir)
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return Path(xdg_cache) / "fermix" / "seed"
    return Path.home() / ".cache" / "fermix" / "seed"


def get_compiler_version(cc: str) -> str:
    """Return exact compiler identity/version output (`cc --version`)."""
    try:
        proc = subprocess.run(
            [cc, "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return f"unavailable:{cc}:{exc}"
    output = (proc.stdout or proc.stderr).strip()
    return output or f"unknown:{cc}"


def compute_seed_cache_key(
    seed_c: Path,
    std_c: Path,
    std_h: Path,
    compiler_version: str,
    flags: list[str] | tuple[str, ...],
    *,
    system: str | None = None,
    machine: str | None = None,
) -> str:
    """Compute SHA-256 key over seed/runtime bytes, compiler version, flags, and host platform/arch."""
    sys_name = platform_mod.system() if system is None else system
    mach_name = platform_mod.machine() if machine is None else machine
    hasher = hashlib.sha256()
    for part in (
        b"seed_c",
        seed_c.read_bytes(),
        b"std_c",
        std_c.read_bytes(),
        b"std_h",
        std_h.read_bytes(),
        b"cc_version",
        compiler_version.encode("utf-8"),
        b"flags",
        "\0".join(flags).encode("utf-8"),
        b"platform",
        f"{sys_name}\0{mach_name}".encode(),
    ):
        hasher.update(len(part).to_bytes(8, "big"))
        hasher.update(part)
    return hasher.hexdigest()


def _load_run_tests_parallel_module(root: Path):
    rtp_path = root / "scripts" / "run_tests_parallel.py"
    if not rtp_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("fermix_rtp_multitu", rtp_path)
    if spec is None or spec.loader is None:
        return None
    rtp_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rtp_mod)
    return rtp_mod


def _compile_stage1_c(
    cc: str,
    c_src: Path,
    std_c: Path,
    std_inc: Path,
    out_bin: Path,
    root: Path,
    *,
    opt_level: str = "O2",
    no_split: bool = False,
) -> None:
    flags = stage1_build_flags(cc=cc, opt_level=opt_level)
    norm_opt = _normalize_opt_level(opt_level)
    if _uses_gcc_or_clang(cc) and std_c == std_inc / "fermix_std.c":
        rtp_mod = _load_run_tests_parallel_module(root)
        if rtp_mod is not None:
            std_val = next((f.removeprefix("-std=") for f in flags if f.startswith("-std=")), "c23")
            extra_cflags = [
                f for f in flags
                if not f.startswith("-std=")
                and f != f"-{norm_opt}"
                and f != "-pipe"
                and not f.startswith("-Wl,")
            ]
            extra_ldflags = [f for f in flags if f.startswith("-Wl,")]
            rtp_mod.compile_c_binary(
                cc,
                c_src,
                std_inc,
                out_bin,
                opt_flag=f"-{norm_opt}",
                shards=1 if no_split else None,
                extra_cflags=extra_cflags,
                extra_ldflags=extra_ldflags,
                include_fwrapv=False,
                std_candidates=(std_val,),
                cwd=root,
            )
            return
    subprocess.run(
        [
            cc,
            *flags,
            str(c_src),
            str(std_c),
            f"-I{std_inc}",
            "-o",
            str(out_bin),
        ],
        cwd=root,
        check=True,
    )


def _compile_stage1_c_with_split(
    cc: str,
    c_src: Path,
    std_c: Path,
    std_inc: Path,
    out_bin: Path,
    root: Path,
    *,
    opt_level: str = "O2",
    no_split: bool = False,
    split_tus: int = 0,
    jobs: int = 0,
) -> None:
    """Compile a Stage-1 C source, splitting it into parallel TUs when possible."""
    if no_split:
        print(f"SPLIT COMPILE DISABLED (--no-split): compiling {c_src.name} as a single translation unit")
        _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
        return
    if not _uses_gcc_or_clang(cc) or std_c != std_inc / "fermix_std.c":
        print(
            f"SPLIT COMPILE UNAVAILABLE for {c_src.name}: unsupported compiler/runtime layout; "
            "falling back to single-file compile"
        )
        _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
        return
    try:
        rtp_mod = _load_run_tests_parallel_module(root)
    except Exception as exc:
        print(
            f"SPLIT COMPILE UNAVAILABLE for {c_src.name}: failed to load run_tests_parallel ({exc}); "
            "falling back to single-file compile"
        )
        _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
        return
    if rtp_mod is None:
        print(
            f"SPLIT COMPILE UNAVAILABLE for {c_src.name}: scripts/run_tests_parallel.py not found; "
            "falling back to single-file compile"
        )
        _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
        return

    if split_tus > 0:
        shards = split_tus
    else:
        shards = rtp_mod._default_tu_shards()
    if shards < 2:
        print(
            f"SPLIT COMPILE DISABLED (--split-tus {shards}): compiling {c_src.name} as a single translation unit"
        )
        _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
        return

    with tempfile.TemporaryDirectory(prefix="fermix_split_") as split_tmp:
        split_dir = Path(split_tmp)
        try:
            shard_srcs = rtp_mod.split_monolithic_c(c_src, split_dir, shards)
        except Exception as exc:
            print(
                f"SPLIT COMPILE FAILED for {c_src.name}: split_monolithic_c error ({exc}); "
                "falling back to single-file compile"
            )
            _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
            return
        if shard_srcs is None:
            print(
                f"SPLIT COMPILE UNAVAILABLE for {c_src.name}: below multi-TU thresholds or unsplittable; "
                "falling back to single-file compile"
            )
            _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
            return

        flags = stage1_build_flags(cc=cc, opt_level=opt_level)
        norm_opt = _normalize_opt_level(opt_level)
        std_val = next((f.removeprefix("-std=") for f in flags if f.startswith("-std=")), "c23")
        compile_flags = [f for f in flags if not f.startswith("-Wl,")]
        link_flags = [f for f in flags if f.startswith("-Wl,")]
        compile_jobs: list[tuple[Path, Path]] = [
            (sp, split_dir / f"{sp.stem}.o") for sp in shard_srcs
        ]
        compile_jobs.append((std_c, split_dir / "fermix_std.o"))

        def _compile_one(job: tuple[Path, Path]) -> tuple[str, int, str]:
            src_p, obj_p = job
            proc = subprocess.run(
                [
                    cc,
                    *compile_flags,
                    "-c",
                    f"-I{split_dir}",
                    f"-I{std_inc}",
                    str(src_p),
                    "-o",
                    str(obj_p),
                ],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            return src_p.name, proc.returncode, (proc.stderr or proc.stdout).strip()

        max_workers = jobs if jobs > 0 else len(compile_jobs)
        max_workers = max(1, min(max_workers, len(compile_jobs)))
        failed_err = ""
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_compile_one, job) for job in compile_jobs]
            for fut in as_completed(futures):
                src_name, rc, err = fut.result()
                if rc != 0 and not failed_err:
                    failed_err = f"{src_name}: {err}"
        if failed_err:
            print(
                f"SPLIT COMPILE FAILED for {c_src.name}: {failed_err}; falling back to single-file compile"
            )
            _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
            return
        objs = [str(obj_p) for _, obj_p in compile_jobs]
        link_proc = subprocess.run(
            [cc, f"-std={std_val}", f"-{norm_opt}", *link_flags, *objs, "-o", str(out_bin)],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if link_proc.returncode != 0 or not out_bin.is_file():
            err = (link_proc.stderr or link_proc.stdout).strip()
            print(
                f"SPLIT LINK FAILED for {c_src.name}: {err}; falling back to single-file compile"
            )
            _compile_stage1_c(cc, c_src, std_c, std_inc, out_bin, root, opt_level=opt_level, no_split=True)
            return
        print(
            f"SPLIT COMPILE OK: {c_src.name} -> {len(shard_srcs)} shards "
            f"(split_tus={shards}, jobs={max_workers}, -{norm_opt})"
        )


def _atomic_write_file(target: Path, data: bytes, mode: int | None = None) -> None:
    """Atomically replace `target` with `data`, preserving file mode unless specified."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = target.stat().st_mode & 0o777 if target.exists() else 0o644
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _compile_seed_with_cache(
    cc: str,
    seed_c: Path,
    std_c: Path,
    std_inc: Path,
    out_bin: Path,
    root: Path,
    *,
    opt_level: str = "O2",
    use_cache: bool = True,
    cache_dir: Path | None = None,
    no_split: bool = False,
    split_tus: int = 0,
    jobs: int = 0,
) -> bool:
    """Compile the Stage-1 seed binary using the atomic local cache. Returns True on cache hit."""
    if not use_cache:
        _compile_stage1_c_with_split(
            cc,
            seed_c,
            std_c,
            std_inc,
            out_bin,
            root,
            opt_level=opt_level,
            no_split=no_split,
            split_tus=split_tus,
            jobs=jobs,
        )
        return False

    std_h = std_inc / "fermix_std.h"
    if not std_h.is_file():
        _compile_stage1_c_with_split(
            cc,
            seed_c,
            std_c,
            std_inc,
            out_bin,
            root,
            opt_level=opt_level,
            no_split=no_split,
            split_tus=split_tus,
            jobs=jobs,
        )
        return False

    flags = stage1_build_flags(cc=cc, opt_level=opt_level)
    compiler_ver = get_compiler_version(cc)
    key = compute_seed_cache_key(seed_c, std_c, std_h, compiler_ver, flags)
    resolved_dir = default_seed_cache_dir() if cache_dir is None else cache_dir
    cached_bin = resolved_dir / f"stage1_seed_{key}{out_bin.suffix}"

    if cached_bin.is_file() and cached_bin.stat().st_size > 0:
        _atomic_write_file(out_bin, cached_bin.read_bytes(), mode=0o755)
        print(f"SEED CACHE HIT: {cached_bin.name} (-{opt_level})")
        return True

    print(f"SEED CACHE MISS: compiling {seed_c.name} -> {cached_bin.name} (-{opt_level})")
    _compile_stage1_c_with_split(
        cc,
        seed_c,
        std_c,
        std_inc,
        out_bin,
        root,
        opt_level=opt_level,
        no_split=no_split,
        split_tus=split_tus,
        jobs=jobs,
    )
    _atomic_write_file(cached_bin, out_bin.read_bytes(), mode=0o755)
    return False


def _run_decoupled_chain(
    root: Path,
    src: Path,
    seed: Path,
    cc: str,
    exe: str,
    work: Path,
    *,
    opt_level: str = "O2",
    seed_opt_level: str = "O2",
    use_cache: bool = False,
    cache_dir: Path | None = None,
    no_split: bool = False,
    split_tus: int = 0,
    jobs: int = 0,
) -> tuple[Path, Path, str, str] | None:
    """Run stage1_old -> stage2.c -> stage2 -> stage3.c -> stage3 -> stage4.c and check fixed point."""
    std_c = root / "runtime" / "fermix_std.c"
    std_inc = root / "runtime"

    stage1_old = work / f"stage1_old{exe}"
    stage2_c = work / "stage2.c"
    stage2 = work / f"stage2{exe}"
    stage3_c = work / "stage3.c"
    stage3 = work / f"stage3{exe}"
    stage4_c = work / "stage4.c"

    def _compile_stage(c_src: Path, out_bin: Path, stage_opt: str = opt_level) -> None:
        _compile_stage1_c_with_split(
            cc,
            c_src,
            std_c,
            std_inc,
            out_bin,
            root,
            opt_level=stage_opt,
            no_split=no_split,
            split_tus=split_tus,
            jobs=jobs,
        )

    if use_cache:
        _compile_seed_with_cache(
            cc,
            seed,
            std_c,
            std_inc,
            stage1_old,
            root,
            opt_level=seed_opt_level,
            use_cache=True,
            cache_dir=cache_dir,
            no_split=no_split,
            split_tus=split_tus,
            jobs=jobs,
        )
    else:
        _compile_stage(seed, stage1_old, seed_opt_level)
    subprocess.run([str(stage1_old), str(src), str(stage2_c)], cwd=root, check=True)

    _compile_stage(stage2_c, stage2)
    subprocess.run([str(stage2), str(src), str(stage3_c)], cwd=root, check=True)

    h2 = sha256_file(stage2_c)
    h3 = sha256_file(stage3_c)
    if h2 == h3:
        if check_binary_size(stage2, work) != 0:
            return None
        h_seed = sha256_file(seed)
        return stage2, stage2_c, h_seed, h2

    _compile_stage(stage3_c, stage3)
    subprocess.run([str(stage3), str(src), str(stage4_c)], cwd=root, check=True)

    h4 = sha256_file(stage4_c)
    if h3 != h4:
        print(
            f"DECOUPLED FIXED-POINT FAILED:\n  stage3.c: {h3}\n  stage4.c: {h4}",
            file=sys.stderr,
        )
        return None

    if check_binary_size(stage3, work) != 0:
        return None

    h_seed = sha256_file(seed)
    return stage3, stage3_c, h_seed, h3


def verify_stage1_suite(root: Path, compiler: Path, cc: str, exe: str, work: Path) -> None:
    stage1_dir = root / "bootstrap" / "stage1"
    examples_script = stage1_dir / "tests" / "verify_examples.py"
    if not examples_script.is_file():
        raise RuntimeError(f"Missing unified Stage-1 verification runner: {examples_script}")
    subprocess.run(
        [sys.executable, str(examples_script), "--stage1", str(compiler), "--cc", cc],
        cwd=root,
        check=True,
    )

    kernel_dir = root / "examples" / "prod_packet_kernel"
    if (kernel_dir / "packet_kernel.fmx").is_file():
        kp_prefix = work / "packet_kernel"
        subprocess.run(
            [str(compiler), "emit", "--lib", str(kernel_dir / "packet_kernel.fmx"), str(kp_prefix)],
            cwd=root,
            check=True,
        )
        host_bin = work / f"host_c_demo{exe}"
        subprocess.run(
            [
                cc,
                detect_c23_std_flag(cc),
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{work}",
                str(kernel_dir / "host_c_demo.c"),
                f"{kp_prefix}.c",
                "-o",
                str(host_bin),
            ],
            cwd=root,
            check=True,
        )
        subprocess.run([str(host_bin)], cwd=root, check=True)
        subprocess.run(
            [sys.executable, str(kernel_dir / "host_python_demo.py"), "--c-src", f"{kp_prefix}.c"],
            cwd=root,
            check=True,
        )


def verify_from_seed(
    root: Path,
    src: Path,
    cc: str,
    exe: str,
    run_full_suite: bool = True,
    out_stage1: Path | None = None,
    *,
    opt_level: str = "O2",
    use_cache: bool = True,
    no_split: bool = False,
    split_tus: int = 0,
    jobs: int = 0,
) -> int:
    seed = root / "bootstrap" / "seed" / "fermix1.c"
    std_c = root / "runtime" / "fermix_std.c"
    std_inc = root / "runtime"
    if not seed.is_file():
        print(f"error: missing seed {seed}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="fermix_seed_boot_") as tmp:
        work = Path(tmp)
        stage1 = work / f"stage1_seed{exe}"
        stage2_c = work / "stage2.c"
        _compile_seed_with_cache(
            cc,
            seed,
            std_c,
            std_inc,
            stage1,
            root,
            opt_level=opt_level,
            use_cache=use_cache,
            no_split=no_split,
            split_tus=split_tus,
            jobs=jobs,
        )
        if check_binary_size(stage1, work) != 0:
            return 1
        subprocess.run([str(stage1), str(src), str(stage2_c)], cwd=root, check=True)
        h_seed = sha256_file(seed)
        h2 = sha256_file(stage2_c)
        if h_seed != h2:
            print(
                f"SEED FIXED-POINT FAILED:\n  seed:     {h_seed}\n  stage2.c: {h2}",
                file=sys.stderr,
            )
            return 1
        print(f"ZERO-RUST SEED BOOTSTRAP PASSED ({stage2_c.stat().st_size} bytes, SHA-256: {h2})")
        if out_stage1 is not None:
            out_stage1.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stage1, out_stage1)
            print(f"Exported verified Stage-1 binary to {out_stage1}")
        if run_full_suite:
            verify_stage1_suite(root, stage1, cc, exe, work)
        return 0


def verify_decoupled(
    root: Path,
    src: Path,
    cc: str,
    exe: str,
    run_full_suite: bool = True,
    out_stage1: Path | None = None,
    *,
    opt_level: str = "O1",
    seed_opt_level: str = "O2",
    use_cache: bool = True,
    no_split: bool = False,
    split_tus: int = 0,
    jobs: int = 0,
) -> int:
    """Verify strict Stage-1 self-hosting fixed point without failing on seed drift."""
    seed = root / "bootstrap" / "seed" / "fermix1.c"
    if not seed.is_file():
        print(f"error: missing seed {seed}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="fermix_decoupled_boot_") as tmp:
        work = Path(tmp)
        result = _run_decoupled_chain(
            root,
            src,
            seed,
            cc,
            exe,
            work,
            opt_level=opt_level,
            seed_opt_level=seed_opt_level,
            use_cache=use_cache,
            no_split=no_split,
            split_tus=split_tus,
            jobs=jobs,
        )
        if result is None:
            return 1
        stage3, stage3_c, h_seed, h3 = result
        drift_note = "seed matches fixed point" if h_seed == h3 else f"seed drift tolerated (seed={h_seed[:12]}...)"
        print(
            f"DECOUPLED SELF-HOST FIXED-POINT PASSED ({stage3_c.stat().st_size} bytes, "
            f"SHA-256: {h3}; {drift_note})"
        )
        if out_stage1 is not None:
            out_stage1.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stage3, out_stage1)
            print(f"Exported verified Stage-1 binary to {out_stage1}")
        if run_full_suite:
            verify_stage1_suite(root, stage3, cc, exe, work)
        return 0


def refresh_seed(
    root: Path,
    src: Path,
    cc: str,
    exe: str,
    run_full_suite: bool = True,
    out_stage1: Path | None = None,
    *,
    opt_level: str = "O2",
    use_cache: bool = True,
    no_split: bool = False,
    split_tus: int = 0,
    jobs: int = 0,
) -> int:
    """Rebuild Stage-1 to fixed point, atomically refresh `bootstrap/seed/fermix1.c`, and verify."""
    seed = root / "bootstrap" / "seed" / "fermix1.c"
    if not seed.is_file():
        print(f"error: missing seed {seed}", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="fermix_refresh_seed_") as tmp:
        work = Path(tmp)
        result = _run_decoupled_chain(
            root,
            src,
            seed,
            cc,
            exe,
            work,
            opt_level=opt_level,
            seed_opt_level=opt_level,
            use_cache=use_cache,
            no_split=no_split,
            split_tus=split_tus,
            jobs=jobs,
        )
        if result is None:
            return 1
        _stage3, stage3_c, h_seed, h3 = result
        stage3_bytes = stage3_c.read_bytes()
        _atomic_write_file(seed, stage3_bytes)
        if h_seed == h3:
            print(f"SEED ALREADY UP TO DATE ({len(stage3_bytes)} bytes, SHA-256: {h3})")
        else:
            print(
                f"REFRESHED bootstrap/seed/fermix1.c ({len(stage3_bytes)} bytes, "
                f"SHA-256: {h_seed[:12]}... -> {h3})"
            )
    return verify_from_seed(
        root,
        src,
        cc,
        exe,
        run_full_suite=run_full_suite,
        out_stage1=out_stage1,
        opt_level=opt_level,
        use_cache=use_cache,
        no_split=no_split,
        split_tus=split_tus,
        jobs=jobs,
    )


def verify_with_stage0(root: Path, src: Path, cc: str, exe: str) -> int:
    fermix = find_fermix_bin(root)

    with tempfile.TemporaryDirectory(prefix="fermix_bootstrap_") as tmp:
        work = Path(tmp)
        cache_dir = work / "cache"
        stage1 = work / f"stage1{exe}"
        stage2_c = work / "stage2.c"
        stage2 = work / f"stage2{exe}"
        stage3_c = work / "stage3.c"

        env = os.environ.copy()
        env["FERMIX_CACHE_DIR"] = str(cache_dir)

        subprocess.run(
            [str(fermix), "build", "--std", str(src), "-o", str(stage1)],
            cwd=root,
            env=env,
            check=True,
        )
        subprocess.run([str(stage1), str(src), str(stage2_c)], cwd=root, check=True)

        std_libs = list(cache_dir.rglob("libfermix_std.a"))
        if not std_libs:
            print("error: libfermix_std.a not found in cache", file=sys.stderr)
            return 1
        std_lib = std_libs[0]

        subprocess.run(
            [
                cc,
                *stage1_build_flags(cc=cc),
                str(stage2_c),
                str(std_lib),
                "-o",
                str(stage2),
            ],
            cwd=root,
            check=True,
        )
        if check_binary_size(stage2, work) != 0:
            return 1
        subprocess.run([str(stage2), str(src), str(stage3_c)], cwd=root, check=True)

        h2 = sha256_file(stage2_c)
        h3 = sha256_file(stage3_c)
        if h2 != h3:
            print(
                f"BOOTSTRAP FIXED-POINT FAILED:\n  stage2.c: {h2}\n  stage3.c: {h3}",
                file=sys.stderr,
            )
            return 1

        print(f"BOOTSTRAP FIXED-POINT PASSED ({stage2_c.stat().st_size} bytes, SHA-256: {h2})")
        verify_stage1_suite(root, stage2, cc, exe, work)
        return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Verify the Fermix Stage-1 self-hosting fixed-point bootstrap chain "
            "(zero-Rust C23 seed-first by default)."
        )
    )
    parser.add_argument(
        "--from-seed",
        action="store_true",
        help="Backward-compatible flag for zero-Rust C23 seed-first bootstrap (now the default).",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Backward-compatible flag; the full Stage-1 unified suite now runs by default.",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--decoupled",
        "--allow-seed-drift",
        dest="decoupled",
        action="store_true",
        help=(
            "Run multi-pass decoupled self-host (seed -> stage2 -> stage3 -> stage4.c), "
            "asserting SHA-256(stage3.c) == SHA-256(stage4.c) without failing on seed drift."
        ),
    )
    mode_group.add_argument(
        "--refresh-seed",
        action="store_true",
        help=(
            "Rebuild Stage-1 to fixed point, atomically update bootstrap/seed/fermix1.c, "
            "and verify strict byte-for-byte seed bootstrap."
        ),
    )
    mode_group.add_argument(
        "--with-stage0",
        action="store_true",
        help="Run legacy Stage-0 Rust -> Stage-1 -> Stage-2 fixed-point parity verification.",
    )
    parser.add_argument(
        "--opt-level",
        choices=("auto", "O0", "O1", "O2"),
        default="auto",
        help=(
            "C compiler optimization level for Stage-1 bootstrap builds "
            "(default: auto -> -O1 for --decoupled, -O2 for --from-seed/--refresh-seed)."
        ),
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass the local Stage-1 seed binary cache ($FERMIX_SEED_CACHE_DIR).",
    )
    parser.add_argument(
        "--no-split",
        action="store_true",
        help="Disable multi-TU split compilation and compile generated C as a single translation unit.",
    )
    parser.add_argument(
        "--split-tus",
        type=int,
        default=0,
        metavar="N",
        help=(
            "Split generated Stage-1 C into N parallel translation units "
            "(default: 0 -> auto from available CPUs, capped at 8)."
        ),
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=0,
        metavar="N",
        help="Maximum parallel C compile jobs for split compilation (default: 0 -> one job per TU).",
    )
    parser.add_argument(
        "--out-stage1",
        type=Path,
        default=None,
        help="Copy the verified Stage-1 binary to this path for downstream CI reuse.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    src = root / "bootstrap" / "stage1" / "fermix1.fmx"
    if not src.is_file():
        print(f"error: missing {src}", file=sys.stderr)
        return 1

    cc = find_c_compiler()
    exe = ".exe" if os.name == "nt" else ""
    opt_level = resolve_opt_level(
        args.opt_level,
        decoupled=args.decoupled,
        refresh_seed=args.refresh_seed,
    )
    cached_seed_opt_level = resolve_cached_seed_opt_level(args.opt_level, opt_level)
    use_cache = not args.no_cache
    if args.refresh_seed:
        return refresh_seed(
            root,
            src,
            cc,
            exe,
            run_full_suite=True,
            out_stage1=args.out_stage1,
            opt_level=opt_level,
            use_cache=use_cache,
            no_split=args.no_split,
            split_tus=args.split_tus,
            jobs=args.jobs,
        )
    if args.decoupled:
        return verify_decoupled(
            root,
            src,
            cc,
            exe,
            run_full_suite=True,
            out_stage1=args.out_stage1,
            opt_level=opt_level,
            seed_opt_level=cached_seed_opt_level,
            use_cache=use_cache,
            no_split=args.no_split,
            split_tus=args.split_tus,
            jobs=args.jobs,
        )
    if args.with_stage0:
        return verify_with_stage0(root, src, cc, exe)
    return verify_from_seed(
        root,
        src,
        cc,
        exe,
        run_full_suite=True,
        out_stage1=args.out_stage1,
        opt_level=opt_level,
        use_cache=use_cache,
        no_split=args.no_split,
        split_tus=args.split_tus,
        jobs=args.jobs,
    )


if __name__ == "__main__":
    raise SystemExit(main())
