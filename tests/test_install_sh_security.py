"""Security regression tests for install.sh (Wave 4 S3, Issue #355)."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / "install.sh"

FAKE_SEED = b"/* fake seed */\n"
FAKE_STD_C = b"/* fake std c */\n"
FAKE_STD_H = b"/* fake std h */\n"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_executable(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _make_stub_cc(bin_dir: Path, *, version_exit: int = 0, marker: str = "stub-ok") -> Path:
    """Create a stub C23 compiler that emits a small executable shell script."""
    script = f"""#!/bin/sh
set -eu
out=""
is_syntax=0
while [ $# -gt 0 ]; do
    case "$1" in
        -fsyntax-only)
            is_syntax=1
            shift
            ;;
        -o)
            out="$2"
            shift 2
            ;;
        *)
            shift
            ;;
    esac
done
if [ "$is_syntax" -eq 1 ]; then
    exit 0
fi
cat <<'EOS' > "$out"
#!/bin/sh
if [ "${{1:-}}" = "version" ]; then
    printf '%s\\n' "{marker}"
    exit {version_exit}
fi
exit 0
EOS
chmod 755 "$out"
exit 0
"""
    return _write_executable(bin_dir / "fake-cc", script)


def _make_stub_curl(bin_dir: Path, remote_dir: Path, log_file: Path) -> Path:
    """Create a stub curl that logs arguments and serves files from remote_dir."""
    script = f"""#!/bin/sh
set -eu
printf 'ARGS:%s\\n' "$*" >> "{log_file}"
url=""
dest=""
while [ $# -gt 0 ]; do
    case "$1" in
        -o)
            dest="$2"
            shift 2
            ;;
        https://*|http://*)
            url="$1"
            shift
            ;;
        *)
            shift
            ;;
    esac
done
rel="${{url#*://*/}}"
# Strip leading owner/repo/ref path prefix for raw.githubusercontent.com URLs
case "$rel" in
    fermix-lang/fermix/*/*)
        rel="${{rel#fermix-lang/fermix/*/}}"
        ;;
esac
src="{remote_dir}/$rel"
if [ ! -f "$src" ]; then
    printf 'stub curl: missing %s\\n' "$src" >&2
    exit 22
fi
cp "$src" "$dest"
"""
    return _write_executable(bin_dir / "curl", script)


def _make_local_checkout(root: Path, *, poisoned: bool = False) -> None:
    seed_dir = root / "bootstrap" / "seed"
    runtime_dir = root / "runtime"
    seed_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    payload = b"/* POISONED */\n" if poisoned else FAKE_SEED
    (seed_dir / "fermix1.c").write_bytes(payload)
    (runtime_dir / "fermix_std.c").write_bytes(FAKE_STD_C)
    (runtime_dir / "fermix_std.h").write_bytes(FAKE_STD_H)


def _make_remote_tree(root: Path, *, manifest_content: str | None = None) -> Path:
    _make_local_checkout(root, poisoned=False)
    if manifest_content is None:
        manifest_content = (
            f"{_sha256(FAKE_SEED)}  bootstrap/seed/fermix1.c\n"
            f"{_sha256(FAKE_STD_C)}  runtime/fermix_std.c\n"
            f"{_sha256(FAKE_STD_H)}  runtime/fermix_std.h\n"
        )
    (root / "SHA256SUMS").write_text(manifest_content, encoding="utf-8")
    return root


def _base_env(bin_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    for key in (
        "FERMIX_REF",
        "FERMIX_VERSION",
        "FERMIX_RAW_BASE_URL",
        "FERMIX_SHA256SUMS",
        "FERMIX_SHA256_SEED",
        "FERMIX_SHA256_STD_C",
        "FERMIX_SHA256_STD_H",
        "FERMIX_ALLOW_UNVERIFIED",
    ):
        env.pop(key, None)
    return env


def _run_install(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(INSTALL_SH), *args],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


class TestInstallShSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory(prefix="fermix_install_sec_")
        self.tmp_path = Path(self._tmp_dir.name)

    def tearDown(self) -> None:
        self._tmp_dir.cleanup()

    def test_install_sh_syntax_and_static_hardening_guards(self) -> None:
        syntax = subprocess.run(
            ["sh", "-n", str(INSTALL_SH)],
            text=True,
            capture_output=True,
            check=False,
        )
        assert syntax.returncode == 0, syntax.stderr

        text = INSTALL_SH.read_text(encoding="utf-8")
        assert "curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL" in text
        assert "wget --https-only" in text
        assert 'DEFAULT_REF="v2026.12.29-abi1"' in text
        assert 'cp "$BUILD_BIN" "$INSTALL_BIN"' not in text
        assert 'mktemp "${INSTALL_DIR}/.fermix.tmp.XXXXXX"' in text
        assert 'mv -f "$STAGED_BIN" "$INSTALL_BIN"' in text

    def test_from_local_installs_atomically(self) -> None:
        tmp_path = self.tmp_path
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        cc = _make_stub_cc(bin_dir, marker="local-build-v1")

        checkout = tmp_path / "checkout"
        _make_local_checkout(checkout)
        prefix = tmp_path / "prefix"

        res = _run_install(
            ["--from-local", "--prefix", str(prefix), "--cc", str(cc)],
            cwd=checkout,
            env=_base_env(bin_dir),
        )
        assert res.returncode == 0, res.stderr
        assert "Source: local checkout" in res.stdout

        installed = prefix / "bin" / "fermix"
        assert installed.exists()
        assert installed.stat().st_mode & 0o755 == 0o755
        assert list((prefix / "bin").glob(".fermix.tmp.*")) == []

        ver = subprocess.run([str(installed), "version"], text=True, capture_output=True, check=False)
        assert ver.returncode == 0
        assert ver.stdout.strip() == "local-build-v1"

    def test_implicit_dot_directory_is_not_trusted_without_from_local(self) -> None:
        tmp_path = self.tmp_path
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        cc = _make_stub_cc(bin_dir, marker="remote-verified")
        log_file = tmp_path / "curl.log"

        remote = _make_remote_tree(tmp_path / "remote")
        _make_stub_curl(bin_dir, remote, log_file)

        poisoned_cwd = tmp_path / "untrusted"
        _make_local_checkout(poisoned_cwd, poisoned=True)
        prefix = tmp_path / "prefix"

        res = _run_install(
            ["--prefix", str(prefix), "--cc", str(cc)],
            cwd=poisoned_cwd,
            env=_base_env(bin_dir),
        )
        assert res.returncode == 0, res.stderr
        assert "Source: local checkout" not in res.stdout
        assert "SHA-256 verification passed." in res.stdout

        curl_log = log_file.read_text(encoding="utf-8")
        assert "--proto =https" in curl_log
        assert "--proto-redir =https" in curl_log
        assert "--tlsv1.2" in curl_log
        assert "https://raw.githubusercontent.com/fermix-lang/fermix/v2026.12.29-abi1/" in curl_log
        assert "SHA256SUMS" in curl_log

    def test_pinned_ref_is_used_for_downloads(self) -> None:
        tmp_path = self.tmp_path
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        cc = _make_stub_cc(bin_dir)
        log_file = tmp_path / "curl.log"
        remote = _make_remote_tree(tmp_path / "remote")
        _make_stub_curl(bin_dir, remote, log_file)

        prefix = tmp_path / "prefix"
        res = _run_install(
            ["--ref", "v9.9.9-pin", "--prefix", str(prefix), "--cc", str(cc)],
            cwd=tmp_path,
            env=_base_env(bin_dir),
        )
        assert res.returncode == 0, res.stderr
        curl_log = log_file.read_text(encoding="utf-8")
        assert "https://raw.githubusercontent.com/fermix-lang/fermix/v9.9.9-pin/" in curl_log

    def test_invalid_ref_and_non_https_urls_fail_closed(self) -> None:
        tmp_path = self.tmp_path
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        cc = _make_stub_cc(bin_dir)
        prefix = tmp_path / "prefix"

        bad_ref = _run_install(
            ["--ref", "../evil", "--prefix", str(prefix), "--cc", str(cc)],
            cwd=tmp_path,
            env=_base_env(bin_dir),
        )
        assert bad_ref.returncode != 0
        assert "invalid release ref/version" in bad_ref.stderr

        env_http = _base_env(bin_dir)
        env_http["FERMIX_RAW_BASE_URL"] = "http://example.com/fermix"
        bad_base = _run_install(
            ["--prefix", str(prefix), "--cc", str(cc)],
            cwd=tmp_path,
            env=env_http,
        )
        assert bad_base.returncode != 0
        assert "refusing non-HTTPS URL" in bad_base.stderr

        log_file = tmp_path / "curl.log"
        remote = _make_remote_tree(tmp_path / "remote")
        _make_stub_curl(bin_dir, remote, log_file)
        bad_checksums = _run_install(
            [
                "--checksums",
                "http://example.com/SHA256SUMS",
                "--prefix",
                str(prefix),
                "--cc",
                str(cc),
            ],
            cwd=tmp_path,
            env=_base_env(bin_dir),
        )
        assert bad_checksums.returncode != 0
        assert "refusing non-HTTPS checksums URL" in bad_checksums.stderr

    def test_checksum_mismatch_fails_closed_and_preserves_existing_binary(self) -> None:
        tmp_path = self.tmp_path
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        cc = _make_stub_cc(bin_dir)
        log_file = tmp_path / "curl.log"

        bad_manifest = (
            f"{'0' * 64}  bootstrap/seed/fermix1.c\n"
            f"{_sha256(FAKE_STD_C)}  runtime/fermix_std.c\n"
            f"{_sha256(FAKE_STD_H)}  runtime/fermix_std.h\n"
        )
        remote = _make_remote_tree(tmp_path / "remote", manifest_content=bad_manifest)
        _make_stub_curl(bin_dir, remote, log_file)

        prefix = tmp_path / "prefix"
        install_bin = prefix / "bin" / "fermix"
        install_bin.parent.mkdir(parents=True)
        install_bin.write_text("existing-good-binary", encoding="utf-8")

        res = _run_install(
            ["--prefix", str(prefix), "--cc", str(cc)],
            cwd=tmp_path,
            env=_base_env(bin_dir),
        )
        assert res.returncode != 0
        assert "SHA-256 mismatch for bootstrap/seed/fermix1.c" in res.stderr
        assert install_bin.read_text(encoding="utf-8") == "existing-good-binary"

    def test_explicit_sha256_pins_work_and_allow_unverified_warns(self) -> None:
        tmp_path = self.tmp_path
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        cc = _make_stub_cc(bin_dir)
        log_file = tmp_path / "curl.log"

        remote = _make_remote_tree(tmp_path / "remote")
        (remote / "SHA256SUMS").unlink()
        _make_stub_curl(bin_dir, remote, log_file)

        prefix = tmp_path / "prefix"
        res = _run_install(
            [
                "--prefix",
                str(prefix),
                "--cc",
                str(cc),
                "--sha256-seed",
                _sha256(FAKE_SEED).upper(),
                "--sha256-std-c",
                _sha256(FAKE_STD_C),
                "--sha256-std-h",
                _sha256(FAKE_STD_H),
            ],
            cwd=tmp_path,
            env=_base_env(bin_dir),
        )
        assert res.returncode == 0, res.stderr
        assert "SHA-256 verification passed." in res.stdout
        assert "SHA256SUMS" not in log_file.read_text(encoding="utf-8")

        # Without pins and without --allow-unverified, missing SHA256SUMS fails closed.
        res_fail = _run_install(
            ["--prefix", str(prefix), "--cc", str(cc)],
            cwd=tmp_path,
            env=_base_env(bin_dir),
        )
        assert res_fail.returncode != 0

        # With --allow-unverified, install succeeds with warning.
        res_opt_in = _run_install(
            ["--allow-unverified", "--prefix", str(prefix), "--cc", str(cc)],
            cwd=tmp_path,
            env=_base_env(bin_dir),
        )
        assert res_opt_in.returncode == 0, res_opt_in.stderr
        assert "WARNING: skipping SHA-256 verification" in res_opt_in.stderr

    def test_missing_verifier_tool_fails_closed(self) -> None:
        tmp_path = self.tmp_path
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        cc = _make_stub_cc(bin_dir)
        log_file = tmp_path / "curl.log"
        remote = _make_remote_tree(tmp_path / "remote")
        _make_stub_curl(bin_dir, remote, log_file)

        # Link only basic POSIX tools into an isolated PATH (no sha256sum, shasum, openssl).
        isolated_bin = tmp_path / "isolated_bin"
        isolated_bin.mkdir()
        for tool in (
            "sh",
            "awk",
            "tr",
            "basename",
            "dirname",
            "mktemp",
            "cp",
            "rm",
            "mkdir",
            "chmod",
            "mv",
            "wc",
            "cat",
            "pwd",
        ):
            src = subprocess.run(
                ["which", tool], text=True, capture_output=True, check=False
            ).stdout.strip()
            if src:
                target = isolated_bin / tool
                if not target.exists():
                    target.symlink_to(src)
        (isolated_bin / "curl").symlink_to(bin_dir / "curl")
        (isolated_bin / "fake-cc").symlink_to(cc)

        env = _base_env(isolated_bin)
        env["PATH"] = str(isolated_bin)

        prefix = tmp_path / "prefix"
        res = _run_install(
            ["--prefix", str(prefix), "--cc", "fake-cc"],
            cwd=tmp_path,
            env=env,
        )
        assert res.returncode != 0
        assert "no SHA-256 verifier tool found" in res.stderr

    def test_atomic_install_preserves_existing_on_verify_failure_and_replaces_inode_on_success(
        self,
    ) -> None:
        tmp_path = self.tmp_path
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        bad_cc = _make_stub_cc(bin_dir, version_exit=42, marker="broken-binary")

        checkout = tmp_path / "checkout"
        _make_local_checkout(checkout)
        prefix = tmp_path / "prefix"
        install_bin = prefix / "bin" / "fermix"
        install_bin.parent.mkdir(parents=True)
        install_bin.write_text("previous-working-binary", encoding="utf-8")
        old_inode = install_bin.stat().st_ino

        res_fail = _run_install(
            ["--from-local", "--prefix", str(prefix), "--cc", str(bad_cc)],
            cwd=checkout,
            env=_base_env(bin_dir),
        )
        assert res_fail.returncode != 0
        assert install_bin.read_text(encoding="utf-8") == "previous-working-binary"
        assert install_bin.stat().st_ino == old_inode
        assert list((prefix / "bin").glob(".fermix.tmp.*")) == []

        good_cc = _make_stub_cc(bin_dir, version_exit=0, marker="new-working-binary")
        res_ok = _run_install(
            ["--from-local", "--prefix", str(prefix), "--cc", str(good_cc)],
            cwd=checkout,
            env=_base_env(bin_dir),
        )
        assert res_ok.returncode == 0, res_ok.stderr
        assert install_bin.stat().st_ino != old_inode
        assert list((prefix / "bin").glob(".fermix.tmp.*")) == []
        ver = subprocess.run([str(install_bin), "version"], text=True, capture_output=True, check=False)
        assert ver.returncode == 0
        assert ver.stdout.strip() == "new-working-binary"


if __name__ == "__main__":
    unittest.main()
