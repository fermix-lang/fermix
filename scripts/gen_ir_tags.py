#!/usr/bin/env python3
"""Declarative IR Tags Single-Source-of-Truth generator and parity checker.

Reads ``schema/fmx_ir_tags.json`` and:
  - Generates ``bootstrap/stage1/src/ir_tags_gen.fmx`` (--write)
  - Verifies 100% parity against source .fmx files and generated output (--check)
  - Generates a Lean 4 tag table file (--lean-out <path>)

Uses Python 3 standard library only (zero external dependencies).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

CONST_RE = re.compile(
    r"^\s*const\s+((?:FC2|ABI|CORE)_[A-Z0-9_]+)\s*:\s*i64\s*=\s*(-?\d+)\s*;"
)
ABI_KIND_ARM_RE = re.compile(
    r"AbiTypeKind\.([A-Za-z0-9_]+)\s*=>\s*\{\s*id\s*=\s*(\d+)\s*;\s*\}"
)

DEFAULT_SCHEMA = pathlib.Path("schema/fmx_ir_tags.json")
DEFAULT_FMX_OUT = pathlib.Path("bootstrap/stage1/src/ir_tags_gen.fmx")


def load_schema(schema_path: pathlib.Path) -> dict:
    try:
        data = json.loads(schema_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SystemExit(f"error: schema file not found: {schema_path}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"error: invalid JSON in {schema_path}: {exc}") from exc

    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise SystemExit("error: schema must be an object with schema_version == 1")
    if not isinstance(data.get("source_files"), list) or not data["source_files"]:
        raise SystemExit("error: schema missing non-empty source_files list")
    if not isinstance(data.get("tables"), list) or not data["tables"]:
        raise SystemExit("error: schema missing non-empty tables list")

    seen: dict[str, int] = {}
    for table in data["tables"]:
        tname = table.get("name")
        tsrc = table.get("source")
        tags = table.get("tags")
        if not isinstance(tname, str) or not tname:
            raise SystemExit(f"error: invalid table name in schema: {table!r}")
        if not isinstance(tsrc, str) or not tsrc:
            raise SystemExit(f"error: table {tname!r} missing source path")
        if not isinstance(tags, list) or not tags:
            raise SystemExit(f"error: table {tname!r} missing non-empty tags list")
        for tag in tags:
            name = tag.get("name")
            val = tag.get("value")
            if not isinstance(name, str) or not re.fullmatch(
                r"(?:FC2|ABI|CORE)_[A-Z0-9_]+", name
            ):
                raise SystemExit(f"error: invalid tag name {name!r} in table {tname!r}")
            if isinstance(val, bool) or not isinstance(val, int):
                raise SystemExit(
                    f"error: tag {name!r} in table {tname!r} must have integer value"
                )
            if name in seen:
                raise SystemExit(
                    f"error: duplicate tag {name!r} in schema (previously {seen[name]})"
                )
            seen[name] = val
    return data


def parse_fmx_consts(fmx_path: pathlib.Path) -> dict[str, int]:
    consts: dict[str, int] = {}
    for line in fmx_path.read_text(encoding="utf-8").splitlines():
        m = CONST_RE.match(line)
        if m:
            consts[m.group(1)] = int(m.group(2))
    return consts


def parse_abi_type_kind_enum(abi_ir_path: pathlib.Path) -> list[tuple[str, int]]:
    items: list[tuple[str, int]] = []
    for line in abi_ir_path.read_text(encoding="utf-8").splitlines():
        m = ABI_KIND_ARM_RE.search(line)
        if m:
            items.append((m.group(1), int(m.group(2))))
    return items


def verify_source_parity(schema: dict, repo_root: pathlib.Path) -> list[str]:
    errors: list[str] = []
    source_files = list(dict.fromkeys(schema["source_files"]))
    for table in schema["tables"]:
        if table["source"] not in source_files:
            errors.append(
                f"table {table['name']!r} references unlisted source {table['source']!r}"
            )

    parsed_by_src: dict[str, dict[str, int]] = {}
    for rel in source_files:
        p = repo_root / rel
        if not p.is_file():
            errors.append(f"missing source file: {rel}")
            continue
        parsed_by_src[rel] = parse_fmx_consts(p)

    schema_by_src: dict[str, dict[str, int]] = {rel: {} for rel in source_files}
    all_tags: dict[str, int] = {}

    for table in schema["tables"]:
        rel = table["source"]
        if rel not in schema_by_src:
            schema_by_src[rel] = {}
        for tag in table["tags"]:
            name, val = tag["name"], tag["value"]
            schema_by_src[rel][name] = val
            all_tags[name] = val
            src_consts = parsed_by_src.get(rel, {})
            if name not in src_consts:
                errors.append(f"schema tag {name} missing from {rel}")
            elif src_consts[name] != val:
                errors.append(
                    f"value drift for {name} in {rel}: "
                    f"schema={val} vs source={src_consts[name]}"
                )

    for rel, src_consts in parsed_by_src.items():
        expected = schema_by_src.get(rel, {})
        for name, val in src_consts.items():
            if name not in expected:
                errors.append(
                    f"source constant {name}={val} in {rel} is missing from schema"
                )

    # Verify 1:1 parity between FC2_PRIM_* and ABI_PRIM_*.
    fc2_prims = {
        k[len("FC2_PRIM_") :]: v
        for k, v in all_tags.items()
        if k.startswith("FC2_PRIM_")
    }
    abi_prims = {
        k[len("ABI_PRIM_") :]: v
        for k, v in all_tags.items()
        if k.startswith("ABI_PRIM_")
    }
    if fc2_prims != abi_prims:
        errors.append(
            f"FC2_PRIM_* vs ABI_PRIM_* mismatch: fc2={sorted(fc2_prims.items())} "
            f"abi={sorted(abi_prims.items())}"
        )

    # Verify abi_type_kind_enum if present in schema.
    if "abi_type_kind_enum" in schema:
        abi_ir_path = repo_root / "bootstrap/stage1/src/abi_ir.fmx"
        if abi_ir_path.is_file():
            src_enum = parse_abi_type_kind_enum(abi_ir_path)
            schema_enum = [
                (item["name"], item["id"]) for item in schema["abi_type_kind_enum"]
            ]
            if src_enum != schema_enum:
                errors.append(
                    f"abi_type_kind_enum drift: schema={schema_enum} vs abi_ir.fmx={src_enum}"
                )

    return errors


def render_fermix(schema: dict) -> str:
    lines: list[str] = [
        "module ir_tags_gen;",
        "",
        "// ============================================================================",
        "// GENERATED FILE — DO NOT EDIT BY HAND.",
        "// Source of Truth: schema/fmx_ir_tags.json",
        "// Generator:       scripts/gen_ir_tags.py --write",
        "// Check:           python3 scripts/gen_ir_tags.py --check",
        "// ============================================================================",
        "",
    ]
    for table in schema["tables"]:
        lines.append(f"// ---- {table['name']} ({table['source']}) ----")
        for tag in table["tags"]:
            lines.append(f"const {tag['name']}: i64 = {tag['value']};")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_lean(schema: dict) -> str:
    lines: list[str] = [
        "/-",
        "  GENERATED FILE — DO NOT EDIT BY HAND.",
        "  Source of Truth: schema/fmx_ir_tags.json",
        "  Generator:       scripts/gen_ir_tags.py --lean-out <path>",
        "-/",
        "",
        "namespace Fermix.IrTagsSchema",
        "",
    ]
    for table in schema["tables"]:
        lines.append(f"/-- Table `{table['name']}` from `{table['source']}`. -/")
        for tag in table["tags"]:
            lines.append(f"def {tag['name']} : Int := {tag['value']}")
        lines.append("")

    if schema.get("abi_type_kind_enum"):
        lines.append("inductive AbiTypeKind where")
        for item in schema["abi_type_kind_enum"]:
            lines.append(f"  | {item['name']}")
        lines.append("  deriving DecidableEq, Repr")
        lines.append("")
        lines.append("def abiTypeKindId : AbiTypeKind → Int")
        for item in schema["abi_type_kind_enum"]:
            lines.append(f"  | .{item['name']} => {item['id']}")
        lines.append("")

    fc2_prims = sorted(
        tag["name"][len("FC2_PRIM_") :]
        for table in schema["tables"]
        for tag in table["tags"]
        if tag["name"].startswith("FC2_PRIM_")
    )
    if fc2_prims:
        lines.append("-- Verified 1:1 parity between FC2_PRIM_* and ABI_PRIM_*")
        for suffix in fc2_prims:
            lines.append(f"example : FC2_PRIM_{suffix} = ABI_PRIM_{suffix} := rfl")
        lines.append("")

    lines.append("end Fermix.IrTagsSchema")
    return "\n".join(lines).rstrip() + "\n"


def count_tags(schema: dict) -> tuple[int, int]:
    return len(schema["tables"]), sum(len(t["tags"]) for t in schema["tables"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate and check Fermix declarative IR tag SSOT artifacts."
    )
    parser.add_argument(
        "--schema",
        type=pathlib.Path,
        default=DEFAULT_SCHEMA,
        help="Path to schema JSON (default: schema/fmx_ir_tags.json)",
    )
    parser.add_argument(
        "--out",
        type=pathlib.Path,
        default=DEFAULT_FMX_OUT,
        help="Path to generated Fermix file (default: bootstrap/stage1/src/ir_tags_gen.fmx)",
    )
    parser.add_argument(
        "--repo-root",
        type=pathlib.Path,
        default=pathlib.Path("."),
        help="Repository root directory for source parity checks (default: .)",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write generated Fermix module after verifying source parity",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify 100%% parity between schema, source .fmx files, and generated file(s)",
    )
    parser.add_argument(
        "--lean-out",
        type=pathlib.Path,
        default=None,
        help="Optional output path for generated Lean 4 IrTagsSchema.lean file",
    )
    args = parser.parse_args(argv)

    if not args.write and not args.check and args.lean_out is None:
        parser.error("specify at least one of --write, --check, or --lean-out")

    schema = load_schema(args.schema)
    n_tables, n_tags = count_tags(schema)
    parity_errors = verify_source_parity(schema, args.repo_root)
    if parity_errors:
        for err in parity_errors:
            print(f"error: {err}", file=sys.stderr)
        print(
            f"FAILED: {len(parity_errors)} parity error(s) detected.",
            file=sys.stderr,
        )
        return 1

    fmx_text = render_fermix(schema)
    lean_text = render_lean(schema) if args.lean_out is not None else None

    if args.write:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(fmx_text, encoding="utf-8")
        print(f"wrote {args.out} ({n_tables} tables, {n_tags} tags)")
        if args.lean_out is not None and lean_text is not None:
            args.lean_out.parent.mkdir(parents=True, exist_ok=True)
            args.lean_out.write_text(lean_text, encoding="utf-8")
            print(f"wrote {args.lean_out} ({n_tables} tables, {n_tags} tags)")
        return 0

    if args.check:
        if not args.out.is_file():
            print(f"error: generated file missing: {args.out}", file=sys.stderr)
            return 1
        actual_fmx = args.out.read_text(encoding="utf-8")
        if actual_fmx != fmx_text:
            print(
                f"error: generated file out of date: {args.out} "
                f"(run python3 scripts/gen_ir_tags.py --write)",
                file=sys.stderr,
            )
            return 1
        if args.lean_out is not None and lean_text is not None:
            if not args.lean_out.is_file():
                print(f"error: lean file missing: {args.lean_out}", file=sys.stderr)
                return 1
            if args.lean_out.read_text(encoding="utf-8") != lean_text:
                print(
                    f"error: lean file out of date: {args.lean_out}",
                    file=sys.stderr,
                )
                return 1
        print(f"OK: {n_tables} tables, {n_tags} tags verified in 100% parity.")
        return 0

    if args.lean_out is not None and lean_text is not None:
        args.lean_out.parent.mkdir(parents=True, exist_ok=True)
        args.lean_out.write_text(lean_text, encoding="utf-8")
        print(f"wrote {args.lean_out} ({n_tables} tables, {n_tags} tags)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
