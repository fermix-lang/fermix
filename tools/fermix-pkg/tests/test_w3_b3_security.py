"""Unit tests for Wave 3 Track B3 (#338): allow_caps, SHA-256/SM3 digests, signing envelopes."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import struct
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
PKG_NAME = "_fermix_pkg_w3_b3_test"


def _load_pkg():
    if PKG_NAME not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            PKG_NAME,
            TOOL_DIR / "__init__.py",
            submodule_search_locations=[str(TOOL_DIR)],
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[PKG_NAME] = mod
        spec.loader.exec_module(mod)
    return (
        importlib.import_module(f"{PKG_NAME}.crypto_registry"),
        importlib.import_module(f"{PKG_NAME}.fmxlib"),
        importlib.import_module(f"{PKG_NAME}.manifest"),
        importlib.import_module(f"{PKG_NAME}.fermix_pkg"),
        importlib.import_module(f"{PKG_NAME}.verify"),
    )


crypto_registry, fmxlib, manifest, fermix_pkg, verify = _load_pkg()


class TestAllowCapsWhitelist(unittest.TestCase):
    """Strict allow_caps whitelist enforcement with structured error codes."""

    def test_exact_match_and_empty_allowlist_pass(self) -> None:
        manifest.validate_capabilities_against_allowlist(["Alloc", "Mem"], ["Alloc", "Mem", "Fs"])
        manifest.validate_capabilities_against_allowlist([], [])
        manifest.validate_capabilities_against_allowlist(["Alloc"], None)

    def test_rejects_disallowed_undeclared_capabilities(self) -> None:
        with self.assertRaises(manifest.ManifestError) as ctx:
            manifest.validate_capabilities_against_allowlist(["Alloc", "NetCap"], ["Alloc"])
        self.assertEqual(ctx.exception.code, "DISALLOWED_CAPABILITY")
        self.assertIn("NetCap", str(ctx.exception))

    def test_rejects_missing_allow_caps_when_required(self) -> None:
        with self.assertRaises(manifest.ManifestError) as ctx:
            manifest.validate_capabilities_against_allowlist(
                ["Alloc"], None, require_allow_caps=True
            )
        self.assertEqual(ctx.exception.code, "MISSING_ALLOW_CAPS")

    def test_rejects_wildcard_capabilities_in_allowlist_and_declared(self) -> None:
        for bad in ("*", "Alloc*", "Fs.*", "Net?", "*Cap"):
            with self.assertRaises(manifest.ManifestError) as ctx_a:
                manifest.validate_capabilities_against_allowlist(["Alloc"], [bad])
            self.assertEqual(ctx_a.exception.code, "WILDCARD_CAPABILITY")
            with self.assertRaises(manifest.ManifestError) as ctx_d:
                manifest.validate_capabilities_against_allowlist([bad], ["Alloc"])
            self.assertEqual(ctx_d.exception.code, "WILDCARD_CAPABILITY")

    def test_manifest_toml_rejects_wildcard_in_package_and_security(self) -> None:
        pkg_wild = """
[package]
name = "wild_pkg"
version = "0.1.0"
capabilities = ["Alloc*"]
"""
        with self.assertRaises(manifest.ManifestError) as ctx_p:
            manifest.parse_manifest_toml(pkg_wild)
        self.assertEqual(ctx_p.exception.code, "WILDCARD_CAPABILITY")

        sec_wild = """
[package]
name = "sec_wild"
version = "0.1.0"
capabilities = ["Alloc"]

[security]
allow_caps = ["*"]
"""
        with self.assertRaises(manifest.ManifestError) as ctx_s:
            manifest.parse_manifest_toml(sec_wild)
        self.assertEqual(ctx_s.exception.code, "WILDCARD_CAPABILITY")

    def test_verify_archive_and_cli_allow_caps(self) -> None:
        archive = fmxlib.pack_fmxlib(
            name="cap_demo",
            version="0.1.0",
            public_header=b"int foo(void);\n",
            objects={"x86_64-unknown-linux-gnu": b"\x7fELFdemo"},
            capabilities=["Alloc", "Mem"],
        )
        fmxlib.verify_archive(archive, allow_caps=["Alloc", "Mem", "FsCap"])
        with self.assertRaises(fmxlib.FmxPkgError):
            fmxlib.verify_archive(archive, allow_caps=["Alloc"])
        with self.assertRaises(fmxlib.FmxPkgError):
            fmxlib.verify_archive(archive, allow_caps=["*"])

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cap_demo.fmxlib"
            path.write_bytes(archive)
            rc_ok = fermix_pkg.main(
                ["verify", str(path), "--allow-cap", "Alloc", "--allow-cap", "Mem"]
            )
            self.assertEqual(rc_ok, 0)
            rc_bad = fermix_pkg.main(["verify", str(path), "--allow-cap", "Alloc"])
            self.assertEqual(rc_bad, 1)


class TestInlineDigestVerification(unittest.TestCase):
    """Constant-time SHA-256 and SM3 inline digest verification."""

    def test_sha256_and_sm3_positive_hex_and_bytes(self) -> None:
        payload = b"abc"
        sha_hex = hashlib.sha256(payload).hexdigest()
        sha_raw = hashlib.sha256(payload).digest()
        # Official GB/T 32905 SM3("abc") vector
        sm3_hex = "66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0"
        sm3_raw = bytes.fromhex(sm3_hex)

        self.assertEqual(verify.verify_inline_digest(payload, sha_hex).hash_id, 0x01)
        self.assertEqual(
            verify.verify_inline_digest(payload, sha_raw, hash_alg="sha-256").hash_id, 0x01
        )
        self.assertEqual(verify.verify_inline_digest(payload, sm3_hex, hash_id=0x02).hash_id, 0x02)
        self.assertEqual(
            verify.verify_inline_digest(payload, sm3_raw, hash_alg="SM3").hash_id, 0x02
        )

    def test_rejects_mismatched_digest(self) -> None:
        payload = b"fermix-payload"
        wrong_sha = hashlib.sha256(b"other").hexdigest()
        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx:
            crypto_registry.verify_inline_digest(payload, wrong_sha, hash_id=0x01)
        self.assertEqual(ctx.exception.code, "DIGEST_MISMATCH")

        wrong_sm3 = crypto_registry.sm3_hexdigest(b"other")
        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx2:
            crypto_registry.verify_inline_digest(payload, wrong_sm3, hash_id=0x02)
        self.assertEqual(ctx2.exception.code, "DIGEST_MISMATCH")

    def test_rejects_truncated_and_malformed_digests(self) -> None:
        payload = b"abc"
        sha_hex = hashlib.sha256(payload).hexdigest()
        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_t:
            crypto_registry.verify_inline_digest(payload, sha_hex[:32], hash_id=0x01)
        self.assertEqual(ctx_t.exception.code, "DIGEST_TRUNCATED")

        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_tb:
            crypto_registry.verify_inline_digest(payload, b"\x00" * 16, hash_id=0x01)
        self.assertEqual(ctx_tb.exception.code, "DIGEST_TRUNCATED")

        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_m:
            crypto_registry.verify_inline_digest(payload, sha_hex.upper(), hash_id=0x01)
        self.assertEqual(ctx_m.exception.code, "DIGEST_MALFORMED")

        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_l:
            crypto_registry.verify_inline_digest(payload, sha_hex + "00", hash_id=0x01)
        self.assertEqual(ctx_l.exception.code, "DIGEST_MALFORMED")

    def test_rejects_unknown_and_conflicting_hash_algorithms(self) -> None:
        payload = b"abc"
        sha_hex = hashlib.sha256(payload).hexdigest()
        with self.assertRaises(crypto_registry.CryptoPolicyError):
            crypto_registry.verify_inline_digest(payload, sha_hex, hash_id=0x99)
        with self.assertRaises(crypto_registry.CryptoPolicyError):
            crypto_registry.verify_inline_digest(payload, sha_hex, hash_alg="md5")
        with self.assertRaises(crypto_registry.CryptoPolicyError):
            crypto_registry.verify_inline_digest(payload, sha_hex, hash_alg="sm3", hash_id=0x01)


class TestSigningEnvelopeValidation(unittest.TestCase):
    """Strict signing envelope validation, algorithm confusion, and tamper detection."""

    def setUp(self) -> None:
        self.key_id = bytes.fromhex("0123456789abcdef0123456789abcdef")
        self.payload = b"fermix-signed-package-body"
        self.abi_hash = hashlib.sha256(b"FMX1-ABI").hexdigest()
        self.sig_bytes = b"\xaa" * (64 + 3309)  # ed25519+ml-dsa-65
        self.raw_env = crypto_registry.pack_inline_envelope(
            alg_id=crypto_registry.ALG_ID_ED25519_ML_DSA_65,
            key_id=self.key_id,
            sig_bytes=self.sig_bytes,
            hash_id=crypto_registry.HASH_ID_SHA256,
        )
        self.payload_sha = hashlib.sha256(self.payload).hexdigest()
        self.transcript = crypto_registry.compute_signing_transcript(
            payload_digest=self.payload_sha,
            fmx1_abi_hash=self.abi_hash,
            has_untrusted_asm=False,
            declared_caps=["Alloc", "RING0_EXEC"],
            alg_id=crypto_registry.ALG_ID_ED25519_ML_DSA_65,
            key_id=self.key_id,
            hash_id=crypto_registry.HASH_ID_SHA256,
        )

    def test_valid_envelope_and_transcript_pass(self) -> None:
        env = verify.verify_signing_envelope(
            self.raw_env,
            payload_bytes=self.payload,
            payload_digest=self.payload_sha,
            fmx1_abi_hash=self.abi_hash,
            has_untrusted_asm=False,
            declared_caps=["RING0_EXEC", "Alloc"],
            expected_alg_id=crypto_registry.ALG_ID_ED25519_ML_DSA_65,
            expected_hash_id=crypto_registry.HASH_ID_SHA256,
            expected_key_id="0123456789abcdef0123456789abcdef",
            expected_transcript_digest=self.transcript,
        )
        self.assertEqual(env.alg_id, crypto_registry.ALG_ID_ED25519_ML_DSA_65)
        self.assertEqual(env.key_id, self.key_id)

    def test_structured_envelope_dict_validation(self) -> None:
        valid_dict = {
            "alg_id": crypto_registry.ALG_ID_ML_DSA_65,
            "hash_id": crypto_registry.HASH_ID_SHA256,
            "flags": 0,
            "sig_len": 3309,
            "key_id": "0123456789abcdef0123456789abcdef",
            "sig_bytes": b"\x55" * 3309,
        }
        env = verify.validate_signing_envelope_dict(valid_dict)
        self.assertEqual(env.alg_id, crypto_registry.ALG_ID_ML_DSA_65)

        # u32 sig_len (> 0xFFFF) is accepted by 24-byte header framing for extension alg_id
        large_sig_dict = {
            "alg_id": 0x8001,
            "hash_id": crypto_registry.HASH_ID_SHA256,
            "flags": 0,
            "sig_len": 70000,
            "key_id": "0123456789abcdef0123456789abcdef",
            "sig_bytes": b"\x77" * 70000,
        }
        large_env = verify.validate_signing_envelope_dict(
            large_sig_dict, allowed_extension_ids=(0x8001,)
        )
        self.assertEqual(large_env.sig_len, 70000)

        # Old 'reserved' field is now rejected as unknown
        with_reserved = dict(valid_dict)
        with_reserved["reserved"] = 0
        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_r:
            verify.validate_signing_envelope_dict(with_reserved)
        self.assertEqual(ctx_r.exception.code, "ENVELOPE_UNKNOWN_FIELD")

        missing_field = dict(valid_dict)
        del missing_field["key_id"]
        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_m:
            verify.validate_signing_envelope_dict(missing_field)
        self.assertEqual(ctx_m.exception.code, "ENVELOPE_MISSING_FIELD")

        extra_field = dict(valid_dict)
        extra_field["evil"] = 1
        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_u:
            verify.validate_signing_envelope_dict(extra_field)
        self.assertEqual(ctx_u.exception.code, "ENVELOPE_UNKNOWN_FIELD")

    def test_rejects_algorithm_confusion_and_key_mismatch(self) -> None:
        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_alg:
            verify.verify_signing_envelope(
                self.raw_env,
                expected_alg_id=crypto_registry.ALG_ID_ML_DSA_65,
            )
        self.assertEqual(ctx_alg.exception.code, "ALGORITHM_CONFUSION")

        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_hash:
            verify.verify_signing_envelope(
                self.raw_env,
                expected_hash_id=crypto_registry.HASH_ID_SM3,
            )
        self.assertEqual(ctx_hash.exception.code, "HASH_CONFUSION")

        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_key:
            verify.verify_signing_envelope(
                self.raw_env,
                expected_key_id="fedcba9876543210fedcba9876543210",
            )
        self.assertEqual(ctx_key.exception.code, "KEY_ID_MISMATCH")

    def test_rejects_tampered_payload_and_transcript(self) -> None:
        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_p:
            verify.verify_signing_envelope(
                self.raw_env,
                payload_bytes=b"tampered-bytes",
                payload_digest=self.payload_sha,
            )
        self.assertEqual(ctx_p.exception.code, "DIGEST_MISMATCH")

        with self.assertRaises(crypto_registry.CryptoPolicyError) as ctx_tx:
            verify.verify_signing_envelope(
                self.raw_env,
                payload_bytes=b"tampered-bytes",
                fmx1_abi_hash=self.abi_hash,
                has_untrusted_asm=False,
                declared_caps=["Alloc", "RING0_EXEC"],
                expected_transcript_digest=self.transcript,
            )
        self.assertEqual(ctx_tx.exception.code, "TRANSCRIPT_MISMATCH")

    def test_rejects_malformed_envelopes_and_legacy_ring0_endorsement(self) -> None:
        # Trailing garbage byte
        with self.assertRaises(crypto_registry.CryptoPolicyError):
            verify.verify_signing_envelope(self.raw_env + b"\x00")
        # Non-zero flags field
        bad_hdr = struct.pack(
            "<HBBI16s",
            crypto_registry.ALG_ID_SM2_SM3_RAW,
            crypto_registry.HASH_ID_SM3,
            1,
            64,
            self.key_id,
        ) + (b"\x00" * 64)
        with self.assertRaises(crypto_registry.CryptoPolicyError):
            verify.verify_signing_envelope(bad_hdr)
        # Legacy classical algorithm attempting RING0_EXEC endorsement
        legacy_env = crypto_registry.pack_inline_envelope(
            alg_id=crypto_registry.ALG_ID_SM2_SM3_RAW,
            key_id=self.key_id,
            sig_bytes=b"\x01" * 64,
            hash_id=crypto_registry.HASH_ID_SM3,
        )
        with self.assertRaises(crypto_registry.CryptoPolicyError):
            verify.verify_signing_envelope(legacy_env, declared_caps=["RING0_EXEC"])


if __name__ == "__main__":
    unittest.main()
