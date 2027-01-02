#!/usr/bin/env python3
"""Zero-dependency CLI for Fermix `.fmxlib` (`FMXPKG1`) and `fermix.toml` / `fermix.lock`.

Subcommands: pack, inspect, verify, extract-obj, extract-header, check-manifest, lock, build, test.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    _pkg_dir = Path(__file__).resolve().parent
    _pkg_name = "_fermix_pkg_cli"
    _spec = importlib.util.spec_from_file_location(
        _pkg_name,
        _pkg_dir / "__init__.py",
        submodule_search_locations=[str(_pkg_dir)],
    )
    if _spec is None or _spec.loader is None:
        raise RuntimeError(f"failed to load package from {_pkg_dir}")
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules[_pkg_name] = _mod
    _spec.loader.exec_module(_mod)
    crypto_registry = importlib.import_module(f"{_pkg_name}.crypto_registry")
    fmxlib = importlib.import_module(f"{_pkg_name}.fmxlib")
    manifest = importlib.import_module(f"{_pkg_name}.manifest")
else:
    from . import crypto_registry, fmxlib, manifest


def _parse_obj_arg(raw: str) -> tuple[str, Path]:
    if "=" not in raw:
        raise argparse.ArgumentTypeError(f"expected TARGET=PATH, got {raw!r}")
    target, path_str = raw.split("=", 1)
    if not target or not path_str:
        raise argparse.ArgumentTypeError(f"expected TARGET=PATH, got {raw!r}")
    return target, Path(path_str)


def _cmd_pack(args: argparse.Namespace) -> int:
    header_path = Path(args.header)
    if not header_path.is_file():
        print(f"error: header not found: {header_path}", file=sys.stderr)
        return 1

    objects: dict[str, bytes] = {}
    for target, obj_path in args.obj:
        if not obj_path.is_file():
            print(f"error: object file not found: {obj_path}", file=sys.stderr)
            return 1
        objects[target] = obj_path.read_bytes()

    archive_bytes = fmxlib.pack_fmxlib(
        name=args.name,
        version=args.version,
        abi_version=args.abi_version,
        capabilities=args.capability,
        public_header=header_path.read_bytes(),
        objects=objects,
    )
    out_path = _atomic_write_bytes(Path(args.output), archive_bytes)
    print(f"packed {out_path} ({len(archive_bytes)} bytes, sha256={fmxlib.sha256_hex(archive_bytes)})")
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    data = Path(args.archive).read_bytes()
    archive, pkg_manifest = fmxlib.verify_archive(data)
    info = {
        "format": "FMXPKG1",
        "format_version": archive.format_version,
        "entry_count": archive.entry_count,
        "size_bytes": len(data),
        "sha256": fmxlib.sha256_hex(data),
        "manifest": pkg_manifest,
        "toc": [
            {
                "name": e.name,
                "offset": e.payload_offset,
                "size": e.payload_size,
                "crc32": f"0x{e.crc32:08x}",
            }
            for e in archive.entries
        ],
    }
    print(json.dumps(info, indent=2, sort_keys=True))
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    data = Path(args.archive).read_bytes()
    archive, pkg_manifest = fmxlib.verify_archive(
        data,
        expected_target=args.target,
        expected_abi_version=args.abi_version,
        allow_caps=args.allow_cap,
    )
    print(
        f"ok: {pkg_manifest['name']}@{pkg_manifest['version']} "
        f"(abi={pkg_manifest['abi_version']}, entries={archive.entry_count}, "
        f"targets={','.join(pkg_manifest['targets'])})"
    )
    return 0


def _cmd_extract_obj(args: argparse.Namespace) -> int:
    data = Path(args.archive).read_bytes()
    out_path = fmxlib.extract_object(
        data,
        args.target,
        Path(args.output),
        expected_abi_version=args.abi_version,
    )
    print(f"extracted obj/{args.target}.o -> {out_path}")
    return 0


_atomic_write_bytes = fmxlib.atomic_write_bytes


def _cmd_extract_header(args: argparse.Namespace) -> int:
    data = Path(args.archive).read_bytes()
    archive, _manifest = fmxlib.verify_archive(
        data,
        expected_abi_version=args.abi_version,
    )
    header_bytes = archive.read_entry(fmxlib.PUBLIC_HEADER_ENTRY, verify_crc=True)
    out_path = _atomic_write_bytes(Path(args.output), header_bytes)
    print(f"extracted {fmxlib.PUBLIC_HEADER_ENTRY} -> {out_path}")
    return 0


def _cmd_check_manifest(args: argparse.Namespace) -> int:
    raw_path = Path(args.manifest)
    manifest_path = manifest.find_manifest_file(raw_path) if raw_path.is_dir() else raw_path
    parsed = manifest.load_manifest(manifest_path)
    manifest.resolve_lock_entries(parsed, manifest_path.parent)
    if args.check_lock:
        lock_path = Path(args.lockfile) if args.lockfile else manifest_path.parent / "fermix.lock"
        manifest.check_lockfile(manifest_path, lock_path)
    print(
        f"ok: {parsed.package.name}@{parsed.package.version} "
        f"(abi={parsed.package.abi_version}, deps={len(parsed.dependencies)})"
    )
    return 0


def _cmd_lock(args: argparse.Namespace) -> int:
    raw_path = Path(args.manifest)
    manifest_path = manifest.find_manifest_file(raw_path) if raw_path.is_dir() else raw_path
    lock_path = Path(args.output) if args.output else manifest_path.parent / "fermix.lock"
    if args.check:
        manifest.check_lockfile(manifest_path, lock_path)
        print(f"ok: lockfile up to date: {lock_path}")
        return 0
    rendered = manifest.generate_lockfile(manifest_path)
    rendered_bytes = rendered.encode("utf-8")
    _atomic_write_bytes(lock_path, rendered_bytes)
    print(f"wrote {lock_path} ({len(rendered_bytes)} bytes)")
    return 0


def _find_fermix_compiler(explicit: str | None = None) -> Path:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    for env_key in ("FERMIX_BIN", "FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        env_val = os.environ.get(env_key)
        if env_val:
            candidates.append(env_val)
    for name in ("fermix", "fermix1"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for cand in candidates:
        p = Path(cand)
        if p.is_file() and os.access(p, os.X_OK):
            return p
    raise manifest.ManifestError(
        "could not locate Fermix compiler (pass --fermix or set FERMIX_BIN / FERMIX1_BIN)"
    )


def _resolve_package_entry(pkg_dir: Path, explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = pkg_dir / p
        if not p.is_file():
            raise manifest.ManifestError(f"entry file not found: {p}")
        return p
    for rel in ("src/main.fmx", "main.fmx", "src/lib.fmx"):
        cand = pkg_dir / rel
        if cand.is_file():
            return cand
    raise manifest.ManifestError(
        f"no entry file found in {pkg_dir} (checked src/main.fmx, main.fmx, src/lib.fmx)"
    )


def _resolve_package_tests(pkg_dir: Path, explicit: list[str] | None) -> list[Path]:
    if explicit:
        out: list[Path] = []
        for raw in explicit:
            p = Path(raw)
            if not p.is_absolute():
                p = pkg_dir / p
            if not p.is_file():
                raise manifest.ManifestError(f"test file not found: {p}")
            out.append(p)
        return out
    tests_dir = pkg_dir / "tests"
    if tests_dir.is_dir():
        found = sorted(p for p in tests_dir.glob("*.fmx") if p.is_file())
        if found:
            return found
    for rel in ("src/main.fmx", "main.fmx"):
        cand = pkg_dir / rel
        if cand.is_file():
            return [cand]
    raise manifest.ManifestError(
        f"no test files found in {pkg_dir} (checked tests/*.fmx, src/main.fmx, main.fmx)"
    )


def _cmd_build(args: argparse.Namespace) -> int:
    raw_path = Path(args.manifest)
    manifest_path = manifest.find_manifest_file(raw_path) if raw_path.is_dir() else raw_path
    pkg_dir = manifest_path.parent
    parsed = manifest.load_manifest(manifest_path)
    entry = _resolve_package_entry(pkg_dir, args.entry)
    compiler = _find_fermix_compiler(args.fermix)
    out_path = Path(args.output) if args.output else pkg_dir / "build" / parsed.package.name
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd: list[str] = [str(compiler), "build"]
    if args.std:
        cmd.append("--std")
    if args.static:
        cmd.append("--static")
    if args.profile:
        cmd.append(f"--profile={args.profile}")
    if args.no_cache:
        cmd.append("--no-cache")
    cmd.extend([str(entry), "-o", str(out_path)])
    proc = subprocess.run(cmd, cwd=pkg_dir, check=False)
    if proc.returncode == 0:
        print(f"built {parsed.package.name}@{parsed.package.version} -> {out_path}")
    return proc.returncode


def _cmd_test(args: argparse.Namespace) -> int:
    raw_path = Path(args.manifest)
    manifest_path = manifest.find_manifest_file(raw_path) if raw_path.is_dir() else raw_path
    pkg_dir = manifest_path.parent
    parsed = manifest.load_manifest(manifest_path)
    test_files = _resolve_package_tests(pkg_dir, args.file)
    compiler = _find_fermix_compiler(args.fermix)
    failures = 0
    for tf in test_files:
        cmd: list[str] = [str(compiler), "test"]
        if args.std:
            cmd.append("--std")
        cmd.append(str(tf))
        proc = subprocess.run(cmd, cwd=pkg_dir, check=False)
        if proc.returncode != 0:
            failures += 1
    passed = len(test_files) - failures
    print(f"tested {parsed.package.name}@{parsed.package.version}: {passed}/{len(test_files)} passed")
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fermix-pkg",
        description="Zero-dependency Fermix .fmxlib (FMXPKG1) and fermix.toml/fermix.lock CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pack = sub.add_parser("pack", help="Pack abi/public.h and obj/{target}.o files into a .fmxlib archive.")
    p_pack.add_argument("--name", required=True, help="Package name.")
    p_pack.add_argument("--version", required=True, help="Package version.")
    p_pack.add_argument("--abi-version", default=fmxlib.DEFAULT_ABI_VERSION, help="Fermix ABI version.")
    p_pack.add_argument("--header", required=True, help="Path to public C ABI header (abi/public.h).")
    p_pack.add_argument(
        "--obj",
        action="append",
        required=True,
        type=_parse_obj_arg,
        metavar="TARGET=PATH",
        help="Object file for target triple (repeatable).",
    )
    p_pack.add_argument(
        "--capability",
        action="append",
        default=[],
        help="Required using(...) capability name (repeatable).",
    )
    p_pack.add_argument("-o", "--output", required=True, help="Output .fmxlib file path.")
    p_pack.set_defaults(func=_cmd_pack)

    p_inspect = sub.add_parser("inspect", help="Inspect header, manifest, and TOC of a .fmxlib archive.")
    p_inspect.add_argument("archive", help="Path to .fmxlib archive.")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_verify = sub.add_parser("verify", help="Verify FMXPKG1 integrity and optional pre-link constraints.")
    p_verify.add_argument("archive", help="Path to .fmxlib archive.")
    p_verify.add_argument("--target", default=None, help="Require target triple object.")
    p_verify.add_argument("--abi-version", default=None, help="Require exact ABI version.")
    p_verify.add_argument(
        "--allow-cap",
        action="append",
        default=None,
        help="Allowed capability whitelist entry (repeatable).",
    )
    p_verify.set_defaults(func=_cmd_verify)

    p_extract = sub.add_parser("extract-obj", help="Verify and extract obj/{target}.o from a .fmxlib archive.")
    p_extract.add_argument("archive", help="Path to .fmxlib archive.")
    p_extract.add_argument("--target", required=True, help="Target triple to extract.")
    p_extract.add_argument("--abi-version", default=None, help="Require exact ABI version.")
    p_extract.add_argument("-o", "--output", required=True, help="Output object file path.")
    p_extract.set_defaults(func=_cmd_extract_obj)

    p_extract_header = sub.add_parser(
        "extract-header", help="Verify and extract abi/public.h from a .fmxlib archive."
    )
    p_extract_header.add_argument("archive", help="Path to .fmxlib archive.")
    p_extract_header.add_argument("--abi-version", default=None, help="Require exact ABI version.")
    p_extract_header.add_argument("-o", "--output", required=True, help="Output header file path.")
    p_extract_header.set_defaults(func=_cmd_extract_header)

    p_check = sub.add_parser("check-manifest", help="Parse and validate fermix.toml.")
    p_check.add_argument("manifest", nargs="?", default="fermix.toml", help="Path to fermix.toml.")
    p_check.add_argument("--check-lock", action="store_true", help="Also verify fermix.lock matches.")
    p_check.add_argument("--lockfile", default=None, help="Custom path to fermix.lock.")
    p_check.set_defaults(func=_cmd_check_manifest)

    p_lock = sub.add_parser("lock", help="Generate or check deterministic fermix.lock.")
    p_lock.add_argument("manifest", nargs="?", default="fermix.toml", help="Path to fermix.toml.")
    p_lock.add_argument("-o", "--output", default=None, help="Output fermix.lock path.")
    p_lock.add_argument("--check", action="store_true", help="Fail if fermix.lock has drifted.")
    p_lock.set_defaults(func=_cmd_lock)

    p_build = sub.add_parser("build", help="Validate fermix.toml and build package entry with fermix build.")
    p_build.add_argument("manifest", nargs="?", default="fermix.toml", help="Path to fermix.toml or package directory.")
    p_build.add_argument("--entry", default=None, help="Override entry .fmx file (default: src/main.fmx, main.fmx, src/lib.fmx).")
    p_build.add_argument("-o", "--output", default=None, help="Output binary path (default: build/<package.name>).")
    p_build.add_argument("--fermix", default=None, help="Path to fermix/fermix1 compiler binary.")
    p_build.add_argument("--std", action="store_true", help="Pass --std to fermix build.")
    p_build.add_argument("--static", action="store_true", help="Pass --static to fermix build.")
    p_build.add_argument("--profile", default=None, help="Pass --profile=<P> to fermix build.")
    p_build.add_argument("--no-cache", action="store_true", help="Pass --no-cache to fermix build.")
    p_build.set_defaults(func=_cmd_build)

    p_test = sub.add_parser("test", help="Validate fermix.toml and run package tests with fermix test.")
    p_test.add_argument("manifest", nargs="?", default="fermix.toml", help="Path to fermix.toml or package directory.")
    p_test.add_argument("--file", action="append", default=None, help="Override test .fmx file(s) (repeatable).")
    p_test.add_argument("--fermix", default=None, help="Path to fermix/fermix1 compiler binary.")
    p_test.add_argument("--std", action="store_true", help="Pass --std to fermix test.")
    p_test.set_defaults(func=_cmd_test)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (fmxlib.FmxPkgError, manifest.ManifestError, crypto_registry.CryptoPolicyError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
