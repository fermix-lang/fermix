#!/usr/bin/env python3
"""Contract-level differential verification for the pure-Fermix native backend.

Three-layer oracle for every fixture:
  1. Stage-1 C23 backend (`fermix emit`) compiled with the host C compiler
  2. N1 x86_64 SysV assembly backend (`fcore_to_x86_64`) assembled with the host C compiler
  3. N4 direct ELF64 backend (`fermix-native`) in both --O0 and --O2 modes

Asserts byte-identical stdout and identical exit codes, verifies the ELF64
multi-segment W^X layout (R-X / R-- / RW-) and RIP-relative data addressing,
and covers SysV AMD64 >16B sret, mixed INTEGER+SSE aggregates, and AL varargs.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
NATIVE_DIR = ROOT / "backends" / "native"
FIXTURES_DIR = NATIVE_DIR / "tests" / "fixtures"
TV_BACKEND_SRC = ROOT / "examples" / "native_backend_n3" / "fmx_tv_backend.fmx"

TV_EXPECTED_PIPELINE = ["CoreIR", "RTL", "LTL", "Linear", "Mach", "Asm"]
TV_EXPECTED_PASSES = [
    ("CoreIR->RTL", "CoreIR", "RTL"),
    ("RTL->RTL_Opt", "RTL", "RTL_Opt"),
    ("RTL->LTL", "RTL", "LTL"),
    ("LTL->Linear", "LTL", "Linear"),
    ("Linear->Mach", "Linear", "Mach"),
    ("Mach->Mach_Opt", "Mach", "Mach_Opt"),
    ("Mach->Asm", "Mach", "Asm"),
]
TV_CORPUS = (
    "test_loop_sum",
    "test_fib_multi",
    "test_spill_stress",
    "test_opt_cse_shl",
    "test_opt_bitwise_alg",
    "test_struct_array_ctrl",
)

SMOKE_EXPECTED_RC = {
    "test_fib_multi": 46,
    "test_loop_sum": 45,
    "test_opt_cse_shl": 45,
    "test_spill_stress": 63,
}

EXPECTED_STDOUT = {
    "strings_io": "42\nsum = 5\nhello\ntrue\nfalse\n",
    "floats_abi": "7.5\n3.75\n1\n0.5\n-2.25\n1\n10\n7.5\n",
    "struct_abi": "3\n7.5\n30\n1.25\n",
    "arrays_algo": "27\n6\n55\n",
    "varargs_abi": "79\n",
    "test_opt_bitwise_alg": "17\n282\n484\n356\n-8\n432099\n",
    "test_struct_array_ctrl": "181\n28\n3\n63\n",
}


def _load_build_module():
    spec = importlib.util.spec_from_file_location("fermix_native_build", NATIVE_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = _load_build_module()


def run(cmd: list[str], *, input_text: str | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=ROOT, input=input_text, text=True, capture_output=True, check=False, env=env)


def parse_elf64_loads(path: Path) -> tuple[int, list[dict[str, int]], bytes]:
    data = path.read_bytes()
    assert data[:4] == b"\x7fELF", "not an ELF file"
    assert data[4] == 2 and data[5] == 1, "not ELF64 little-endian"
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    assert e_type == 2 and e_machine == 62, f"unexpected ELF type/machine {e_type}/{e_machine}"
    e_entry = struct.unpack_from("<Q", data, 24)[0]
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 54)
    assert e_phentsize == 56, "unexpected phentsize"
    loads = []
    for i in range(e_phnum):
        base = e_phoff + i * e_phentsize
        p_type, p_flags = struct.unpack_from("<II", data, base)
        if p_type != 1:
            continue
        p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align = struct.unpack_from("<QQQQQQ", data, base + 8)
        loads.append(
            {
                "flags": p_flags,
                "offset": p_offset,
                "vaddr": p_vaddr,
                "paddr": p_paddr,
                "filesz": p_filesz,
                "memsz": p_memsz,
                "align": p_align,
            }
        )
    return e_entry, loads, data


def check_elf_wx(path: Path, *, need_rip_lea: bool = False, ro_contains: list[bytes] | None = None) -> bytes:
    entry, loads, data = parse_elf64_loads(path)
    assert len(loads) == 3, f"expected 3 PT_LOAD segments, got {len(loads)}: {loads}"
    flags = [s["flags"] for s in loads]
    assert flags == [5, 4, 6], f"expected R-X/R--/RW- flags [5,4,6], got {flags}"
    for seg in loads:
        assert (seg["flags"] & 3) != 3, "W^X violation: writable + executable segment"
        assert seg["vaddr"] % 4096 == 0, f"segment vaddr not page aligned: {seg}"
        assert seg["offset"] % 4096 == 0, f"segment offset not page aligned: {seg}"
        assert seg["align"] == 4096, f"unexpected p_align: {seg}"
        assert seg["filesz"] == seg["memsz"] and seg["memsz"] > 0
    # non-overlapping virtual ranges
    for a, b in zip(loads, loads[1:]):
        assert a["vaddr"] + a["memsz"] <= b["vaddr"], f"overlapping PT_LOAD segments: {a} {b}"
    assert loads[0]["vaddr"] <= entry < loads[0]["vaddr"] + loads[0]["memsz"], "entry not inside R-X segment"
    if ro_contains:
        ro = loads[1]
        ro_bytes = data[ro["offset"] : ro["offset"] + ro["filesz"]]
        for needle in ro_contains:
            assert needle in ro_bytes, f"rodata missing {needle!r}"
    if need_rip_lea:
        found = False
        for reg in range(16):
            rex = 0x48 | (((reg >> 3) & 1) << 2)
            modrm = ((reg & 7) << 3) | 5
            if bytes([rex, 0x8D, modrm]) in data:
                found = True
                break
        assert found, "expected RIP-relative LEA for data/string addressing"
    return data


def validate_rtl_rewrite(rw: dict[str, Any]) -> None:
    rule = rw.get("rule")
    lhs = rw.get("lhs")
    rhs = rw.get("rhs")
    res = rw.get("result")
    cert = rw.get("cert", "")
    assert cert, f"Empty cert in rewrite: {rw}"
    if rule == "const_fold_add":
        assert lhs + rhs == res, f"Invalid const_fold_add: {rw}"
    elif rule == "const_fold_sub":
        assert lhs - rhs == res, f"Invalid const_fold_sub: {rw}"
    elif rule == "const_fold_mul":
        assert lhs * rhs == res, f"Invalid const_fold_mul: {rw}"
    elif rule == "const_fold_neg":
        assert -lhs == res, f"Invalid const_fold_neg: {rw}"
    elif rule == "alg_add_zero":
        assert rhs == 0 and res == lhs, f"Invalid alg_add_zero: {rw}"
    elif rule == "alg_sub_zero":
        assert rhs == 0 and res == lhs, f"Invalid alg_sub_zero: {rw}"
    elif rule == "alg_sub_self":
        assert lhs == rhs and res == 0, f"Invalid alg_sub_self: {rw}"
    elif rule == "alg_mul_one":
        assert rhs == 1 and res == lhs, f"Invalid alg_mul_one: {rw}"
    elif rule == "alg_mul_zero":
        assert rhs == 0 and res == 0, f"Invalid alg_mul_zero: {rw}"
    elif rule in ("self_mov_elim", "const_prop_mov", "dce_pure_def"):
        pass
    else:
        raise AssertionError(f"Unknown RTL rewrite rule: {rw}")


def validate_regalloc(regalloc: dict[str, Any], fn_name: str) -> None:
    assert regalloc["k_regs"] == 3, f"{fn_name}: expected k_regs=3"
    assert regalloc["injection_verified"] is True, f"{fn_name}: injection_verified is False"

    alloc_map: list[dict[str, Any]] = regalloc["alloc_map"]
    live_entries = [e for e in alloc_map if e["live_end"] >= 0]

    for entry in live_entries:
        if entry["kind"] == "preg":
            assert 0 <= entry["preg_idx"] < 3, f"{fn_name}: bad preg_idx {entry}"
            assert entry["spill_slot"] == -1, f"{fn_name}: preg has spill_slot {entry}"
        elif entry["kind"] == "spill_slot":
            assert entry["spill_slot"] >= 0, f"{fn_name}: bad spill_slot {entry}"
            assert entry["preg_idx"] == -1, f"{fn_name}: spill has preg_idx {entry}"
        else:
            raise AssertionError(f"{fn_name}: live vreg has invalid kind: {entry}")

    for i in range(len(live_entries)):
        u = live_entries[i]
        for j in range(i + 1, len(live_entries)):
            v = live_entries[j]
            overlap = u["live_start"] <= v["live_end"] and v["live_start"] <= u["live_end"]
            if overlap:
                if u["kind"] == "preg" and v["kind"] == "preg":
                    assert u["preg_idx"] != v["preg_idx"], (
                        f"{fn_name}: overlapping live vregs {u['vreg']} and {v['vreg']} "
                        f"share preg {u['loc']}"
                    )
                if u["kind"] == "spill_slot" and v["kind"] == "spill_slot":
                    assert u["spill_slot"] != v["spill_slot"], (
                        f"{fn_name}: overlapping live vregs {u['vreg']} and {v['vreg']} "
                        f"share spill_slot {u['spill_slot']}"
                    )


def validate_tv_witness(
    data: dict[str, Any],
    expected_fns: list[str] | None,
    label: str,
) -> dict[str, int]:
    assert data.get("schema") == "fmx-tv-backend-v1", f"{label}: bad schema {data.get('schema')}"
    assert data.get("pipeline") == TV_EXPECTED_PIPELINE, (
        f"{label}: bad pipeline {data.get('pipeline')}"
    )

    fns: list[dict[str, Any]] = data.get("functions", [])
    assert fns, f"{label}: witness has no functions"
    fn_names = [f["name"] for f in fns]
    if expected_fns is not None:
        assert fn_names == expected_fns, (
            f"{label}: expected functions {expected_fns}, got {fn_names}"
        )

    total_rtl_rw = 0
    total_mach_rw = 0
    total_spills = 0

    for fn in fns:
        passes: list[dict[str, Any]] = fn["passes"]
        assert len(passes) == len(TV_EXPECTED_PASSES), (
            f"{fn['name']}: expected {len(TV_EXPECTED_PASSES)} passes, got {len(passes)}"
        )
        for idx, (p, (pname, pfrom, pto)) in enumerate(zip(passes, TV_EXPECTED_PASSES)):
            assert p["pass"] == pname, f"{fn['name']}: pass {idx} name {p['pass']} != {pname}"
            assert p["from"] == pfrom and p["to"] == pto
            assert p["before_count"] >= 0 and p["after_count"] >= 0
            if idx > 0:
                prev_after = passes[idx - 1]["after_count"]
                assert p["before_count"] == prev_after, (
                    f"{fn['name']}: count discontinuity at {pname}: "
                    f"prev_after={prev_after}, before={p['before_count']}"
                )

            if pname == "RTL->RTL_Opt":
                for rw in p["rewrites"]:
                    validate_rtl_rewrite(rw)
                    total_rtl_rw += 1
            elif pname == "RTL->LTL":
                validate_regalloc(p["regalloc"], fn["name"])
                total_spills += int(p["regalloc"]["n_spills"])
            elif pname == "Mach->Mach_Opt":
                for rw in p["rewrites"]:
                    assert rw["rule"] in ("mach_self_mov_elim", "mach_redundant_pair_elim"), (
                        f"{fn['name']}: unknown Mach rewrite rule {rw}"
                    )
                    assert rw.get("cert"), f"{fn['name']}: empty cert in Mach rewrite {rw}"
                    total_mach_rw += 1

    return {
        "n_functions": len(fns),
        "rtl_rewrites": total_rtl_rw,
        "mach_rewrites": total_mach_rw,
        "spills": total_spills,
    }


def extract_asm_symbols(asm_text: str) -> set[str]:
    return set(re.findall(r"^\s*\.globl\s+([A-Za-z_][A-Za-z0-9_]*)\s*$", asm_text, re.M))


def count_asm_instructions(asm_text: str) -> int:
    return sum(
        1
        for line in asm_text.splitlines()
        if line.startswith("    ") and not line.startswith("    .")
    )


def verify_core_to_asm_tv(
    witness: dict[str, Any],
    asm_o0: str,
    asm_o2: str,
    *,
    label: str,
    expected_fns: list[str] | None = None,
    require_o2_reduction: bool = False,
) -> dict[str, int]:
    """Validate fmx-tv witness and cross-check CoreIR->Asm symbols and counts."""
    stats = validate_tv_witness(witness, expected_fns, label)
    tv_fns = {fn["name"] for fn in witness["functions"]}
    syms_o0 = extract_asm_symbols(asm_o0)
    syms_o2 = extract_asm_symbols(asm_o2)
    missing_o0 = tv_fns - syms_o0
    missing_o2 = tv_fns - syms_o2
    assert not missing_o0, f"{label}: N1 --O0 asm missing TV functions: {sorted(missing_o0)}"
    assert not missing_o2, f"{label}: N1 --O2 asm missing TV functions: {sorted(missing_o2)}"
    ins_o0 = count_asm_instructions(asm_o0)
    ins_o2 = count_asm_instructions(asm_o2)
    assert ins_o0 > 0 and ins_o2 > 0, f"{label}: empty N1 asm output"
    if require_o2_reduction:
        assert ins_o2 < ins_o0, (
            f"{label}: expected N1 --O2 < --O0 insns: {ins_o2} >= {ins_o0}"
        )
    stats["asm_o0_insns"] = ins_o0
    stats["asm_o2_insns"] = ins_o2
    return stats


def main() -> int:
    cc = os.environ.get("CC") or build.find_cc()
    with tempfile.TemporaryDirectory(prefix="fermix_native_diff_") as tmp:
        work = Path(tmp)
        stage1 = build.build_stage1(cc=cc, out=work / "fermix1_stage1")
        native_bin = build.emit_and_build(
            stage1, NATIVE_DIR / "fermix_native.fmx", work / "fermix-native", cc=cc, work=work
        )
        n1_bin = build.emit_and_build(
            stage1, NATIVE_DIR / "fcore_to_x86_64.fmx", work / "fcore_to_x86_64", cc=cc, work=work
        )
        tv_bin = build.emit_and_build(
            stage1, TV_BACKEND_SRC, work / "fmx_tv_backend", cc=cc, work=work
        )

        fixtures = sorted(FIXTURES_DIR.glob("*.fmx"))
        assert fixtures, "no differential fixtures found"
        for fmx in fixtures:
            name = fmx.stem
            with tempfile.TemporaryDirectory(prefix=f"diff_{name}_", dir=work) as case_tmp:
                case_dir = Path(case_tmp)
                # Layer 1: C23 oracle
                c_path = case_dir / f"{name}.c"
                em_c = run([str(stage1), "emit", str(fmx), str(c_path)])
                assert em_c.returncode == 0, f"C23 emit failed for {name}: {em_c.stderr}"
                c23_bin = case_dir / f"{name}_c23"
                build._run_cc(
                    cc,
                    ["-O2", "-Wall", "-Wextra", "-Werror", str(c_path), str(ROOT / "runtime" / "fermix_std.c"), f"-I{ROOT / 'runtime'}", *([] if os.name == "nt" else ["-pthread"]), "-o", str(c23_bin)],
                )
                c23_run = run([str(c23_bin)])
                expected_rc = SMOKE_EXPECTED_RC.get(name, 0)
                assert c23_run.returncode == expected_rc, (
                    f"C23 rc mismatch for {name}: got {c23_run.returncode}, expected {expected_rc}\n{c23_run.stderr}"
                )
                if name in EXPECTED_STDOUT:
                    assert c23_run.stdout == EXPECTED_STDOUT[name], (
                        f"C23 stdout mismatch for {name}: {c23_run.stdout!r} != {EXPECTED_STDOUT[name]!r}"
                    )

                # F-Core v2 for both native layers
                fc2 = case_dir / f"{name}.fcore2"
                em2 = run([str(stage1), "emit-fcore-v2", str(fmx), str(fc2)])
                assert em2.returncode == 0, f"emit-fcore-v2 failed for {name}: {em2.stderr}"

                # Layer 2: N1 assembly -> native x86_64 (--O0 and --O2)
                fc2_text = fc2.read_text(encoding="utf-8")
                asm_by_opt: dict[str, str] = {}
                for opt in ("--O0", "--O2"):
                    asm_p = run([str(n1_bin), opt], input_text=fc2_text)
                    assert asm_p.returncode == 0, f"N1 {opt} emit failed for {name}: {asm_p.stderr}"
                    asm_by_opt[opt] = asm_p.stdout
                    tag = opt.lstrip("-")
                    asm_path = case_dir / f"{name}_{tag}.s"
                    asm_path.write_text(asm_p.stdout, encoding="utf-8")
                    n1_exe = case_dir / f"{name}_n1_{tag}"
                    build._run_cc(cc, [str(asm_path), "-o", str(n1_exe)])
                    n1_run = run([str(n1_exe)])
                    assert n1_run.returncode == c23_run.returncode, (
                        f"N1 {opt} rc mismatch for {name}: {n1_run.returncode} != {c23_run.returncode}\n{n1_run.stderr}"
                    )
                    assert n1_run.stdout == c23_run.stdout, f"N1 {opt} stdout mismatch for {name}: {n1_run.stdout!r} != {c23_run.stdout!r}"
                asm_o0 = asm_by_opt["--O0"]
                asm_o2 = asm_by_opt["--O2"]

                # Core-IR -> Asm translation validation (fmx-tv) differential check
                if name in TV_CORPUS:
                    fc1 = case_dir / f"{name}.fcore"
                    em1 = run([str(stage1), "emit-core", str(fmx), str(fc1)])
                    assert em1.returncode == 0, f"emit-core failed for {name}: {em1.stderr}"
                    tv_p = run([str(tv_bin)], input_text=fc1.read_text(encoding="utf-8"))
                    assert tv_p.returncode == 0, f"fmx_tv_backend failed for {name}: {tv_p.stderr}"
                    witness = json.loads(tv_p.stdout)
                    opt_fixture = name in (
                        "test_opt_cse_shl",
                        "test_opt_bitwise_alg",
                        "test_struct_array_ctrl",
                    )
                    verify_core_to_asm_tv(
                        witness,
                        asm_o0,
                        asm_o2,
                        label=name,
                        require_o2_reduction=opt_fixture,
                    )

                # Layer 3: N4 direct ELF64 (--O0 and --O2), executed without PATH tools
                elf_o0 = case_dir / f"{name}_o0.elf"
                elf_o2 = case_dir / f"{name}_o2.elf"
                for opt, elf in (("--O0", elf_o0), ("--O2", elf_o2)):
                    comp = run([str(native_bin), opt, str(fc2), "-o", str(elf)])
                    assert comp.returncode == 0, f"fermix-native {opt} failed for {name}: {comp.stdout}{comp.stderr}"
                    assert elf.is_file() and elf.stat().st_size > 0
                    minimal_env = {"PATH": "/nonexistent", **{k: v for k, v in os.environ.items() if k in ("HOME", "LANG", "LC_ALL")}}
                    nr = run([str(elf)], env=minimal_env)
                    assert nr.returncode == c23_run.returncode, (
                        f"N4 {opt} rc mismatch for {name}: {nr.returncode} != {c23_run.returncode}\n{nr.stderr}"
                    )
                    assert nr.stdout == c23_run.stdout, f"N4 {opt} stdout mismatch for {name}: {nr.stdout!r} != {c23_run.stdout!r}"

                # ELF W^X / RIP-relative / rodata string checks
                ro_needles = [b"hello"] if name == "strings_io" else None
                check_elf_wx(elf_o2, need_rip_lea=(name in ("strings_io", "floats_abi", "struct_abi")), ro_contains=ro_needles)

                # Varargs AL static checks on generated native code
                if name == "varargs_abi":
                    assert "movl $1, %eax" in asm_o2 and "call weighted3@PLT" in asm_o2
                    elf_bytes = check_elf_wx(elf_o2)
                    assert b"\xb8\x01\x00\x00\x00\xe8" in elf_bytes, "expected movl $1,%eax before native call (AL varargs)"
                if name == "floats_abi":
                    assert "movl $1, %eax" in asm_o2, "expected AL=1 before variadic printf call in N1"
                    elf_bytes = check_elf_wx(elf_o2)
                    assert b"\xb8\x02\x00\x00\x00\xe8" in elf_bytes, "expected AL=2 before addf call in native ELF"

                # N2 optimization effectiveness checks (--O2 vs --O0)
                if name in ("test_opt_cse_shl", "test_opt_bitwise_alg", "test_struct_array_ctrl"):
                    ins_o0 = [ln for ln in asm_o0.splitlines() if ln.startswith("    ") and not ln.startswith("    .")]
                    ins_o2 = [ln for ln in asm_o2.splitlines() if ln.startswith("    ") and not ln.startswith("    .")]
                    assert len(ins_o2) < len(ins_o0), f"expected N1 --O2 < --O0 insns for {name}: {len(ins_o2)} >= {len(ins_o0)}"
                    _, loads_o0, _ = parse_elf64_loads(elf_o0)
                    _, loads_o2, _ = parse_elf64_loads(elf_o2)
                    assert loads_o2[0]["filesz"] < loads_o0[0]["filesz"], (
                        f"expected N4 --O2 .text < --O0 .text for {name}: {loads_o2[0]['filesz']} >= {loads_o0[0]['filesz']}"
                    )
                if name == "test_opt_cse_shl":
                    assert "addq %rax, %rax" in asm_o2, "expected *2 strength reduction in --O2"
                    assert "addq $3, %rax" in asm_o2, "expected immediate ALU folding in --O2"
                    assert "jge .Lf" in asm_o2, "expected fused compare-branch in --O2"
                if name == "test_opt_bitwise_alg":
                    assert "shlq $" in asm_o2, "expected power-of-2 / constant shlq $k in --O2"
                    assert "sarq $" in asm_o2, "expected constant sarq $k in --O2"

                # ABI-specific output assertions (sret >16B, mixed INTEGER+SSE)
                if name == "struct_abi":
                    assert c23_run.stdout == "3\n7.5\n30\n1.25\n"

        # External C variadic interop (N1 layer): validates AL=1 for SSE vararg
        va_fmx = work / "va_probe.fmx"
        va_fmx.write_text(
            'module va_probe;\n'
            'extern "C" fn va_probe(n: i64, a: i64, b: f64) -> i64;\n'
            'fn main() -> i32 using (FFI, IO) {\n'
            '    @print(va_probe(1, 2, 1.5));\n'
            '    return 0;\n'
            '}\n',
            encoding="utf-8",
        )
        va_fc2 = work / "va_probe.fcore2"
        p = run([str(stage1), "emit-fcore-v2", str(va_fmx), str(va_fc2)])
        assert p.returncode == 0, p.stderr
        asm_p = run([str(n1_bin)], input_text=va_fc2.read_text(encoding="utf-8"))
        assert asm_p.returncode == 0, asm_p.stderr
        assert "movl $1, %eax" in asm_p.stdout and "call va_probe@PLT" in asm_p.stdout
        va_s = work / "va_probe.s"
        va_s.write_text(asm_p.stdout, encoding="utf-8")
        va_c = work / "va_probe_harness.c"
        va_c.write_text(
            "#include <stdarg.h>\n"
            "#include <stdint.h>\n"
            "int64_t va_probe(int64_t n, ...) {\n"
            "    va_list ap;\n"
            "    va_start(ap, n);\n"
            "    int64_t a = va_arg(ap, int64_t);\n"
            "    double b = va_arg(ap, double);\n"
            "    va_end(ap);\n"
            "    return n + a + (int64_t)(b * 4);\n"
            "}\n",
            encoding="utf-8",
        )
        va_exe = work / "va_probe_exe"
        build._run_cc(cc, [str(va_s), str(va_c), "-o", str(va_exe)])
        va_run = run([str(va_exe)])
        assert va_run.returncode == 0 and va_run.stdout == "9\n", (
            f"varargs AL interop mismatch: rc={va_run.returncode}, stdout={va_run.stdout!r}, stderr={va_run.stderr}"
        )

    print("ALL NATIVE DIFFERENTIAL CHECKS PASSED: C23 == N1 == N4 (--O0/--O2), W^X ELF64, sret/mixed-SSE/AL.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
