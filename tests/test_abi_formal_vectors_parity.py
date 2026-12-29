"""Cross-repo ABI v1.0 golden-vector parity test (`fermix` <-> `fermix-formal`).

Verifies that Fermix's emitted C23 headers (`abi_ir.fmx`, `emit_expr_types.fmx`),
Rust bindings (`abi_ir.fmx`), and runtime (`runtime/fermix_std.c`) match every
golden constant exported by `fermix-formal`:
  `lake exe fmx-tv --emit-abi-v1-header-vectors`

When `FERMIX_FORMAL_ROOT` (or sibling `../fermix-formal`) is present and `lake`
is available, the test dynamically runs `fmx-tv --emit-abi-v1-header-vectors`
to lock live SSOT parity without hardcoding drift.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Canonical fallback snapshot matching `fermix-formal@9896041`
# (`tests/test_abi_header_vectors.py`). Overridden live when `lake` +
# `fermix-formal` are available in the environment.
SNAPSHOT_VECTORS: dict[str, object] = {
    "schema": "fmx-abi-v1-header-vectors-v1",
    "abi_header": {
        "magic": 0x464D5831,
        "major": 1,
        "bytes": 16,
        "compat_mask": 0x0000FFFF,
        "incompat_mask": 0xFFFF0000,
    },
    "pwt_header": {
        "bytes": 64,
        "drop_fn_offset": 64,
    },
    "closure_vtable_option_b": {
        "drop_offset": 16,
        "lp64_call_offset": 24,
        "lp64_bytes": 32,
        "ilp32_call_offset": 20,
        "ilp32_bytes": 24,
    },
    "generic_buf_handle": {
        "bytes": 24,
    },
}


def _load_formal_vectors() -> tuple[dict[str, object], str]:
    candidates: list[Path] = []
    env_root = os.environ.get("FERMIX_FORMAL_ROOT")
    if env_root:
        candidates.append(Path(env_root))
    candidates.append(ROOT.parent / "fermix-formal")
    if shutil.which("lake"):
        for cand in candidates:
            if (cand / "lakefile.lean").is_file() or (cand / "lakefile.toml").is_file():
                proc = subprocess.run(
                    ["lake", "exe", "fmx-tv", "--emit-abi-v1-header-vectors"],
                    cwd=cand,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                if proc.returncode == 0:
                    return json.loads(proc.stdout), f"live:{cand}"
    return SNAPSHOT_VECTORS, "snapshot:9896041"


class AbiFormalVectorsParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.vectors, cls.source = _load_formal_vectors()
        cls.abi_ir = (ROOT / "bootstrap" / "stage1" / "src" / "abi_ir.fmx").read_text(encoding="utf-8")
        cls.cli = (ROOT / "bootstrap" / "stage1" / "src" / "cli.fmx").read_text(encoding="utf-8")
        cls.emit_c23_types = (ROOT / "bootstrap" / "stage1" / "src" / "emit_c23_types.fmx").read_text(encoding="utf-8")
        cls.emit_expr_types = (ROOT / "bootstrap" / "stage1" / "src" / "emit_expr_types.fmx").read_text(encoding="utf-8")
        cls.runtime_c = (ROOT / "runtime" / "fermix_std.c").read_text(encoding="utf-8")

    def test_abi_header_golden_constants_match_c_and_rust(self) -> None:
        hdr = self.vectors["abi_header"]
        assert isinstance(hdr, dict)
        magic_hex = f"0x{int(hdr['magic']):08X}"
        compat_hex = f"0x{int(hdr['compat_mask']):08X}"
        incompat_hex = f"0x{int(hdr['incompat_mask']):08X}"
        compat_rs = f"0x{int(hdr['compat_mask']):08X}"
        compat_rs = f"{compat_rs[:6]}_{compat_rs[6:]}"
        incompat_rs = f"0x{int(hdr['incompat_mask']):08X}"
        incompat_rs = f"{incompat_rs[:6]}_{incompat_rs[6:]}"

        # C emitter checks
        self.assertIn(f"#define FERMIX_ABI_MAGIC UINT32_C({magic_hex})", self.abi_ir)
        self.assertIn(f"#define FERMIX_ABI_MAJOR {int(hdr['major'])}U", self.abi_ir)
        self.assertIn(f"#define FERMIX_ABI_HEADER_BYTES {int(hdr['bytes'])}U", self.abi_ir)
        self.assertIn(f"#define FERMIX_ABI_FLAG_COMPAT_MASK UINT32_C({compat_hex})", self.abi_ir)
        self.assertIn(f"#define FERMIX_ABI_FLAG_INCOMPAT_MASK UINT32_C({incompat_hex})", self.abi_ir)
        self.assertIn(f'sizeof(FmxAbiHeader) == {int(hdr["bytes"])}', self.abi_ir)

        # Rust emitter checks
        self.assertIn(f"pub const FERMIX_ABI_MAGIC: u32 = {magic_hex};", self.abi_ir)
        self.assertIn(f"pub const FERMIX_ABI_MAJOR: u16 = {int(hdr['major'])};", self.abi_ir)
        self.assertIn(f"pub const FERMIX_ABI_HEADER_BYTES: usize = {int(hdr['bytes'])};", self.abi_ir)
        self.assertIn(f"pub const FERMIX_ABI_FLAG_COMPAT_MASK: u32 = {compat_rs};", self.abi_ir)
        self.assertIn(f"pub const FERMIX_ABI_FLAG_INCOMPAT_MASK: u32 = {incompat_rs};", self.abi_ir)
        self.assertIn(f"const _: [u8; {int(hdr['bytes'])}] = [0; core::mem::size_of::<FmxAbiHeader>()];", self.abi_ir)

        # Runtime C mask parity
        self.assertIn(f"#define FERMIX_ABI_FLAG_COMPAT_MASK UINT32_C({compat_hex})", self.runtime_c)

    def test_pwt_header_and_fail_closed_validation_match_vectors(self) -> None:
        pwt = self.vectors["pwt_header"]
        assert isinstance(pwt, dict)
        pwt_bytes = int(pwt["bytes"])
        self.assertEqual(int(pwt["drop_fn_offset"]), pwt_bytes)
        self.assertIn(f"#define FERMIX_PWT_HEADER_BYTES {pwt_bytes}U", self.abi_ir)
        self.assertIn(f"sizeof(FmxPwtHeader) == {pwt_bytes}", self.abi_ir)
        self.assertIn(f"pub const FERMIX_PWT_HEADER_BYTES: usize = {pwt_bytes};", self.cli)
        self.assertIn(f"const _: [u8; {pwt_bytes}] = [0; core::mem::size_of::<FmxPwtHeader>()];", self.cli)
        # Ensure _pad == 0 and INCOMPAT_MASK fail-closed checks remain locked
        self.assertIn("pwt->_pad != 0U", self.abi_ir)
        self.assertIn("pwt->header.flags & FERMIX_ABI_FLAG_INCOMPAT_MASK", self.abi_ir)
        # Confirm drop_fn immediately follows FmxPwtHeader
        self.assertIn("FmxPwtHeader header;\\n    void (*drop_fn)(void *);", self.emit_c23_types)

    def test_closure_vtable_option_b_layout_matches_vectors(self) -> None:
        cvt = self.vectors["closure_vtable_option_b"]
        assert isinstance(cvt, dict)
        drop_off = int(cvt["drop_offset"])
        lp64_call = int(cvt["lp64_call_offset"])
        lp64_bytes = int(cvt["lp64_bytes"])
        ilp32_call = int(cvt["ilp32_call_offset"])
        ilp32_bytes = int(cvt["ilp32_bytes"])

        self.assertIn(f"drop) == {drop_off}", self.emit_expr_types)
        self.assertIn(f") == {lp64_bytes}", self.emit_expr_types)
        self.assertIn(f"call) == {lp64_call}", self.emit_expr_types)
        self.assertIn(f") == {ilp32_bytes}", self.emit_expr_types)
        self.assertIn(f"call) == {ilp32_call}", self.emit_expr_types)

        self.assertIn(f'offsetof(FmxClosureVTable_i64_unit, drop) == {drop_off}', self.runtime_c)
        self.assertNotIn("FmxClosureFn", self.abi_ir)
        self.assertNotIn("FmxClosureFn", self.emit_expr_types)
        self.assertNotIn("FmxClosureFn", self.runtime_c)

    def test_generic_buf_handle_and_vwt_pad_guards_match_vectors(self) -> None:
        gbuf = self.vectors["generic_buf_handle"]
        assert isinstance(gbuf, dict)
        gbuf_bytes = int(gbuf["bytes"])
        self.assertIn(f"sizeof(FmxGenericBufHandle) == {gbuf_bytes}", self.abi_ir)
        # Ensure Rust FmxGenericBufHandle stays 24B view-only with explicit 32-bit _pad
        self.assertIn("pub struct FmxGenericBufHandle", self.abi_ir)
        self.assertIn("pub _pad: u32", self.abi_ir)
        # Ensure VWT zero-padding check remains enforced in fmx_vwt_valid
        self.assertIn("v->_pad0!=0U||v->_pad1!=0U", self.abi_ir)
        self.assertIsNotNone(re.search(r"sizeof\(fermix_vwt_t\) == 144", self.abi_ir))
        self.assertIsNotNone(re.search(r"size_of::<fermix_vwt_t>\(\)", self.abi_ir))


if __name__ == "__main__":
    unittest.main()
