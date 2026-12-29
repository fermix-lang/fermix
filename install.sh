#!/bin/sh
# Fermix Stage-1 Zero-Rust Installer
# Builds and installs `fermix` directly from the C23 seed and runtime.
#
# Usage:
#   curl --proto '=https' --tlsv1.2 -fsSL \
#     https://raw.githubusercontent.com/fermix-lang/fermix/v2026.12.29-abi1/install.sh | sh
#   sh install.sh [--prefix <dir>] [--from-local] [--cc <compiler>] [--ref <ref>]
#                 [--checksums <url-or-path>] [--allow-unverified] [--help]

set -eu

DEFAULT_REF="v2026.12.29-abi1"
REF="${FERMIX_REF:-${FERMIX_VERSION:-$DEFAULT_REF}}"
CUSTOM_RAW_BASE="${FERMIX_RAW_BASE_URL:-}"
PREFIX="${HOME}/.local"
FROM_LOCAL=0
USER_CC=""
CHECKSUMS_SPEC="${FERMIX_SHA256SUMS:-}"
SHA256_SEED="${FERMIX_SHA256_SEED:-}"
SHA256_STD_C="${FERMIX_SHA256_STD_C:-}"
SHA256_STD_H="${FERMIX_SHA256_STD_H:-}"
ALLOW_UNVERIFIED=0

case "${FERMIX_ALLOW_UNVERIFIED:-0}" in
    1|true|TRUE|yes|YES)
        ALLOW_UNVERIFIED=1
        ;;
esac

usage() {
    cat <<'EOF'
Fermix Stage-1 Zero-Rust Installer

Usage:
  install.sh [OPTIONS]

Options:
  --prefix <dir>              Install directory prefix (default: $HOME/.local)
  --from-local                Build from explicit local repository checkout
  --cc <compiler>             C23 compiler to use (e.g. gcc, clang, "zig cc")
  --ref <ref>                 Pinned git tag, commit SHA, or branch (default: v2026.12.29-abi1)
  --version <ref>             Alias for --ref
  --checksums <url-or-path>   SHA256SUMS manifest URL (https://) or local file path
  --sha256-seed <hex>         Expected SHA-256 digest for bootstrap/seed/fermix1.c
  --sha256-std-c <hex>        Expected SHA-256 digest for runtime/fermix_std.c
  --sha256-std-h <hex>        Expected SHA-256 digest for runtime/fermix_std.h
  --allow-unverified          Skip SHA-256 verification (INSECURE; not recommended)
  -h, --help                  Show this help message and exit

Environment:
  CC                          Fallback C23 compiler if --cc is not specified
  FERMIX_REF / FERMIX_VERSION Fallback pinned ref if --ref is not specified
  FERMIX_RAW_BASE_URL         Override HTTPS base URL for remote downloads
  FERMIX_SHA256SUMS           Fallback SHA256SUMS URL (https://) or local file path
  FERMIX_SHA256_SEED          Fallback SHA-256 digest for bootstrap/seed/fermix1.c
  FERMIX_SHA256_STD_C         Fallback SHA-256 digest for runtime/fermix_std.c
  FERMIX_SHA256_STD_H         Fallback SHA-256 digest for runtime/fermix_std.h
  FERMIX_ALLOW_UNVERIFIED=1   Skip SHA-256 verification (INSECURE; not recommended)
EOF
}

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix)
            [ $# -ge 2 ] || die "--prefix requires a directory argument"
            PREFIX="$2"
            shift 2
            ;;
        --prefix=*)
            PREFIX="${1#*=}"
            [ -n "$PREFIX" ] || die "--prefix requires a non-empty directory"
            shift
            ;;
        --from-local)
            FROM_LOCAL=1
            shift
            ;;
        --cc)
            [ $# -ge 2 ] || die "--cc requires a compiler argument"
            USER_CC="$2"
            shift 2
            ;;
        --cc=*)
            USER_CC="${1#*=}"
            [ -n "$USER_CC" ] || die "--cc requires a non-empty compiler"
            shift
            ;;
        --ref|--version)
            [ $# -ge 2 ] || die "$1 requires a git ref/version argument"
            REF="$2"
            shift 2
            ;;
        --ref=*|--version=*)
            REF="${1#*=}"
            [ -n "$REF" ] || die "${1%%=*} requires a non-empty ref/version"
            shift
            ;;
        --checksums)
            [ $# -ge 2 ] || die "--checksums requires a URL or file path"
            CHECKSUMS_SPEC="$2"
            shift 2
            ;;
        --checksums=*)
            CHECKSUMS_SPEC="${1#*=}"
            [ -n "$CHECKSUMS_SPEC" ] || die "--checksums requires a non-empty URL or file path"
            shift
            ;;
        --sha256-seed)
            [ $# -ge 2 ] || die "--sha256-seed requires a SHA-256 hex digest"
            SHA256_SEED="$2"
            shift 2
            ;;
        --sha256-seed=*)
            SHA256_SEED="${1#*=}"
            [ -n "$SHA256_SEED" ] || die "--sha256-seed requires a non-empty SHA-256 hex digest"
            shift
            ;;
        --sha256-std-c)
            [ $# -ge 2 ] || die "--sha256-std-c requires a SHA-256 hex digest"
            SHA256_STD_C="$2"
            shift 2
            ;;
        --sha256-std-c=*)
            SHA256_STD_C="${1#*=}"
            [ -n "$SHA256_STD_C" ] || die "--sha256-std-c requires a non-empty SHA-256 hex digest"
            shift
            ;;
        --sha256-std-h)
            [ $# -ge 2 ] || die "--sha256-std-h requires a SHA-256 hex digest"
            SHA256_STD_H="$2"
            shift 2
            ;;
        --sha256-std-h=*)
            SHA256_STD_H="${1#*=}"
            [ -n "$SHA256_STD_H" ] || die "--sha256-std-h requires a non-empty SHA-256 hex digest"
            shift
            ;;
        --allow-unverified)
            ALLOW_UNVERIFIED=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "unknown option: $1 (run with --help for usage)"
            ;;
    esac
done

case "$REF" in
    ""|*..*|*[[:space:]]*)
        die "invalid release ref/version: '$REF'"
        ;;
esac

if [ -n "$CUSTOM_RAW_BASE" ]; then
    REPO_RAW_BASE="${CUSTOM_RAW_BASE%/}"
else
    REPO_RAW_BASE="https://raw.githubusercontent.com/fermix-lang/fermix/${REF}"
fi

TMP_DIR=""
STAGED_BIN=""
cleanup() {
    if [ -n "$STAGED_BIN" ] && [ -e "$STAGED_BIN" ]; then
        rm -f "$STAGED_BIN"
    fi
    if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi
}
trap cleanup EXIT INT TERM

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/fermix-install.XXXXXX")"

# --- 1. Probe C23 compiler: --cc -> $CC -> gcc -> clang -> zig cc ---

PROBE_C="${TMP_DIR}/c23_probe.c"
cat <<'EOF' > "$PROBE_C"
#include <stddef.h>
static constexpr int k_ok = 0;
int main(void) {
    void *p = nullptr;
    (void)p;
    return k_ok;
}
EOF

CC_BIN=""
CC_SUB=""
CC_DISPLAY=""

probe_compiler() {
    cand="$1"
    if [ -z "$cand" ]; then
        return 1
    fi
    if command -v "$cand" >/dev/null 2>&1; then
        if "$cand" -std=c23 -x c -fsyntax-only "$PROBE_C" >/dev/null 2>&1; then
            CC_BIN="$cand"
            CC_SUB=""
            CC_DISPLAY="$cand"
            return 0
        fi
        return 1
    fi
    # Handle two-word compiler invocations such as "zig cc"
    # shellcheck disable=SC2086
    set -- $cand
    if [ $# -eq 2 ] && command -v "$1" >/dev/null 2>&1; then
        if "$1" "$2" -std=c23 -x c -fsyntax-only "$PROBE_C" >/dev/null 2>&1; then
            CC_BIN="$1"
            CC_SUB="$2"
            CC_DISPLAY="$1 $2"
            return 0
        fi
    fi
    return 1
}

if [ -n "$USER_CC" ]; then
    probe_compiler "$USER_CC" || die "compiler '$USER_CC' is not available or does not support -std=c23"
else
    ENV_CC="${CC:-}"
    if [ -n "$ENV_CC" ] && probe_compiler "$ENV_CC"; then
        :
    elif probe_compiler "gcc"; then
        :
    elif probe_compiler "clang"; then
        :
    elif probe_compiler "zig cc"; then
        :
    else
        die "no C23-capable compiler found (tried: \$CC, gcc, clang, zig cc). Install GCC 14+, Clang 18+, or Zig, or pass --cc <compiler>."
    fi
fi

printf 'Using C23 compiler: %s\n' "$CC_DISPLAY"

# --- 2. Locate local checkout (explicit only) or download verified sources ---

has_local_sources() {
    dir="$1"
    [ -f "${dir}/bootstrap/seed/fermix1.c" ] &&
        [ -f "${dir}/runtime/fermix_std.c" ] &&
        [ -f "${dir}/runtime/fermix_std.h" ]
}

require_https_url() {
    url="$1"
    case "$url" in
        https://*)
            ;;
        *)
            die "refusing non-HTTPS URL: $url"
            ;;
    esac
}

download_file() {
    url="$1"
    dest="$2"
    require_https_url "$url"
    if command -v curl >/dev/null 2>&1; then
        curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL "$url" -o "$dest"
    elif command -v wget >/dev/null 2>&1; then
        wget --https-only -qO "$dest" "$url"
    else
        die "neither curl nor wget is available to download Fermix sources"
    fi
}

is_valid_sha256() {
    case "$1" in
        *[!0-9a-fA-F]*) return 1 ;;
    esac
    [ "${#1}" -eq 64 ]
}

normalize_sha256() {
    printf '%s' "$1" | tr 'A-F' 'a-f'
}

compute_sha256() {
    file="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$file" | awk '{print $1}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$file" | awk '{print $1}'
    elif command -v openssl >/dev/null 2>&1; then
        openssl dgst -sha256 "$file" | awk '{print $NF}'
    else
        return 1
    fi
}

lookup_sha256_in_manifest() {
    manifest="$1"
    rel_path="$2"
    base_name="$(basename -- "$rel_path")"
    awk -v rel="$rel_path" -v base="$base_name" '
        /^[[:space:]]*#/ || /^[[:space:]]*$/ { next }
        {
            sub(/\r$/, "")
            hash = $1
            sub(/^[^[:space:]]+[[:space:]]+/, "")
            sub(/^\*/, "")
            sub(/[[:space:]]+$/, "")
            sub(/^\.\//, "")
            if ($0 == rel) {
                exact = hash
            } else if ($0 == base && fallback == "") {
                fallback = hash
            }
        }
        END {
            if (exact != "") print exact
            else if (fallback != "") print fallback
        }
    ' "$manifest"
}

verify_sha256() {
    file="$1"
    expected_raw="$2"
    label="$3"
    expected="$(normalize_sha256 "$expected_raw")"
    is_valid_sha256 "$expected" || die "invalid SHA-256 checksum for ${label}: '${expected_raw}'"
    actual_raw="$(compute_sha256 "$file")" || die "no SHA-256 verifier tool found (need sha256sum, shasum, or openssl); pass --allow-unverified to bypass"
    actual="$(normalize_sha256 "$actual_raw")"
    if [ "$actual" != "$expected" ]; then
        die "SHA-256 mismatch for ${label}: expected ${expected}, got ${actual}"
    fi
}

load_manifest() {
    spec="$1"
    out="$2"
    case "$spec" in
        https://*)
            download_file "$spec" "$out"
            ;;
        *://*)
            die "refusing non-HTTPS checksums URL: $spec"
            ;;
        *)
            [ -f "$spec" ] || die "checksums file not found: $spec"
            cp "$spec" "$out"
            ;;
    esac
}

verify_sources_if_required() {
    mode="$1"
    seed_path="$2"
    std_c_path="$3"
    std_h_path="$4"

    has_any_pin=0
    if [ -n "$CHECKSUMS_SPEC" ] || [ -n "$SHA256_SEED" ] || [ -n "$SHA256_STD_C" ] || [ -n "$SHA256_STD_H" ]; then
        has_any_pin=1
    fi

    if [ "$mode" = "local" ] && [ "$has_any_pin" -eq 0 ]; then
        return 0
    fi

    if [ "$ALLOW_UNVERIFIED" -eq 1 ] && [ "$has_any_pin" -eq 0 ]; then
        printf 'WARNING: skipping SHA-256 verification (--allow-unverified / FERMIX_ALLOW_UNVERIFIED=1).\n' >&2
        return 0
    fi

    manifest_file=""
    if [ -n "$CHECKSUMS_SPEC" ]; then
        manifest_file="${TMP_DIR}/SHA256SUMS"
        load_manifest "$CHECKSUMS_SPEC" "$manifest_file"
    elif [ -z "$SHA256_SEED" ] || [ -z "$SHA256_STD_C" ] || [ -z "$SHA256_STD_H" ]; then
        manifest_file="${TMP_DIR}/SHA256SUMS"
        manifest_url="${REPO_RAW_BASE}/SHA256SUMS"
        printf 'Downloading checksum manifest from %s ...\n' "$manifest_url"
        download_file "$manifest_url" "$manifest_file"
    fi

    exp_seed="$SHA256_SEED"
    exp_std_c="$SHA256_STD_C"
    exp_std_h="$SHA256_STD_H"

    if [ -n "$manifest_file" ]; then
        [ -n "$exp_seed" ] || exp_seed="$(lookup_sha256_in_manifest "$manifest_file" "bootstrap/seed/fermix1.c")"
        [ -n "$exp_std_c" ] || exp_std_c="$(lookup_sha256_in_manifest "$manifest_file" "runtime/fermix_std.c")"
        [ -n "$exp_std_h" ] || exp_std_h="$(lookup_sha256_in_manifest "$manifest_file" "runtime/fermix_std.h")"
    fi

    [ -n "$exp_seed" ] || die "missing SHA-256 checksum for bootstrap/seed/fermix1.c (pass --checksums, --sha256-seed, or --allow-unverified)"
    [ -n "$exp_std_c" ] || die "missing SHA-256 checksum for runtime/fermix_std.c (pass --checksums, --sha256-std-c, or --allow-unverified)"
    [ -n "$exp_std_h" ] || die "missing SHA-256 checksum for runtime/fermix_std.h (pass --checksums, --sha256-std-h, or --allow-unverified)"

    verify_sha256 "$seed_path" "$exp_seed" "bootstrap/seed/fermix1.c"
    verify_sha256 "$std_c_path" "$exp_std_c" "runtime/fermix_std.c"
    verify_sha256 "$std_h_path" "$exp_std_h" "runtime/fermix_std.h"
    printf 'SHA-256 verification passed.\n'
}

if [ "$FROM_LOCAL" -eq 1 ]; then
    LOCAL_ROOT=""
    if has_local_sources "."; then
        LOCAL_ROOT="."
    else
        SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" 2>/dev/null && pwd || true)"
        if [ -n "$SCRIPT_DIR" ] && has_local_sources "$SCRIPT_DIR"; then
            LOCAL_ROOT="$SCRIPT_DIR"
        fi
    fi
    [ -n "$LOCAL_ROOT" ] || die "--from-local specified, but bootstrap/seed/fermix1.c and runtime/fermix_std.{c,h} were not found"
    SEED_C="${LOCAL_ROOT}/bootstrap/seed/fermix1.c"
    RUNTIME_DIR="${LOCAL_ROOT}/runtime"
    STD_C="${RUNTIME_DIR}/fermix_std.c"
    STD_H="${RUNTIME_DIR}/fermix_std.h"
    printf 'Source: local checkout (%s)\n' "$LOCAL_ROOT"
    verify_sources_if_required "local" "$SEED_C" "$STD_C" "$STD_H"
else
    require_https_url "$REPO_RAW_BASE"
    SEED_C="${TMP_DIR}/fermix1.c"
    RUNTIME_DIR="${TMP_DIR}"
    STD_C="${TMP_DIR}/fermix_std.c"
    STD_H="${TMP_DIR}/fermix_std.h"
    printf 'Downloading Fermix C23 seed and runtime from %s ...\n' "$REPO_RAW_BASE"
    download_file "${REPO_RAW_BASE}/bootstrap/seed/fermix1.c" "$SEED_C"
    download_file "${REPO_RAW_BASE}/runtime/fermix_std.c" "$STD_C"
    download_file "${REPO_RAW_BASE}/runtime/fermix_std.h" "$STD_H"
    verify_sources_if_required "remote" "$SEED_C" "$STD_C" "$STD_H"
fi

# --- 3. Compile, strip, verify, and atomically install ---

BUILD_BIN="${TMP_DIR}/fermix"
printf 'Compiling fermix (-std=c23 -O2) ...\n'
if [ -n "$CC_SUB" ]; then
    "$CC_BIN" "$CC_SUB" -std=c23 -O2 -I"$RUNTIME_DIR" "$SEED_C" "$STD_C" -o "$BUILD_BIN"
else
    "$CC_BIN" -std=c23 -O2 -I"$RUNTIME_DIR" "$SEED_C" "$STD_C" -o "$BUILD_BIN"
fi

STRIPPED_NOTE="unstripped"
if command -v strip >/dev/null 2>&1; then
    if strip "$BUILD_BIN" 2>/dev/null; then
        STRIPPED_NOTE="stripped"
    fi
fi

INSTALL_DIR="${PREFIX}/bin"
INSTALL_BIN="${INSTALL_DIR}/fermix"
mkdir -p "$INSTALL_DIR"
STAGED_BIN="$(mktemp "${INSTALL_DIR}/.fermix.tmp.XXXXXX")"
cp "$BUILD_BIN" "$STAGED_BIN"
chmod 755 "$STAGED_BIN"

printf 'Verifying %s version ...\n' "$STAGED_BIN"
"$STAGED_BIN" version

mv -f "$STAGED_BIN" "$INSTALL_BIN"
STAGED_BIN=""

SIZE_BYTES="$(wc -c < "$INSTALL_BIN" | tr -d '[:space:]')"
SIZE_KIB_INT=$((SIZE_BYTES / 1024))
SIZE_KIB_DEC=$(((SIZE_BYTES % 1024) * 10 / 1024))

printf 'Installed: %s (%s bytes / %s.%s KiB, %s)\n' \
    "$INSTALL_BIN" "$SIZE_BYTES" "$SIZE_KIB_INT" "$SIZE_KIB_DEC" "$STRIPPED_NOTE"

case ":${PATH:-}:" in
    *":${INSTALL_DIR}:"*)
        ;;
    *)
        printf 'Note: add %s to your PATH to run `fermix` directly.\n' "$INSTALL_DIR"
        ;;
esac
