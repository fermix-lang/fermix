"""Lightweight ``fermix.toml`` parser, validator, and deterministic ``fermix.lock`` tool.

Pure Python 3 standard library implementation (``tomllib``, ADR-05 zero-dep).
Supports canonical ``fermix.toml`` with fallback to ``fermix-wheels`` manifests
(``fmxpkg.toml`` and ``wheel.toml``), optional ``[security]`` / ``allow_caps``
capability whitelists, and ``#209`` crypto-agile hash/signature metadata validation.
Specification: docs/specs/FMXLIB_AND_MANIFEST_RFC.md.
"""

from __future__ import annotations

import hashlib
import os
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .crypto_registry import (
    KERNEL_PRIVILEGED_CAPS,
    CryptoPolicyError,
    enforce_endorsement_policy,
    resolve_algorithm,
    resolve_hash_algorithm,
    validate_key_id_hex,
)
from .fmxlib import DEFAULT_ABI_VERSION, MAGIC, FmxPkgError, verify_archive

LOCK_VERSION = 1
MANIFEST_FILENAMES: tuple[str, ...] = ("fermix.toml", "fmxpkg.toml", "wheel.toml")
SUPPORTED_EDITIONS: frozenset[str] = frozenset({"2026"})
DEFAULT_EDITION: str = "2026"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_CAP_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}\Z")
_TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_ALLOWED_TOP_KEYS = frozenset({"package", "targets", "security", "dependencies"})
_ALLOWED_FMXPKG_TOP_KEYS = frozenset(
    {"package", "entrypoints", "capabilities", "targets", "security", "dependencies"}
)
_ALLOWED_WHEEL_TOP_KEYS = frozenset({"wheel"})
_ALLOWED_SECURITY_KEYS = frozenset(
    {
        "allow_caps",
        "hash_alg",
        "hash_id",
        "sig_alg",
        "alg_id",
        "key_id",
        "allow_deprecated_legacy",
    }
)


class ManifestError(ValueError):
    """Raised when ``fermix.toml`` or ``fermix.lock`` is malformed or invalid."""

    def __init__(self, message: str, *, code: str = "MANIFEST_ERROR") -> None:
        super().__init__(message)
        self.code = code


def validate_edition(edition: str, *, context: str = "package") -> str:
    """Validate an edition identifier fail-closed against ``SUPPORTED_EDITIONS``."""
    if edition not in SUPPORTED_EDITIONS:
        supported = ", ".join(sorted(SUPPORTED_EDITIONS))
        raise ManifestError(
            f"{context}: unsupported edition {edition!r} (supported: {supported})",
            code="UNSUPPORTED_EDITION",
        )
    return edition


@dataclass(frozen=True)
class PackageMeta:
    """Validated ``[package]`` section."""

    name: str
    version: str
    abi_version: str = DEFAULT_ABI_VERSION
    edition: str = DEFAULT_EDITION
    capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class TargetsMeta:
    """Validated ``[targets]`` section."""

    default: str | None = None
    supported: tuple[str, ...] = ()


@dataclass(frozen=True)
class SecurityMeta:
    """Validated optional ``[security]`` section (``allow_caps`` and ``#209`` signing policy)."""

    allow_caps: tuple[str, ...] | None = None
    hash_alg: str | None = None
    hash_id: int | None = None
    sig_alg: str | None = None
    alg_id: int | None = None
    key_id: str | None = None
    allow_deprecated_legacy: bool = False


@dataclass(frozen=True)
class DependencySpec:
    """Validated single entry under ``[dependencies]``."""

    name: str
    kind: str  # "path" | "fmxlib" | "wheel"
    source: str
    version: str | None = None
    abi_version: str | None = None
    sha256: str | None = None
    local_path: str | None = None
    sig_alg: str | None = None
    alg_id: int | None = None
    key_id: str | None = None


@dataclass(frozen=True)
class FermixManifest:
    """Fully parsed and validated manifest (``fermix.toml``, ``fmxpkg.toml``, or ``wheel.toml``)."""

    package: PackageMeta
    targets: TargetsMeta
    dependencies: tuple[DependencySpec, ...]
    security: SecurityMeta = SecurityMeta()


@dataclass(frozen=True)
class LockedDependency:
    """Single resolved entry in ``fermix.lock``."""

    name: str
    kind: str
    source: str
    version: str
    abi_version: str
    sha256: str
    sig_alg: str | None = None
    alg_id: int | None = None
    key_id: str | None = None


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_directory(root: Path) -> str:
    """Compute a deterministic SHA-256 digest over every regular file in ``root``."""
    if root.is_symlink():
        raise ManifestError(
            f"fail-closed: symlink forbidden at path dependency root: {root}",
            code="SYMLINK_FORBIDDEN",
        )
    if not root.is_dir():
        raise ManifestError(f"path dependency directory not found: {root}")
    entries: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for dirname in dirnames:
            dir_path = Path(dirpath) / dirname
            if dir_path.is_symlink():
                raise ManifestError(
                    f"fail-closed: symlink directory forbidden in path dependency: {dir_path}",
                    code="SYMLINK_FORBIDDEN",
                )
        for filename in sorted(filenames):
            file_path = Path(dirpath) / filename
            if file_path.is_symlink():
                raise ManifestError(
                    f"fail-closed: symlink forbidden in path dependency: {file_path}",
                    code="SYMLINK_FORBIDDEN",
                )
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(root).as_posix()
            entries.append((rel, file_path))
    entries.sort(key=lambda item: item[0].encode("utf-8"))
    digest = hashlib.sha256()
    for rel, file_path in entries:
        rel_bytes = rel.encode("utf-8")
        data = file_path.read_bytes()
        digest.update(len(rel_bytes).to_bytes(8, "big"))
        digest.update(rel_bytes)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def _intersect_allow_caps(
    parent: tuple[str, ...] | None,
    child: tuple[str, ...] | None,
) -> tuple[str, ...] | None:
    if parent is None:
        return child
    if child is None:
        return parent
    return tuple(sorted(set(parent) & set(child)))


def _enforce_capability_policy(
    declared_caps: Sequence[str],
    allow_caps: Sequence[str] | None,
    alg_id: int | None,
    *,
    context: str,
    defer_unpinned_privileged: bool = False,
    allow_deprecated_legacy: bool = False,
) -> None:
    validate_capabilities_against_allowlist(declared_caps, allow_caps, context=context)
    if alg_id is None:
        privileged = sorted(set(declared_caps) & KERNEL_PRIVILEGED_CAPS)
        if privileged and not defer_unpinned_privileged:
            raise ManifestError(
                f"{context}: fail-closed: privileged capability(ies) {privileged!r} require a "
                "Core Mandatory signing alg_id (0x0002-0x0009); unsigned/unpinned declaration rejected"
            )
        return
    try:
        enforce_endorsement_policy(
            alg_id, declared_caps, allow_deprecated_legacy=allow_deprecated_legacy
        )
    except CryptoPolicyError as exc:
        raise ManifestError(f"{context}: {exc}") from exc


def _toml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    val = mapping.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ManifestError(f"{context}: field {key!r} must be a non-empty string")
    return val


def _optional_str(mapping: dict[str, Any], key: str, context: str) -> str | None:
    if key not in mapping:
        return None
    return _require_str(mapping, key, context)


def _optional_u8(mapping: dict[str, Any], key: str, context: str) -> int | None:
    if key not in mapping:
        return None
    val = mapping[key]
    if not isinstance(val, int) or isinstance(val, bool) or not (0 <= val <= 0xFF):
        raise ManifestError(f"{context}: field {key!r} must be an integer in 0..255")
    return val


def _optional_u16(mapping: dict[str, Any], key: str, context: str) -> int | None:
    if key not in mapping:
        return None
    val = mapping[key]
    if not isinstance(val, int) or isinstance(val, bool) or not (0 <= val <= 0xFFFF):
        raise ManifestError(f"{context}: field {key!r} must be an integer in 0..65535")
    return val


def _optional_str_list(mapping: dict[str, Any], key: str, context: str) -> tuple[str, ...]:
    if key not in mapping:
        return ()
    val = mapping[key]
    if not isinstance(val, list) or not all(isinstance(item, str) and item.strip() for item in val):
        raise ManifestError(f"{context}: field {key!r} must be a list of non-empty strings")
    return tuple(val)


def _validate_capability_name(cap: str, *, context: str, role: str) -> None:
    """Reject empty, wildcard, or malformed capability identifiers with structured codes."""
    if not isinstance(cap, str) or not cap.strip():
        raise ManifestError(
            f"{context}: invalid empty capability name {cap!r} in {role}",
            code="INVALID_CAPABILITY",
        )
    if "*" in cap or "?" in cap:
        raise ManifestError(
            f"{context}: wildcard capability {cap!r} is strictly forbidden in {role}",
            code="WILDCARD_CAPABILITY",
        )
    if not _CAP_RE.match(cap):
        raise ManifestError(
            f"{context}: invalid capability name {cap!r} in {role}",
            code="INVALID_CAPABILITY",
        )


def validate_capabilities_against_allowlist(
    declared_caps: Sequence[str],
    allow_caps: Sequence[str] | None,
    *,
    context: str = "package",
    require_allow_caps: bool = False,
) -> None:
    """Verify every capability in ``declared_caps`` is permitted by ``allow_caps``."""
    for cap in declared_caps:
        _validate_capability_name(cap, context=context, role="declared capabilities")
    if allow_caps is None:
        if require_allow_caps:
            raise ManifestError(
                f"{context}: missing required [security].allow_caps whitelist",
                code="MISSING_ALLOW_CAPS",
            )
        return
    for cap in allow_caps:
        _validate_capability_name(cap, context=context, role="[security].allow_caps")
    allowed_set = set(allow_caps)
    disallowed = sorted(set(declared_caps) - allowed_set)
    if disallowed:
        raise ManifestError(
            f"{context}: capability(ies) {disallowed!r} not permitted by "
            f"[security].allow_caps {sorted(allowed_set)!r}",
            code="DISALLOWED_CAPABILITY",
        )


def _parse_sig_fields(
    mapping: dict[str, Any],
    context: str,
    *,
    allow_deprecated_legacy: bool = False,
) -> tuple[str | None, int | None, str | None]:
    sig_alg_raw = _optional_str(mapping, "sig_alg", context)
    alg_id_raw = _optional_u16(mapping, "alg_id", context)
    key_id_raw = _optional_str(mapping, "key_id", context)

    sig_alg: str | None = None
    alg_id: int | None = None
    if sig_alg_raw is not None or alg_id_raw is not None:
        try:
            resolved = resolve_algorithm(
                sig_alg=sig_alg_raw,
                alg_id=alg_id_raw,
                allow_deprecated_legacy=allow_deprecated_legacy,
            )
        except CryptoPolicyError as exc:
            raise ManifestError(f"{context}: {exc}") from exc
        sig_alg = resolved.name
        alg_id = resolved.alg_id

    if key_id_raw is not None:
        try:
            validate_key_id_hex(key_id_raw)
        except CryptoPolicyError as exc:
            raise ManifestError(f"{context}: {exc}") from exc

    return sig_alg, alg_id, key_id_raw


def find_manifest_file(package_dir: Path) -> Path:
    """Return the highest-priority manifest file in ``package_dir``.

    Resolution order: ``fermix.toml`` -> ``fmxpkg.toml`` -> ``wheel.toml``.
    """
    for filename in MANIFEST_FILENAMES:
        candidate = package_dir / filename
        if candidate.is_file():
            return candidate
    raise ManifestError(
        f"missing manifest in {package_dir} (expected one of: {', '.join(MANIFEST_FILENAMES)})"
    )


def _parse_targets(raw: dict[str, Any], source: str) -> TargetsMeta:
    tgt_raw = raw.get("targets", {})
    if not isinstance(tgt_raw, dict):
        raise ManifestError(f"{source}: [targets] must be a table")
    tgt_default = _optional_str(tgt_raw, "default", f"{source} [targets]")
    if tgt_default is not None and not _TARGET_RE.match(tgt_default):
        raise ManifestError(f"{source} [targets]: invalid default target {tgt_default!r}")
    tgt_supported = tuple(sorted(set(_optional_str_list(tgt_raw, "supported", f"{source} [targets]"))))
    for t in tgt_supported:
        if not _TARGET_RE.match(t):
            raise ManifestError(f"{source} [targets]: invalid supported target {t!r}")
    if tgt_default is not None and tgt_supported and tgt_default not in tgt_supported:
        raise ManifestError(
            f"{source} [targets]: default target {tgt_default!r} must be in supported list {list(tgt_supported)!r}"
        )
    return TargetsMeta(default=tgt_default, supported=tgt_supported)


def _parse_security(raw: dict[str, Any], source: str) -> SecurityMeta:
    if "security" not in raw:
        return SecurityMeta()
    sec_raw = raw["security"]
    ctx = f"{source} [security]"
    if not isinstance(sec_raw, dict):
        raise ManifestError(f"{source}: [security] must be a table")
    unknown_keys = set(sec_raw) - _ALLOWED_SECURITY_KEYS
    if unknown_keys:
        raise ManifestError(f"{ctx}: unknown field(s): {sorted(unknown_keys)}")

    allow_caps: tuple[str, ...] | None = None
    if "allow_caps" in sec_raw:
        raw_caps = _optional_str_list(sec_raw, "allow_caps", ctx)
        for cap in raw_caps:
            _validate_capability_name(cap, context=ctx, role="allow_caps")
        allow_caps = tuple(sorted(set(raw_caps)))

    hash_alg_raw = _optional_str(sec_raw, "hash_alg", ctx)
    hash_id_raw = _optional_u8(sec_raw, "hash_id", ctx)
    hash_alg: str | None = None
    hash_id: int | None = None
    if hash_alg_raw is not None or hash_id_raw is not None:
        try:
            resolved_hash = resolve_hash_algorithm(hash_alg=hash_alg_raw, hash_id=hash_id_raw)
        except CryptoPolicyError as exc:
            raise ManifestError(f"{ctx}: {exc}") from exc
        hash_alg = resolved_hash.name
        hash_id = resolved_hash.hash_id

    allow_deprecated_raw = sec_raw.get("allow_deprecated_legacy", False)
    if not isinstance(allow_deprecated_raw, bool):
        raise ManifestError(f"{ctx}: field 'allow_deprecated_legacy' must be a boolean")

    sig_alg, alg_id, key_id = _parse_sig_fields(
        sec_raw, ctx, allow_deprecated_legacy=allow_deprecated_raw
    )
    return SecurityMeta(
        allow_caps=allow_caps,
        hash_alg=hash_alg,
        hash_id=hash_id,
        sig_alg=sig_alg,
        alg_id=alg_id,
        key_id=key_id,
        allow_deprecated_legacy=allow_deprecated_raw,
    )


def _parse_dependencies(
    raw: dict[str, Any],
    source: str,
    *,
    allow_deprecated_legacy: bool = False,
) -> tuple[DependencySpec, ...]:
    deps_raw = raw.get("dependencies", {})
    if not isinstance(deps_raw, dict):
        raise ManifestError(f"{source}: [dependencies] must be a table")

    deps: list[DependencySpec] = []
    for dep_name in sorted(deps_raw):
        if not _NAME_RE.match(dep_name):
            raise ManifestError(f"{source} [dependencies]: invalid dependency name {dep_name!r}")
        entry = deps_raw[dep_name]
        ctx = f"{source} [dependencies.{dep_name}]"
        if not isinstance(entry, dict):
            raise ManifestError(f"{ctx}: dependency must be an inline or standard table")

        if "wheel" in entry:
            if "fmxlib" in entry:
                raise ManifestError(
                    f"{ctx}: 'wheel' dependency cannot be combined with 'fmxlib'"
                )
            kind = "wheel"
            dep_source = _require_str(entry, "wheel", ctx)
            dep_local_path = _optional_str(entry, "path", ctx)
        elif "fmxlib" in entry:
            if "path" in entry:
                raise ManifestError(
                    f"{ctx}: 'fmxlib' dependency cannot be combined with 'path'"
                )
            kind = "fmxlib"
            dep_source = _require_str(entry, "fmxlib", ctx)
            dep_local_path = None
        elif "path" in entry:
            kind = "path"
            dep_source = _require_str(entry, "path", ctx)
            dep_local_path = None
        else:
            raise ManifestError(
                f"{ctx}: must specify one of 'path', 'fmxlib', or 'wheel' (got none)"
            )
        dep_version = _optional_str(entry, "version", ctx)
        dep_abi = _optional_str(entry, "abi_version", ctx)
        dep_sha = _optional_str(entry, "sha256", ctx)
        dep_sig_alg, dep_alg_id, dep_key_id = _parse_sig_fields(
            entry, ctx, allow_deprecated_legacy=allow_deprecated_legacy
        )

        if dep_sha is not None and not _SHA256_RE.match(dep_sha):
            raise ManifestError(f"{ctx}: invalid sha256 digest {dep_sha!r} (expected 64 lowercase hex chars)")

        if kind == "wheel" and dep_version is None:
            raise ManifestError(f"{ctx}: 'wheel' dependency requires a 'version' string")

        deps.append(
            DependencySpec(
                name=dep_name,
                kind=kind,
                source=dep_source,
                version=dep_version,
                abi_version=dep_abi,
                sha256=dep_sha,
                local_path=dep_local_path,
                sig_alg=dep_sig_alg,
                alg_id=dep_alg_id,
                key_id=dep_key_id,
            )
        )
    return tuple(deps)


def parse_manifest_toml(
    text: str,
    *,
    source: str = "fermix.toml",
    defer_unpinned_privileged: bool = False,
) -> FermixManifest:
    """Parse and validate a ``fermix.toml``, ``fmxpkg.toml``, or ``wheel.toml`` string."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ManifestError(f"{source}: invalid TOML syntax: {exc}") from exc

    source_name = Path(source).name

    if source_name == "wheel.toml" or (
        source_name != "fermix.toml" and "wheel" in raw and "package" not in raw
    ):
        unknown_top = set(raw) - _ALLOWED_WHEEL_TOP_KEYS
        if unknown_top:
            raise ManifestError(f"{source}: unknown top-level section(s): {sorted(unknown_top)}")
        wheel_raw = raw.get("wheel")
        if not isinstance(wheel_raw, dict):
            raise ManifestError(f"{source}: missing required [wheel] table")
        pkg_name = _require_str(wheel_raw, "name", f"{source} [wheel]")
        if not _NAME_RE.match(pkg_name):
            raise ManifestError(f"{source} [wheel]: invalid package name {pkg_name!r}")
        pkg_version = _optional_str(wheel_raw, "version", f"{source} [wheel]") or "0.0.0"
        pkg_abi = _optional_str(wheel_raw, "abi_version", f"{source} [wheel]") or DEFAULT_ABI_VERSION
        pkg_edition_raw = _optional_str(wheel_raw, "edition", f"{source} [wheel]")
        pkg_edition = (
            DEFAULT_EDITION
            if pkg_edition_raw is None
            else validate_edition(pkg_edition_raw, context=f"{source} [wheel]")
        )
        return FermixManifest(
            package=PackageMeta(
                name=pkg_name,
                version=pkg_version,
                abi_version=pkg_abi,
                edition=pkg_edition,
            ),
            targets=TargetsMeta(),
            dependencies=(),
            security=SecurityMeta(),
        )

    is_fmxpkg = source_name == "fmxpkg.toml"
    allowed_top = _ALLOWED_FMXPKG_TOP_KEYS if is_fmxpkg else _ALLOWED_TOP_KEYS
    unknown_top = set(raw) - allowed_top
    if unknown_top:
        raise ManifestError(f"{source}: unknown top-level section(s): {sorted(unknown_top)}")

    pkg_raw = raw.get("package")
    if not isinstance(pkg_raw, dict):
        raise ManifestError(f"{source}: missing required [package] table")

    pkg_name = _require_str(pkg_raw, "name", f"{source} [package]")
    if not _NAME_RE.match(pkg_name):
        raise ManifestError(f"{source} [package]: invalid package name {pkg_name!r}")
    pkg_version = _require_str(pkg_raw, "version", f"{source} [package]")
    pkg_abi = _optional_str(pkg_raw, "abi_version", f"{source} [package]") or DEFAULT_ABI_VERSION
    pkg_edition_raw = _optional_str(pkg_raw, "edition", f"{source} [package]")
    pkg_edition = (
        DEFAULT_EDITION
        if pkg_edition_raw is None
        else validate_edition(pkg_edition_raw, context=f"{source} [package]")
    )

    caps_list = list(_optional_str_list(pkg_raw, "capabilities", f"{source} [package]"))
    if is_fmxpkg and "capabilities" in raw:
        caps_raw = raw["capabilities"]
        if not isinstance(caps_raw, dict):
            raise ManifestError(f"{source}: [capabilities] must be a table")
        caps_list.extend(_optional_str_list(caps_raw, "using", f"{source} [capabilities]"))
    pkg_caps = tuple(sorted(set(caps_list)))

    package = PackageMeta(
        name=pkg_name,
        version=pkg_version,
        abi_version=pkg_abi,
        edition=pkg_edition,
        capabilities=pkg_caps,
    )
    targets = _parse_targets(raw, source)
    security = _parse_security(raw, source)
    _enforce_capability_policy(
        package.capabilities,
        security.allow_caps,
        security.alg_id,
        context=f"{source} [package]",
        defer_unpinned_privileged=defer_unpinned_privileged,
        allow_deprecated_legacy=security.allow_deprecated_legacy,
    )

    dependencies = _parse_dependencies(
        raw, source, allow_deprecated_legacy=security.allow_deprecated_legacy
    )
    return FermixManifest(
        package=package,
        targets=targets,
        dependencies=dependencies,
        security=security,
    )


def load_manifest(manifest_path: Path) -> FermixManifest:
    """Load and validate a manifest file (``fermix.toml``, ``fmxpkg.toml``, or ``wheel.toml``) from disk."""
    if not manifest_path.is_file():
        raise ManifestError(f"manifest not found: {manifest_path}")
    return parse_manifest_toml(manifest_path.read_text(encoding="utf-8"), source=str(manifest_path))


def _load_dependency_manifest(manifest_path: Path) -> FermixManifest:
    """Load a dependency manifest, deferring unpinned privileged-cap checks to its consumer."""
    if not manifest_path.is_file():
        raise ManifestError(f"manifest not found: {manifest_path}")
    return parse_manifest_toml(
        manifest_path.read_text(encoding="utf-8"),
        source=str(manifest_path),
        defer_unpinned_privileged=True,
    )


def _effective_dependency_alg_id(
    dep: DependencySpec,
    dep_manifest: FermixManifest | None,
) -> int | None:
    if dep.alg_id is not None:
        return dep.alg_id
    if dep_manifest is not None and dep_manifest.security.alg_id is not None:
        return dep_manifest.security.alg_id
    return None


def _reject_symlink_components(
    base_dir: Path,
    raw_path: str,
    *,
    context: str,
    label: str,
) -> Path:
    """Return ``base_dir / raw_path`` after rejecting symlinks at the target or any relative component."""
    target = base_dir / raw_path
    if target.is_symlink():
        raise ManifestError(
            f"{context}: fail-closed: symlink forbidden at {label} {target}",
            code="SYMLINK_FORBIDDEN",
        )
    rel_path = Path(raw_path)
    if not rel_path.is_absolute():
        cur = base_dir
        for part in rel_path.parts:
            if part in ("", "."):
                continue
            cur = cur / part
            if cur.is_symlink():
                raise ManifestError(
                    f"{context}: fail-closed: symlink forbidden at {label} component {cur}",
                    code="SYMLINK_FORBIDDEN",
                )
    return target


def _validate_dependency_tree(
    manifest: FermixManifest,
    base_dir: Path,
    *,
    effective_allow_caps: tuple[str, ...] | None,
    effective_allow_deprecated: bool,
    stack: tuple[Path, ...],
) -> None:
    """Recursively validate transitive dependency capabilities, signing policy, and cycles."""
    for dep in sorted(manifest.dependencies, key=lambda d: d.name):
        context = f"dependency {dep.name!r}"
        dep_manifest: FermixManifest | None = None
        dep_dir: Path | None = None

        if dep.kind == "fmxlib":
            artifact_path = _reject_symlink_components(
                base_dir,
                dep.source,
                context=context,
                label=".fmxlib path",
            )
            if not artifact_path.is_file():
                raise ManifestError(f"{context}: .fmxlib not found at {artifact_path}")
            try:
                _archive, pkg_manifest = verify_archive(
                    artifact_path.read_bytes(),
                    expected_abi_version=dep.abi_version,
                    allow_deprecated_legacy=effective_allow_deprecated,
                )
            except FmxPkgError as exc:
                raise ManifestError(f"{context}: invalid .fmxlib {dep.source!r}: {exc}") from exc
            dep_caps = tuple(pkg_manifest.get("capabilities", ()))
        elif dep.kind == "path":
            raw_dep_dir = _reject_symlink_components(
                base_dir,
                dep.source,
                context=context,
                label="path dependency",
            )
            dep_dir = raw_dep_dir.resolve()
            try:
                dep_manifest_path = find_manifest_file(dep_dir)
            except ManifestError as exc:
                raise ManifestError(f"{context}: {exc}") from exc
            dep_manifest = _load_dependency_manifest(dep_manifest_path)
            dep_caps = dep_manifest.package.capabilities
        elif dep.kind == "wheel":
            dep_caps = ()
            if dep.local_path is not None:
                local = _reject_symlink_components(
                    base_dir,
                    dep.local_path,
                    context=context,
                    label="wheel path",
                )
                if local.is_dir():
                    dep_dir = local.resolve()
                    try:
                        dep_manifest_path = find_manifest_file(dep_dir)
                    except ManifestError as exc:
                        raise ManifestError(f"{context}: {exc}") from exc
                    dep_manifest = _load_dependency_manifest(dep_manifest_path)
                    dep_caps = dep_manifest.package.capabilities
                    if dep.sha256 is not None:
                        actual_digest = _sha256_directory(local)
                        if dep.sha256 != actual_digest:
                            raise ManifestError(
                                f"{context}: sha256 mismatch for {local}: "
                                f"expected {dep.sha256}, got {actual_digest}"
                            )
                elif local.is_file():
                    raw = local.read_bytes()
                    if dep.sha256 is not None:
                        actual_digest = hashlib.sha256(raw).hexdigest()
                        if dep.sha256 != actual_digest:
                            raise ManifestError(
                                f"{context}: sha256 mismatch for {local}: "
                                f"expected {dep.sha256}, got {actual_digest}"
                            )
                    if not raw.startswith(MAGIC):
                        raise ManifestError(
                            f"{context}: fail-closed: wheel artifact {dep.local_path!r} is not an "
                            "FMXPKG1 archive"
                        )
                    try:
                        _archive, pkg_manifest = verify_archive(
                            raw,
                            expected_abi_version=dep.abi_version,
                            allow_deprecated_legacy=effective_allow_deprecated,
                        )
                    except FmxPkgError as exc:
                        raise ManifestError(
                            f"{context}: invalid wheel archive {dep.local_path!r}: {exc}"
                        ) from exc
                    dep_caps = tuple(pkg_manifest.get("capabilities", ()))
                else:
                    raise ManifestError(f"{context}: wheel path not found at {local}")
            elif effective_allow_caps is not None:
                raise ManifestError(
                    f"{context}: fail-closed: cannot verify wheel capabilities against strict "
                    "allow_caps without a local path artifact"
                )
        else:
            raise ManifestError(f"unsupported dependency kind: {dep.kind!r}")

        effective_alg_id = _effective_dependency_alg_id(dep, dep_manifest)
        _enforce_capability_policy(
            dep_caps,
            effective_allow_caps,
            effective_alg_id,
            context=context,
            allow_deprecated_legacy=effective_allow_deprecated,
        )

        if dep_dir is not None and dep_manifest is not None:
            if dep_dir in stack:
                chain = " -> ".join(str(path) for path in (*stack, dep_dir))
                raise ManifestError(f"{context}: dependency cycle detected: {chain}")
            child_allow_caps = _intersect_allow_caps(
                effective_allow_caps, dep_manifest.security.allow_caps
            )
            _validate_dependency_tree(
                dep_manifest,
                dep_dir,
                effective_allow_caps=child_allow_caps,
                effective_allow_deprecated=(
                    effective_allow_deprecated
                    and dep_manifest.security.allow_deprecated_legacy
                ),
                stack=(*stack, dep_dir),
            )


def resolve_lock_entries(manifest: FermixManifest, base_dir: Path) -> tuple[LockedDependency, ...]:
    """Resolve every dependency to a pinned ``LockedDependency`` with exact SHA-256."""
    root_dir = base_dir.resolve()
    _validate_dependency_tree(
        manifest,
        base_dir,
        effective_allow_caps=manifest.security.allow_caps,
        effective_allow_deprecated=manifest.security.allow_deprecated_legacy,
        stack=(root_dir,),
    )

    locked: list[LockedDependency] = []
    for dep in sorted(manifest.dependencies, key=lambda d: d.name):
        if dep.kind == "fmxlib":
            artifact_path = _reject_symlink_components(
                base_dir,
                dep.source,
                context=f"dependency {dep.name!r}",
                label=".fmxlib path",
            )
            if not artifact_path.is_file():
                raise ManifestError(f"dependency {dep.name!r}: .fmxlib not found at {artifact_path}")
            data = artifact_path.read_bytes()
            try:
                _archive, pkg_manifest = verify_archive(
                    data,
                    expected_abi_version=dep.abi_version,
                )
            except FmxPkgError as exc:
                raise ManifestError(f"dependency {dep.name!r}: invalid .fmxlib {dep.source!r}: {exc}") from exc
            digest = hashlib.sha256(data).hexdigest()
            if dep.sha256 is not None and dep.sha256 != digest:
                raise ManifestError(
                    f"dependency {dep.name!r}: sha256 mismatch for {dep.source!r}: "
                    f"expected {dep.sha256}, got {digest}"
                )
            locked.append(
                LockedDependency(
                    name=dep.name,
                    kind="fmxlib",
                    source=dep.source,
                    version=pkg_manifest["version"],
                    abi_version=pkg_manifest["abi_version"],
                    sha256=digest,
                    sig_alg=dep.sig_alg,
                    alg_id=dep.alg_id,
                    key_id=dep.key_id,
                )
            )
        elif dep.kind == "path":
            dep_dir = _reject_symlink_components(
                base_dir,
                dep.source,
                context=f"dependency {dep.name!r}",
                label="path dependency",
            )
            try:
                dep_manifest_path = find_manifest_file(dep_dir)
            except ManifestError as exc:
                raise ManifestError(f"dependency {dep.name!r}: {exc}") from exc
            dep_manifest = _load_dependency_manifest(dep_manifest_path)
            digest = _sha256_directory(dep_dir)
            if dep.sha256 is not None and dep.sha256 != digest:
                raise ManifestError(
                    f"dependency {dep.name!r}: sha256 mismatch for {dep_dir}: "
                    f"expected {dep.sha256}, got {digest}"
                )
            locked.append(
                LockedDependency(
                    name=dep.name,
                    kind="path",
                    source=dep.source,
                    version=dep_manifest.package.version,
                    abi_version=dep_manifest.package.abi_version,
                    sha256=digest,
                    sig_alg=dep.sig_alg,
                    alg_id=dep.alg_id,
                    key_id=dep.key_id,
                )
            )
        elif dep.kind == "wheel":
            if dep.local_path is not None:
                wheel_path = _reject_symlink_components(
                    base_dir,
                    dep.local_path,
                    context=f"dependency {dep.name!r}",
                    label="wheel path",
                )
                if wheel_path.is_dir():
                    digest = _sha256_directory(wheel_path)
                elif wheel_path.is_file():
                    digest = _sha256_file(wheel_path)
                else:
                    raise ManifestError(f"dependency {dep.name!r}: wheel path not found at {wheel_path}")
                if dep.sha256 is not None and dep.sha256 != digest:
                    raise ManifestError(
                        f"dependency {dep.name!r}: sha256 mismatch for {wheel_path}: "
                        f"expected {dep.sha256}, got {digest}"
                    )
            elif dep.sha256 is not None:
                digest = dep.sha256
            else:
                raise ManifestError(
                    f"dependency {dep.name!r}: 'wheel' dependency must declare 'sha256' or local 'path' to lock"
                )
            locked.append(
                LockedDependency(
                    name=dep.name,
                    kind="wheel",
                    source=dep.source,
                    version=dep.version or "",
                    abi_version=dep.abi_version or manifest.package.abi_version,
                    sha256=digest,
                    sig_alg=dep.sig_alg,
                    alg_id=dep.alg_id,
                    key_id=dep.key_id,
                )
            )
        else:
            raise ManifestError(f"unsupported dependency kind: {dep.kind!r}")
    return tuple(locked)


def render_lockfile(manifest: FermixManifest, locked: tuple[LockedDependency, ...]) -> str:
    """Render deterministic ``fermix.lock`` TOML content."""
    lines = [
        f"lock_version = {LOCK_VERSION}",
        f"package_name = {_toml_quote(manifest.package.name)}",
        f"package_version = {_toml_quote(manifest.package.version)}",
    ]
    for dep in sorted(locked, key=lambda d: d.name):
        dep_fields: list[tuple[str, str]] = [
            ("abi_version", _toml_quote(dep.abi_version)),
            ("kind", _toml_quote(dep.kind)),
            ("name", _toml_quote(dep.name)),
            ("sha256", _toml_quote(dep.sha256)),
            ("source", _toml_quote(dep.source)),
            ("version", _toml_quote(dep.version)),
        ]
        if dep.alg_id is not None:
            dep_fields.append(("alg_id", str(dep.alg_id)))
        if dep.key_id is not None:
            dep_fields.append(("key_id", _toml_quote(dep.key_id)))
        if dep.sig_alg is not None:
            dep_fields.append(("sig_alg", _toml_quote(dep.sig_alg)))
        dep_fields.sort(key=lambda kv: kv[0])
        lines.append("")
        lines.append("[[dependency]]")
        for key, value in dep_fields:
            lines.append(f"{key} = {value}")
    return "\n".join(lines) + "\n"


def generate_lockfile(manifest_path: Path) -> str:
    """Load manifest, resolve dependencies, and render deterministic ``fermix.lock``."""
    manifest = load_manifest(manifest_path)
    locked = resolve_lock_entries(manifest, manifest_path.parent)
    return render_lockfile(manifest, locked)


def check_lockfile(manifest_path: Path, lock_path: Path) -> None:
    """Verify that ``lock_path`` matches the deterministically generated lockfile."""
    if not lock_path.is_file():
        raise ManifestError(f"lockfile not found: {lock_path}")
    expected = generate_lockfile(manifest_path)
    actual = lock_path.read_text(encoding="utf-8")
    if actual != expected:
        raise ManifestError(f"lockfile drift detected in {lock_path}; regenerate with 'fermix-pkg lock'")
