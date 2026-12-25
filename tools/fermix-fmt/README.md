# fermix-fmt

Standalone pure-Fermix source formatter (zero Rust, sibling binary to `fermix`).

## Behaviour

- Canonical 4-space indentation per block brace level.
- Normalizes token spacing (`x: i64 = 1;`, `->`, `!`, `.[T]`, `.inout.`, `*var T`).
- Enforces E3 / Route A canonical syntax: parenthesizes `where requires(...)` / `ensures(...)` /
  `invariant(...)` predicates, strips redundant `let` and deprecated `in` parameter modifiers
  (and deprecated `in` call-site annotations, preserving `for x in iter`), and indents multi-line
  `where` predicates one level deeper than `where` with `{` aligned to the declaration.
- Keeps block braces multiline while keeping struct literals inline (`Point.{ x: 1, y: 2 }`).
- Preserves line comments, nested block comments, trailing comments, blank lines, and
  user line breaks (continuation lines re-indented).
- Formats stdin by default, or one or more file paths to stdout; `--write`/`-w`
  updates each file in place.
- `--check` prints the path of every unformatted file and exits `1`.
- `--diff` prints a line diff (`---`/`+++` headers and `-`/`+` lines) without modifying
  files and exits `1` when formatting would change the input.

## CLI

```text
fermix-fmt [--check] [--write|-w] [--diff] [file.fmx ...]
fermix-fmt --version | --help
```

Exit codes: `0` success / already formatted, `1` `--check` or `--diff` detected
differences, `2` usage or I/O error.

## Build & Test

```sh
python3 tools/fermix-fmt/build.py --out /tmp/fermix-fmt
python3 tools/fermix-fmt/verify.py
```

`fermix-fmt` is emitted from `fermix_fmt.fmx` by the Stage-1 compiler and linked
against the pure-C runtime `runtime/fermix_std.c`; it is intentionally kept out of the
core `fermix` binary to preserve the 8 MiB core budget.
