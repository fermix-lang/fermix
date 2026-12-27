"""Unit tests for tools/fermix-pkg (FMXPKG1 .fmxlib and fermix.toml/fermix.lock)."""

from __future__ import annotations

import importlib
import importlib.util
import io
import json
import os
import stat
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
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

fmxlib = importlib.import_module(f"{_PKG_NAME}.fmxlib")
manifest = importlib.import_module(f"{_PKG_NAME}.manifest")
fermix_pkg = importlib.import_module(f"{_PKG_NAME}.fermix_pkg")


class TestFmxlibContainer(unittest.TestCase):
    def _sample_inputs(self) -> tuple[bytes, dict[str, bytes]]:
        header = b"#ifndef DEMO_H\n#define DEMO_H\nint demo_add(int a, int b);\n#endif\n"
        objs = {
            "x86_64-unknown-linux-gnu": b"\x7fELF\x02\x01\x01\x00x86_64-payload-bytes",
            "aarch64-unknown-linux-gnu": b"\x7fELF\x02\x01\x01\x00aarch64-obj",
        }
        return header, objs

    def test_multi_target_round_trip_and_ologn_lookup(self) -> None:
        header, objs = self._sample_inputs()
        packed = fmxlib.pack_fmxlib(
            name="demo_lib",
            version="0.2.1",
            abi_version="1.0",
            capabilities=["Mem", "Alloc"],
            public_header=header,
            objects=objs,
        )

        # File size and every payload offset must be 8-byte aligned
        self.assertEqual(len(packed) % 8, 0)
        archive, meta = fmxlib.verify_archive(
            packed,
            expected_target="x86_64-unknown-linux-gnu",
            expected_abi_version="1.0",
        )
        self.assertEqual(meta["name"], "demo_lib")
        self.assertEqual(meta["capabilities"], ["Alloc", "Mem"])
        self.assertEqual(
            meta["targets"],
            ["aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu"],
        )

        # Strictly sorted TOC and O(log N) binary search
        names = [e.name for e in archive.entries]
        self.assertEqual(names, sorted(names, key=lambda s: s.encode("utf-8")))
        for idx, name in enumerate(names):
            self.assertEqual(archive.lookup_index(name), idx)
        self.assertIsNone(archive.lookup_index("obj/riscv64-unknown-linux-gnu.o"))

        self.assertEqual(archive.read_entry("abi/public.h"), header)
        for tgt, obj_bytes in objs.items():
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / f"{tgt}.o"
                fmxlib.extract_object(packed, tgt, out, expected_abi_version="1.0")
                self.assertEqual(out.read_bytes(), obj_bytes)

    def test_bit_for_bit_determinism_independent_of_insertion_order(self) -> None:
        header, objs = self._sample_inputs()
        a = fmxlib.pack_fmxlib(
            name="det_pkg",
            version="1.0.0",
            public_header=header,
            objects={
                "x86_64-unknown-linux-gnu": objs["x86_64-unknown-linux-gnu"],
                "aarch64-unknown-linux-gnu": objs["aarch64-unknown-linux-gnu"],
            },
            capabilities=["NetCap", "Alloc"],
            extra_entries={"extra/z.txt": b"zzz", "extra/a.txt": b"aaa"},
        )
        b = fmxlib.pack_fmxlib(
            name="det_pkg",
            version="1.0.0",
            public_header=header,
            objects={
                "aarch64-unknown-linux-gnu": objs["aarch64-unknown-linux-gnu"],
                "x86_64-unknown-linux-gnu": objs["x86_64-unknown-linux-gnu"],
            },
            capabilities=["Alloc", "NetCap"],
            extra_entries={"extra/a.txt": b"aaa", "extra/z.txt": b"zzz"},
        )
        self.assertEqual(a, b)
        self.assertEqual(fmxlib.sha256_hex(a), fmxlib.sha256_hex(b))

    def test_rejects_header_crc_corruption(self) -> None:
        header, objs = self._sample_inputs()
        packed = bytearray(
            fmxlib.pack_fmxlib(
                name="demo_lib",
                version="0.1.0",
                public_header=header,
                objects=objs,
            )
        )
        # Flip a reserved bit in header flags
        packed[12] ^= 0x01
        with self.assertRaises(fmxlib.FmxPkgError):
            fmxlib.verify_archive(bytes(packed))

        # Flip header CRC directly
        packed2 = bytearray(
            fmxlib.pack_fmxlib(
                name="demo_lib",
                version="0.1.0",
                public_header=header,
                objects=objs,
            )
        )
        packed2[39] ^= 0xFF
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "header CRC-32 mismatch"):
            fmxlib.verify_archive(bytes(packed2))

    def test_rejects_payload_crc_corruption(self) -> None:
        header, objs = self._sample_inputs()
        packed = bytearray(
            fmxlib.pack_fmxlib(
                name="demo_lib",
                version="0.1.0",
                public_header=header,
                objects=objs,
            )
        )
        archive = fmxlib.parse_archive(bytes(packed))
        hdr_entry = archive.get_entry("abi/public.h")
        packed[hdr_entry.payload_offset] ^= 0x01
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "CRC-32 mismatch"):
            fmxlib.verify_archive(bytes(packed))

    def test_rejects_manifest_sha256_tampering(self) -> None:
        header, objs = self._sample_inputs()
        bad_manifest = fmxlib.build_manifest(
            name="demo_lib",
            version="0.1.0",
            targets=list(objs),
            entries={
                "abi/public.h": header,
                **{f"obj/{t}.o": d for t, d in objs.items()},
            },
        )
        # Tamper SHA-256 while keeping container CRC-32 valid
        bad_manifest["entries"]["abi/public.h"]["sha256"] = "0" * 64
        raw_entries = {
            "abi/public.h": header,
            "meta/manifest.json": fmxlib.canonical_json_bytes(bad_manifest),
            **{f"obj/{t}.o": d for t, d in objs.items()},
        }
        tampered = fmxlib.pack_entries(raw_entries)
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "SHA-256 mismatch"):
            fmxlib.verify_archive(tampered)

    def test_rejects_missing_target_and_abi_mismatch(self) -> None:
        header, objs = self._sample_inputs()
        packed = fmxlib.pack_fmxlib(
            name="demo_lib",
            version="0.1.0",
            abi_version="1.0",
            public_header=header,
            objects=objs,
        )
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "target mismatch"):
            fmxlib.verify_archive(packed, expected_target="wasm32-unknown-unknown")
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "ABI version mismatch"):
            fmxlib.verify_archive(packed, expected_abi_version="2.0")

    def test_rejects_strtab_gaps_and_hidden_payload(self) -> None:
        name_bytes = b"abi/public.h"
        strtab = name_bytes + b"\x00" + b"HIDDENPAYLOAD"
        strtab_pad = fmxlib.zero_pad8(
            fmxlib.HEADER_SIZE + fmxlib.TOC_ENTRY_SIZE + len(strtab)
        )
        data_offset = (
            fmxlib.HEADER_SIZE + fmxlib.TOC_ENTRY_SIZE + len(strtab) + len(strtab_pad)
        )
        payload = b"12345678"
        toc = struct.pack(
            fmxlib.TOC_ENTRY_FMT,
            0,
            len(name_bytes),
            fmxlib.crc32_u32(payload),
            0,
            data_offset,
            len(payload),
            0,
        )
        header_wo_crc = struct.pack(
            fmxlib.HEADER_FMT,
            fmxlib.MAGIC,
            fmxlib.FORMAT_VERSION,
            0,
            1,
            0,
            fmxlib.HEADER_SIZE,
            len(strtab),
            0,
        )[:36]
        header = header_wo_crc + struct.pack("<I", fmxlib.crc32_u32(header_wo_crc))
        crafted = header + toc + strtab + strtab_pad + payload
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "trailing bytes outside TOC"):
            fmxlib.parse_archive(crafted)

        # Leading gap: TOC name_offset points past a hidden prefix
        strtab2 = b"HIDE" + name_bytes + b"\x00"
        strtab2_pad = fmxlib.zero_pad8(
            fmxlib.HEADER_SIZE + fmxlib.TOC_ENTRY_SIZE + len(strtab2)
        )
        data_offset2 = (
            fmxlib.HEADER_SIZE + fmxlib.TOC_ENTRY_SIZE + len(strtab2) + len(strtab2_pad)
        )
        toc2 = struct.pack(
            fmxlib.TOC_ENTRY_FMT,
            4,
            len(name_bytes),
            fmxlib.crc32_u32(payload),
            0,
            data_offset2,
            len(payload),
            0,
        )
        header_wo_crc2 = struct.pack(
            fmxlib.HEADER_FMT,
            fmxlib.MAGIC,
            fmxlib.FORMAT_VERSION,
            0,
            1,
            0,
            fmxlib.HEADER_SIZE,
            len(strtab2),
            0,
        )[:36]
        header2 = header_wo_crc2 + struct.pack("<I", fmxlib.crc32_u32(header_wo_crc2))
        crafted2 = header2 + toc2 + strtab2 + strtab2_pad + payload
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "no gaps or overlaps"):
            fmxlib.parse_archive(crafted2)

    def test_signature_envelope_reserved_slot_excluded_from_manifest(self) -> None:
        crypto_registry = importlib.import_module(f"{_PKG_NAME}.crypto_registry")
        header, objs = self._sample_inputs()
        key_id = bytes.fromhex("0123456789abcdef0123456789abcdef")
        envelope = crypto_registry.pack_inline_envelope(
            alg_id=0x0103,
            hash_id=0x02,
            key_id=key_id,
            sig_bytes=b"\x5a" * 64,
        )
        packed = fmxlib.pack_fmxlib(
            name="signed_lib",
            version="1.0.0",
            public_header=header,
            objects=objs,
            extra_entries={fmxlib.SIGNATURE_ENVELOPE_ENTRY: envelope},
        )
        archive, manifest = fmxlib.verify_archive(packed)
        self.assertEqual(archive.read_entry(fmxlib.SIGNATURE_ENVELOPE_ENTRY), envelope)
        self.assertNotIn(fmxlib.SIGNATURE_ENVELOPE_ENTRY, manifest["entries"])

        # V5(a): Ring-3 envelope CANNOT endorse RING0_EXEC or BRIDGE_CTL inside .fmxlib
        for priv_cap in ("RING0_EXEC", "BRIDGE_CTL"):
            priv_packed = fmxlib.pack_fmxlib(
                name="priv_signed_lib",
                version="1.0.0",
                capabilities=[priv_cap],
                public_header=header,
                objects=objs,
                extra_entries={fmxlib.SIGNATURE_ENVELOPE_ENTRY: envelope},
            )
            with self.assertRaisesRegex(fmxlib.FmxPkgError, "ineligible"):
                fmxlib.verify_archive(priv_packed)

        # V5(b): Omitted or None expected_abi_version MUST enforce DEFAULT_ABI_VERSION ("1.0")
        v2_packed = fmxlib.pack_fmxlib(
            name="future_lib",
            version="2.0.0",
            abi_version="2.0",
            public_header=header,
            objects=objs,
        )
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "ABI version mismatch"):
            fmxlib.verify_archive(v2_packed)
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "ABI version mismatch"):
            fmxlib.verify_archive(v2_packed, expected_abi_version=None)
        fmxlib.verify_archive(v2_packed, expected_abi_version="2.0")

        # Invalid envelope payload at the reserved slot fails closed
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "invalid meta/signature.fmxenv"):
            fmxlib.pack_fmxlib(
                name="bad_signed_lib",
                version="1.0.0",
                public_header=header,
                objects=objs,
                extra_entries={fmxlib.SIGNATURE_ENVELOPE_ENTRY: b"garbage"},
            )

        # Invalid capability identifiers are rejected on build and manifest read
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "invalid capability name"):
            fmxlib.pack_fmxlib(
                name="bad_cap_lib",
                version="1.0.0",
                capabilities=["bad cap!"],
                public_header=header,
                objects=objs,
            )

    def test_rejects_path_traversal_on_pack_and_parse(self) -> None:
        for bad_name in ("../evil", "abi/../evil.h", "/abs/path.h", "win\\path.h", "a//b", "a/./b"):
            with self.assertRaises(fmxlib.FmxPkgError):
                fmxlib.pack_entries({bad_name: b"bad"})

        # Craft an archive with a valid header/CRC but a path-traversal entry in the string table
        name_bytes = b"../pwn"
        strtab = name_bytes + b"\x00"
        strtab_pad = fmxlib.zero_pad8(fmxlib.HEADER_SIZE + fmxlib.TOC_ENTRY_SIZE + len(strtab))
        data_offset = fmxlib.HEADER_SIZE + fmxlib.TOC_ENTRY_SIZE + len(strtab) + len(strtab_pad)
        payload = b"12345678"
        toc = struct.pack(
            fmxlib.TOC_ENTRY_FMT,
            0,
            len(name_bytes),
            fmxlib.crc32_u32(payload),
            0,
            data_offset,
            len(payload),
            0,
        )
        header_wo_crc = struct.pack(
            fmxlib.HEADER_FMT,
            fmxlib.MAGIC,
            fmxlib.FORMAT_VERSION,
            0,
            1,
            0,
            fmxlib.HEADER_SIZE,
            len(strtab),
            0,
        )[:36]
        header = header_wo_crc + struct.pack("<I", fmxlib.crc32_u32(header_wo_crc))
        crafted = header + toc + strtab + strtab_pad + payload
        with self.assertRaisesRegex(fmxlib.FmxPkgError, "unsafe path segment"):
            fmxlib.parse_archive(crafted)


class TestManifestAndLock(unittest.TestCase):
    def test_manifest_parse_lock_and_drift_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Create local path dependency
            dep_dir = root / "deps" / "util"
            dep_dir.mkdir(parents=True)
            (dep_dir / "fermix.toml").write_text(
                '[package]\nname = "util"\nversion = "0.3.0"\nabi_version = "1.0"\n',
                encoding="utf-8",
            )

            # Create vendor .fmxlib dependency
            vendor_dir = root / "vendor"
            vendor_dir.mkdir(parents=True)
            fmx_bytes = fmxlib.pack_fmxlib(
                name="codec",
                version="0.5.0",
                abi_version="1.0",
                public_header=b"void codec_init(void);\n",
                objects={"x86_64-unknown-linux-gnu": b"\x7fELFcodec"},
            )
            (vendor_dir / "codec.fmxlib").write_bytes(fmx_bytes)

            wheel_sha = "a" * 64
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                f"""
[package]
name = "app"
version = "0.1.0"
abi_version = "1.0"
capabilities = ["Alloc"]

[targets]
default = "x86_64-unknown-linux-gnu"
supported = ["x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"]

[dependencies]
codec = {{ fmxlib = "vendor/codec.fmxlib", abi_version = "1.0" }}
util = {{ path = "deps/util" }}
math_wheel = {{ wheel = "fermix-math", version = "0.2.0", sha256 = "{wheel_sha}" }}
""".lstrip(),
                encoding="utf-8",
            )

            lock1 = manifest.generate_lockfile(manifest_path)
            lock2 = manifest.generate_lockfile(manifest_path)
            self.assertEqual(lock1, lock2)
            self.assertIn(fmxlib.sha256_hex(fmx_bytes), lock1)
            self.assertIn(wheel_sha, lock1)

            lock_path = root / "fermix.lock"
            lock_path.write_text(lock1, encoding="utf-8")
            manifest.check_lockfile(manifest_path, lock_path)

            # Mutating the local path dependency must trigger lockfile drift
            (dep_dir / "fermix.toml").write_text(
                '[package]\nname = "util"\nversion = "0.3.1"\nabi_version = "1.0"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "drift detected"):
                manifest.check_lockfile(manifest_path, lock_path)

    def test_rejects_malformed_manifests(self) -> None:
        bad_cases = [
            "not valid toml = [",
            '[targets]\ndefault = "x86_64-unknown-linux-gnu"\n',
            '[package]\nname = "app"\nversion = "0.1.0"\n[targets]\ndefault = "mips"\nsupported = ["x86_64-unknown-linux-gnu"]\n',
            '[package]\nname = "app"\nversion = "0.1.0"\n[dependencies]\nbad = { path = "a", fmxlib = "b" }\n',
            '[package]\nname = "app"\nversion = "0.1.0"\n[dependencies]\nbad = { wheel = "w" }\n',
            '[package]\nname = "app"\nversion = "0.1.0"\n[dependencies]\nbad = { wheel = "w", version = "1.0", sha256 = "nothex" }\n',
            '[package]\nname = "app"\nversion = "0.1.0"\n[extra]\nfoo = 1\n',
        ]
        for text in bad_cases:
            with self.assertRaises(manifest.ManifestError):
                manifest.parse_manifest_toml(text)

    def test_cli_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hdr = root / "public.h"
            obj_x86 = root / "x86.o"
            obj_arm = root / "arm.o"
            out_lib = root / "libdemo.fmxlib"
            extracted = root / "extracted_x86.o"

            hdr.write_bytes(b"int answer(void);\n")
            obj_x86.write_bytes(b"\x7fELFx86_64")
            obj_arm.write_bytes(b"\x7fELFaa64")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = fermix_pkg.main(
                    [
                        "pack",
                        "--name",
                        "demo",
                        "--version",
                        "0.1.0",
                        "--header",
                        str(hdr),
                        "--obj",
                        f"x86_64-unknown-linux-gnu={obj_x86}",
                        "--obj",
                        f"aarch64-unknown-linux-gnu={obj_arm}",
                        "--capability",
                        "Alloc",
                        "-o",
                        str(out_lib),
                    ]
                )
            self.assertEqual(rc, 0)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = fermix_pkg.main(["inspect", str(out_lib)])
            self.assertEqual(rc, 0)
            inspected = json.loads(buf.getvalue())
            self.assertEqual(inspected["format"], "FMXPKG1")
            self.assertEqual(inspected["manifest"]["name"], "demo")

            with redirect_stdout(io.StringIO()):
                rc = fermix_pkg.main(
                    ["verify", str(out_lib), "--target", "x86_64-unknown-linux-gnu", "--abi-version", "1.0"]
                )
            self.assertEqual(rc, 0)

            with redirect_stderr(io.StringIO()):
                rc = fermix_pkg.main(["verify", str(out_lib), "--abi-version", "9.9"])
            self.assertEqual(rc, 1)

            with redirect_stdout(io.StringIO()):
                rc = fermix_pkg.main(
                    ["extract-obj", str(out_lib), "--target", "x86_64-unknown-linux-gnu", "-o", str(extracted)]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(extracted.read_bytes(), obj_x86.read_bytes())

            manifest_path = root / "fermix.toml"
            lock_path = root / "fermix.lock"
            manifest_path.write_text(
                '[package]\nname = "consumer"\nversion = "0.1.0"\n'
                '[dependencies]\ndemo = { fmxlib = "libdemo.fmxlib", abi_version = "1.0" }\n',
                encoding="utf-8",
            )
            with redirect_stdout(io.StringIO()):
                self.assertEqual(fermix_pkg.main(["check-manifest", str(manifest_path)]), 0)
                self.assertEqual(fermix_pkg.main(["lock", str(manifest_path), "-o", str(lock_path)]), 0)
                self.assertEqual(fermix_pkg.main(["lock", str(manifest_path), "-o", str(lock_path), "--check"]), 0)
                self.assertEqual(
                    fermix_pkg.main(
                        ["check-manifest", str(manifest_path), "--check-lock", "--lockfile", str(lock_path)]
                    ),
                    0,
                )


    def test_fmxpkg_and_wheel_toml_path_deps_lock_and_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # Dependency with fmxpkg.toml (FMXPKG/1) and wheel.toml -> fmxpkg.toml must win
            crc_dir = root / "wheels" / "fmx_crc32"
            crc_dir.mkdir(parents=True)
            fmxpkg_content = (
                '[package]\n'
                'format = "FMXPKG/1"\n'
                'name = "fmx_crc32"\n'
                'version = "0.1.0"\n'
                'kind = "library"\n'
                '\n'
                '[entrypoints]\n'
                'source = "fmx_crc32.fmx"\n'
                '\n'
                '[capabilities]\n'
                'using = ["Mem"]\n'
                'forbid_raw_ffi = true\n'
                'freestanding = true\n'
            )
            (crc_dir / "fmxpkg.toml").write_text(fmxpkg_content, encoding="utf-8")
            (crc_dir / "wheel.toml").write_text(
                '[wheel]\nname = "fmx_crc32"\ncategory = "checksums"\nentry = "fmx_crc32.fmx"\n',
                encoding="utf-8",
            )

            # Dependency with only wheel.toml
            legacy_dir = root / "wheels" / "legacy_pkg"
            legacy_dir.mkdir(parents=True)
            wheel_content = (
                '[wheel]\n'
                'name = "legacy_pkg"\n'
                'category = "misc"\n'
                'entry = "legacy_pkg.fmx"\n'
            )
            (legacy_dir / "wheel.toml").write_text(wheel_content, encoding="utf-8")

            # Verify resolution priority
            self.assertEqual(manifest.find_manifest_file(crc_dir).name, "fmxpkg.toml")
            self.assertEqual(manifest.find_manifest_file(legacy_dir).name, "wheel.toml")

            parsed_crc = manifest.load_manifest(crc_dir / "fmxpkg.toml")
            self.assertEqual(parsed_crc.package.name, "fmx_crc32")
            self.assertEqual(parsed_crc.package.version, "0.1.0")
            self.assertEqual(parsed_crc.package.abi_version, fmxlib.DEFAULT_ABI_VERSION)
            self.assertEqual(parsed_crc.package.capabilities, ("Mem",))

            parsed_legacy = manifest.load_manifest(legacy_dir / "wheel.toml")
            self.assertEqual(parsed_legacy.package.name, "legacy_pkg")
            self.assertEqual(parsed_legacy.package.version, "0.0.0")
            self.assertEqual(parsed_legacy.package.abi_version, fmxlib.DEFAULT_ABI_VERSION)

            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\n'
                'fmx_crc32 = { path = "wheels/fmx_crc32" }\n'
                'legacy_pkg = { path = "wheels/legacy_pkg" }\n',
                encoding="utf-8",
            )
            lock_text = manifest.generate_lockfile(manifest_path)
            self.assertIn(manifest._sha256_directory(crc_dir), lock_text)
            self.assertIn(manifest._sha256_directory(legacy_dir), lock_text)
            self.assertIn('version = "0.1.0"', lock_text)
            self.assertIn('version = "0.0.0"', lock_text)

            lock_path = root / "fermix.lock"
            lock_path.write_text(lock_text, encoding="utf-8")
            manifest.check_lockfile(manifest_path, lock_path)

            # Mutating fmxpkg.toml must trigger drift detection
            (crc_dir / "fmxpkg.toml").write_text(
                fmxpkg_content.replace('version = "0.1.0"', 'version = "0.1.1"'),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "drift detected"):
                manifest.check_lockfile(manifest_path, lock_path)

            # Mutating back restores match; mutating wheel.toml triggers drift
            (crc_dir / "fmxpkg.toml").write_text(fmxpkg_content, encoding="utf-8")
            manifest.check_lockfile(manifest_path, lock_path)
            (legacy_dir / "wheel.toml").write_text(
                wheel_content + 'description = "updated"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "drift detected"):
                manifest.check_lockfile(manifest_path, lock_path)

            # Adding fermix.toml to crc_dir must take priority over fmxpkg.toml
            (crc_dir / "fermix.toml").write_text(
                '[package]\nname = "fmx_crc32"\nversion = "1.0.0"\n',
                encoding="utf-8",
            )
            self.assertEqual(manifest.find_manifest_file(crc_dir).name, "fermix.toml")

            # CLI accepts directory path directly
            with redirect_stdout(io.StringIO()):
                self.assertEqual(fermix_pkg.main(["check-manifest", str(crc_dir)]), 0)
                self.assertEqual(
                    fermix_pkg.main(["lock", str(crc_dir), "-o", str(root / "crc.lock")]),
                    0,
                )

    def test_transitive_dependency_allow_caps_and_cycle_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dep_b = root / "deps" / "b"
            dep_a = root / "deps" / "a"
            dep_b.mkdir(parents=True)
            dep_a.mkdir(parents=True)
            (dep_b / "fermix.toml").write_text(
                '[package]\nname = "b"\nversion = "0.1.0"\ncapabilities = ["NetCap"]\n',
                encoding="utf-8",
            )
            (dep_a / "fermix.toml").write_text(
                '[package]\nname = "a"\nversion = "0.1.0"\n'
                '[dependencies]\nb = { path = "../b" }\n',
                encoding="utf-8",
            )
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nallow_caps = ["Alloc"]\n'
                '[dependencies]\na = { path = "deps/a" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "not permitted by"):
                manifest.generate_lockfile(manifest_path)

            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[security]\nallow_caps = ["Alloc", "NetCap"]\n'
                '[dependencies]\na = { path = "deps/a" }\n',
                encoding="utf-8",
            )
            lock_text = manifest.generate_lockfile(manifest_path)
            self.assertIn('name = "a"', lock_text)

            # Dependency cycles must fail closed instead of recursing forever.
            cyc_a = root / "cycles" / "a"
            cyc_b = root / "cycles" / "b"
            cyc_a.mkdir(parents=True)
            cyc_b.mkdir(parents=True)
            (cyc_a / "fermix.toml").write_text(
                '[package]\nname = "ca"\nversion = "0.1.0"\n'
                '[dependencies]\nb = { path = "../b" }\n',
                encoding="utf-8",
            )
            (cyc_b / "fermix.toml").write_text(
                '[package]\nname = "cb"\nversion = "0.1.0"\n'
                '[dependencies]\na = { path = "../a" }\n',
                encoding="utf-8",
            )
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\na = { path = "cycles/a" }\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "cycle detected"):
                manifest.generate_lockfile(manifest_path)

    def test_path_dependency_lock_hashes_full_source_tree(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dep_dir = root / "deps" / "util"
            (dep_dir / "src").mkdir(parents=True)
            (dep_dir / "fermix.toml").write_text(
                '[package]\nname = "util"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            (dep_dir / "src" / "lib.fmx").write_text("pub fn util() -> i64 { 1 }\n", encoding="utf-8")
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                '[dependencies]\nutil = { path = "deps/util" }\n',
                encoding="utf-8",
            )
            lock_path = root / "fermix.lock"
            lock_text = manifest.generate_lockfile(manifest_path)
            self.assertIn(manifest._sha256_directory(dep_dir), lock_text)
            lock_path.write_text(lock_text, encoding="utf-8")
            manifest.check_lockfile(manifest_path, lock_path)

            (dep_dir / "src" / "lib.fmx").write_text("pub fn util() -> i64 { 2 }\n", encoding="utf-8")
            with self.assertRaisesRegex(manifest.ManifestError, "drift detected"):
                manifest.check_lockfile(manifest_path, lock_path)

    def test_check_manifest_validates_dependency_caps_and_extract_header(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            header = b"#ifndef DEMO_H\n#define DEMO_H\nint demo(void);\n#endif\n"
            archive_path = root / "demo.fmxlib"
            archive_path.write_bytes(
                fmxlib.pack_fmxlib(
                    name="demo",
                    version="0.1.0",
                    abi_version="1.0",
                    capabilities=["Alloc"],
                    public_header=header,
                    objects={"x86_64-unknown-linux-gnu": b"\x7fELFdemo"},
                )
            )

            out_header = root / "public.h"
            with redirect_stdout(io.StringIO()):
                rc = fermix_pkg.main(
                    ["extract-header", str(archive_path), "--abi-version", "1.0", "-o", str(out_header)]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(out_header.read_bytes(), header)

            # Atomic write must replace a symlink rather than following it.
            victim = root / "victim.txt"
            victim.write_bytes(b"do-not-touch")
            link = root / "linked.h"
            try:
                link.symlink_to(victim)
            except OSError:
                link = None
            if link is not None:
                with redirect_stdout(io.StringIO()):
                    rc = fermix_pkg.main(["extract-header", str(archive_path), "-o", str(link)])
                self.assertEqual(rc, 0)
                self.assertEqual(victim.read_bytes(), b"do-not-touch")
                self.assertFalse(link.is_symlink())
                self.assertEqual(link.read_bytes(), header)

            net_archive = root / "net.fmxlib"
            net_archive.write_bytes(
                fmxlib.pack_fmxlib(
                    name="net_mod",
                    version="0.1.0",
                    abi_version="1.0",
                    capabilities=["NetCap"],
                    public_header=b"void net_send(void);\n",
                    objects={"x86_64-unknown-linux-gnu": b"\x7fELFnet"},
                )
            )
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\nname = "sandboxed"\nversion = "0.1.0"\n'
                '[security]\nallow_caps = ["Alloc"]\n'
                '[dependencies]\nnet_mod = { fmxlib = "net.fmxlib" }\n',
                encoding="utf-8",
            )
            with redirect_stderr(io.StringIO()):
                rc = fermix_pkg.main(["check-manifest", str(manifest_path)])
            self.assertEqual(rc, 1)

    def test_edition_gating_defaults_and_fail_closed_validation(self) -> None:
        ssot = json.loads((Path(__file__).resolve().parents[3] / "ssot" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.DEFAULT_EDITION, ssot["default_edition"])
        self.assertEqual(sorted(manifest.SUPPORTED_EDITIONS), sorted(ssot["supported_editions"]))

        legacy_fermix = manifest.parse_manifest_toml('[package]\nname = "leg"\nversion = "0.1.0"\n')
        self.assertEqual(legacy_fermix.package.edition, "2026")

        legacy_fmxpkg = manifest.parse_manifest_toml(
            '[package]\nname = "leg_pkg"\nversion = "0.1.0"\n',
            source="fmxpkg.toml",
        )
        self.assertEqual(legacy_fmxpkg.package.edition, "2026")

        legacy_wheel = manifest.parse_manifest_toml('[wheel]\nname = "leg_wheel"\n', source="wheel.toml")
        self.assertEqual(legacy_wheel.package.edition, "2026")

        explicit_ok = manifest.parse_manifest_toml(
            '[package]\nname = "ok"\nversion = "0.1.0"\nedition = "2026"\n'
        )
        self.assertEqual(explicit_ok.package.edition, "2026")

        for source, body in (
            ("fermix.toml", '[package]\nname = "bad"\nversion = "0.1.0"\nedition = "2025"\n'),
            ("fmxpkg.toml", '[package]\nname = "bad"\nversion = "0.1.0"\nedition = "2099"\n'),
            ("wheel.toml", '[wheel]\nname = "bad"\nedition = "legacy"\n'),
        ):
            with self.assertRaises(manifest.ManifestError) as ctx:
                manifest.parse_manifest_toml(body, source=source)
            self.assertEqual(ctx.exception.code, "UNSUPPORTED_EDITION")

    def test_atomic_writes_replace_symlinks_and_preserve_modes(self) -> None:
        header = b"int atomic_demo(void);\n"
        obj_bytes = b"\x7fELFatomic-obj"
        target = "x86_64-unknown-linux-gnu"
        packed = fmxlib.pack_fmxlib(
            name="atomic_demo",
            version="0.1.0",
            abi_version="1.0",
            capabilities=["Alloc"],
            public_header=header,
            objects={target: obj_bytes},
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            victim = root / "victim.txt"
            victim.write_bytes(b"do-not-touch")

            # extract_object must replace a pre-existing symlink rather than following it.
            obj_link = root / "out.o"
            try:
                obj_link.symlink_to(victim)
            except OSError:
                obj_link = None
            if obj_link is not None:
                fmxlib.extract_object(packed, target, obj_link, expected_abi_version="1.0")
                self.assertFalse(obj_link.is_symlink())
                self.assertEqual(victim.read_bytes(), b"do-not-touch")
                self.assertEqual(obj_link.read_bytes(), obj_bytes)

            # _cmd_pack must replace a pre-existing symlink target.
            header_path = root / "public.h"
            header_path.write_bytes(header)
            obj_path = root / "input.o"
            obj_path.write_bytes(obj_bytes)
            pack_link = root / "packed.fmxlib"
            try:
                pack_link.symlink_to(victim)
            except OSError:
                pack_link = None
            if pack_link is not None:
                with redirect_stdout(io.StringIO()):
                    rc = fermix_pkg.main(
                        [
                            "pack",
                            "--name",
                            "atomic_demo",
                            "--version",
                            "0.1.0",
                            "--abi-version",
                            "1.0",
                            "--header",
                            str(header_path),
                            "--obj",
                            f"{target}={obj_path}",
                            "--capability",
                            "Alloc",
                            "-o",
                            str(pack_link),
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertFalse(pack_link.is_symlink())
                self.assertEqual(victim.read_bytes(), b"do-not-touch")
                self.assertEqual(pack_link.read_bytes(), packed)

            # _cmd_lock must replace a pre-existing symlink target and write LF line endings.
            manifest_path = root / "fermix.toml"
            manifest_path.write_text(
                '[package]\nname = "atomic_lock"\nversion = "0.1.0"\n',
                encoding="utf-8",
            )
            lock_link = root / "fermix.lock"
            try:
                lock_link.symlink_to(victim)
            except OSError:
                lock_link = None
            if lock_link is not None:
                with redirect_stdout(io.StringIO()):
                    rc = fermix_pkg.main(["lock", str(manifest_path), "-o", str(lock_link)])
                self.assertEqual(rc, 0)
                self.assertFalse(lock_link.is_symlink())
                self.assertEqual(victim.read_bytes(), b"do-not-touch")
                lock_bytes = lock_link.read_bytes()
                self.assertIn(b"\n", lock_bytes)
                self.assertNotIn(b"\r\n", lock_bytes)

            # On POSIX, new files default to 0o644 (not 0o600) and existing regular files keep their mode.
            if os.name == "posix":
                fresh = root / "fresh.bin"
                fmxlib.atomic_write_bytes(fresh, b"hello")
                fresh_mode = stat.S_IMODE(fresh.lstat().st_mode)
                self.assertNotEqual(fresh_mode, 0o600)
                self.assertEqual(fresh_mode, 0o644)

                custom = root / "custom.bin"
                custom.write_bytes(b"old")
                os.chmod(custom, 0o640)
                fmxlib.atomic_write_bytes(custom, b"new")
                self.assertEqual(custom.read_bytes(), b"new")
                self.assertEqual(stat.S_IMODE(custom.lstat().st_mode), 0o640)

    def test_v6_build_avoids_shared_tmp_seed_paths(self) -> None:
        build_src = (_PKG_DIR / "build.py").read_text(encoding="utf-8")
        self.assertNotIn("/tmp/fermix1_local", build_src)
        self.assertNotIn('"fermix1_pkg_seed"', build_src)
        self.assertIn("fermix_pkg_seed_", build_src)


    def test_wheel_dependency_sha256_verification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_sha = "0" * 64

            # Local wheel directory
            wheel_dir = root / "wheels" / "crc_wheel"
            wheel_dir.mkdir(parents=True)
            (wheel_dir / "wheel.toml").write_text(
                '[wheel]\nname = "crc_wheel"\ncategory = "checksums"\nentry = "crc.fmx"\n',
                encoding="utf-8",
            )
            (wheel_dir / "crc.fmx").write_text("pub fn crc() -> i64 { 42 }\n", encoding="utf-8")
            dir_digest = manifest._sha256_directory(wheel_dir)

            # Local wheel single file (FMXPKG1 archive)
            wheel_file = root / "wheels" / "bin_wheel.fmxlib"
            wheel_file.write_bytes(
                fmxlib.pack_fmxlib(
                    name="bin_wheel",
                    version="0.2.0",
                    abi_version="1.0",
                    capabilities=[],
                    public_header=b"int bw(void);\n",
                    objects={"x86_64-unknown-linux-gnu": b"\x7fELFbw"},
                )
            )
            file_digest = manifest._sha256_file(wheel_file)

            manifest_path = root / "fermix.toml"

            # 1. Local wheel directory with mismatched sha256 raises ManifestError
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                "[dependencies]\n"
                f'crc_wheel = {{ wheel = "crc_wheel", version = "0.1.0", path = "wheels/crc_wheel", sha256 = "{bad_sha}" }}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "sha256 mismatch"):
                manifest.generate_lockfile(manifest_path)

            # 2. Local wheel single file with mismatched sha256 raises ManifestError
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                "[dependencies]\n"
                f'bin_wheel = {{ wheel = "bin_wheel", version = "0.2.0", path = "wheels/bin_wheel.fmxlib", sha256 = "{bad_sha}" }}\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(manifest.ManifestError, "sha256 mismatch"):
                manifest.generate_lockfile(manifest_path)

            # 3. Local wheel directory and single file with matching declared sha256 succeed
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                "[dependencies]\n"
                f'crc_wheel = {{ wheel = "crc_wheel", version = "0.1.0", path = "wheels/crc_wheel", sha256 = "{dir_digest}" }}\n'
                f'bin_wheel = {{ wheel = "bin_wheel", version = "0.2.0", path = "wheels/bin_wheel.fmxlib", sha256 = "{file_digest}" }}\n',
                encoding="utf-8",
            )
            lock_entries = manifest.resolve_lock_entries(manifest.load_manifest(manifest_path), root)
            by_name = {entry.name: entry for entry in lock_entries}
            self.assertEqual(by_name["crc_wheel"].sha256, dir_digest)
            self.assertEqual(by_name["bin_wheel"].sha256, file_digest)

            # 4. Local wheel with no declared sha256 computes and records the real digest
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                "[dependencies]\n"
                'crc_wheel = { wheel = "crc_wheel", version = "0.1.0", path = "wheels/crc_wheel" }\n'
                'bin_wheel = { wheel = "bin_wheel", version = "0.2.0", path = "wheels/bin_wheel.fmxlib" }\n',
                encoding="utf-8",
            )
            lock_entries = manifest.resolve_lock_entries(manifest.load_manifest(manifest_path), root)
            by_name = {entry.name: entry for entry in lock_entries}
            self.assertEqual(by_name["crc_wheel"].sha256, dir_digest)
            self.assertEqual(by_name["bin_wheel"].sha256, file_digest)

            # 5. Remote-only wheel (local_path is None) retains declared sha256 pass-through
            remote_sha = "a" * 64
            manifest_path.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                "[dependencies]\n"
                f'remote_wheel = {{ wheel = "remote_wheel", version = "1.0.0", sha256 = "{remote_sha}" }}\n',
                encoding="utf-8",
            )
            lock_entries = manifest.resolve_lock_entries(manifest.load_manifest(manifest_path), root)
            self.assertEqual(len(lock_entries), 1)
            self.assertEqual(lock_entries[0].name, "remote_wheel")
            self.assertEqual(lock_entries[0].sha256, remote_sha)

if __name__ == "__main__":
    unittest.main()
