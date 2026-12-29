"""FMXPKG1 binary container packer, O(log N) TOC lookup, and pre-link verifier.

Pure Python 3 standard library implementation (ADR-05 zero-dependency policy).
Format specification: docs/specs/FMXLIB_AND_MANIFEST_RFC.md.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import struct
import tempfile
import zlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .crypto_registry import (
    CryptoPolicyError,
    InlineSignatureEnvelope,
    enforce_endorsement_policy,
    parse_inline_envelope,
)

MAGIC = b"FMXPKG1\x00"
FORMAT_VERSION = 1
HEADER_FMT = "<8sIIIIQII"
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 40 bytes
TOC_ENTRY_FMT = "<IIIIQQQ"
TOC_ENTRY_SIZE = struct.calcsize(TOC_ENTRY_FMT)  # 40 bytes

MANIFEST_ENTRY = "meta/manifest.json"
SIGNATURE_ENVELOPE_ENTRY = "meta/signature.fmxenv"
PUBLIC_HEADER_ENTRY = "abi/public.h"
DEFAULT_ABI_VERSION = "1.0"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
_TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_CAP_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")
_RESERVED_ENTRIES = frozenset({MANIFEST_ENTRY, SIGNATURE_ENVELOPE_ENTRY})


class FmxPkgError(ValueError):
    """Raised when an `.fmxlib` container or manifest violates FMXPKG1 rules."""


@dataclass(frozen=True)
class TocEntry:
    """Single fixed-stride (40-byte) entry in the sorted FMXPKG1 TOC."""

    name: str
    name_bytes: bytes
    name_offset: int
    name_len: int
    crc32: int
    entry_flags: int
    payload_offset: int
    payload_size: int


@dataclass(frozen=True)
class FmxArchive:
    """Parsed view over an FMXPKG1 container."""

    data: bytes
    format_version: int
    flags: int
    entry_count: int
    toc_offset: int
    strtab_size: int
    header_crc32: int
    entries: tuple[TocEntry, ...]

    def lookup_index(self, name: str) -> int | None:
        """Return the TOC index for ``name`` using O(log N) binary search."""
        target = name.encode("utf-8")
        lo = 0
        hi = len(self.entries) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            cur = self.entries[mid].name_bytes
            if cur == target:
                return mid
            if cur < target:
                lo = mid + 1
            else:
                hi = mid - 1
        return None

    def get_entry(self, name: str) -> TocEntry:
        """Return the TOC entry for ``name`` or raise ``FmxPkgError``."""
        idx = self.lookup_index(name)
        if idx is None:
            raise FmxPkgError(f"entry not found in archive: {name!r}")
        return self.entries[idx]

    def read_entry(self, name: str, *, verify_crc: bool = True) -> bytes:
        """Read payload bytes for ``name`` and optionally verify its IEEE CRC-32."""
        entry = self.get_entry(name)
        start = entry.payload_offset
        end = start + entry.payload_size
        payload = self.data[start:end]
        if len(payload) != entry.payload_size:
            raise FmxPkgError(f"truncated payload for entry {name!r}")
        if verify_crc:
            actual = crc32_u32(payload)
            if actual != entry.crc32:
                raise FmxPkgError(
                    f"CRC-32 mismatch for {name!r}: expected 0x{entry.crc32:08x}, got 0x{actual:08x}"
                )
        return payload


def align8(value: int) -> int:
    """Round ``value`` up to the nearest multiple of 8."""
    return (value + 7) & ~7


def zero_pad8(size: int) -> bytes:
    """Return 0..7 zero bytes needed to pad ``size`` to an 8-byte boundary."""
    rem = size & 7
    return b"" if rem == 0 else b"\x00" * (8 - rem)


def crc32_u32(data: bytes) -> int:
    """Compute unsigned 32-bit IEEE CRC-32."""
    return zlib.crc32(data) & 0xFFFFFFFF


def sha256_hex(data: bytes) -> str:
    """Compute lowercase 64-character hex SHA-256 digest."""
    return hashlib.sha256(data).hexdigest()


def validate_entry_name(name: str) -> bytes:
    """Validate that ``name`` is a safe normalized relative POSIX path."""
    if not isinstance(name, str) or not name:
        raise FmxPkgError(f"invalid empty entry name: {name!r}")
    if "\x00" in name:
        raise FmxPkgError(f"entry name contains NUL byte: {name!r}")
    if "\\" in name:
        raise FmxPkgError(f"entry name must use POSIX '/' separators: {name!r}")
    if ":" in name:
        raise FmxPkgError(f"entry name must not contain ':': {name!r}")
    if name.startswith("/") or name.endswith("/"):
        raise FmxPkgError(f"entry name must be relative without leading/trailing '/': {name!r}")
    parts = name.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise FmxPkgError(f"unsafe path segment in entry name: {name!r}")
    return name.encode("utf-8")


def validate_target_triple(target: str) -> str:
    """Validate a target triple string for ``obj/{target}.o``."""
    if not isinstance(target, str) or not _TARGET_RE.match(target):
        raise FmxPkgError(f"invalid target triple: {target!r}")
    return target


def canonical_json_bytes(obj: Mapping[str, Any]) -> bytes:
    """Serialize JSON canonically with sorted keys and trailing newline."""
    return (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode("utf-8")


def build_manifest(
    *,
    name: str,
    version: str,
    abi_version: str = DEFAULT_ABI_VERSION,
    targets: Sequence[str],
    capabilities: Sequence[str] = (),
    entries: Mapping[str, bytes],
) -> dict[str, Any]:
    """Construct a canonical ``meta/manifest.json`` mapping."""
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise FmxPkgError(f"invalid package name: {name!r}")
    if not isinstance(version, str) or not version.strip():
        raise FmxPkgError(f"invalid package version: {version!r}")
    if not isinstance(abi_version, str) or not abi_version.strip():
        raise FmxPkgError(f"invalid abi_version: {abi_version!r}")

    sorted_targets = sorted({validate_target_triple(t) for t in targets})
    if not sorted_targets:
        raise FmxPkgError("at least one target triple is required")
    for target in sorted_targets:
        obj_path = f"obj/{target}.o"
        if obj_path not in entries:
            raise FmxPkgError(f"missing object file for declared target: {obj_path!r}")

    if PUBLIC_HEADER_ENTRY not in entries:
        raise FmxPkgError(f"missing required header entry: {PUBLIC_HEADER_ENTRY!r}")

    sorted_caps = sorted({str(c) for c in capabilities})
    if any(not c.strip() for c in sorted_caps):
        raise FmxPkgError("capabilities must not contain empty names")
    for cap in sorted_caps:
        if not _CAP_RE.match(cap):
            raise FmxPkgError(f"invalid capability name: {cap!r}")

    entry_hashes: dict[str, dict[str, str]] = {}
    for entry_name in sorted(entries, key=lambda s: s.encode("utf-8")):
        if entry_name in _RESERVED_ENTRIES:
            continue
        validate_entry_name(entry_name)
        entry_hashes[entry_name] = {"sha256": sha256_hex(entries[entry_name])}

    return {
        "abi_version": abi_version,
        "capabilities": sorted_caps,
        "entries": entry_hashes,
        "name": name,
        "targets": sorted_targets,
        "version": version,
    }


def pack_entries(entries: Mapping[str, bytes]) -> bytes:
    """Pack raw entries deterministically into an ``FMXPKG1`` binary container."""
    validated: list[tuple[bytes, str, bytes]] = []
    seen: set[bytes] = set()
    for name, payload in entries.items():
        name_bytes = validate_entry_name(name)
        if name_bytes in seen:
            raise FmxPkgError(f"duplicate entry name: {name!r}")
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise FmxPkgError(f"payload for {name!r} must be bytes-like")
        seen.add(name_bytes)
        validated.append((name_bytes, name, bytes(payload)))

    validated.sort(key=lambda item: item[0])

    entry_count = len(validated)
    toc_offset = HEADER_SIZE
    toc_size = entry_count * TOC_ENTRY_SIZE

    strtab_parts: list[bytes] = []
    name_offsets: list[int] = []
    cursor = 0
    for name_bytes, _name, _payload in validated:
        name_offsets.append(cursor)
        strtab_parts.append(name_bytes + b"\x00")
        cursor += len(name_bytes) + 1

    strtab_raw = b"".join(strtab_parts)
    strtab_size = len(strtab_raw)
    strtab_pad = zero_pad8(toc_offset + toc_size + strtab_size)

    data_offset = toc_offset + toc_size + strtab_size + len(strtab_pad)
    if data_offset % 8 != 0:
        raise AssertionError("internal error: data_offset must be 8-byte aligned")

    toc_parts: list[bytes] = []
    payload_parts: list[bytes] = []
    payload_cursor = data_offset
    for idx, (name_bytes, _name, payload) in enumerate(validated):
        payload_size = len(payload)
        entry_crc = crc32_u32(payload)
        toc_parts.append(
            struct.pack(
                TOC_ENTRY_FMT,
                name_offsets[idx],
                len(name_bytes),
                entry_crc,
                0,
                payload_cursor,
                payload_size,
                0,
            )
        )
        pad = zero_pad8(payload_size)
        payload_parts.append(payload + pad)
        payload_cursor += payload_size + len(pad)

    header_wo_crc = struct.pack(
        HEADER_FMT,
        MAGIC,
        FORMAT_VERSION,
        0,
        entry_count,
        0,
        toc_offset,
        strtab_size,
        0,
    )[:36]
    header_crc = crc32_u32(header_wo_crc)
    header = header_wo_crc + struct.pack("<I", header_crc)

    return header + b"".join(toc_parts) + strtab_raw + strtab_pad + b"".join(payload_parts)


def pack_fmxlib(
    *,
    name: str,
    version: str,
    public_header: bytes,
    objects: Mapping[str, bytes],
    abi_version: str = DEFAULT_ABI_VERSION,
    capabilities: Sequence[str] = (),
    extra_entries: Mapping[str, bytes] | None = None,
) -> bytes:
    """Build a standard ``.fmxlib`` archive with ``meta/manifest.json``."""
    all_entries: dict[str, bytes] = {PUBLIC_HEADER_ENTRY: bytes(public_header)}
    targets: list[str] = []
    for target, obj_bytes in objects.items():
        clean_target = validate_target_triple(target)
        targets.append(clean_target)
        all_entries[f"obj/{clean_target}.o"] = bytes(obj_bytes)

    if extra_entries:
        for path, data in extra_entries.items():
            validate_entry_name(path)
            if path == MANIFEST_ENTRY:
                raise FmxPkgError(f"{MANIFEST_ENTRY!r} is generated automatically")
            if path in all_entries:
                raise FmxPkgError(f"duplicate entry path: {path!r}")
            if path == SIGNATURE_ENVELOPE_ENTRY:
                _validate_signature_envelope_bytes(bytes(data))
            all_entries[path] = bytes(data)

    manifest_obj = build_manifest(
        name=name,
        version=version,
        abi_version=abi_version,
        targets=targets,
        capabilities=capabilities,
        entries=all_entries,
    )
    all_entries[MANIFEST_ENTRY] = canonical_json_bytes(manifest_obj)
    return pack_entries(all_entries)


def _validate_signature_envelope_bytes(
    payload: bytes,
    *,
    allowed_extension_ids: Collection[int] = (),
    allow_deprecated_legacy: bool = False,
) -> InlineSignatureEnvelope:
    """Validate an inline signature envelope reserved at ``meta/signature.fmxenv``."""
    try:
        return parse_inline_envelope(
            payload,
            allowed_extension_ids=allowed_extension_ids,
            allow_deprecated_legacy=allow_deprecated_legacy,
        )
    except CryptoPolicyError as exc:
        raise FmxPkgError(f"invalid {SIGNATURE_ENVELOPE_ENTRY}: {exc}") from exc


def parse_archive(data: bytes) -> FmxArchive:
    """Parse and structurally validate an ``FMXPKG1`` container."""
    if len(data) < HEADER_SIZE:
        raise FmxPkgError(f"archive too short: {len(data)} bytes (minimum {HEADER_SIZE})")
    if len(data) % 8 != 0:
        raise FmxPkgError(f"archive size {len(data)} is not a multiple of 8 bytes")

    (
        magic,
        format_version,
        flags,
        entry_count,
        reserved,
        toc_offset,
        strtab_size,
        header_crc32,
    ) = struct.unpack_from(HEADER_FMT, data, 0)

    if magic != MAGIC:
        raise FmxPkgError(f"invalid magic: expected {MAGIC!r}, got {magic!r}")
    if format_version != FORMAT_VERSION:
        raise FmxPkgError(f"unsupported format_version: {format_version}")
    if flags != 0:
        raise FmxPkgError(f"unsupported non-zero header flags: 0x{flags:08x}")
    if reserved != 0:
        raise FmxPkgError(f"non-zero reserved header field: 0x{reserved:08x}")
    if toc_offset != HEADER_SIZE:
        raise FmxPkgError(f"unexpected toc_offset {toc_offset} (expected {HEADER_SIZE})")

    expected_header_crc = crc32_u32(data[:36])
    if header_crc32 != expected_header_crc:
        raise FmxPkgError(
            f"header CRC-32 mismatch: expected 0x{expected_header_crc:08x}, got 0x{header_crc32:08x}"
        )

    toc_size = entry_count * TOC_ENTRY_SIZE
    strtab_offset = toc_offset + toc_size
    strtab_end = strtab_offset + strtab_size
    data_offset = align8(strtab_end)
    if data_offset > len(data):
        raise FmxPkgError("archive truncated inside TOC or string table")

    strtab_pad = data[strtab_end:data_offset]
    if any(b != 0 for b in strtab_pad):
        raise FmxPkgError("non-zero padding byte after string table")

    strtab = data[strtab_offset:strtab_end]
    parsed_entries: list[TocEntry] = []
    prev_name_bytes: bytes | None = None
    expected_payload_offset = data_offset
    expected_name_offset = 0

    for idx in range(entry_count):
        off = toc_offset + idx * TOC_ENTRY_SIZE
        (
            name_offset,
            name_len,
            entry_crc,
            entry_flags,
            payload_offset,
            payload_size,
            entry_reserved,
        ) = struct.unpack_from(TOC_ENTRY_FMT, data, off)

        if entry_flags != 0:
            raise FmxPkgError(f"entry {idx}: non-zero entry_flags 0x{entry_flags:08x}")
        if entry_reserved != 0:
            raise FmxPkgError(f"entry {idx}: non-zero reserved field 0x{entry_reserved:016x}")
        if name_offset + name_len + 1 > strtab_size:
            raise FmxPkgError(f"entry {idx}: name slice exceeds string table bounds")
        if name_offset != expected_name_offset:
            raise FmxPkgError(
                f"entry {idx}: string table slice starts at {name_offset}, "
                f"expected {expected_name_offset} (no gaps or overlaps permitted)"
            )
        if strtab[name_offset + name_len] != 0:
            raise FmxPkgError(f"entry {idx}: string table entry is not NUL-terminated")
        expected_name_offset = name_offset + name_len + 1

        name_bytes = strtab[name_offset : name_offset + name_len]
        try:
            name = name_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise FmxPkgError(f"entry {idx}: invalid UTF-8 entry name") from exc

        validate_entry_name(name)

        if prev_name_bytes is not None and name_bytes <= prev_name_bytes:
            raise FmxPkgError(f"TOC is not strictly sorted at entry {idx}: {name!r}")
        prev_name_bytes = name_bytes

        if payload_offset % 8 != 0:
            raise FmxPkgError(f"entry {name!r}: payload_offset {payload_offset} is not 8-byte aligned")
        if payload_offset != expected_payload_offset:
            raise FmxPkgError(
                f"entry {name!r}: unexpected payload_offset {payload_offset} "
                f"(expected {expected_payload_offset})"
            )
        payload_end = payload_offset + payload_size
        aligned_end = align8(payload_end)
        if aligned_end > len(data):
            raise FmxPkgError(f"entry {name!r}: payload exceeds archive bounds")
        if any(b != 0 for b in data[payload_end:aligned_end]):
            raise FmxPkgError(f"entry {name!r}: non-zero alignment padding byte")

        expected_payload_offset = aligned_end
        parsed_entries.append(
            TocEntry(
                name=name,
                name_bytes=name_bytes,
                name_offset=name_offset,
                name_len=name_len,
                crc32=entry_crc,
                entry_flags=entry_flags,
                payload_offset=payload_offset,
                payload_size=payload_size,
            )
        )

    if expected_name_offset != strtab_size:
        raise FmxPkgError(
            f"string table has {strtab_size - expected_name_offset} trailing bytes outside TOC name slices"
        )

    if expected_payload_offset != len(data):
        raise FmxPkgError(
            f"unexpected trailing bytes in archive: expected EOF at {expected_payload_offset}, got {len(data)}"
        )

    return FmxArchive(
        data=data,
        format_version=format_version,
        flags=flags,
        entry_count=entry_count,
        toc_offset=toc_offset,
        strtab_size=strtab_size,
        header_crc32=header_crc32,
        entries=tuple(parsed_entries),
    )


def read_manifest(archive: FmxArchive) -> dict[str, Any]:
    """Read and validate ``meta/manifest.json`` from an already-parsed archive."""
    raw = archive.read_entry(MANIFEST_ENTRY, verify_crc=True)
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FmxPkgError(f"malformed {MANIFEST_ENTRY}: {exc}") from exc

    if not isinstance(manifest, dict):
        raise FmxPkgError(f"{MANIFEST_ENTRY} root must be a JSON object")

    for req_key in ("name", "version", "abi_version", "targets", "capabilities", "entries"):
        if req_key not in manifest:
            raise FmxPkgError(f"{MANIFEST_ENTRY} missing required field {req_key!r}")

    if not isinstance(manifest["name"], str) or not _NAME_RE.match(manifest["name"]):
        raise FmxPkgError(f"invalid manifest name: {manifest['name']!r}")
    if not isinstance(manifest["version"], str) or not manifest["version"].strip():
        raise FmxPkgError(f"invalid manifest version: {manifest['version']!r}")
    if not isinstance(manifest["abi_version"], str) or not manifest["abi_version"].strip():
        raise FmxPkgError(f"invalid manifest abi_version: {manifest['abi_version']!r}")

    targets = manifest["targets"]
    if not isinstance(targets, list) or not targets or not all(isinstance(t, str) for t in targets):
        raise FmxPkgError("manifest targets must be a non-empty list of strings")
    for t in targets:
        validate_target_triple(t)

    capabilities = manifest["capabilities"]
    if not isinstance(capabilities, list) or not all(isinstance(c, str) for c in capabilities):
        raise FmxPkgError("manifest capabilities must be a list of strings")
    for cap in capabilities:
        if not _CAP_RE.match(cap):
            raise FmxPkgError(f"invalid capability name in manifest: {cap!r}")

    entries = manifest["entries"]
    if not isinstance(entries, dict):
        raise FmxPkgError("manifest entries must be a JSON object")
    if SIGNATURE_ENVELOPE_ENTRY in entries:
        raise FmxPkgError(
            f"reserved entry {SIGNATURE_ENVELOPE_ENTRY!r} must be excluded from "
            f"{MANIFEST_ENTRY} entries"
        )
    for entry_name, meta in entries.items():
        validate_entry_name(entry_name)
        if not isinstance(meta, dict) or not isinstance(meta.get("sha256"), str):
            raise FmxPkgError(f"manifest entry {entry_name!r} must have string 'sha256'")
        if not _SHA256_RE.match(meta["sha256"]):
            raise FmxPkgError(f"invalid SHA-256 hex digest for {entry_name!r}")

    return manifest


def verify_archive(
    data: bytes,
    *,
    expected_target: str | None = None,
    expected_abi_version: str | None = DEFAULT_ABI_VERSION,
    allow_caps: Sequence[str] | None = None,
    allowed_extension_ids: Collection[int] = (),
    allow_deprecated_legacy: bool = False,
) -> tuple[FmxArchive, dict[str, Any]]:
    """Run full FMXPKG1 structural, CRC-32, manifest SHA-256, and pre-link checks."""
    archive = parse_archive(data)
    manifest = read_manifest(archive)

    # Verify every entry CRC-32 and bijection with manifest["entries"]
    archive_non_manifest: set[str] = set()
    for entry in archive.entries:
        payload = archive.read_entry(entry.name, verify_crc=True)
        if entry.name == MANIFEST_ENTRY:
            continue
        if entry.name == SIGNATURE_ENVELOPE_ENTRY:
            env = _validate_signature_envelope_bytes(
                payload,
                allowed_extension_ids=allowed_extension_ids,
                allow_deprecated_legacy=allow_deprecated_legacy,
            )
            try:
                enforce_endorsement_policy(
                    env.alg_id,
                    manifest["capabilities"],
                    allowed_extension_ids=allowed_extension_ids,
                    allow_deprecated_legacy=allow_deprecated_legacy,
                )
            except CryptoPolicyError as exc:
                raise FmxPkgError(f"invalid {SIGNATURE_ENVELOPE_ENTRY}: {exc}") from exc
            continue
        archive_non_manifest.add(entry.name)
        if entry.name not in manifest["entries"]:
            raise FmxPkgError(f"entry {entry.name!r} missing from {MANIFEST_ENTRY}")
        expected_sha = manifest["entries"][entry.name]["sha256"]
        actual_sha = sha256_hex(payload)
        if actual_sha != expected_sha:
            raise FmxPkgError(
                f"SHA-256 mismatch for {entry.name!r}: expected {expected_sha}, got {actual_sha}"
            )

    extra_in_manifest = set(manifest["entries"]) - archive_non_manifest
    if extra_in_manifest:
        missing = min(extra_in_manifest)
        raise FmxPkgError(f"entry {missing!r} listed in {MANIFEST_ENTRY} is missing from archive")

    if archive.lookup_index(PUBLIC_HEADER_ENTRY) is None:
        raise FmxPkgError(f"missing required header entry {PUBLIC_HEADER_ENTRY!r}")

    for target in manifest["targets"]:
        obj_name = f"obj/{target}.o"
        if archive.lookup_index(obj_name) is None:
            raise FmxPkgError(f"declared target object missing from archive: {obj_name!r}")

    effective_abi_version = (
        DEFAULT_ABI_VERSION if expected_abi_version is None else expected_abi_version
    )
    if manifest["abi_version"] != effective_abi_version:
        raise FmxPkgError(
            f"ABI version mismatch: archive has {manifest['abi_version']!r}, "
            f"expected {effective_abi_version!r}"
        )

    if expected_target is not None:
        validate_target_triple(expected_target)
        if expected_target not in manifest["targets"]:
            raise FmxPkgError(
                f"target mismatch: {expected_target!r} not in archive targets {manifest['targets']!r}"
            )
        obj_name = f"obj/{expected_target}.o"
        if archive.lookup_index(obj_name) is None:
            raise FmxPkgError(f"missing object for target {expected_target!r}: {obj_name!r}")

    if allow_caps is not None:
        for cap in allow_caps:
            if not isinstance(cap, str) or "*" in cap or "?" in cap or not _CAP_RE.match(cap):
                raise FmxPkgError(f"invalid or wildcard capability in allow_caps: {cap!r}")
        allowed_set = set(allow_caps)
        disallowed = sorted(set(manifest["capabilities"]) - allowed_set)
        if disallowed:
            raise FmxPkgError(
                f"capability(ies) {disallowed!r} not permitted by "
                f"allow_caps {sorted(allowed_set)!r}"
            )

    return archive, manifest


def atomic_write_bytes(output_path: Path, data: bytes) -> Path:
    """Atomically write ``data`` without following symlinks at ``output_path``."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    mode: int | None = None
    if os.name == "posix":
        mode = 0o644
        if not output_path.is_symlink() and output_path.is_file():
            try:
                mode = stat.S_IMODE(output_path.lstat().st_mode)
            except OSError:
                mode = 0o644
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.",
        suffix=".tmp",
        dir=str(output_path.parent),
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, output_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return output_path


def extract_object(
    data: bytes,
    target: str,
    output_path: Path,
    *,
    expected_abi_version: str | None = DEFAULT_ABI_VERSION,
    allowed_extension_ids: Collection[int] = (),
    allow_deprecated_legacy: bool = False,
) -> Path:
    """Verify an ``.fmxlib`` archive and extract ``obj/{target}.o`` to ``output_path``."""
    archive, _manifest = verify_archive(
        data,
        expected_target=target,
        expected_abi_version=expected_abi_version,
        allowed_extension_ids=allowed_extension_ids,
        allow_deprecated_legacy=allow_deprecated_legacy,
    )
    obj_bytes = archive.read_entry(f"obj/{target}.o", verify_crc=True)
    return atomic_write_bytes(output_path, obj_bytes)
