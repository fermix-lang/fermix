"""End-to-end contract tests for Fermix std modules (`std/slice.fmx`, `std/collections.fmx`, `std/io.fmx`, `std/os.fmx`, `std/sync.fmx`)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_DIR = ROOT / "runtime"
RUNTIME_C = RUNTIME_DIR / "fermix_std.c"
STD_DIR = ROOT / "std"


def _find_cc() -> str:
    for cand in (os.environ.get("CC"), "gcc", "clang", "cc"):
        if cand:
            resolved = shutil.which(cand)
            if resolved:
                return resolved
    raise RuntimeError("No C compiler found on PATH")


def _run(cmd: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _c_std_flag(cc: str, work: Path) -> str:
    probe = work / "std_probe.c"
    probe.write_text("int main(void) { return 0; }\n", encoding="utf-8")
    for flag in ("-std=c23", "-std=c2x"):
        if _run([cc, flag, str(probe), "-o", str(work / "std_probe")]).returncode == 0:
            return flag
    raise RuntimeError(f"Compiler {cc} supports neither -std=c23 nor -std=c2x")


def _sanitizer_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    if extra:
        env.update(extra)
    return env


class StdLibraryTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_std_lib_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = _find_cc()
        cls.c_std = _c_std_flag(cls.cc, cls.work)
        override = os.environ.get("FERMIX_STAGE1_BIN") or os.environ.get("FERMIX1_BIN")
        if override:
            cls.fermix1 = Path(override)
            if not cls.fermix1.is_file():
                raise RuntimeError(f"Configured Stage-1 compiler not found: {cls.fermix1}")
        else:
            out = cls.work / "fermix1"
            proc = _run(
                [
                    cls.cc,
                    cls.c_std,
                    "-O2",
                    f"-I{RUNTIME_DIR}",
                    str(SEED_C),
                    str(RUNTIME_C),
                    *([] if os.name == "nt" else ["-pthread"]),
                    "-o",
                    str(out),
                ]
            )
            if proc.returncode != 0:
                raise RuntimeError(f"Failed to compile seed compiler:\n{proc.stdout}\n{proc.stderr}")
            cls.fermix1 = out

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _check_source(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(source, encoding="utf-8")
        return _run([str(self.fermix1), "check", str(fmx)])

    def _compile_and_run_sanitized(
        self,
        name: str,
        source: str,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        fmx = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        bin_path = self.work / f"{name}_asan"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", str(fmx), str(c_path)])
        self.assertEqual(emit.returncode, 0, f"emit failed for {name}:\n{emit.stdout}\n{emit.stderr}")

        cc = _run(
            [
                self.cc,
                self.c_std,
                "-O1",
                "-g",
                "-fwrapv",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(cc.returncode, 0, f"C23 compile failed for {name}:\n{cc.stdout}\n{cc.stderr}")

        return _run([str(bin_path)], env=_sanitizer_env(extra_env))

    def test_all_std_modules_check_and_have_no_legacy_let_params(self) -> None:
        legacy_let_param = re.compile(r"(\(|,\s*)let\s+")
        for fname in ("slice.fmx", "collections.fmx", "io.fmx", "os.fmx", "sync.fmx", "prelude.fmx"):
            path = STD_DIR / fname
            self.assertTrue(path.is_file(), f"Missing std module: {path}")
            src = path.read_text(encoding="utf-8")
            stripped = "\n".join(line.split("//", 1)[0] for line in src.splitlines())
            self.assertIsNone(
                legacy_let_param.search(stripped),
                f"Legacy `let` parameter modifier found in {path}",
            )
            chk = _run([str(self.fermix1), "check", str(path)])
            self.assertEqual(
                chk.returncode,
                0,
                f"fermix1 check failed on {path}:\n{chk.stdout}\n{chk.stderr}",
            )

        # Every public function in std/io.fmx and std/os.fmx must declare explicit IO capability.
        for fname in ("io.fmx", "os.fmx"):
            src = (STD_DIR / fname).read_text(encoding="utf-8")
            pub_fns = [line.strip() for line in src.splitlines() if line.strip().startswith("pub fn ")]
            self.assertTrue(pub_fns, f"Expected pub fn declarations in std/{fname}")
            for line in pub_fns:
                self.assertIn("IO", line, f"Missing explicit IO capability in std/{fname}: {line}")

        # std/slice.fmx must be pure freestanding Fermix (zero raw/extern "C").
        slice_src = (STD_DIR / "slice.fmx").read_text(encoding="utf-8")
        slice_code = "\n".join(line.split("//", 1)[0] for line in slice_src.splitlines())
        self.assertNotIn('extern "C"', slice_code)
        self.assertNotIn("raw(", slice_code)
        slice_c = self.work / "slice_freestanding.c"
        slice_o = self.work / "slice_freestanding.o"
        emit_fs = _run([str(self.fermix1), "emit", "--freestanding", str(STD_DIR / "slice.fmx"), str(slice_c)])
        self.assertEqual(emit_fs.returncode, 0, f"freestanding emit failed for std/slice.fmx:\n{emit_fs.stdout}\n{emit_fs.stderr}")
        cc_fs = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                "-ffreestanding",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(slice_c),
                "-o",
                str(slice_o),
            ]
        )
        self.assertEqual(cc_fs.returncode, 0, f"freestanding C23 compile failed for std/slice.fmx:\n{cc_fs.stdout}\n{cc_fs.stderr}")

    def test_collections_raii_wrappers_asan_ubsan_zero_leaks(self) -> None:
        src = """module test_collections_e2e;
import "__COLLECTIONS_PATH__";

fn test_safe_string() -> i64 using (FFI) {
    var s1: SafeString = string_new();
    string_push_cstr(inout s1, "fermix-");
    string_push_i64(inout s1, 248);

    var s2: SafeString = string_from_cstr("fermix-248");
    var s3: SafeString = string_from_cstr("fermix-999");

    if string_len(inout s1) != 10 {
        return 1;
    }
    if !string_eq(inout s1, inout s2) {
        return 2;
    }
    if string_eq(inout s1, inout s3) {
        return 3;
    }
    if !string_contains(inout s1, "248") {
        return 4;
    }
    if string_contains(inout s1, "xyz") {
        return 5;
    }
    if !string_contains(inout s1, "") {
        return 6;
    }
    let _cstr: str = string_as_cstr(inout s1);
    return 0;
}

fn test_vec_i64() -> i64 using (FFI) {
    var v: VecI64 = vec_i64_with_capacity(8);
    if vec_i64_len(inout v) != 0 || vec_i64_cap(inout v) < 8 {
        return 10;
    }
    var i: i64 = 0;
    while i < 20 {
        vec_i64_push(inout v, i * 10);
        i += 1;
    }
    if vec_i64_len(inout v) != 20 || vec_i64_cap(inout v) < 20 {
        return 11;
    }
    if vec_i64_get(inout v, 7) != 70 {
        return 12;
    }
    vec_i64_set(inout v, 7, 777);
    if vec_i64_get(inout v, 7) != 777 {
        return 13;
    }
    let last: i64 = vec_i64_pop(inout v);
    if last != 190 || vec_i64_len(inout v) != 19 {
        return 14;
    }
    var v2: VecI64 = vec_i64_new();
    vec_i64_push(inout v2, -42);
    if vec_i64_pop(inout v2) != -42 {
        return 15;
    }
    return 0;
}

fn test_vec_f64() -> i64 using (FFI) {
    var v: VecF64 = vec_f64_with_capacity(4);
    if vec_f64_len(inout v) != 0 || vec_f64_cap(inout v) < 4 {
        return 20;
    }
    vec_f64_push(inout v, 1.5);
    vec_f64_push(inout v, 2.25);
    vec_f64_push(inout v, 3.75);
    vec_f64_push(inout v, 4.5);
    vec_f64_push(inout v, 5.0);
    if vec_f64_len(inout v) != 5 || vec_f64_cap(inout v) < 5 {
        return 21;
    }
    if vec_f64_get(inout v, 1) != 2.25 {
        return 22;
    }
    vec_f64_set(inout v, 1, 9.5);
    if vec_f64_get(inout v, 1) != 9.5 {
        return 23;
    }
    let last: f64 = vec_f64_pop(inout v);
    if last != 5.0 || vec_f64_len(inout v) != 4 {
        return 24;
    }
    var v2: VecF64 = vec_f64_new();
    vec_f64_push(inout v2, 0.5);
    if vec_f64_pop(inout v2) != 0.5 {
        return 25;
    }
    return 0;
}

fn test_hashmap_i64() -> i64 using (FFI) {
    var m: HashMapI64 = hashmap_i64_new();
    if hashmap_i64_len(inout m) != 0 {
        return 30;
    }
    var k: i64 = 0;
    while k < 40 {
        let inserted: bool = hashmap_i64_insert(inout m, k, k * k + 1);
        if !inserted {
            return 31;
        }
        k += 1;
    }
    if hashmap_i64_len(inout m) != 40 || hashmap_i64_cap(inout m) < 40 {
        return 32;
    }
    // Overwrite existing key returns false
    if hashmap_i64_insert(inout m, 10, 9999) {
        return 33;
    }
    var out_val: i64 = 0;
    if !hashmap_i64_get(inout m, 10, inout out_val) || out_val != 9999 {
        return 34;
    }
    if !hashmap_i64_contains(inout m, 39) || hashmap_i64_contains(inout m, 999) {
        return 35;
    }
    if !hashmap_i64_remove(inout m, 10) || hashmap_i64_remove(inout m, 10) {
        return 36;
    }
    if hashmap_i64_len(inout m) != 39 {
        return 37;
    }
    if hashmap_i64_get(inout m, 10, inout out_val) {
        return 38;
    }
    return 0;
}

fn test_arena_and_compaction() -> i64 using (Mem, FFI) {
    var a: Arena = arena_new();
    let h0: FermixHandle = arena_alloc(inout a, 100);
    let h1: FermixHandle = arena_alloc(inout a, 200);
    let h2: FermixHandle = arena_alloc(inout a, 300);
    let h3: FermixHandle = arena_alloc(inout a, 400);

    if arena_live_count(inout a) != 4 || arena_capacity(inout a) < 4 {
        return 40;
    }
    var val: i64 = 0;
    if !arena_get(inout a, h1, inout val) || val != 200 {
        return 41;
    }
    if !arena_set(inout a, h1, 222) {
        return 42;
    }
    if !arena_get(inout a, h1, inout val) || val != 222 {
        return 43;
    }

    // Remove h1 and verify generational invalidation
    if !arena_remove(inout a, h1) {
        return 44;
    }
    if arena_remove(inout a, h1) || arena_get(inout a, h1, inout val) || arena_set(inout a, h1, 999) {
        return 45;
    }
    // Reallocating reuses slot with bumped generation; old h1 stays invalid
    let h1_new: FermixHandle = arena_alloc(inout a, 555);
    if handle_eq(h1, h1_new) {
        return 46;
    }
    if arena_get(inout a, h1, inout val) {
        return 47;
    }
    if !arena_get(inout a, h1_new, inout val) || val != 555 {
        return 48;
    }

    // Remove h0 and h2, then compact
    if !arena_remove(inout a, h0) || !arena_remove(inout a, h2) {
        return 49;
    }
    var comp: ArenaCompaction = arena_compact(inout a);
    if arena_compaction_count(inout comp) != 2 {
        return 50;
    }
    if arena_compaction_new_capacity(inout comp) != 2 || arena_compaction_old_capacity(inout comp) < 4 {
        return 51;
    }
    if arena_compaction_reclaimed_slots(inout comp) == 0 {
        return 52;
    }

    // Pre-compaction handles must be invalidated
    if arena_get(inout a, h1_new, inout val) || arena_get(inout a, h3, inout val) {
        return 53;
    }

    // Remapped handles resolve to the preserved values
    var r1: FermixHandle = FermixHandle.{ index: 0, gen: 0 };
    var r3: FermixHandle = FermixHandle.{ index: 0, gen: 0 };
    if !arena_compaction_remap(inout comp, h1_new, inout r1) {
        return 54;
    }
    if !arena_compaction_remap(inout comp, h3, inout r3) {
        return 55;
    }
    if !arena_get(inout a, r1, inout val) || val != 555 {
        return 56;
    }
    if !arena_get(inout a, r3, inout val) || val != 400 {
        return 57;
    }
    return 0;
}

fn write_slice_helper(inout b: UninitBuf, s: [u8]) -> bool using (Mem, FFI) {
    return uninit_buf_write_slice(inout b, s);
}

fn test_uninit_buf() -> i64 using (Mem, FFI) {
    var b: UninitBuf = uninit_buf_alloc_uninit(6);
    if uninit_buf_cap(inout b) != 6 || uninit_buf_len_init(inout b) != 0 {
        return 60;
    }
    if !uninit_buf_write_byte(inout b, 65) {
        return 61;
    }
    var payload: [u8; 4] = [66, 67, 68, 69];
    if !write_slice_helper(inout b, payload[0..4]) {
        return 62;
    }
    if uninit_buf_len_init(inout b) != 5 {
        return 63;
    }
    if uninit_buf_read_byte(inout b, 0) != 65 || uninit_buf_read_byte(inout b, 4) != 69 {
        return 64;
    }
    // Exceeding capacity must fail cleanly without overflow
    if write_slice_helper(inout b, payload[0..2]) {
        return 65;
    }
    uninit_buf_reset(inout b);
    if uninit_buf_len_init(inout b) != 0 || uninit_buf_cap(inout b) != 6 {
        return 66;
    }
    if !uninit_buf_write_byte(inout b, 90) || uninit_buf_read_byte(inout b, 0) != 90 {
        return 67;
    }
    return 0;
}

fn main() -> i32 using (Mem, FFI, IO) {
    let r1: i64 = test_safe_string();
    let r2: i64 = test_vec_i64();
    let r3: i64 = test_vec_f64();
    let r4: i64 = test_hashmap_i64();
    let r5: i64 = test_arena_and_compaction();
    let r6: i64 = test_uninit_buf();
    if r1 != 0 || r2 != 0 || r3 != 0 || r4 != 0 || r5 != 0 || r6 != 0 {
        @print("FAIL");
        @print(r1);
        @print(r2);
        @print(r3);
        @print(r4);
        @print(r5);
        @print(r6);
        return 1;
    }
    @print("COLLECTIONS_RAII_OK");
    return 0;
}
""".replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx"))

        # Ensure user test code contains zero raw(FFI) or manual fermix_*_free calls
        self.assertNotIn("raw(FFI)", src)
        self.assertNotIn("extern \"C\"", src)
        self.assertNotIn("_free(", src)

        run = self._compile_and_run_sanitized("test_collections_e2e", src)
        self.assertEqual(
            run.returncode,
            0,
            f"ASan+UBSan collections run failed:\n{run.stdout}\n{run.stderr}",
        )
        self.assertIn("COLLECTIONS_RAII_OK", run.stdout)

    def test_io_and_os_raii_wrappers_asan_ubsan_zero_leaks(self) -> None:
        tmp_file = self.work / "io_roundtrip.txt"
        missing_file = self.work / "does_not_exist_248.txt"

        src = """module test_io_os_e2e;
import "__COLLECTIONS_PATH__";
import "__IO_PATH__";
import "__OS_PATH__";

fn main() -> i32 using (IO, FFI) {
    var msg: SafeString = string_from_cstr("hello fermix std ");
    string_push_i64(inout msg, 248);

    if !write_file("__TMP_FILE__", inout msg) {
        return 1;
    }

    var ok: bool = false;
    var loaded: SafeString = read_file("__TMP_FILE__", inout ok);
    if !ok || !string_eq(inout msg, inout loaded) {
        return 2;
    }

    var missing_ok: bool = true;
    var missing_str: SafeString = read_file("__MISSING_FILE__", inout missing_ok);
    if missing_ok || string_len(inout missing_str) != 0 {
        return 3;
    }

    println_str(inout loaded);
    println_i64(248);
    println_f64(3.5);

    let t1: u64 = time_ns();
    let t2: u64 = time_ns();
    if t1 == 0 || t2 < t1 {
        return 4;
    }

    var env_found: bool = false;
    var env_val: SafeString = env_get("FERMIX_TEST_248_VAR", inout env_found);
    var expected_env: SafeString = string_from_cstr("ok-248");
    if !env_found || !string_eq(inout env_val, inout expected_env) {
        return 5;
    }

    var absent_found: bool = true;
    var absent_val: SafeString = env_get("FERMIX_TEST_248_ABSENT_XYZ", inout absent_found);
    if absent_found || string_len(inout absent_val) != 0 {
        return 6;
    }

    return 0;
}
"""
        src = (
            src.replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx"))
            .replace("__IO_PATH__", str(STD_DIR / "io.fmx"))
            .replace("__OS_PATH__", str(STD_DIR / "os.fmx"))
            .replace("__TMP_FILE__", str(tmp_file))
            .replace("__MISSING_FILE__", str(missing_file))
        )

        self.assertNotIn("raw(FFI)", src)
        self.assertNotIn("extern \"C\"", src)
        self.assertNotIn("_free(", src)

        run = self._compile_and_run_sanitized(
            "test_io_os_e2e",
            src,
            extra_env={"FERMIX_TEST_248_VAR": "ok-248"},
        )
        self.assertEqual(
            run.returncode,
            0,
            f"ASan+UBSan io/os run failed:\n{run.stdout}\n{run.stderr}",
        )
        self.assertIn("hello fermix std 248", run.stdout)
        self.assertIn("248", run.stdout)
        self.assertIn("3.5", run.stdout)
        self.assertEqual(tmp_file.read_text(encoding="utf-8"), "hello fermix std 248")

    def test_slice_views_and_combinators_asan_ubsan(self) -> None:
        src = """module test_slice_e2e;
import "__SLICE_PATH__";

fn test_spans_and_cursors() -> i64 {
    let base: SliceSpan = span_new(2, 10);
    if span_end(base) != 12 || span_is_empty(base) || !span_contains(base, 2) || span_contains(base, 12) {
        return 1;
    }
    let sub: SliceSpan = span_subspan(base, 3, 4);
    if sub.start != 5 || sub.len != 4 {
        return 2;
    }
    let hd: SliceSpan = span_head(sub, 2);
    let tl: SliceSpan = span_tail(sub, 2);
    if hd.start != 5 || hd.len != 2 || tl.start != 7 || tl.len != 2 {
        return 3;
    }
    var oob_caught: bool = false;
    let _bad: SliceSpan = span_try_subspan(base, 8, 5) catch _e => {
        oob_caught = true;
        SliceSpan.{ start: 0, len: 0 }
    };
    if !oob_caught {
        return 4;
    }

    let data: [u8; 7] = [1, 2, 3, 4, 5, 6, 7];
    let view: [u8] = data[..];
    if windows_count(view.len, 3) != 5 {
        return 5;
    }
    var wit: WindowIter = windows_new(view.len, 3);
    var win_sum: u32 = 0;
    var win_n: usize = 0;
    while windows_has_next(wit) {
        let sp: SliceSpan = windows_next(inout wit) catch _e => SliceSpan.{ start: 0, len: 0 };
        let w: [u8] = view[sp.start..sp.start + sp.len];
        win_sum += (w[0] as u32) + (w[1] as u32) + (w[2] as u32);
        win_n += 1;
    }
    // Windows: [1,2,3]=6, [2,3,4]=9, [3,4,5]=12, [4,5,6]=15, [5,6,7]=18 => sum = 60
    if win_n != 5 || win_sum != 60 {
        return 6;
    }

    if chunks_count(view.len, 3) != 3 || chunks_exact_count(view.len, 3) != 2 {
        return 7;
    }
    var cit: ChunkIter = chunks_new(view.len, 3);
    var exact_total: u32 = 0;
    while chunks_has_exact_next(cit) {
        let sp: SliceSpan = chunks_next_exact(inout cit) catch _e => SliceSpan.{ start: 0, len: 0 };
        let c: [u8] = view[sp.start..sp.start + sp.len];
        exact_total += (c[0] as u32) + (c[1] as u32) + (c[2] as u32);
    }
    let rem: SliceSpan = chunks_remainder(cit);
    if exact_total != 21 || rem.start != 6 || rem.len != 1 || view[rem.start] != 7 {
        return 8;
    }
    return 0;
}

fn test_byte_slices_and_endian() -> i64 {
    let msg: [u8; 8] = [102, 101, 114, 109, 105, 120, 45, 49]; // "fermix-1"
    let pfx: [u8; 3] = [102, 101, 114];
    let sfx: [u8; 2] = [45, 49];
    let mid: [u8; 3] = [109, 105, 120];
    let bad: [u8; 2] = [120, 121];

    if !slice_u8_starts_with(msg, pfx) || !slice_u8_ends_with(msg, sfx) {
        return 10;
    }
    if !slice_u8_contains(msg, mid) || slice_u8_contains(msg, bad) {
        return 11;
    }
    if slice_u8_find_byte(msg, 45) != 6 || slice_u8_find_byte(msg, 99) != -1 {
        return 12;
    }
    if slice_u8_count_byte(msg, 101) != 1 {
        return 13;
    }

    var buf: [u8; 16] = [0; 16];
    let filled: usize = slice_u8_fill_range(inout buf, 0, 16, 0xAA) catch _e => 0;
    if filled != 16 || buf[0] != 0xAA || buf[15] != 0xAA {
        return 14;
    }
    let copied: usize = slice_u8_copy_range(inout buf, 4, msg, 0, 8) catch _e => 0;
    if copied != 8 || !slice_u8_eq(buf[4..12], msg) {
        return 15;
    }

    slice_u8_write_u32_le(inout buf, 0, 0x11223344);
    slice_u8_write_u32_be(inout buf, 4, 0x55667788);
    slice_u8_write_u64_le(inout buf, 8, 0x0102030405060708);
    if slice_u8_read_u32_le(buf, 0) != 0x11223344 || slice_u8_read_u32_be(buf, 4) != 0x55667788 {
        return 16;
    }
    if slice_u8_read_u64_le(buf, 8) != 0x0102030405060708 {
        return 17;
    }
    slice_u8_write_u64_be(inout buf, 8, 0x0807060504030201);
    if slice_u8_read_u64_be(buf, 8) != 0x0807060504030201 {
        return 18;
    }

    let raw_bytes: [u8; 5] = [0x10, 0x01, 0x20, 0x02, 0x33];
    var xors: [u8; 3] = [0; 3];
    let n_chunks: usize = slice_u8_chunk_xor(raw_bytes, 2, inout xors) catch _e => 0;
    if n_chunks != 3 || xors[0] != 0x11 || xors[1] != 0x22 || xors[2] != 0x33 {
        return 19;
    }
    return 0;
}

fn test_numeric_reductions() -> i64 {
    let vals: [i64; 6] = [10, 20, 30, 40, 50, 60];
    if slice_i64_sum(vals) != 210 {
        return 20;
    }
    let mn: i64 = slice_i64_min(vals) catch _e => -1;
    let mx: i64 = slice_i64_max(vals) catch _e => -1;
    if mn != 10 || mx != 60 {
        return 21;
    }

    var wsums: [i64; 4] = [0; 4];
    let nw: usize = slice_i64_window_sums(vals, 3, inout wsums) catch _e => 0;
    if nw != 4 || wsums[0] != 60 || wsums[1] != 90 || wsums[2] != 120 || wsums[3] != 150 {
        return 22;
    }

    var csums: [i64; 3] = [0; 3];
    let nc: usize = slice_i64_chunk_sums(vals, 2, inout csums) catch _e => 0;
    if nc != 3 || csums[0] != 30 || csums[1] != 70 || csums[2] != 110 {
        return 23;
    }

    let fa: [f64; 4] = [2.0, 4.0, 6.0, 8.0];
    let fb: [f64; 4] = [1.0, 0.5, 0.5, 0.25];
    let dp: f64 = slice_f64_dot(fa, fb) catch _e => -1.0;
    if slice_f64_sum(fa) != 20.0 || dp != 9.0 {
        return 24;
    }
    var means: [f64; 3] = [0.0; 3];
    let nm: usize = slice_f64_window_means(fa, 2, inout means) catch _e => 0;
    if nm != 3 || means[0] != 3.0 || means[1] != 5.0 || means[2] != 7.0 {
        return 25;
    }

    // Typed error check: LengthMismatch on mismatched slices
    let short_b: [f64; 2] = [1.0, 2.0];
    var mismatch_caught: bool = false;
    let _bad_dot: f64 = slice_f64_dot(fa, short_b) catch _e => {
        mismatch_caught = true;
        0.0
    };
    if !mismatch_caught {
        return 26;
    }
    return 0;
}

fn main() -> i32 using (IO) {
    let r1: i64 = test_spans_and_cursors();
    let r2: i64 = test_byte_slices_and_endian();
    let r3: i64 = test_numeric_reductions();
    if r1 != 0 || r2 != 0 || r3 != 0 {
        @print("SLICE_FAIL");
        @print(r1);
        @print(r2);
        @print(r3);
        return 1;
    }
    @print("SLICE_VIEWS_OK");
    return 0;
}
""".replace("__SLICE_PATH__", str(STD_DIR / "slice.fmx"))

        self.assertNotIn("raw(FFI)", src)
        self.assertNotIn('extern "C"', src)
        self.assertNotIn("_free(", src)

        run = self._compile_and_run_sanitized("test_slice_e2e", src)
        self.assertEqual(
            run.returncode,
            0,
            f"ASan+UBSan slice views run failed:\n{run.stdout}\n{run.stderr}",
        )
        self.assertIn("SLICE_VIEWS_OK", run.stdout)

    def test_formatted_output_and_file_writer_asan_ubsan_zero_leaks(self) -> None:
        report_file = self.work / "fmt_report.txt"
        stream_file = self.work / "stream_writer.txt"
        drop_file = self.work / "drop_flush.txt"
        bytes_file = self.work / "raw_bytes.bin"
        nul_checked_file = self.work / "nul_checked.bin"
        nul_fmt_file = self.work / "nul_fmt.bin"
        nul_stream_file = self.work / "nul_stream.bin"
        bad_dir_file = self.work / "nonexistent_dir_286" / "out.txt"

        src = """module test_fmt_io_e2e;
import "__COLLECTIONS_PATH__";
import "__IO_PATH__";

fn write_and_drop_scope(path: str) -> usize ! IoErr using (IO, FFI) {
    var w: FileWriter = file_writer_create(path)?;
    let n1: usize = file_write_line(inout w, "auto-flushed-on-drop")?;
    let n2: usize = file_write_i64(inout w, -42)?;
    let n3: usize = file_write_str(inout w, ",")?;
    let n4: usize = file_write_f64_fixed(inout w, 3.14159, 2)?;
    // Leave scope without calling file_close: RAII Drop must flush and close cleanly.
    return n1 + n2 + n3 + n4;
}

fn run_suite() -> i64 ! IoErr using (IO, Mem, FFI) {
    // 1. FmtBuf formatting: str, i64, u64, f64, f64_fixed, bool, bytes, kv
    var buf: FmtBuf = fmt_new();
    fmt_kv_str(inout buf, "lang", "fermix");
    fmt_kv_i64(inout buf, "count", -12345);
    fmt_str(inout buf, "u64=");
    fmt_u64(inout buf, 9000000000);
    fmt_str(inout buf, " ok=");
    fmt_bool(inout buf, true);
    fmt_str(inout buf, " pi=");
    fmt_f64_fixed(inout buf, 3.1415926, 3);
    fmt_str(inout buf, " tag=");
    let tag_bytes: [u8; 3] = [65, 66, 67];
    fmt_bytes(inout buf, tag_bytes);
    fmt_nl(inout buf);

    let written_report: usize = fmt_write_file(inout buf, "__REPORT_FILE__")?;
    if written_report == 0 || fmt_len(inout buf) != written_report {
        return 1;
    }

    // Flush formatted buffer to stdout (clears buffer after flush)
    let flushed_stdout: usize = fmt_flush_stdout(inout buf)?;
    if flushed_stdout != written_report || fmt_len(inout buf) != 0 {
        return 2;
    }

    // Append a second line via fmt_append_file
    fmt_kv_f64(inout buf, "ratio", 0.5, 2);
    let _appended: usize = fmt_append_file(inout buf, "__REPORT_FILE__")?;

    // 2. FileWriter streaming + auto-flush (> 4096 bytes) + explicit close + AlreadyClosed error
    var fw: FileWriter = file_writer_create("__STREAM_FILE__")?;
    let _h: usize = file_write_line(inout fw, "header:v1")?;
    var i: i64 = 0;
    while i < 200 {
        let _s1: usize = file_write_str(inout fw, "row=")?;
        let _s2: usize = file_write_i64(inout fw, i)?;
        let _s3: usize = file_write_str(inout fw, " val=")?;
        let _s4: usize = file_write_f64_fixed(inout fw, 1.25, 2)?;
        let _s5: usize = file_write_line(inout fw, "")?;
        i += 1;
    }
    let _fl: usize = file_flush(inout fw)?;
    let closed_ok: bool = file_close(inout fw)?;
    if !closed_ok {
        return 3;
    }

    // Writing after explicit close must return typed IoErr.AlreadyClosed
    var closed_err_seen: bool = false;
    let _after_close: usize = file_write_str(inout fw, "nope") catch e => {
        match e {
            IoErr.AlreadyClosed => { closed_err_seen = true; }
            _ => {}
        }
        0
    };
    if !closed_err_seen {
        return 4;
    }

    // 3. RAII Drop auto-flush & close
    let drop_n: usize = write_and_drop_scope("__DROP_FILE__")?;
    if drop_n == 0 {
        return 5;
    }

    // 4. Raw bytes file helper
    let raw_payload: [u8; 4] = [70, 77, 88, 33]; // "FMX!"
    let raw_n: usize = write_bytes_file("__BYTES_FILE__", raw_payload)?;
    if raw_n != 4 {
        return 6;
    }

    // 5. Typed error checks: InvalidPath and OpenFailed
    var invalid_path_seen: bool = false;
    let _bad1: usize = write_bytes_file("", raw_payload) catch e => {
        match e {
            IoErr.InvalidPath => { invalid_path_seen = true; }
            _ => {}
        }
        0
    };
    if !invalid_path_seen {
        return 7;
    }

    var open_failed_seen: bool = false;
    let _bad2: usize = write_bytes_file("__BAD_DIR_FILE__", raw_payload) catch e => {
        match e {
            IoErr.OpenFailed => { open_failed_seen = true; }
            _ => {}
        }
        0
    };
    if !open_failed_seen {
        return 8;
    }

    // 6. Embedded NUL payloads must keep explicit length across fmt/string/file writers
    var nul_buf: FmtBuf = fmt_new();
    fmt_str(inout nul_buf, "A");
    fmt_char(inout nul_buf, 0);
    fmt_str(inout nul_buf, "B");
    var nul_s: SafeString = fmt_to_string(inout nul_buf);
    if string_len(inout nul_s) != 3 {
        return 9;
    }
    var nul_roundtrip: FmtBuf = fmt_new();
    fmt_safe_str(inout nul_roundtrip, inout nul_s);
    var nul_round_s: SafeString = fmt_to_string(inout nul_roundtrip);
    if string_len(inout nul_round_s) != 3 || !string_eq(inout nul_s, inout nul_round_s) {
        return 10;
    }
    let nul_checked_n: usize = write_file_checked("__NUL_CHECKED_FILE__", inout nul_s)?;
    if nul_checked_n != 3 {
        return 11;
    }
    let nul_fmt_n: usize = fmt_write_file(inout nul_buf, "__NUL_FMT_FILE__")?;
    if nul_fmt_n != 3 {
        return 12;
    }
    var nul_fw: FileWriter = file_writer_create("__NUL_STREAM_FILE__")?;
    let nul_stream_n: usize = file_write_fmt(inout nul_fw, inout nul_buf)?;
    let _nul_closed: bool = file_close(inout nul_fw)?;
    if nul_stream_n != 3 {
        return 13;
    }

    let _p: usize = println_cstr("FMT_IO_E2E_OK")?;
    return 0;
}

fn main() -> i32 using (IO, Mem, FFI) {
    let rc: i64 = run_suite() catch _e => 99;
    if rc != 0 {
        @print("FMT_IO_FAIL");
        @print(rc);
        return 1;
    }
    return 0;
}
"""
        src = (
            src.replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx"))
            .replace("__IO_PATH__", str(STD_DIR / "io.fmx"))
            .replace("__REPORT_FILE__", str(report_file))
            .replace("__STREAM_FILE__", str(stream_file))
            .replace("__DROP_FILE__", str(drop_file))
            .replace("__BYTES_FILE__", str(bytes_file))
            .replace("__NUL_CHECKED_FILE__", str(nul_checked_file))
            .replace("__NUL_FMT_FILE__", str(nul_fmt_file))
            .replace("__NUL_STREAM_FILE__", str(nul_stream_file))
            .replace("__BAD_DIR_FILE__", str(bad_dir_file))
        )

        self.assertNotIn("raw(FFI)", src)
        self.assertNotIn('extern "C"', src)
        self.assertNotIn("_free(", src)

        run = self._compile_and_run_sanitized("test_fmt_io_e2e", src)
        self.assertEqual(
            run.returncode,
            0,
            f"ASan+UBSan formatted io/FileWriter run failed:\n{run.stdout}\n{run.stderr}",
        )
        self.assertIn("lang=fermix", run.stdout)
        self.assertIn("count=-12345", run.stdout)
        self.assertIn("u64=9000000000 ok=true pi=3.142 tag=ABC", run.stdout)
        self.assertIn("FMT_IO_E2E_OK", run.stdout)

        report_text = report_file.read_text(encoding="utf-8")
        self.assertEqual(
            report_text,
            "lang=fermix\ncount=-12345\nu64=9000000000 ok=true pi=3.142 tag=ABC\nratio=0.50\n",
        )
        stream_lines = stream_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(stream_lines), 201)
        self.assertEqual(stream_lines[0], "header:v1")
        self.assertEqual(stream_lines[-1], "row=199 val=1.25")
        self.assertEqual(drop_file.read_text(encoding="utf-8"), "auto-flushed-on-drop\n-42,3.14")
        self.assertEqual(bytes_file.read_bytes(), b"FMX!")
        self.assertEqual(nul_checked_file.read_bytes(), b"A\x00B")
        self.assertEqual(nul_fmt_file.read_bytes(), b"A\x00B")
        self.assertEqual(nul_stream_file.read_bytes(), b"A\x00B")

    def test_stage1_build_command_with_std_wrappers(self) -> None:
        src = """module test_std_build;
import "__COLLECTIONS_PATH__";
import "__OS_PATH__";

fn main() -> i32 using (IO, FFI) {
    var s: SafeString = string_from_cstr("build-ok");
    var v: VecI64 = vec_i64_with_capacity(2);
    vec_i64_push(inout v, 11);
    vec_i64_push(inout v, 31);
    let total: i64 = vec_i64_get(inout v, 0) + vec_i64_get(inout v, 1);
    let ts: u64 = time_ns();
    if total != 42 || ts == 0 || !string_contains(inout s, "ok") {
        return 1;
    }
    @print("STD_BUILD_OK");
    return 0;
}
"""
        src = src.replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx")).replace(
            "__OS_PATH__", str(STD_DIR / "os.fmx")
        )
        fmx = self.work / "test_std_build.fmx"
        bin_path = self.work / "test_std_build_bin"
        fmx.write_text(src, encoding="utf-8")

        build = _run([str(self.fermix1), "build", "--std", str(fmx), "-o", str(bin_path)])
        self.assertEqual(
            build.returncode,
            0,
            f"fermix1 build --std failed:\n{build.stdout}\n{build.stderr}",
        )
        run = _run([str(bin_path)])
        self.assertEqual(run.returncode, 0, f"built binary failed:\n{run.stdout}\n{run.stderr}")
        self.assertIn("STD_BUILD_OK", run.stdout)

    def test_negative_capability_and_non_send_diagnostics(self) -> None:
        cases = (
            (
                "missing_ffi_for_println",
                "E2004",
                """module missing_ffi_for_println;
import "__IO_PATH__";
fn helper() using (IO) {
    println_i64(42);
}
fn main() -> i32 using (IO) {
    helper();
    return 0;
}
""",
            ),
            (
                "missing_mem_for_uninit_buf_write",
                "E2007",
                """module missing_mem_for_uninit_buf_write;
import "__COLLECTIONS_PATH__";
fn main() -> i32 using (FFI) {
    var b: UninitBuf = uninit_buf_alloc_uninit(4);
    let _ok: bool = uninit_buf_write_byte(inout b, 1);
    return 0;
}
""",
            ),
            (
                "non_send_safe_string_chan_send",
                "E5001",
                """module non_send_safe_string_chan_send;
import "__COLLECTIONS_PATH__";
import "__SYNC_PATH__";
fn main() -> i32 using (FFI) {
    var ch: ChannelI64 = chan_new(4);
    let s: SafeString = string_from_cstr("no-send");
    let _ok: bool = chan_send(inout ch, s);
    return 0;
}
""",
            ),
            (
                "non_send_fmt_buf_chan_send",
                "E5001",
                """module non_send_fmt_buf_chan_send;
import "__IO_PATH__";
import "__SYNC_PATH__";
fn main() -> i32 using (IO, FFI) {
    var ch: ChannelI64 = chan_new(4);
    let b: FmtBuf = fmt_new();
    let _ok: bool = chan_send(inout ch, b);
    return 0;
}
""",
            ),
        )
        for name, expected_code, template in cases:
            source = (
                template.replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx"))
                .replace("__IO_PATH__", str(STD_DIR / "io.fmx"))
                .replace("__OS_PATH__", str(STD_DIR / "os.fmx"))
                .replace("__SYNC_PATH__", str(STD_DIR / "sync.fmx"))
            )
            proc = self._check_source(name, source)
            combined = f"{proc.stdout}\n{proc.stderr}"
            self.assertNotEqual(proc.returncode, 0, f"{name} unexpectedly passed check")
            self.assertIn(expected_code, combined, f"{name} missing {expected_code}:\n{combined}")


if __name__ == "__main__":
    unittest.main()
