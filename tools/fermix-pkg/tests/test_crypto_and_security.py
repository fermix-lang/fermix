"""Unit tests for #209/#84 crypto-agile inline signing envelope, hash/alg_id policy, and allow_caps."""

from __future__ import annotations

import importlib
import importlib.util
import struct
import sys
import tempfile
import unittest
from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parent.parent
_PKG_NAME = "_fermix_pkg_test_pkg"

if _PKG_NAME not in sys.modules:
    _spec = importlib.util.spec_from_file_location(
        _PKG_NAME,
        _PKG_DIR / "__init__.py",
        submodule_search_locations=[str(_PKG_DIR)],
    )
    assert _spec is not None and _spec.loader is not None
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules[_PKG_NAME] = _mod
    _spec.loader.exec_module(_mod)

crypto_registry = importlib.import_module(f"{_PKG_NAME}.crypto_registry")
fmxlib = importlib.import_module(f"{_PKG_NAME}.fmxlib")
manifest = importlib.import_module(f"{_PKG_NAME}.manifest")


class TestCryptoRegistryAndEnvelope(unittest.TestCase):
    def test_inline_hash_registry(self) -> None:
        sha256 = crypto_registry.lookup_hash_by_id(0x01)
        self.assertEqual(sha256.name, "sha-256")
        self.assertTrue(sha256.default)
        self.assertEqual(crypto_registry.lookup_hash_by_name("SHA-256"), sha256)
        self.assertEqual(crypto_registry.lookup_hash_by_name("sha256"), sha256)

        sm3 = crypto_registry.lookup_hash_by_id(0x02)
        self.assertEqual(sm3.name, "sm3")
        self.assertFalse(sm3.default)
        self.assertEqual(crypto_registry.lookup_hash_by_name("SM3"), sm3)

        for bad_hash_id in (0x00, 0x03, 0xFF):
            with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "fail-closed"):
                crypto_registry.lookup_hash_by_id(bad_hash_id)

        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "fail-closed"):
            crypto_registry.lookup_hash_by_name("md5")

        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "mismatch"):
            crypto_registry.resolve_hash_algorithm(hash_alg="sm3", hash_id=0x01)

    def test_core_mandatory_registry_algorithms(self) -> None:
        expected_core = {
            0x0002: ("ml-dsa-65", "ML-DSA-65"),
            0x0003: ("ed25519+ml-dsa-65", "Ed25519 + ML-DSA-65"),
            0x0004: ("slh-dsa-sha2-128s", "SLH-DSA-SHA2-128s"),
            0x0005: ("sm2(sm3)+ml-dsa-65", "SM2(SM3) + ML-DSA-65"),
            0x0006: ("slh-dsa-sm3-128s", "SLH-DSA-SM3-128s"),
            0x0007: ("ml-dsa-87", "ML-DSA-87"),
            0x0008: ("ecdsa-p384+ml-dsa-87", "ECDSA-P384 + ML-DSA-87"),
            0x0009: ("ed448+ml-dsa-87", "Ed448 + ML-DSA-87"),
        }
        for alg_id, (canonical, display) in expected_core.items():
            alg = crypto_registry.lookup_algorithm_by_id(alg_id)
            self.assertEqual(alg.name, canonical)
            self.assertEqual(alg.band, "core")
            self.assertEqual(alg.ceiling_tier, "ring0_and_bridge")
            self.assertTrue(alg.is_core)
            self.assertTrue(alg.is_pq)
            self.assertTrue(alg.ring0_eligible)
            self.assertTrue(alg.bridge_eligible)
            self.assertTrue(alg.kernel_eligible)
            self.assertEqual(crypto_registry.lookup_algorithm_by_name(display), alg)

        self.assertTrue(crypto_registry.lookup_algorithm_by_id(0x0003).default_for_fmxlib)
        # Normative SM2 Z_A preprocessing defaults (GB/T 32918.2 / GM/T 0009) for 0x0005 & 0x0103
        self.assertEqual(crypto_registry.SM2_DEFAULT_ID_A, b"1234567812345678")
        self.assertEqual(len(crypto_registry.SM2_DEFAULT_ID_A), 16)
        self.assertEqual(crypto_registry.SM2_DEFAULT_ENTL_A, 0x0080)
        self.assertEqual(crypto_registry.SM2_DEFAULT_ENTL_A, len(crypto_registry.SM2_DEFAULT_ID_A) * 8)

        # Cross-validation mismatch fails closed
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "mismatch"):
            crypto_registry.resolve_algorithm(sig_alg="ml-dsa-65", alg_id=0x0003)

    def test_rfc_crypto_registry_ssot_parity(self) -> None:
        rfc_path = (
            Path(__file__).resolve().parents[3]
            / "docs"
            / "specs"
            / "FMXLIB_AND_MANIFEST_RFC.md"
        )
        rfc_text = rfc_path.read_text(encoding="utf-8")

        core_ids = sorted(
            alg.alg_id
            for alg in crypto_registry.CORE_ALGORITHMS.values()
            if alg.band == "core"
        )
        legacy_ids = sorted(
            alg.alg_id
            for alg in crypto_registry.LEGACY_INTEROP_ALGORITHMS.values()
            if alg.band == "legacy_interop"
        )
        self.assertTrue(core_ids, "Expected non-empty core algorithm registry")
        self.assertTrue(legacy_ids, "Expected non-empty legacy_interop algorithm registry")
        expected_plain = f"0x{core_ids[0]:04x}–0x{core_ids[-1]:04x}"
        expected_code = f"`{expected_plain}`"
        expected_bt = f"`0x{core_ids[0]:04x}`–`0x{core_ids[-1]:04x}`"

        self.assertTrue(
            f"已分配 {expected_code}" in rfc_text
            or f"已分配 {expected_plain}" in rfc_text
            or f"已分配 {expected_bt}" in rfc_text,
            f"Chinese RFC summary does not match live SSOT core range {expected_plain}",
        )
        self.assertTrue(
            f"assigned {expected_code}" in rfc_text
            or f"assigned {expected_plain}" in rfc_text
            or f"assigned {expected_bt}" in rfc_text,
            f"English RFC summary does not match live SSOT core range {expected_plain}",
        )
        self.assertNotIn("0x0002–0x0006", rfc_text)
        self.assertNotIn("`0x0002`–`0x0006`", rfc_text)

        for alg_id in (*core_ids, *legacy_ids):
            hex_id = f"`0x{alg_id:04x}`"
            self.assertIn(
                hex_id,
                rfc_text,
                f"Algorithm {hex_id} from crypto_registry.py missing in FMXLIB_AND_MANIFEST_RFC.md",
            )

    def test_legacy_classical_low_privilege_interop_band(self) -> None:
        # 0x0101 (ECDSA-P256-Raw) is deprecated and fails closed by default
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "deprecated"):
            crypto_registry.lookup_algorithm_by_id(0x0101)
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "deprecated"):
            crypto_registry.lookup_algorithm_by_name("ECDSA-P256-Raw")
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "deprecated"):
            crypto_registry.pack_inline_envelope(
                alg_id=0x0101, hash_id=0x01, key_id=b"k" * 16, sig_bytes=b"\x00" * 64
            )

        for alg_id, name, needs_opt_in in (
            (0x0101, "ECDSA-P256-Raw", True),
            (0x0102, "RSA-PSS-3072", False),
            (0x0103, "SM2-SM3-Raw", False),
        ):
            alg = crypto_registry.lookup_algorithm_by_id(
                alg_id, allow_deprecated_legacy=needs_opt_in
            )
            self.assertEqual(alg.band, "legacy_interop")
            self.assertEqual(alg.ceiling_tier, "ring3_userspace")
            self.assertEqual(alg.deprecated, needs_opt_in)
            self.assertFalse(alg.is_core)
            self.assertFalse(alg.is_pq)
            self.assertFalse(alg.ring0_eligible)
            self.assertFalse(alg.bridge_eligible)
            self.assertFalse(
                crypto_registry.is_kernel_endorsement_eligible(
                    alg_id, allow_deprecated_legacy=needs_opt_in
                )
            )
            self.assertEqual(
                crypto_registry.lookup_algorithm_by_name(
                    name, allow_deprecated_legacy=needs_opt_in
                ),
                alg,
            )

            # Valid ONLY for low-privilege Ring 3 user-space interop
            resolved = crypto_registry.enforce_endorsement_policy(
                alg_id, ["Alloc", "Mem"], allow_deprecated_legacy=needs_opt_in
            )
            self.assertEqual(resolved.alg_id, alg_id)

            # Strictly ineligible for BOTH RING0_EXEC and BRIDGE_CTL even with opt-in
            for priv_cap in ("RING0_EXEC", "BRIDGE_CTL"):
                with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "ineligible"):
                    crypto_registry.enforce_endorsement_policy(
                        alg_id, [priv_cap], allow_deprecated_legacy=needs_opt_in
                    )

    def test_fail_closed_on_unknown_and_excluded_algorithms(self) -> None:
        for bad_id in (0x0000, 0x0001, 0x000A, 0x00FF, 0x0100, 0x0104, 0x01FF, 0x0200, 0x7FFF, 0x8000, 0xFFFF):
            with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "fail-closed"):
                crypto_registry.lookup_algorithm_by_id(bad_id)

        for out_of_range in (-1, 0x10000, True):
            with self.assertRaises(crypto_registry.CryptoPolicyError):
                crypto_registry.lookup_algorithm_by_id(out_of_range)  # type: ignore[arg-type]

        excluded_names = (
            "p256",
            "ecdsa-p256",
            "ecdsa-p256-der",
            "ecdsa-asn1",
            "secp256r1",
            "p384",
            "ecdsa-p384",
            "secp384r1",
            "ed25519",
            "x25519",
            "ed448",
            "x448",
            "rsa",
            "rsa-pkcs1v15",
            "ecdsa",
            "non-deterministic-ecdsa",
            "lms",
            "xmss",
            "fn-dsa",
            "falcon",
            "sm2",
            "sm2(sm3)",
        )
        for excluded in excluded_names:
            with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "excluded|rejected"):
                crypto_registry.lookup_algorithm_by_name(excluded)

        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "fail-closed"):
            crypto_registry.lookup_algorithm_by_name("unknown-custom-sig")

    def test_kernel_and_bridge_endorsement_ceiling_ev(self) -> None:
        # All 5 Core Mandatory PQ/Hybrid algorithms may endorse RING0_EXEC and BRIDGE_CTL
        for core_id in (0x0002, 0x0003, 0x0004, 0x0005, 0x0006, 0x0007, 0x0008, 0x0009):
            self.assertTrue(crypto_registry.is_kernel_endorsement_eligible(core_id))
            resolved = crypto_registry.enforce_endorsement_policy(
                core_id, ["Alloc", "RING0_EXEC", "BRIDGE_CTL"]
            )
            self.assertEqual(resolved.alg_id, core_id)

        # Extension band (0x8000-0xFFFF) and future-standard (0x0200-0x7FFF) are NEVER eligible for RING0_EXEC or BRIDGE_CTL
        for ext_id in (0x0200, 0x8001):
            self.assertFalse(
                crypto_registry.is_kernel_endorsement_eligible(ext_id, allowed_extension_ids={ext_id})
            )
            ext_alg = crypto_registry.enforce_endorsement_policy(
                ext_id, ["Alloc"], allowed_extension_ids={ext_id}
            )
            self.assertFalse(ext_alg.is_core)
            for priv_cap in ("RING0_EXEC", "BRIDGE_CTL"):
                with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "ineligible"):
                    crypto_registry.enforce_endorsement_policy(
                        ext_id, [priv_cap], allowed_extension_ids={ext_id}
                    )

    def test_sm3_gb_t_32905_official_test_vectors(self) -> None:
        # GB/T 32905 official vectors (and empty-message vector)
        vectors = (
            (
                b"abc",
                "66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0",
            ),
            (
                b"abcd" * 16,
                "debe9ff92275b8a138604889c18e5a4d6fdb70e5387e5765293dcba39c0c5732",
            ),
            (
                b"",
                "1ab21d8355cfa17f8e61194831e81a8f22bec8c728fefb747ed035eb5082aa2b",
            ),
        )
        for msg, expected in vectors:
            self.assertEqual(crypto_registry.sm3_hexdigest(msg), expected)
            self.assertEqual(crypto_registry.sm3_digest(msg).hex(), expected)
            self.assertEqual(
                crypto_registry.compute_hash_digest(msg, 0x02),
                crypto_registry.sm3_digest(msg),
            )
            # hash_id 0x02 must never silently downgrade to SHA-256
            self.assertNotEqual(
                crypto_registry.compute_hash_digest(msg, 0x02),
                crypto_registry.compute_hash_digest(msg, 0x01),
            )

    def test_alg_hash_pair_and_fixed_signature_lengths(self) -> None:
        # SM3-only families reject SHA-256 transcripts (and vice versa)
        for alg_id in (0x0005, 0x0006, 0x0103):
            with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "does not permit"):
                crypto_registry.validate_alg_hash_pair(alg_id, 0x01)
        for alg_id in (0x0004, 0x0008, 0x0009, 0x0102):
            with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "does not permit"):
                crypto_registry.validate_alg_hash_pair(alg_id, 0x02)
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "does not permit"):
            crypto_registry.validate_alg_hash_pair(0x0101, 0x02, allow_deprecated_legacy=True)
        crypto_registry.validate_alg_hash_pair(0x0103, 0x02)
        crypto_registry.validate_alg_hash_pair(0x0003, 0x01)
        crypto_registry.validate_alg_hash_pair(0x0007, 0x01)
        crypto_registry.validate_alg_hash_pair(0x0007, 0x02)
        crypto_registry.validate_alg_hash_pair(0x0008, 0x01)
        crypto_registry.validate_alg_hash_pair(0x0009, 0x01)

        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0103), 64)
        self.assertEqual(
            crypto_registry.expected_sig_len_for_alg(0x0101, allow_deprecated_legacy=True), 64
        )
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0102), 384)
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0002), 3309)
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0003), 3373)
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0005), 3373)
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0004), 7856)
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0006), 7856)
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0007), 4627)
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0008), 4723)
        self.assertEqual(crypto_registry.expected_sig_len_for_alg(0x0009), 4741)

        # Packing with a mismatched fixed sig_len fails closed
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "invalid sig_len"):
            crypto_registry.pack_inline_envelope(
                alg_id=0x0103, hash_id=0x02, key_id=b"k" * 16, sig_bytes=b"\x00" * 63
            )
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "does not permit"):
            crypto_registry.pack_inline_envelope(
                alg_id=0x0103, hash_id=0x01, key_id=b"k" * 16, sig_bytes=b"\x00" * 64
            )

    def test_inline_signing_envelope_round_trip_and_transcript(self) -> None:
        key_id = bytes.fromhex("0123456789abcdef0123456789abcdef")
        sig_bytes = b"\xab" * 64
        raw = crypto_registry.pack_inline_envelope(
            alg_id=0x0103,
            hash_id=0x02,
            key_id=key_id,
            sig_bytes=sig_bytes,
        )
        self.assertEqual(len(raw), 24 + len(sig_bytes))
        env = crypto_registry.parse_inline_envelope(raw)
        self.assertEqual(env.alg_id, 0x0103)
        self.assertEqual(env.hash_id, 0x02)
        self.assertEqual(env.sig_len, len(sig_bytes))
        self.assertEqual(env.key_id, key_id)
        self.assertEqual(env.key_id_hex, "0123456789abcdef0123456789abcdef")
        self.assertEqual(env.sig_bytes, sig_bytes)

        # Crafted envelope with unknown alg_id or unknown hash_id must fail closed
        bad_alg_env = struct.pack("<HBBI16s", 0x8042, 0x01, 0, 4, key_id) + b"\x01\x02\x03\x04"
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "fail-closed"):
            crypto_registry.parse_inline_envelope(bad_alg_env)

        bad_hash_env = struct.pack("<HBBI16s", 0x0003, 0x99, 0, 4, key_id) + b"\x01\x02\x03\x04"
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "fail-closed"):
            crypto_registry.parse_inline_envelope(bad_hash_env)

        # Negative envelope framing tests: non-zero flags
        for flags in (1, 0xFF):
            bad_fields = (
                struct.pack("<HBBI16s", 0x0103, 0x02, flags, 64, key_id)
                + b"\x00" * 64
            )
            with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "non-zero"):
                crypto_registry.parse_inline_envelope(bad_fields)

        # Zero-length signature
        zero_len = struct.pack("<HBBI16s", 0x0103, 0x02, 0, 0, key_id)
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "zero-length"):
            crypto_registry.parse_inline_envelope(zero_len)

        # Wrong fixed signature length for known alg_id
        wrong_len = struct.pack("<HBBI16s", 0x0103, 0x02, 0, 63, key_id) + b"\x00" * 63
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "invalid sig_len"):
            crypto_registry.parse_inline_envelope(wrong_len)

        # Truncated buffer (header-only and header+partial signature)
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "too short"):
            crypto_registry.parse_inline_envelope(raw[:16])
        truncated = struct.pack("<HBBI16s", 0x0103, 0x02, 0, 64, key_id) + b"\x00" * 10
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "length mismatch"):
            crypto_registry.parse_inline_envelope(truncated)

        # Illegal (alg_id, hash_id) pair (SM3-only 0x0103 with SHA-256)
        bad_pair = (
            struct.pack("<HBBI16s", 0x0103, 0x01, 0, 64, key_id) + b"\x00" * 64
        )
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "does not permit"):
            crypto_registry.parse_inline_envelope(bad_pair)

        # Transcript is deterministic and sensitive to all binding fields + hash_id
        h1 = "1" * 64
        h2 = "2" * 64
        t_a = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Mem", "Alloc"],
            alg_id=0x0003,
            key_id=key_id,
            hash_id=0x01,
        )
        t_b = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Alloc", "Mem"],
            alg_id=0x0003,
            key_id=key_id,
            hash_id=0x01,
        )
        t_sm3 = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Alloc", "Mem"],
            alg_id=0x0003,
            key_id=key_id,
            hash_id=0x02,
        )
        t_asm = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=True,
            declared_caps=["Alloc", "Mem"],
            alg_id=0x0003,
            key_id=key_id,
            hash_id=0x01,
        )
        self.assertEqual(t_a, t_b)
        self.assertNotEqual(t_a, t_sm3)
        self.assertNotEqual(t_a, t_asm)
        self.assertEqual(len(t_sm3), 32)

        # Binding alg_id / key_id changes transcript; hybrid suites are domain-separated
        t_alg = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Alloc", "Mem"],
            alg_id=0x0002,
            key_id=key_id,
            hash_id=0x01,
        )
        self.assertNotEqual(t_a, t_alg)
        t_hybrid = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Alloc", "Mem"],
            alg_id=0x0005,
            key_id=key_id,
            hash_id=0x02,
        )
        t_pq_only = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Alloc", "Mem"],
            alg_id=0x0002,
            key_id=key_id,
            hash_id=0x02,
        )
        self.assertNotEqual(t_hybrid, t_pq_only)
        t_key2 = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Alloc", "Mem"],
            alg_id=0x0005,
            key_id=bytes.fromhex("fedcba9876543210fedcba9876543210"),
            hash_id=0x02,
        )
        self.assertNotEqual(t_hybrid, t_key2)
        self.assertEqual(len(t_hybrid), 32)

        # V4: allowed_extension_ids forwarded in compute_signing_transcript and verify_signing_envelope
        with self.assertRaisesRegex(crypto_registry.CryptoPolicyError, "fail-closed"):
            crypto_registry.compute_signing_transcript(
                payload_digest=h1,
                fmx1_abi_hash=h2,
                has_untrusted_asm=False,
                declared_caps=["Alloc"],
                alg_id=0x8001,
                key_id=key_id,
                hash_id=0x01,
            )
        t_ext = crypto_registry.compute_signing_transcript(
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Alloc"],
            alg_id=0x8001,
            key_id=key_id,
            hash_id=0x01,
            allowed_extension_ids=(0x8001,),
        )
        self.assertEqual(len(t_ext), 32)
        ext_env = crypto_registry.pack_inline_envelope(
            alg_id=0x8001,
            hash_id=0x01,
            key_id=key_id,
            sig_bytes=b"\xcd" * 64,
            allowed_extension_ids=(0x8001,),
        )
        verified_ext = crypto_registry.verify_signing_envelope(
            ext_env,
            payload_digest=h1,
            fmx1_abi_hash=h2,
            has_untrusted_asm=False,
            declared_caps=["Alloc"],
            expected_alg_id=0x8001,
            expected_hash_id=0x01,
            expected_key_id=key_id,
            expected_transcript_digest=t_ext,
            allowed_extension_ids=(0x8001,),
        )
        self.assertEqual(verified_ext.alg_id, 0x8001)

        # Non-zero flags and invalid key_id fail closed in transcript
        for kwargs in (
            {"flags": 1},
            {"key_id": b"short"},
            {"key_id": "0123456789abcdef"},  # 16 hex chars (old 8B) rejected
            {"key_id": "not-hex"},
        ):
            args = {
                "payload_digest": h1,
                "fmx1_abi_hash": h2,
                "has_untrusted_asm": False,
                "declared_caps": ["Alloc"],
                "alg_id": 0x0003,
                "key_id": key_id,
                "hash_id": 0x01,
            }
            args.update(kwargs)
            with self.assertRaises(crypto_registry.CryptoPolicyError):
                crypto_registry.compute_signing_transcript(**args)

    def test_envelope_sig_bytes_rejects_trailing_newline(self) -> None:
        key_id = "0123456789abcdef" * 2
        for bad_sig in ("a" * 127 + "\n", "a" * 128 + "\n"):
            envelope = {
                "alg_id": 0x0003,
                "hash_id": 0x01,
                "flags": 0,
                "sig_len": 64,
                "key_id": key_id,
                "sig_bytes": bad_sig,
            }
            with self.subTest(sig_len=len(bad_sig)):
                with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx:
                    crypto_registry.validate_signing_envelope_dict(envelope)
                self.assertEqual(ctx.exception.code, "ENVELOPE_MALFORMED")


class TestSecurityAllowCapsAndLockMetadata(unittest.TestCase):
    def test_security_allow_caps_and_sig_metadata_in_manifest_and_lock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vendor_dir = root / "vendor"
            vendor_dir.mkdir()
            fmx_bytes = fmxlib.pack_fmxlib(
                name="codec",
                version="0.5.0",
                abi_version="1.0",
                capabilities=["Alloc"],
                public_header=b"void codec_init(void);\n",
                objects={"x86_64-unknown-linux-gnu": b"\x7fELFcodec"},
            )
            (vendor_dir / "codec.fmxlib").write_bytes(fmx_bytes)

            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\n'
                'name = "secure_app"\n'
                'version = "0.1.0"\n'
                'capabilities = ["Alloc"]\n'
                '\n'
                '[security]\n'
                'allow_caps = ["Alloc", "Mem"]\n'
                'hash_alg = "sm3"\n'
                'hash_id = 2\n'
                'sig_alg = "sm2(sm3)+ml-dsa-65"\n'
                'alg_id = 5\n'
                'key_id = "0123456789abcdef0123456789abcdef"\n'
                'allow_deprecated_legacy = true\n'
                '\n'
                '[dependencies]\n'
                'codec = { fmxlib = "vendor/codec.fmxlib", abi_version = "1.0", '
                'sig_alg = "ecdsa-p256-raw", key_id = "fedcba9876543210fedcba9876543210" }\n',
                encoding="utf-8",
            )

            parsed = manifest.load_manifest(manifest_path)
            self.assertEqual(parsed.security.allow_caps, ("Alloc", "Mem"))
            self.assertEqual(parsed.security.hash_alg, "sm3")
            self.assertEqual(parsed.security.hash_id, 0x02)
            self.assertEqual(parsed.security.sig_alg, "sm2(sm3)+ml-dsa-65")
            self.assertEqual(parsed.security.alg_id, 0x0005)
            self.assertEqual(parsed.security.key_id, "0123456789abcdef0123456789abcdef")

            lock_text = manifest.generate_lockfile(manifest_path)
            self.assertIn("alg_id = 257", lock_text)  # 0x0101
            self.assertIn('key_id = "fedcba9876543210fedcba9876543210"', lock_text)
            self.assertIn('sig_alg = "ecdsa-p256-raw"', lock_text)

            lock_path = root / "fermix.lock"
            lock_path.write_text(lock_text, encoding="utf-8")
            manifest.check_lockfile(manifest_path, lock_path)

    def test_allow_caps_rejects_disallowed_package_and_dependency_capabilities(self) -> None:
        bad_pkg = (
            '[package]\n'
            'name = "app"\n'
            'version = "0.1.0"\n'
            'capabilities = ["Alloc", "NetCap"]\n'
            '[security]\n'
            'allow_caps = ["Alloc"]\n'
        )
        with self.assertRaisesRegex(manifest.ManifestError, "not permitted by"):
            manifest.parse_manifest_toml(bad_pkg)

        # Legacy classical interop cannot endorse RING0_EXEC or BRIDGE_CTL in manifest
        for priv_cap in ("RING0_EXEC", "BRIDGE_CTL"):
            for legacy_alg in ("ecdsa-p256-raw", "rsa-pss-3072", "sm2-sm3-raw"):
                bad_priv = (
                    '[package]\n'
                    'name = "priv_mod"\n'
                    'version = "0.1.0"\n'
                    f'capabilities = ["{priv_cap}"]\n'
                    '[security]\n'
                    f'allow_caps = ["{priv_cap}"]\n'
                    'allow_deprecated_legacy = true\n'
                    f'sig_alg = "{legacy_alg}"\n'
                )
                with self.assertRaisesRegex(manifest.ManifestError, "ineligible"):
                    manifest.parse_manifest_toml(bad_priv)

        # Core SLH-DSA-SM3-128s (0x0006) CAN endorse RING0_EXEC and BRIDGE_CTL
        good_ring0 = (
            '[package]\n'
            'name = "kernel_mod"\n'
            'version = "0.1.0"\n'
            'capabilities = ["RING0_EXEC", "BRIDGE_CTL"]\n'
            '[security]\n'
            'allow_caps = ["RING0_EXEC", "BRIDGE_CTL"]\n'
            'hash_alg = "sm3"\n'
            'sig_alg = "slh-dsa-sm3-128s"\n'
        )
        parsed_ring0 = manifest.parse_manifest_toml(good_ring0)
        self.assertEqual(parsed_ring0.security.alg_id, 0x0006)

        # Empty allow_caps = [] permits zero capabilities
        zero_caps_ok = (
            '[package]\n'
            'name = "pure_app"\n'
            'version = "0.1.0"\n'
            '[security]\n'
            'allow_caps = []\n'
        )
        parsed_zero = manifest.parse_manifest_toml(zero_caps_ok)
        self.assertEqual(parsed_zero.security.allow_caps, ())

        # Dependency .fmxlib capability exceeds [security].allow_caps during lock resolution
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fmx_bytes = fmxlib.pack_fmxlib(
                name="net_mod",
                version="0.1.0",
                abi_version="1.0",
                capabilities=["NetCap"],
                public_header=b"void net_send(void);\n",
                objects={"x86_64-unknown-linux-gnu": b"\x7fELFnet"},
            )
            (root / "net_mod.fmxlib").write_bytes(fmx_bytes)
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\n'
                'name = "sandboxed"\n'
                'version = "0.1.0"\n'
                '[security]\n'
                'allow_caps = ["Alloc"]\n'
                '[dependencies]\n'
                'net_mod = { fmxlib = "net_mod.fmxlib" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "not permitted by"):
                manifest.generate_lockfile(manifest_path)

    def test_privileged_caps_fail_closed_and_inherit_security_policy(self) -> None:
        unsigned_root = (
            '[package]\n'
            'name = "kernel_mod"\n'
            'version = "0.1.0"\n'
            'capabilities = ["RING0_EXEC"]\n'
            '[security]\n'
            'allow_caps = ["RING0_EXEC"]\n'
        )
        with self.assertRaisesRegex(manifest.ManifestError, "fail-closed"):
            manifest.parse_manifest_toml(unsigned_root)

        signed_root = unsigned_root + 'sig_alg = "slh-dsa-sm3-128s"\n'
        parsed_root = manifest.parse_manifest_toml(signed_root)
        self.assertEqual(parsed_root.security.alg_id, 0x0006)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            priv_fmx = fmxlib.pack_fmxlib(
                name="priv_mod",
                version="0.1.0",
                abi_version="1.0",
                capabilities=["RING0_EXEC"],
                public_header=b"void ring0(void);\n",
                objects={"x86_64-unknown-linux-gnu": b"\x7fELFpriv"},
            )
            (root / "priv.fmxlib").write_bytes(priv_fmx)
            manifest_path = root / "fermix.toml"

            # Unsigned privileged dependency fails closed.
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\npriv_mod = { fmxlib = "priv.fmxlib" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "fail-closed"):
                manifest.generate_lockfile(manifest_path)

            # V1: Unsigned privileged dependency MUST fail closed even when consumer pins PQ sig_alg.
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\n'
                '[dependencies]\npriv_mod = { fmxlib = "priv.fmxlib" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "fail-closed"):
                manifest.generate_lockfile(manifest_path)

            # Explicitly pinning Core Mandatory PQ/Hybrid sig_alg on the dependency itself passes.
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\npriv_mod = { fmxlib = "priv.fmxlib", sig_alg = "ed25519+ml-dsa-65" }\n',
                encoding="utf-8",
            )
            self.assertIn("priv_mod", manifest.generate_lockfile(manifest_path))

            # Per-dependency deprecated ecdsa-p256-raw fails closed by default...
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\n'
                '[dependencies]\npriv_mod = { fmxlib = "priv.fmxlib", sig_alg = "ecdsa-p256-raw" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "deprecated"):
                manifest.generate_lockfile(manifest_path)

            # ...and even with allow_deprecated_legacy = true, it remains ineligible for RING0_EXEC.
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\nallow_deprecated_legacy = true\n'
                '[dependencies]\npriv_mod = { fmxlib = "priv.fmxlib", sig_alg = "ecdsa-p256-raw" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "ineligible"):
                manifest.generate_lockfile(manifest_path)

            # Path and wheel dependencies share the same fail-closed V1 gate (no consumer inheritance).
            priv_dir = root / "priv_path"
            priv_dir.mkdir()
            (priv_dir / "fermix.toml").write_text(
                '[package]\nname = "priv_path"\nversion = "0.1.0"\ncapabilities = ["RING0_EXEC"]\n',
                encoding="utf-8",
            )
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\npriv_path = { path = "priv_path" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "fail-closed"):
                manifest.generate_lockfile(manifest_path)

            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\n'
                '[dependencies]\npriv_path = { path = "priv_path" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "fail-closed"):
                manifest.generate_lockfile(manifest_path)

            # Explicit dep.sig_alg or dep_manifest [security].sig_alg passes.
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\npriv_path = { path = "priv_path", sig_alg = "ed25519+ml-dsa-65" }\n',
                encoding="utf-8",
            )
            self.assertIn("priv_path", manifest.generate_lockfile(manifest_path))

            (priv_dir / "fermix.toml").write_text(
                '[package]\nname = "priv_path"\nversion = "0.1.0"\ncapabilities = ["RING0_EXEC"]\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\n',
                encoding="utf-8",
            )
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\npriv_path = { path = "priv_path" }\n',
                encoding="utf-8",
            )
            self.assertIn("priv_path", manifest.generate_lockfile(manifest_path))

            wheel_dir = root / "priv_wheel"
            wheel_dir.mkdir()
            (wheel_dir / "fmxpkg.toml").write_text(
                '[package]\nformat = "FMXPKG/1"\nname = "priv_wheel"\nversion = "0.1.0"\n'
                '[capabilities]\nusing = ["RING0_EXEC"]\n',
                encoding="utf-8",
            )
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\n'
                '[dependencies]\npriv_wheel = { wheel = "priv_wheel", version = "0.1.0", path = "priv_wheel" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "fail-closed"):
                manifest.generate_lockfile(manifest_path)

            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\npriv_wheel = { wheel = "priv_wheel", version = "0.1.0", path = "priv_wheel", sig_alg = "ed25519+ml-dsa-65" }\n',
                encoding="utf-8",
            )
            lock_text = manifest.generate_lockfile(manifest_path)
            self.assertIn('kind = "wheel"', lock_text)
            self.assertIn('name = "priv_wheel"', lock_text)

            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\npriv_wheel = { wheel = "priv_wheel", version = "0.1.0", path = "priv_wheel" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "fail-closed"):
                manifest.generate_lockfile(manifest_path)

            # Wheel dependencies are subject to [security].allow_caps as well.
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nallow_caps = ["Alloc"]\n'
                '[dependencies]\npriv_wheel = { wheel = "priv_wheel", version = "0.1.0", path = "priv_wheel", sig_alg = "ed25519+ml-dsa-65" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "not permitted by"):
                manifest.generate_lockfile(manifest_path)

    def test_child_cannot_relax_transitive_deprecated_legacy_policy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            leaf = root / "leaf"
            leaf.mkdir()
            (leaf / "fermix.toml").write_text(
                '[package]\nname = "leaf"\nversion = "0.1.0"\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\n'
                '[dependencies]\nlegacy = { path = "legacy" }\n',
                encoding="utf-8",
            )
            legacy = leaf / "legacy"
            legacy.mkdir()
            (legacy / "fermix.toml").write_text(
                '[package]\nname = "legacy"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            # Child dependency attempts to self-relax allow_deprecated_legacy.
            (leaf / "fermix.toml").write_text(
                '[package]\nname = "leaf"\nversion = "0.1.0"\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\nallow_deprecated_legacy = true\n'
                '[dependencies]\nlegacy = { path = "legacy", sig_alg = "ecdsa-p256-raw" }\n',
                encoding="utf-8",
            )
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\nname = "root"\nversion = "0.1.0"\n'
                '[dependencies]\nleaf = { path = "leaf" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "deprecated"):
                manifest.generate_lockfile(manifest_path)

    def test_wheel_dependencies_fail_closed_on_invalid_artifact_and_unknown_caps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_wheel = root / "bad.wheel"
            bad_wheel.write_bytes(b"NOT_FMXPKG1_ARCHIVE")
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nsig_alg = "ed25519+ml-dsa-65"\n'
                '[dependencies]\n'
                'bad = { wheel = "bad", version = "0.1.0", path = "bad.wheel" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "FMXPKG1"):
                manifest.generate_lockfile(manifest_path)

            # Without a local artifact, capabilities cannot be verified under strict allow_caps.
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nallow_caps = ["Alloc"]\nsig_alg = "ed25519+ml-dsa-65"\n'
                '[dependencies]\n'
                'remote = { wheel = "remote", version = "0.1.0", '
                'sha256 = "0000000000000000000000000000000000000000000000000000000000000000" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "fail-closed"):
                manifest.generate_lockfile(manifest_path)

    def test_v2_and_v3_symlinks_and_local_wheel_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # V3: Local wheel file SHA-256 verification
            good_wheel = root / "good.fmxlib"
            wheel_bytes = fmxlib.pack_fmxlib(
                name="good_wheel",
                version="0.1.0",
                abi_version="1.0",
                public_header=b"void ok(void);\n",
                objects={"x86_64-unknown-linux-gnu": b"\x7fELFok"},
            )
            good_wheel.write_bytes(wheel_bytes)
            good_sha = fmxlib.sha256_hex(wheel_bytes)
            bad_sha = "0" * 64
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                f'w = {{ wheel = "good_wheel", version = "0.1.0", path = "good.fmxlib", sha256 = "{bad_sha}" }}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "sha256 mismatch"):
                manifest.generate_lockfile(manifest_path)

            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                f'w = {{ wheel = "good_wheel", version = "0.1.0", path = "good.fmxlib", sha256 = "{good_sha}" }}\n',
                encoding="utf-8",
            )
            self.assertIn(good_sha, manifest.generate_lockfile(manifest_path))

            # V3: Local wheel directory SHA-256 verification
            wheel_dir = root / "wheel_dir"
            wheel_dir.mkdir()
            (wheel_dir / "fermix.toml").write_text(
                '[package]\nname = "wheel_dir"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            dir_sha = manifest._sha256_directory(wheel_dir)
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                f'w = {{ wheel = "wheel_dir", version = "0.1.0", path = "wheel_dir", sha256 = "{bad_sha}" }}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "sha256 mismatch"):
                manifest.generate_lockfile(manifest_path)

            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                f'w = {{ wheel = "wheel_dir", version = "0.1.0", path = "wheel_dir", sha256 = "{dir_sha}" }}\n',
                encoding="utf-8",
            )
            self.assertIn(dir_sha, manifest.generate_lockfile(manifest_path))

            # V2 & V3: Symlinks fail closed (skip cleanly if OS forbids symlink creation)
            outside = root / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            dep_dir = root / "symlink_dep"
            dep_dir.mkdir()
            (dep_dir / "fermix.toml").write_text(
                '[package]\nname = "symdep"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            sym_file = dep_dir / "leak.txt"
            try:
                sym_file.symlink_to(outside)
            except OSError:
                self.skipTest("OS does not permit creating symlinks in this environment")

            with self.assertRaises(manifest.ManifestError) as ctx_file:
                manifest._sha256_directory(dep_dir)
            self.assertEqual(ctx_file.exception.code, "SYMLINK_FORBIDDEN")

            sym_file.unlink()
            outside_dir = root / "outside_dir"
            outside_dir.mkdir()
            sym_dir = dep_dir / "sublink"
            sym_dir.symlink_to(outside_dir)
            with self.assertRaises(manifest.ManifestError) as ctx_dir:
                manifest._sha256_directory(dep_dir)
            self.assertEqual(ctx_dir.exception.code, "SYMLINK_FORBIDDEN")

            sym_wheel = root / "sym.fmxlib"
            sym_wheel.symlink_to(good_wheel)
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                'w = { wheel = "sym_wheel", version = "0.1.0", path = "sym.fmxlib" }\n',
                encoding="utf-8",
            )
            with self.assertRaises(manifest.ManifestError) as ctx_wheel:
                manifest.generate_lockfile(manifest_path)
            self.assertEqual(ctx_wheel.exception.code, "SYMLINK_FORBIDDEN")

            # Symlinked .fmxlib dependency fails closed with SYMLINK_FORBIDDEN
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                'lib = { fmxlib = "sym.fmxlib", abi_version = "1.0" }\n',
                encoding="utf-8",
            )
            with self.assertRaises(manifest.ManifestError) as ctx_fmxlib:
                manifest.generate_lockfile(manifest_path)
            self.assertEqual(ctx_fmxlib.exception.code, "SYMLINK_FORBIDDEN")

            # Direct symlinked path dependency fails closed with SYMLINK_FORBIDDEN
            real_target = root / "real_target"
            real_target.mkdir()
            (real_target / "fermix.toml").write_text(
                '[package]\nname = "real_target"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            sym_path_dep = root / "sym_path_dep"
            sym_path_dep.symlink_to(real_target)
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                'p = { path = "sym_path_dep" }\n',
                encoding="utf-8",
            )
            with self.assertRaises(manifest.ManifestError) as ctx_path_direct:
                manifest.generate_lockfile(manifest_path)
            self.assertEqual(ctx_path_direct.exception.code, "SYMLINK_FORBIDDEN")

            # Transitive symlinked path dependency fails closed with SYMLINK_FORBIDDEN
            mid_dir = root / "mid_pkg"
            mid_dir.mkdir()
            nested_target = root / "nested_target"
            nested_target.mkdir()
            (nested_target / "fermix.toml").write_text(
                '[package]\nname = "nested_target"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            (mid_dir / "linked_leaf").symlink_to(nested_target)
            (mid_dir / "fermix.toml").write_text(
                '[package]\nname = "mid_pkg"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                'leaf = { path = "linked_leaf" }\n',
                encoding="utf-8",
            )
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                'mid = { path = "mid_pkg" }\n',
                encoding="utf-8",
            )
            with self.assertRaises(manifest.ManifestError) as ctx_path_transitive:
                manifest.generate_lockfile(manifest_path)
            self.assertEqual(ctx_path_transitive.exception.code, "SYMLINK_FORBIDDEN")

            # Symlinked intermediate directory component in relative path dependency fails closed
            nested_sub = nested_target / "sub"
            nested_sub.mkdir()
            (nested_sub / "fermix.toml").write_text(
                '[package]\nname = "nested_sub"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                'leaf = { path = "mid_pkg/linked_leaf/sub" }\n',
                encoding="utf-8",
            )
            with self.assertRaises(manifest.ManifestError) as ctx_path_component:
                manifest.generate_lockfile(manifest_path)
            self.assertEqual(ctx_path_component.exception.code, "SYMLINK_FORBIDDEN")

    def test_symlinked_parent_directory_rejected_for_fmxlib_and_wheel(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real_dir = root / "real_artifacts"
            real_dir.mkdir()
            artifact = real_dir / "libdemo.fmxlib"
            artifact.write_bytes(
                fmxlib.pack_fmxlib(
                    name="demo",
                    version="0.1.0",
                    abi_version="1.0",
                    public_header=b"void ok(void);\n",
                    objects={"x86_64-unknown-linux-gnu": b"\x7fELFok"},
                )
            )
            wheel_pkg = real_dir / "wheel_pkg"
            wheel_pkg.mkdir()
            (wheel_pkg / "fermix.toml").write_text(
                '[package]\nname = "wheel_pkg"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )

            link_dir = root / "linked_artifacts"
            try:
                link_dir.symlink_to(real_dir)
            except OSError:
                self.skipTest("OS does not permit creating symlinks in this environment")

            manifest_path = root / "fermix.toml"
            cases = (
                (
                    "fmxlib",
                    'lib = { fmxlib = "linked_artifacts/libdemo.fmxlib", abi_version = "1.0" }\n',
                ),
                (
                    "wheel_file",
                    'w = { wheel = "demo", version = "0.1.0", path = "linked_artifacts/libdemo.fmxlib" }\n',
                ),
                (
                    "wheel_dir",
                    'w = { wheel = "wheel_pkg", version = "0.1.0", path = "linked_artifacts/wheel_pkg" }\n',
                ),
            )
            for label, dep_line in cases:
                with self.subTest(case=label):
                    manifest_path.write_text(
                        '[package]\nname = "app"\nversion = "0.1.0"\n'
                        f"[dependencies]\n{dep_line}",
                        encoding="utf-8",
                    )
                    parsed = manifest.load_manifest(manifest_path)

                    # Validation path (_validate_dependency_tree)
                    with self.assertRaises(manifest.ManifestError) as ctx_validate:
                        manifest._validate_dependency_tree(
                            parsed,
                            root,
                            effective_allow_caps=parsed.security.allow_caps,
                            effective_allow_deprecated=parsed.security.allow_deprecated_legacy,
                            stack=(root.resolve(),),
                        )
                    self.assertEqual(ctx_validate.exception.code, "SYMLINK_FORBIDDEN")

                    # Lock resolution path (resolve_lock_entries)
                    with self.assertRaises(manifest.ManifestError) as ctx_lock:
                        manifest.resolve_lock_entries(parsed, root)
                    self.assertEqual(ctx_lock.exception.code, "SYMLINK_FORBIDDEN")


    def test_manifest_rejects_excluded_and_unknown_sig_and_hash_algs(self) -> None:
        for bad_sec in (
            'sig_alg = "ecdsa-p256"\n',
            'sig_alg = "ed25519"\n',
            'sig_alg = "rsa"\n',
            'sig_alg = "sm2"\n',
            'alg_id = 0x8001\n',
            'alg_id = 0x0100\n',
            'alg_id = 0\n',
            'sig_alg = "ml-dsa-65"\nalg_id = 3\n',
            'hash_alg = "md5"\n',
            'hash_id = 3\n',
            'hash_alg = "sm3"\nhash_id = 1\n',
            'key_id = "not-hex"\n',
            'unknown_field = true\n',
        ):
            text = f'[package]\nname = "app"\nversion = "0.1.0"\n[security]\n{bad_sec}'
            with self.assertRaises(manifest.ManifestError):
                manifest.parse_manifest_toml(text)

    def test_trailing_newline_rejected_by_strict_end_anchors(self) -> None:
        with self.assertRaises(crypto_registry.CryptoPolicyError):
            crypto_registry.validate_key_id_hex("0" * 32 + "\n")

        hello_sha256 = fmxlib.sha256_hex(b"hello")
        with self.assertRaises(crypto_registry.CryptoPolicyError):
            crypto_registry.verify_inline_digest(b"hello", hello_sha256 + "\n")

        self.assertIsNone(crypto_registry.KEY_ID_HEX_RE.match("0" * 32 + "\n"))
        self.assertIsNone(crypto_registry.SHA256_HEX_RE.match("0" * 64 + "\n"))
        self.assertIsNone(fmxlib._SHA256_RE.match("0" * 64 + "\n"))
        self.assertIsNone(manifest._SHA256_RE.match("0" * 64 + "\n"))

        with self.assertRaises(fmxlib.FmxPkgError):
            fmxlib.pack_fmxlib(
                name="demo",
                version="0.1.0",
                abi_version="1.0",
                capabilities=["RING0_EXEC\n"],
                public_header=b"void ok(void);\n",
                objects={"x86_64-linux": b"\x7fELF"},
            )
        with self.assertRaises(fmxlib.FmxPkgError):
            fmxlib.pack_fmxlib(
                name="demo\n",
                version="0.1.0",
                abi_version="1.0",
                public_header=b"void ok(void);\n",
                objects={"x86_64-linux": b"\x7fELF"},
            )
        with self.assertRaises(fmxlib.FmxPkgError):
            fmxlib.pack_fmxlib(
                name="demo",
                version="0.1.0",
                abi_version="1.0",
                public_header=b"void ok(void);\n",
                objects={"x86_64-linux\n": b"\x7fELF"},
            )

        bad_cap_toml = (
            '[package]\nname = "demo"\nversion = "0.1.0"\n'
            'capabilities = ["RING0_EXEC\\n"]\n'
        )
        with self.assertRaises(manifest.ManifestError):
            manifest.parse_manifest_toml(bad_cap_toml)

        bad_name_toml = '[package]\nname = "demo\\n"\nversion = "0.1.0"\n'
        with self.assertRaises(manifest.ManifestError):
            manifest.parse_manifest_toml(bad_name_toml)

        bad_target_toml = (
            '[package]\nname = "demo"\nversion = "0.1.0"\n'
            '[targets]\ndefault = "x86_64-linux\\n"\n'
        )
        with self.assertRaises(manifest.ManifestError):
            manifest.parse_manifest_toml(bad_target_toml)

        bad_sha_toml = (
            '[package]\nname = "demo"\nversion = "0.1.0"\n'
            '[dependencies]\n'
            f'dep = {{ wheel = "dep", version = "0.1.0", sha256 = "{"0" * 64}\\n" }}\n'
        )
        with self.assertRaises(manifest.ManifestError):
            manifest.parse_manifest_toml(bad_sha_toml)


if __name__ == "__main__":
    unittest.main()
