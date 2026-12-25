"""Offline CLI contract matrix tests for the Stage-1 self-hosting compiler.

Builds `fermix1` from the pure-Fermix C seed, then exercises `check
--format=json`, `export-h --c-std=c89|c99|c23` (including C89 header syntax
hygiene), `bindgen-rust` (rustc type/syntax check), `emit-fmxi`, version/SSOT
sync with `ssot/manifest.json`, and invalid-argument exit codes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

try:
    from tests._stage1_harness import expected_stage1_versions
except ModuleNotFoundError:
    from _stage1_harness import expected_stage1_versions

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_C = REPO_ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
MANIFEST_PATH = REPO_ROOT / "ssot" / "manifest.json"
HEADER_FIXTURE = "examples/resilient_export.fmx"
PWT_FIXTURE = "examples/resilient_abi_upgrade/meter_pwt_v1.fmx"


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found (set CC or install gcc/clang)")


def _build_stage1(work: Path) -> Path:
    cc = _find_cc()
    exe = ".exe" if os.name == "nt" else ""
    out = work / f"fermix1{exe}"
    common = [
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        str(SEED_C),
        str(RUNTIME_C),
        f"-I{RUNTIME_DIR}",
        *([] if os.name == "nt" else ["-pthread"]),
        "-o",
        str(out),
    ]
    last_err = ""
    for std in ("c23", "c2x"):
        proc = subprocess.run(
            [cc, f"-std={std}", *common],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and out.is_file():
            return out
        last_err = (proc.stderr or proc.stdout).strip()
    raise RuntimeError(f"Failed to build Stage-1 seed with {cc}: {last_err[:500]}")


def _run(stage1: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(stage1), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _json_obj(raw: str, label: str) -> dict[str, Any]:
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise TypeError(f"{label} must decode to a JSON object")
    return parsed


class CliContractMatrixTests(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    work: Path
    stage1: Path

    @classmethod
    def setUpClass(cls) -> None:
        if not SEED_C.is_file():
            raise RuntimeError(f"Missing Stage-1 seed source: {SEED_C}")
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_cli_matrix_")
        cls.work = Path(cls._tmp.name)
        cls.stage1 = _build_stage1(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_check_format_json_and_diagnostics_contract(self) -> None:
        good = self.work / "good.fmx"
        good.write_text("module good_cli;\nfn main() -> i32 { return 0; }\n", encoding="utf-8")
        proc = _run(self.stage1, ["check", "--format=json", str(good)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        clean_diags = json.loads(proc.stdout)
        self.assertIsInstance(clean_diags, list)
        self.assertEqual(clean_diags, [])

        bad = self.work / "bad.fmx"
        bad.write_text(
            "module bad_cli;\nfn main() -> i32 { let x: i64 = true; return x; }\n",
            encoding="utf-8",
        )
        bad_json = _run(self.stage1, ["check", "--format=json", str(bad)])
        self.assertEqual(bad_json.returncode, 1)
        diags = json.loads(bad_json.stdout)
        self.assertIsInstance(diags, list)
        self.assertEqual(len(diags), 1)
        diag = diags[0]
        for key in (
            "file",
            "severity",
            "line",
            "col",
            "end_col",
            "code",
            "function",
            "message",
            "hint",
        ):
            self.assertIn(key, diag)
        self.assertEqual(diag["severity"], "error")
        self.assertEqual(diag["code"], "E1006")
        self.assertIsInstance(diag["line"], int)
        self.assertIsInstance(diag["message"], str)
        self.assertTrue(diag["message"])

        bad_text = _run(self.stage1, ["check", str(bad)])
        self.assertEqual(bad_text.returncode, 1)
        self.assertIn("E1006", bad_text.stdout + bad_text.stderr)

    def test_version_and_ssot_manifest_cross_check(self) -> None:
        manifest = _json_obj(MANIFEST_PATH.read_text(encoding="utf-8"), "manifest")
        proc = _run(self.stage1, ["version", "--format=json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = _json_obj(proc.stdout, "version --format=json")
        self.assertEqual(payload.get("compiler"), "fermix")
        exp_ver, exp_abi = expected_stage1_versions(manifest, uses_env_override=False)
        self.assertEqual(payload.get("version"), exp_ver)
        self.assertEqual(payload.get("abi"), exp_abi)

        text = _run(self.stage1, ["version"])
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn(
            f"fermix {exp_ver} (ABI {exp_abi})",
            text.stdout,
        )
        self.assertEqual(manifest["abi_protocol"], "FMX1")
        self.assertEqual(manifest["tv_schema"], "fmx-tv-v3")

        # Split Lean schema contract in `ssot/manifest.json`:
        # `lean_obligation_schema` (`fmx-lean-v1`, emitted by `emit-lean`) vs
        # `lean_bridge_schema` / `lean_schema` (`fmx-lean-v2`, formal bridge).
        self.assertEqual(manifest["lean_obligation_schema"], "fmx-lean-v1")
        self.assertEqual(manifest["lean_bridge_schema"], "fmx-lean-v2")
        self.assertEqual(manifest["lean_schema"], "fmx-lean-v2")

        cli_src = (REPO_ROOT / "bootstrap" / "stage1" / "src" / "cli.fmx").read_text(
            encoding="utf-8"
        )
        self.assertIn("  emit-core      ", cli_src)
        self.assertIn("  emit-fcore-v2  ", cli_src)
        self.assertEqual(
            cli_src.count(
                "Compilation profile: hosted|freestanding|audit|verify|library|kernel"
            ),
            3,
        )

    def test_export_h_standards_determinism_and_c89_hygiene(self) -> None:
        for std in ("c89", "c99", "c23"):
            with self.subTest(c_std=std):
                out_a = self.work / f"header_{std}_a.h"
                out_b = self.work / f"header_{std}_b.h"
                for target in (out_a, out_b):
                    proc = _run(
                        self.stage1,
                        ["export-h", f"--c-std={std}", HEADER_FIXTURE, "-o", str(target)],
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                text = out_a.read_text(encoding="utf-8")
                self.assertEqual(text, out_b.read_text(encoding="utf-8"))
                self.assertTrue(text.startswith("/* Generated by Fermix"))
                self.assertTrue(text.endswith("\n"))
                self.assertIn("fermix_vwt_t", text)
                self.assertIn("fmx_vwt_resilient_export_Account", text)
                self.assertIn("FERMIX_VWT_MAGIC", text)
                self.assertNotIn("internal_flags", text)

        c89_header = self.work / "header_c89_a.h"
        gcc = shutil.which("gcc")
        self.assertIsNotNone(gcc, "gcc is required for C89 header hygiene check")
        assert gcc is not None
        hygiene = subprocess.run(
            [gcc, "-std=c89", "-pedantic", "-Werror", "-fsyntax-only", str(c89_header)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            hygiene.returncode,
            0,
            f"C89 header hygiene failed: {hygiene.stderr or hygiene.stdout}",
        )

    def test_bindgen_rust_compiles_with_rustc_and_is_deterministic(self) -> None:
        out_a = self.work / "bindings_a.rs"
        out_b = self.work / "bindings_b.rs"
        for target in (out_a, out_b):
            proc = _run(self.stage1, ["bindgen-rust", HEADER_FIXTURE, "-o", str(target)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
        text_a = out_a.read_text(encoding="utf-8")
        self.assertEqual(text_a, out_b.read_text(encoding="utf-8"))
        self.assertIn("pub struct Money", text_a)
        self.assertIn("pub struct Account", text_a)
        self.assertIn("fn account_deposit", text_a)

        rustc = shutil.which("rustc")
        self.assertIsNotNone(rustc, "rustc is required for bindgen type/syntax validation")
        assert rustc is not None
        rmeta = self.work / "bindings.rmeta"
        compile_proc = subprocess.run(
            [
                rustc,
                "--edition",
                "2021",
                "--crate-type=lib",
                "--emit=metadata",
                str(out_a),
                "-o",
                str(rmeta),
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            compile_proc.returncode,
            0,
            f"rustc rejected bindgen output: {compile_proc.stderr}",
        )

    def test_emit_fmxi_determinism_protocol_and_pwt_summary(self) -> None:
        manifest = _json_obj(MANIFEST_PATH.read_text(encoding="utf-8"), "manifest")
        out_a = self.work / "iface_a.fmxi"
        out_b = self.work / "iface_b.fmxi"
        for target in (out_a, out_b):
            proc = _run(self.stage1, ["emit-fmxi", HEADER_FIXTURE, "-o", str(target)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
        text_a = out_a.read_text(encoding="utf-8")
        self.assertEqual(text_a, out_b.read_text(encoding="utf-8"))
        self.assertTrue(text_a.startswith("// fermix-module-interface v1.0\n"))
        self.assertIn(f'abi_version = "{manifest["abi_protocol"]}";', text_a)
        self.assertIn("@resilient pub struct Account;", text_a)
        self.assertIn('magic = "FMX1";', text_a)

        pwt_out = self.work / "meter.fmxi"
        pwt_proc = _run(self.stage1, ["emit-fmxi", PWT_FIXTURE, "-o", str(pwt_out)])
        self.assertEqual(pwt_proc.returncode, 0, pwt_proc.stderr)
        pwt_text = pwt_out.read_text(encoding="utf-8")
        self.assertIn("pwt fmx_pwt_meter_Meter", pwt_text)
        self.assertIn("slot[0]: value", pwt_text)
        self.assertIn("slot[1]: scaled", pwt_text)

    def test_invalid_cli_arguments_exit_nonzero(self) -> None:
        good = self.work / "good_args.fmx"
        good.write_text("module good_args;\nfn main() -> i32 { return 0; }\n", encoding="utf-8")
        cases: tuple[tuple[str, list[str]], ...] = (
            ("unknown-command", ["definitely-not-a-command"]),
            ("check-missing-input", ["check"]),
            ("check-bad-format", ["check", "--format=xml", str(good)]),
            ("check-zero-fuel", ["check", "--comptime-fuel=0", str(good)]),
            ("version-bad-format", ["version", "--format=xml"]),
            ("emit-tv-bad-mode", ["emit-tv", "--mode=bogus", str(good)]),
            ("emit-tv-missing-input", ["emit-tv", "--mode=defer"]),
            ("export-h-bad-c-std", ["export-h", "--c-std=bogus", str(good)]),
            ("bindgen-rust-unknown-option", ["bindgen-rust", "--bogus", str(good)]),
            ("emit-fmxi-missing-input", ["emit-fmxi"]),
            ("emit-core-missing-output", ["emit-core", str(good)]),
        )
        for label, args in cases:
            with self.subTest(case=label):
                proc = _run(self.stage1, args)
                self.assertEqual(proc.returncode, 2, f"{label} emitted rc={proc.returncode}")
                if label != "emit-core-missing-output":
                    self.assertTrue(
                        (proc.stderr or proc.stdout).strip(),
                        f"{label} should print an error or usage hint",
                    )


if __name__ == "__main__":
    unittest.main()
