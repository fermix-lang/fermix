"""Shared Stage-1 / ABI / F-Core compiler test harness (`tests/_stage1_harness.py`).

Centralizes host C23 compiler discovery, subprocess execution, ASan/UBSan/TSan
environment setup, Stage-1 compiler resolution (`FERMIX_STAGE1_BIN` /
`FERMIX1_BIN` or seed C23 build), and reusable `unittest.TestCase` helpers.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
MANIFEST_PATH = REPO_ROOT / "ssot" / "manifest.json"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def find_cc() -> str:
    """Resolve an available host C compiler from CC, gcc, clang, or cc."""
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found on PATH (set CC or install gcc/clang)")


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path = REPO_ROOT,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess with UTF-8 captured stdout/stderr."""
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        input=input_text,
        capture_output=True,
        text=True,
        check=check,
    )


def asan_env(*, halt_on_error: bool = False) -> dict[str, str]:
    """Return an environment with ASan leak detection (and optional strict sanitizer options)."""
    env = os.environ.copy()
    if halt_on_error:
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
        env["TSAN_OPTIONS"] = "halt_on_error=1:second_deadlock_stack=1"
        return env
    existing = env.get("ASAN_OPTIONS", "")
    if "detect_leaks" not in existing:
        env["ASAN_OPTIONS"] = (existing + ":detect_leaks=1").lstrip(":")
    return env


def detect_c_std_flag(cc: str, work: Path) -> str:
    """Detect whether the host compiler accepts -std=c23 or falls back to -std=c2x."""
    probe = work / "std_probe.c"
    probe.write_text("int main(void) { return 0; }\n", encoding="utf-8")
    out = work / f"std_probe{EXE_SUFFIX}"
    for flag in ("-std=c23", "-std=c2x"):
        if run_cmd([cc, flag, str(probe), "-o", str(out)]).returncode == 0:
            return flag
    raise RuntimeError(f"Compiler {cc} supports neither -std=c23 nor -std=c2x")


def resolve_stage1_compiler(
    work: Path,
    cc: str | None = None,
    *,
    extra_cflags: tuple[str, ...] = ("-fwrapv",),
    strict_warnings: bool = False,
) -> Path:
    """Resolve Stage-1 compiler binary from env override or compile bootstrap/seed/fermix1.c."""
    override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
    if override:
        override_path = Path(override)
        if not override_path.is_file():
            raise RuntimeError(f"Configured Stage-1 compiler binary does not exist: {override_path}")
        return override_path

    if not SEED_C.is_file():
        raise RuntimeError(f"Missing Stage-1 seed source: {SEED_C}")

    compiler = cc or find_cc()
    out = work / f"fermix1{EXE_SUFFIX}"
    warn_flags = ("-Wall", "-Wextra", "-Werror") if strict_warnings else ()
    common = [
        "-O2",
        *extra_cflags,
        *warn_flags,
        f"-I{RUNTIME_DIR}",
        str(SEED_C),
        str(RUNTIME_C),
        *([] if os.name == "nt" or "-pthread" in extra_cflags else ["-pthread"]),
        "-o",
        str(out),
    ]
    last_err = ""
    for std in ("c23", "c2x"):
        proc = run_cmd([compiler, f"-std={std}", *common])
        if proc.returncode == 0 and out.is_file():
            return out
        last_err = (proc.stderr or proc.stdout).strip()
    raise RuntimeError(f"Failed to compile Stage-1 seed with {compiler}:\n{last_err}")


class Stage1TestCase(unittest.TestCase):
    """Base `unittest.TestCase` managing a temp dir, host C compiler, and Stage-1 binary."""

    work_prefix: str = "fmx_stage1_test_"
    need_stage1: bool = True
    detect_c_std: bool = False

    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix=cls.work_prefix)
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work) if cls.detect_c_std else "-std=c23"
        if cls.need_stage1:
            cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)
            cls.stage1 = cls.fermix1

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def write_file(self, filename: str, content: str) -> Path:
        path = self.work / filename
        path.write_text(content, encoding="utf-8")
        return path

    def run_fmx(self, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
        return run_cmd([str(self.fermix1), *args], check=check)

    def check_fmx(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        fmx = self.write_file(f"{name}.fmx", source)
        return self.run_fmx("check", str(fmx))

    def compile_and_run_c(
        self,
        name: str,
        c_path: Path,
        *,
        link_runtime: bool = False,
        sanitize: str | None = "address,undefined",
        extra_cflags: list[str] | tuple[str, ...] = (),
        c_std: str | None = None,
        expected_rc: int = 0,
        env: dict[str, str] | None = None,
        extra_error_context: str = "",
    ) -> subprocess.CompletedProcess[str]:
        bin_path = self.work / f"{name}{EXE_SUFFIX}"
        cmd = [
            self.cc,
            c_std or self.c_std,
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
        ]
        if sanitize:
            cmd.append(f"-fsanitize={sanitize}")
        cmd.extend(extra_cflags)
        if link_runtime:
            cmd.append(f"-I{RUNTIME_DIR}")
        cmd.append(str(c_path))
        if link_runtime:
            cmd.append(str(RUNTIME_C))
            if os.name != "nt" and "-pthread" not in cmd:
                cmd.append("-pthread")
        cmd.extend(["-o", str(bin_path)])

        cc_res = run_cmd(cmd)
        self.assertEqual(
            cc_res.returncode,
            0,
            f"[{name}] C23 compile failed ({' '.join(cmd)}):\n"
            f"stdout:\n{cc_res.stdout}\nstderr:\n{cc_res.stderr}"
            + (f"\n{extra_error_context}" if extra_error_context else ""),
        )
        run_env = env if env is not None else (asan_env() if sanitize else None)
        run_res = run_cmd([str(bin_path)], env=run_env)
        self.assertEqual(
            run_res.returncode,
            expected_rc,
            f"[{name}] executable returned {run_res.returncode}, expected {expected_rc}:\n"
            f"stdout:\n{run_res.stdout}\nstderr:\n{run_res.stderr}",
        )
        return run_res

    def check_emit_compile_run(
        self,
        name: str,
        source: str,
        *,
        link_runtime: bool = True,
        sanitize: str | None = None,
        extra_c_harness: str | None = None,
        extra_cflags: list[str] | tuple[str, ...] = (),
        expected_rc: int = 0,
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
        fmx = self.write_file(f"{name}.fmx", source)
        c_path = self.work / f"{name}.c"

        chk = self.run_fmx("check", str(fmx))
        self.assertEqual(
            chk.returncode,
            0,
            f"[{name}] fermix1 check failed (rc={chk.returncode}):\nstdout:\n{chk.stdout}\nstderr:\n{chk.stderr}",
        )
        em = self.run_fmx("emit", str(fmx), str(c_path))
        self.assertEqual(
            em.returncode,
            0,
            f"[{name}] fermix1 emit failed (rc={em.returncode}):\nstdout:\n{em.stdout}\nstderr:\n{em.stderr}",
        )
        emitted_c = c_path.read_text(encoding="utf-8")
        compile_target = c_path
        if extra_c_harness:
            compile_target = self.write_file(f"{name}_host.c", emitted_c + "\n" + extra_c_harness)

        run_res = self.compile_and_run_c(
            name,
            compile_target,
            link_runtime=link_runtime,
            sanitize=sanitize,
            extra_cflags=extra_cflags,
            expected_rc=expected_rc,
            extra_error_context=f"Emitted C:\n{emitted_c}",
        )
        return emitted_c, run_res


def expected_stage1_versions(manifest: dict[str, object], *, uses_env_override: bool = True) -> tuple[str, str]:
    """Return expected (compiler_version, abi_version) for the active Stage-1 binary.

    When testing an explicit Stage-1 binary (FERMIX_STAGE1_BIN / FERMIX1_BIN) or a refreshed
    bootstrap/seed/fermix1.c, strictly require exact parity with ssot/manifest.json.
    During the decoupled-seed transition window before seed-refresh updates fermix1.c,
    verify that bootstrap/stage1/src/cli.fmx matches ssot/manifest.json and compare the
    pre-refresh seed binary against its embedded version string.
    """
    comp_ver = str(manifest["compiler_version"])
    abi_ver = str(manifest["abi_version"])
    if uses_env_override and (os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")):
        return comp_ver, abi_ver
    seed_path = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
    if seed_path.is_file():
        seed_text = seed_path.read_text(encoding="utf-8", errors="ignore")
        expected_banner = f"fermix {comp_ver} (ABI {abi_ver})"
        if expected_banner not in seed_text:
            cli_text = (REPO_ROOT / "bootstrap" / "stage1" / "src" / "cli.fmx").read_text(encoding="utf-8")
            if expected_banner not in cli_text:
                raise AssertionError(
                    f"bootstrap/stage1/src/cli.fmx does not match ssot/manifest.json ({expected_banner})"
                )
            m = re.search(
                r'fermix ([0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.]+)?) \(ABI ([0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.]+)?)\)',
                seed_text,
            )
            if m:
                return m.group(1), m.group(2)
    return comp_ver, abi_ver
