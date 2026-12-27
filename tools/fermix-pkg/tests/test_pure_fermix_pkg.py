"""Comprehensive positive & adversarial tests for pure-Fermix `fermix-pkg` (#264)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = TOOL_DIR.parent.parent

# Load sibling build.py and Python reference modules (fmxlib, crypto_registry)
sys.path.insert(0, str(TOOL_DIR.parent))
from importlib import import_module

_build_spec = importlib.util.spec_from_file_location("fermix_pkg_build", TOOL_DIR / "build.py")
assert _build_spec and _build_spec.loader
_build_mod = importlib.util.module_from_spec(_build_spec)
_build_spec.loader.exec_module(_build_mod)

# Load Python reference fmxlib & crypto_registry for cross-verification
_pkg_name = "fermix_pkg_ref"
if _pkg_name not in sys.modules:
    import types
    pkg_mod = types.ModuleType(_pkg_name)
    pkg_mod.__path__ = [str(TOOL_DIR)]
    sys.modules[_pkg_name] = pkg_mod

crypto_registry = import_module(f"{_pkg_name}.crypto_registry")
fmxlib_ref = import_module(f"{_pkg_name}.fmxlib")

# RFC 8032 Section 7.1 test vectors
RFC8032_VEC1_SEED = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
RFC8032_VEC1_PUB = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
RFC8032_VEC2_SEED = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb"
RFC8032_VEC2_PUB = "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"


def _extract_entry_map(archive_bytes: bytes) -> dict[str, bytes]:
    arch = fmxlib_ref.parse_archive(archive_bytes)
    return {e.name: arch.read_entry(e.name) for e in arch.entries}


def _repack_with_custom_entry(
    archive_bytes: bytes,
    override_name: str,
    override_bytes: bytes,
) -> bytes:
    """Parse an FMXPKG1 archive with Python reference and replace/inject one entry."""
    entry_map = _extract_entry_map(archive_bytes)
    entry_map[override_name] = override_bytes
    return fmxlib_ref.pack_entries(entry_map)


class TestPureFermixPkg(unittest.TestCase):
    """End-to-end tests of pure-Fermix fermix-pkg compiled with Stage-1 + C23 -Werror + ASan/UBSan."""

    _tmp_dir: tempfile.TemporaryDirectory[str]
    _bin_path: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_dir = tempfile.TemporaryDirectory(prefix="test_pure_fmxpkg_")
        cls._bin_path = Path(cls._tmp_dir.name) / "fermix-pkg-asan"
        fermix1 = _build_mod.find_fermix1(None, seed_dir=Path(cls._tmp_dir.name))
        cc = _build_mod.find_cc(None)
        _build_mod.build_fermix_pkg(
            output=cls._bin_path,
            fermix1=fermix1,
            cc=cc,
            sanitize=True,
            check_freestanding=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_dir.cleanup()

    def _run_pkg(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self._bin_path), *args],
            text=True,
            errors="replace",
            capture_output=True,
            timeout=30,
            check=False,
        )

    def _create_sample_inputs(self, workdir: Path) -> tuple[Path, Path, Path]:
        hdr = workdir / "public.h"
        obj_x86 = workdir / "libdemo_x86.o"
        obj_arm = workdir / "libdemo_arm.o"
        hdr.write_text("/* FMX1 public header */\nint fmx_demo_add(int a, int b);\n", encoding="utf-8")
        obj_x86.write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"x86_64-machine-code-payload" * 4)
        obj_arm.write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"aarch64-machine-code-payload" * 4)
        return hdr, obj_x86, obj_arm

    def _pack_sample(
        self,
        workdir: Path,
        out_name: str = "demo.fmxlib",
        caps: tuple[str, ...] = ("NET_CLIENT", "FS_READ"),
    ) -> tuple[Path, Path, Path, Path]:
        hdr, obj_x86, obj_arm = self._create_sample_inputs(workdir)
        out_path = workdir / out_name
        cmd = [
            "pack",
            "--name", "demo-lib",
            "--version", "1.2.3",
            "--abi-version", "FMX1",
            "--header", str(hdr),
            "--obj", f"x86_64-linux-gnu={obj_x86}",
            "--obj", f"aarch64-linux-gnu={obj_arm}",
        ]
        for cap in caps:
            cmd.extend(["--capability", cap])
        cmd.extend(["-o", str(out_path)])
        proc = self._run_pkg(*cmd)
        self.assertEqual(proc.returncode, 0, f"pack failed: {proc.stdout}\n{proc.stderr}")
        return out_path, hdr, obj_x86, obj_arm

    # -----------------------------------------------------------------------
    # Positive Tests
    # -----------------------------------------------------------------------

    def test_version_and_rfc8032_keygen_vectors(self) -> None:
        v = self._run_pkg("--version")
        self.assertEqual(v.returncode, 0)
        self.assertIn("pure-Fermix", v.stdout)

        k1 = self._run_pkg("keygen", "--seed-hex", RFC8032_VEC1_SEED)
        self.assertEqual(k1.returncode, 0, k1.stdout + k1.stderr)
        self.assertIn(f"pubkey={RFC8032_VEC1_PUB}", k1.stdout)
        expected_kid1 = hashlib.sha256(bytes.fromhex(RFC8032_VEC1_PUB)).digest()[:16].hex()
        self.assertIn(f"key_id={expected_kid1}", k1.stdout)

        k2 = self._run_pkg("keygen", "--seed-hex", RFC8032_VEC2_SEED)
        self.assertEqual(k2.returncode, 0, k2.stdout + k2.stderr)
        self.assertIn(f"pubkey={RFC8032_VEC2_PUB}", k2.stdout)

    def test_deterministic_pack_inspect_verify_extract_and_python_cross_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            p1, _hdr, obj_x86, _ = self._pack_sample(wd, "a.fmxlib", caps=("NET_CLIENT", "FS_READ"))
            p2, _, _, _ = self._pack_sample(wd, "b.fmxlib", caps=("FS_READ", "NET_CLIENT", "FS_READ"))

            b1 = p1.read_bytes()
            b2 = p2.read_bytes()
            # Deterministic packing with canonical sorting/dedup of capabilities
            self.assertEqual(b1, b2)

            # Cross-verify with Python reference verifier
            _, manifest = fmxlib_ref.verify_archive(b1, expected_target="x86_64-linux-gnu", expected_abi_version="FMX1")
            self.assertEqual(manifest["name"], "demo-lib")
            self.assertEqual(manifest["capabilities"], ["FS_READ", "NET_CLIENT"])
            self.assertEqual(manifest["targets"], ["aarch64-linux-gnu", "x86_64-linux-gnu"])

            # Pure-Fermix inspect
            insp = self._run_pkg("inspect", str(p1))
            self.assertEqual(insp.returncode, 0, insp.stdout + insp.stderr)
            self.assertIn("abi/public.h", insp.stdout)
            self.assertIn("meta/manifest.json", insp.stdout)
            self.assertIn("obj/x86_64-linux-gnu.o", insp.stdout)

            # Pure-Fermix verify (positive & negative target/abi)
            ver = self._run_pkg("verify", str(p1), "--target", "x86_64-linux-gnu", "--abi-version", "FMX1")
            self.assertEqual(ver.returncode, 0, ver.stdout + ver.stderr)

            bad_tgt = self._run_pkg("verify", str(p1), "--target", "riscv64-linux-gnu")
            self.assertNotEqual(bad_tgt.returncode, 0)

            bad_abi = self._run_pkg("verify", str(p1), "--abi-version", "FMX2")
            self.assertNotEqual(bad_abi.returncode, 0)

            # Pure-Fermix extract-obj
            out_obj = wd / "extracted.o"
            ext = self._run_pkg("extract-obj", str(p1), "--target", "x86_64-linux-gnu", "-o", str(out_obj))
            self.assertEqual(ext.returncode, 0, ext.stdout + ext.stderr)
            self.assertEqual(out_obj.read_bytes(), obj_x86.read_bytes())

    def test_sign_and_verify_sig_roundtrip_and_envelope_cross_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            unsigned_path, _hdr, _, _ = self._pack_sample(wd)
            signed_path = wd / "demo.signed.fmxlib"

            sign_proc = self._run_pkg(
                "sign", str(unsigned_path),
                "--seed-hex", RFC8032_VEC1_SEED,
                "-o", str(signed_path),
            )
            self.assertEqual(sign_proc.returncode, 0, sign_proc.stdout + sign_proc.stderr)

            # Cross-verify envelope structure via Python crypto_registry
            signed_bytes = signed_path.read_bytes()
            entry_map = _extract_entry_map(signed_bytes)
            self.assertIn("meta/signature.fmxenv", entry_map)
            env_bytes = entry_map["meta/signature.fmxenv"]
            env = crypto_registry.parse_inline_envelope(
                env_bytes,
                allowed_extension_ids=(0x8001,),
            )
            self.assertEqual(env.alg_id, 0x8001)
            self.assertEqual(env.hash_id, 0x01)
            self.assertEqual(env.sig_len, 64)
            self.assertEqual(len(env.sig_bytes), 64)
            self.assertEqual(env.key_id.hex(), hashlib.sha256(bytes.fromhex(RFC8032_VEC1_PUB)).digest()[:16].hex())

            # Pure-Fermix verify-sig succeeds
            expected_kid = hashlib.sha256(bytes.fromhex(RFC8032_VEC1_PUB)).digest()[:16].hex()
            ver = self._run_pkg(
                "verify-sig", str(signed_path),
                "--pubkey-hex", RFC8032_VEC1_PUB,
                "--expected-key-id", expected_kid,
                "--target", "x86_64-linux-gnu",
                "--abi-version", "FMX1",
            )
            self.assertEqual(ver.returncode, 0, ver.stdout + ver.stderr)
            self.assertIn("signature verified OK", ver.stdout)

            # Canonical cap order invariance (passing reversed --cap order still verifies)
            ver_reordered = self._run_pkg(
                "verify-sig", str(signed_path),
                "--pubkey-hex", RFC8032_VEC1_PUB,
                "--cap", "NET_CLIENT",
                "--cap", "FS_READ",
            )
            self.assertEqual(ver_reordered.returncode, 0, ver_reordered.stdout + ver_reordered.stderr)

    # -----------------------------------------------------------------------
    # Adversarial Fail-Closed Tests
    # -----------------------------------------------------------------------

    def test_adversarial_payload_tamper_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            unsigned_path, _, _, _ = self._pack_sample(wd)
            signed_path = wd / "demo.signed.fmxlib"
            self.assertEqual(
                self._run_pkg("sign", str(unsigned_path), "--seed-hex", RFC8032_VEC1_SEED, "-o", str(signed_path)).returncode,
                0,
            )

            # Tamper payload AND update manifest sha256 + container CRCs so ONLY signature binding catches it
            signed_bytes = signed_path.read_bytes()
            entry_map = _extract_entry_map(signed_bytes)
            tampered_obj = bytearray(entry_map["obj/x86_64-linux-gnu.o"])
            tampered_obj[-1] ^= 0x01
            entry_map["obj/x86_64-linux-gnu.o"] = bytes(tampered_obj)
            manifest = json.loads(entry_map["meta/manifest.json"].decode("utf-8"))
            manifest["entries"]["obj/x86_64-linux-gnu.o"]["sha256"] = hashlib.sha256(
                entry_map["obj/x86_64-linux-gnu.o"]
            ).hexdigest()
            entry_map["meta/manifest.json"] = (
                json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
            )
            tampered_path = wd / "tampered_payload.fmxlib"
            tampered_path.write_bytes(fmxlib_ref.pack_entries(entry_map))

            # Container verify passes (manifest + CRCs were re-forged), but verify-sig MUST fail-closed!
            self.assertEqual(self._run_pkg("verify", str(tampered_path)).returncode, 0)
            res = self._run_pkg("verify-sig", str(tampered_path), "--pubkey-hex", RFC8032_VEC1_PUB)
            self.assertNotEqual(res.returncode, 0, "payload tamper MUST fail-closed")

    def test_adversarial_abi_hash_tamper_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            unsigned_path, _, _, _ = self._pack_sample(wd)
            signed_path = wd / "demo.signed.fmxlib"
            self.assertEqual(
                self._run_pkg("sign", str(unsigned_path), "--seed-hex", RFC8032_VEC1_SEED, "-o", str(signed_path)).returncode,
                0,
            )

            # 1. Explicit mismatched --abi-hash fails-closed
            wrong_abi_hash = "00" * 32
            res1 = self._run_pkg(
                "verify-sig", str(signed_path),
                "--pubkey-hex", RFC8032_VEC1_PUB,
                "--abi-hash", wrong_abi_hash,
            )
            self.assertNotEqual(res1.returncode, 0, "ABI hash mismatch MUST fail-closed")

            # 2. Tampering abi/public.h (even with re-forged manifest) fails-closed
            signed_bytes = signed_path.read_bytes()
            entry_map = _extract_entry_map(signed_bytes)
            entry_map["abi/public.h"] = entry_map["abi/public.h"] + b"/* evil */\n"
            manifest = json.loads(entry_map["meta/manifest.json"].decode("utf-8"))
            manifest["entries"]["abi/public.h"]["sha256"] = hashlib.sha256(entry_map["abi/public.h"]).hexdigest()
            manifest["entries"]["abi/public.h"]["size"] = len(entry_map["abi/public.h"])
            entry_map["meta/manifest.json"] = (
                json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
            )
            tampered_hdr = wd / "tampered_abi.fmxlib"
            tampered_hdr.write_bytes(fmxlib_ref.pack_entries(entry_map))
            res2 = self._run_pkg("verify-sig", str(tampered_hdr), "--pubkey-hex", RFC8032_VEC1_PUB)
            self.assertNotEqual(res2.returncode, 0, "tampered abi/public.h MUST fail-closed")

    def test_adversarial_declared_caps_and_untrusted_asm_tamper_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            unsigned_path, _, _, _ = self._pack_sample(wd, caps=("FS_READ", "NET_CLIENT"))
            signed_path = wd / "demo.signed.fmxlib"
            self.assertEqual(
                self._run_pkg(
                    "sign", str(unsigned_path),
                    "--seed-hex", RFC8032_VEC1_SEED,
                    "--has-untrusted-asm", "0",
                    "-o", str(signed_path),
                ).returncode,
                0,
            )

            # Flip has_untrusted_asm 0 -> 1
            res_asm = self._run_pkg(
                "verify-sig", str(signed_path),
                "--pubkey-hex", RFC8032_VEC1_PUB,
                "--has-untrusted-asm", "1",
            )
            self.assertNotEqual(res_asm.returncode, 0, "has_untrusted_asm tamper MUST fail-closed")

            # Tamper declared_caps via --cap override
            res_cap = self._run_pkg(
                "verify-sig", str(signed_path),
                "--pubkey-hex", RFC8032_VEC1_PUB,
                "--cap", "FS_READ",
                "--cap", "FS_WRITE",
            )
            self.assertNotEqual(res_cap.returncode, 0, "declared_caps tamper MUST fail-closed")

            # Ring 3 capability ceiling enforcement on 0x8001 (RING0_EXEC / BRIDGE_CTL)
            priv_unsigned, _, _, _ = self._pack_sample(wd, "priv.fmxlib", caps=("RING0_EXEC",))
            res_priv = self._run_pkg(
                "sign", str(priv_unsigned),
                "--seed-hex", RFC8032_VEC1_SEED,
                "-o", str(wd / "priv.signed.fmxlib"),
            )
            self.assertNotEqual(res_priv.returncode, 0, "RING0_EXEC on 0x8001 MUST fail-closed")

            bridge_unsigned, _, _, _ = self._pack_sample(wd, "bridge.fmxlib", caps=("BRIDGE_CTL",))
            res_bridge = self._run_pkg(
                "sign", str(bridge_unsigned),
                "--seed-hex", RFC8032_VEC1_SEED,
                "-o", str(wd / "bridge.signed.fmxlib"),
            )
            self.assertNotEqual(res_bridge.returncode, 0, "BRIDGE_CTL on 0x8001 MUST fail-closed")

    def test_adversarial_fail_closed_pq_and_disabled_0x0101_algorithms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            unsigned_path, _, _, _ = self._pack_sample(wd)
            signed_path = wd / "demo.signed.fmxlib"
            self.assertEqual(
                self._run_pkg("sign", str(unsigned_path), "--seed-hex", RFC8032_VEC1_SEED, "-o", str(signed_path)).returncode,
                0,
            )
            base_bytes = signed_path.read_bytes()

            # 0x0007..0x0009 (PQ/Hybrid), 0x0003 (Hybrid), 0x0101 (disabled legacy)
            for alg_id, sig_len in [
                (0x0007, 4627),
                (0x0008, 4723),
                (0x0009, 4741),
                (0x0003, 3373),
                (0x0101, 64),
            ]:
                # Must fail-closed on sign
                res_sign = self._run_pkg(
                    "sign", str(unsigned_path),
                    "--seed-hex", RFC8032_VEC1_SEED,
                    "--alg-id", hex(alg_id),
                    "-o", str(wd / f"forged_{alg_id:04x}.fmxlib"),
                )
                self.assertNotEqual(res_sign.returncode, 0, f"sign with {alg_id:#06x} MUST fail-closed")

                # Must fail-closed on verify-sig even with structurally well-formed envelope
                forged_env = struct.pack("<HBBI16s", alg_id, 0x01, 0, sig_len, b"\x11" * 16) + (b"\xaa" * sig_len)
                forged_archive = _repack_with_custom_entry(base_bytes, "meta/signature.fmxenv", forged_env)
                forged_path = wd / f"verify_{alg_id:04x}.fmxlib"
                forged_path.write_bytes(forged_archive)

                res_ver = self._run_pkg("verify-sig", str(forged_path), "--pubkey-hex", RFC8032_VEC1_PUB)
                self.assertNotEqual(res_ver.returncode, 0, f"verify-sig with {alg_id:#06x} MUST fail-closed")

    def test_adversarial_truncated_and_bitflipped_signature_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            unsigned_path, _, _, _ = self._pack_sample(wd)
            signed_path = wd / "demo.signed.fmxlib"
            self.assertEqual(
                self._run_pkg("sign", str(unsigned_path), "--seed-hex", RFC8032_VEC1_SEED, "-o", str(signed_path)).returncode,
                0,
            )
            signed_bytes = signed_path.read_bytes()
            entry_map = _extract_entry_map(signed_bytes)
            orig_env = entry_map["meta/signature.fmxenv"]
            self.assertEqual(len(orig_env), 88)

            # 1. Truncated envelope (< 24B header)
            trunc1 = wd / "trunc_hdr.fmxlib"
            trunc1.write_bytes(_repack_with_custom_entry(signed_bytes, "meta/signature.fmxenv", orig_env[:10]))
            self.assertNotEqual(
                self._run_pkg("verify-sig", str(trunc1), "--pubkey-hex", RFC8032_VEC1_PUB).returncode,
                0,
            )

            # 2. Truncated signature payload (87B instead of 88B)
            trunc2 = wd / "trunc_sig.fmxlib"
            trunc2.write_bytes(_repack_with_custom_entry(signed_bytes, "meta/signature.fmxenv", orig_env[:87]))
            self.assertNotEqual(
                self._run_pkg("verify-sig", str(trunc2), "--pubkey-hex", RFC8032_VEC1_PUB).returncode,
                0,
            )

            # 3. Bit-flipped signature byte
            flipped = bytearray(orig_env)
            flipped[28] ^= 0x01
            flip_path = wd / "flip_sig.fmxlib"
            flip_path.write_bytes(_repack_with_custom_entry(signed_bytes, "meta/signature.fmxenv", bytes(flipped)))
            self.assertNotEqual(
                self._run_pkg("verify-sig", str(flip_path), "--pubkey-hex", RFC8032_VEC1_PUB).returncode,
                0,
            )

            # 4. Non-zero envelope flags byte
            bad_flags = bytearray(orig_env)
            bad_flags[3] = 0x01
            flags_path = wd / "bad_flags.fmxlib"
            flags_path.write_bytes(_repack_with_custom_entry(signed_bytes, "meta/signature.fmxenv", bytes(bad_flags)))
            self.assertNotEqual(
                self._run_pkg("verify-sig", str(flags_path), "--pubkey-hex", RFC8032_VEC1_PUB).returncode,
                0,
            )

            # 5. Wrong public key
            self.assertNotEqual(
                self._run_pkg("verify-sig", str(signed_path), "--pubkey-hex", RFC8032_VEC2_PUB).returncode,
                0,
            )


if __name__ == "__main__":
    unittest.main()
