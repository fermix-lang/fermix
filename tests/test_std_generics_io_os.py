"""End-to-end contract tests for generic collections, fallible IO helpers, and OS primitives.

Covers:
1. Pure-Fermix generic `Vec[T]` (`Vec[i64]`, `Vec[Pair]`) in `std/collections.fmx`:
   - `vec_new`, `vec_with_cap`, `vec_push`, `vec_pop`, `vec_get`, `vec_set`,
     `vec_swap`, `vec_len`, `vec_cap`, `vec_is_empty`, `vec_clear`, `vec_free`.
   - Growth/reallocation beyond initial capacity and `CollectionErr.Empty` /
     `CollectionErr.OutOfBounds`.
2. Pure-Fermix generic `HashMap[K, V]` (`HashMap[i64, i64]`, `HashMap[u64, Pair]`)
   in `std/collections.fmx`:
   - `hashmap_new`, `hashmap_put`, `hashmap_get`, `hashmap_contains`,
     `hashmap_remove`, `hashmap_len`, `hashmap_cap`, `hashmap_is_empty`,
     `hashmap_clear`, `hashmap_free`.
   - Overwrite, tombstone reuse, automatic rehashing, and `CollectionErr.NotFound`.
3. Fallible IO helpers and RAII `FileReader` in `std/io.fmx`:
   - `write_file_res`, `write_file_cstr_res`, `read_file_res`.
   - `file_reader_open`, `file_reader_read_line`, `file_reader_is_eof`,
     `file_reader_close`, and deterministic `Drop`.
   - `IoErr.OpenFailed` on missing file and `IoErr.AlreadyClosed` after close.
   - `read_stdin_line` reading piped stdin.
4. Extended OS primitives in `std/os.fmx`:
   - `time_ns`, `env_get`, `getenv_cstr`, `argc`, `argv`, `exec_cmd`,
     `file_exists`, `mkdir_dir`, `remove_file`, `cwd`, `sleep_ms`.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
        run_cmd as _run,
    )

STD_DIR = ROOT / "std"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


class StdGenericsIoOsTests(unittest.TestCase):
    """End-to-end compilation and execution tests for std P1 additions."""

    cc: str
    c_std: str
    fermix1: Path
    _tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_std_p1_")
        work = Path(cls._tmp.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, work)
        cls.fermix1 = resolve_stage1_compiler(work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _compile_and_run(
        self,
        name: str,
        source: str,
        *,
        stdin_text: str | None = None,
    ) -> str:
        work = Path(self._tmp.name)
        fmx_path = work / f"{name}.fmx"
        c_path = work / f"{name}.c"
        bin_path = work / f"{name}{EXE_SUFFIX}"
        fmx_path.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx_path)])
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        em = _run([str(self.fermix1), "emit", str(fmx_path), str(c_path)])
        self.assertEqual(em.returncode, 0, f"emit failed for {name}:\n{em.stdout}\n{em.stderr}")

        cc_proc = _run(
            [
                self.cc,
                "-pipe",
                self.c_std,
                "-O2",
                "-fwrapv",
                "-Wall",
                "-Wextra",
                "-I",
                str(RUNTIME_DIR),
                str(c_path),
                str(RUNTIME_C),
                "-lpthread",
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(cc_proc.returncode, 0, f"C compile failed for {name}:\n{cc_proc.stdout}\n{cc_proc.stderr}")

        if stdin_text is not None:
            run_proc = subprocess.run(
                [str(bin_path)],
                input=stdin_text,
                text=True,
                capture_output=True,
                check=False,
            )
        else:
            run_proc = _run([str(bin_path)])
        self.assertEqual(
            run_proc.returncode,
            0,
            f"binary exited {run_proc.returncode} for {name}:\nstdout={run_proc.stdout}\nstderr={run_proc.stderr}",
        )
        return run_proc.stdout

    def test_static_io_os_capability_contracts(self) -> None:
        for fname in ("io.fmx", "os.fmx"):
            src = (STD_DIR / fname).read_text(encoding="utf-8")
            pub_fns = [line.strip() for line in src.splitlines() if line.strip().startswith("pub fn ")]
            self.assertTrue(pub_fns, f"Expected pub fn declarations in std/{fname}")
            for line in pub_fns:
                self.assertIn("IO", line, f"Missing explicit IO capability in std/{fname}: {line}")

    def test_generic_vec_and_hashmap(self) -> None:
        collections_path = (STD_DIR / "collections.fmx").as_posix()
        src = f"""module test_std_generic_collections;
import "{collections_path}";

struct Pair {{
    a: i64,
    b: i64,
}}

fn test_vec_i64() -> i64 ! CollectionErr using (Mem) {{
    var v: Vec[i64] = vec_new.[i64]();
    if !vec_is_empty.[i64](v) || vec_len.[i64](v) != 0 {{
        return 1;
    }}
    var empty_err: bool = false;
    let _e: i64 = vec_pop.[i64](inout v) catch err => {{
        match err {{
            CollectionErr.Empty => {{ empty_err = true; }}
            _ => {{}}
        }}
        0
    }};
    if !empty_err {{
        return 2;
    }}

    var i: i64 = 0;
    while i < 20 {{
        vec_push.[i64](inout v, i * 10);
        i += 1;
    }}
    if vec_len.[i64](v) != 20 || vec_cap.[i64](v) < 20 {{
        return 3;
    }}
    let g5: i64 = vec_get.[i64](v, 5)?;
    if g5 != 50 {{
        return 4;
    }}
    let _s: i64 = vec_set.[i64](inout v, 5, 555)?;
    let g5b: i64 = vec_get.[i64](v, 5)?;
    if g5b != 555 {{
        return 5;
    }}
    let _sw: i64 = vec_swap.[i64](inout v, 0, 19)?;
    let g0: i64 = vec_get.[i64](v, 0)?;
    let g19: i64 = vec_get.[i64](v, 19)?;
    if g0 != 190 || g19 != 0 {{
        return 6;
    }}
    var oob_err: bool = false;
    let _o: i64 = vec_get.[i64](v, 99) catch err => {{
        match err {{
            CollectionErr.OutOfBounds => {{ oob_err = true; }}
            _ => {{}}
        }}
        0
    }};
    if !oob_err {{
        return 7;
    }}
    let popped: i64 = vec_pop.[i64](inout v)?;
    if popped != 0 || vec_len.[i64](v) != 19 {{
        return 8;
    }}
    vec_clear.[i64](inout v);
    if !vec_is_empty.[i64](v) {{
        return 9;
    }}
    vec_free.[i64](inout v);
    return 0;
}}

fn test_vec_pair() -> i64 ! CollectionErr using (Mem) {{
    var v: Vec[Pair] = vec_with_cap.[Pair](4);
    vec_push.[Pair](inout v, Pair.{{ a: 1, b: 2 }});
    vec_push.[Pair](inout v, Pair.{{ a: 3, b: 4 }});
    let p: Pair = vec_get.[Pair](v, 1)?;
    if p.a != 3 || p.b != 4 {{
        return 10;
    }}
    vec_free.[Pair](inout v);
    return 0;
}}

fn test_hashmap_i64() -> i64 ! CollectionErr using (Mem) {{
    var m: HashMap[i64, i64] = hashmap_new.[i64, i64]();
    if !hashmap_is_empty.[i64, i64](m) {{
        return 20;
    }}
    var i: i64 = 0;
    while i < 40 {{
        hashmap_put.[i64, i64](inout m, i, i * 3);
        i += 1;
    }}
    if hashmap_len.[i64, i64](m) != 40 || hashmap_cap.[i64, i64](m) < 40 {{
        return 21;
    }}
    hashmap_put.[i64, i64](inout m, 7, 777);
    let v7: i64 = hashmap_get.[i64, i64](m, 7)?;
    if hashmap_len.[i64, i64](m) != 40 || v7 != 777 {{
        return 22;
    }}
    if !hashmap_contains.[i64, i64](m, 15) || hashmap_contains.[i64, i64](m, 999) {{
        return 23;
    }}
    if !hashmap_remove.[i64, i64](inout m, 15) || hashmap_remove.[i64, i64](inout m, 15) {{
        return 24;
    }}
    if hashmap_len.[i64, i64](m) != 39 {{
        return 25;
    }}
    var not_found: bool = false;
    let _nf: i64 = hashmap_get.[i64, i64](m, 15) catch err => {{
        match err {{
            CollectionErr.NotFound => {{ not_found = true; }}
            _ => {{}}
        }}
        0
    }};
    if !not_found {{
        return 26;
    }}
    hashmap_clear.[i64, i64](inout m);
    if !hashmap_is_empty.[i64, i64](m) {{
        return 27;
    }}
    hashmap_free.[i64, i64](inout m);
    return 0;
}}

fn test_hashmap_struct_val() -> i64 ! CollectionErr using (Mem) {{
    var m: HashMap[u64, Pair] = hashmap_new.[u64, Pair]();
    hashmap_put.[u64, Pair](inout m, 42 as u64, Pair.{{ a: 11, b: 22 }});
    let p: Pair = hashmap_get.[u64, Pair](m, 42 as u64)?;
    if p.a != 11 || p.b != 22 {{
        return 30;
    }}
    hashmap_free.[u64, Pair](inout m);
    return 0;
}}

fn run_all() -> i64 ! CollectionErr using (Mem) {{
    let r1: i64 = test_vec_i64()?;
    if r1 != 0 {{ return r1; }}
    let r2: i64 = test_vec_pair()?;
    if r2 != 0 {{ return r2; }}
    let r3: i64 = test_hashmap_i64()?;
    if r3 != 0 {{ return r3; }}
    let r4: i64 = test_hashmap_struct_val()?;
    return r4;
}}

fn main() -> i32 using (Mem) {{
    let rc: i64 = run_all() catch _e => 99;
    return rc as i32;
}}
"""
        self._compile_and_run("std_generic_collections", src)

    def test_fallible_io_and_file_reader(self) -> None:
        io_path = (STD_DIR / "io.fmx").as_posix()
        work = Path(self._tmp.name)
        sample_file = (work / "sample_lines.txt").as_posix()
        missing_file = (work / "does_not_exist.txt").as_posix()
        roundtrip_file = (work / "roundtrip.txt").as_posix()

        src = f"""module test_std_io_reader;
import "{io_path}";

fn run_io() -> i64 ! IoErr using (IO, FFI) {{
    var content: SafeString = string_from_cstr("alpha\\n\\ngamma");
    let wn: usize = write_file_res("{sample_file}", inout content)?;
    if wn != 12 {{
        return 1;
    }}
    var read_back: SafeString = read_file_res("{sample_file}")?;
    if !string_eq(inout read_back, inout content) {{
        return 2;
    }}

    let cwn: usize = write_file_cstr_res("{roundtrip_file}", "hello", 5)?;
    if cwn != 5 {{
        return 3;
    }}
    var rt: SafeString = read_file_res("{roundtrip_file}")?;
    var expected_rt: SafeString = string_from_cstr("hello");
    if !string_eq(inout rt, inout expected_rt) {{
        return 4;
    }}

    // Missing file returns IoErr.OpenFailed
    var missing_err: bool = false;
    let _miss: SafeString = read_file_res("{missing_file}") catch e => {{
        match e {{
            IoErr.OpenFailed => {{ missing_err = true; }}
            _ => {{}}
        }}
        string_new()
    }};
    if !missing_err {{
        return 5;
    }}

    // Line-by-line FileReader
    var r: FileReader = file_reader_open("{sample_file}")?;
    var eof: bool = false;
    var l1: SafeString = file_reader_read_line(inout r, inout eof)?;
    var exp1: SafeString = string_from_cstr("alpha");
    if eof || !string_eq(inout l1, inout exp1) {{
        return 6;
    }}
    var l2: SafeString = file_reader_read_line(inout r, inout eof)?;
    if eof || string_len(inout l2) != 0 {{
        return 7;
    }}
    var l3: SafeString = file_reader_read_line(inout r, inout eof)?;
    var exp3: SafeString = string_from_cstr("gamma");
    if eof || !string_eq(inout l3, inout exp3) {{
        return 8;
    }}
    let _l4: SafeString = file_reader_read_line(inout r, inout eof)?;
    if !eof || !file_reader_is_eof(inout r) {{
        return 9;
    }}
    let closed_ok: bool = file_reader_close(inout r)?;
    if !closed_ok {{
        return 10;
    }}
    var closed_err: bool = false;
    let _after: SafeString = file_reader_read_line(inout r, inout eof) catch e => {{
        match e {{
            IoErr.AlreadyClosed => {{ closed_err = true; }}
            _ => {{}}
        }}
        string_new()
    }};
    if !closed_err {{
        return 11;
    }}

    // Stdin helper
    var s_eof: bool = false;
    var in_line: SafeString = read_stdin_line(inout s_eof);
    var exp_in: SafeString = string_from_cstr("stdin-ok");
    if s_eof || !string_eq(inout in_line, inout exp_in) {{
        return 12;
    }}
    return 0;
}}

fn main() -> i32 using (IO, FFI) {{
    let rc: i64 = run_io() catch _e => 99;
    return rc as i32;
}}
"""
        self._compile_and_run("std_io_reader", src, stdin_text="stdin-ok\n")

    def test_os_primitives(self) -> None:
        os_path = (STD_DIR / "os.fmx").as_posix()
        io_path = (STD_DIR / "io.fmx").as_posix()
        work = Path(self._tmp.name)
        tmp_dir = (work / "os_sub_dir").as_posix()
        tmp_file = (work / "os_sub_dir" / "probe.txt").as_posix()

        src = f"""module test_std_os_primitives;
import "{os_path}";
import "{io_path}";

fn run_os() -> i64 using (IO, FFI) {{
    let t0: u64 = time_ns();
    sleep_ms(1);
    let t1: u64 = time_ns();
    if t1 < t0 {{
        return 1;
    }}

    var cwd_ok: bool = false;
    var dir_s: SafeString = cwd(inout cwd_ok);
    if !cwd_ok || string_len(inout dir_s) == 0 {{
        return 2;
    }}

    if file_exists("{tmp_dir}") {{
        return 3;
    }}
    if !mkdir_dir("{tmp_dir}") {{
        return 4;
    }}
    if !file_exists("{tmp_dir}") {{
        return 5;
    }}

    var content: SafeString = string_from_cstr("ok");
    let _ok: bool = write_file("{tmp_file}", inout content);
    if !file_exists("{tmp_file}") {{
        return 6;
    }}
    if !remove_file("{tmp_file}") {{
        return 7;
    }}
    if file_exists("{tmp_file}") {{
        return 8;
    }}
    if !remove_file("{tmp_dir}") {{
        return 9;
    }}

    let rc: i32 = exec_cmd("true");
    if rc != 0 {{
        return 10;
    }}
    let _ac: i64 = argc();
    let _av: str = argv(0);
    let _g: str = getenv_cstr("FERMIX_NONEXISTENT_ENV_VAR_XYZ");
    return 0;
}}

fn main() -> i32 using (IO, FFI) {{
    return run_os() as i32;
}}
"""
        self._compile_and_run("std_os_primitives", src)

    def test_os_exit_process(self) -> None:
        os_path = (STD_DIR / "os.fmx").as_posix()
        src = f"""module test_std_os_exit;
import "{os_path}";

fn main() -> i32 using (IO, FFI) {{
    exit_process(0);
    return 1;
}}
"""
        self._compile_and_run("std_os_exit", src)


if __name__ == "__main__":
    unittest.main()
