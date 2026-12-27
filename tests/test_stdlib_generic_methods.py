"""Contract and end-to-end tests for stdlib `impl` methods and free-function dispatch (`Refs: #549`)."""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from tests._stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        asan_env,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from tests._stage1_harness import (
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from _stage1_harness import (
        RUNTIME_C,
        RUNTIME_DIR,
        asan_env,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from _stage1_harness import (
        run_cmd as _run,
    )

STD_DIR = ROOT / "std"


def _strip_line_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


class StdlibMethodContractTests(unittest.TestCase):
    """Static source contracts runnable without a host C compiler."""

    def test_sync_impl_blocks_and_redline_boundaries(self) -> None:
        sync_src = (STD_DIR / "sync.fmx").read_text(encoding="utf-8")
        sync_code = _strip_line_comments(sync_src)

        for required in (
            "impl AtomicI64 {",
            "fn load(self: AtomicI64) -> i64",
            "fn store(inout self: AtomicI64, val: i64)",
            "fn fetch_add(inout self: AtomicI64, delta: i64) -> i64",
            "fn fetch_sub(inout self: AtomicI64, delta: i64) -> i64",
            "fn cas(inout self: AtomicI64, expected: i64, desired: i64) -> bool",
            "fn compare_exchange(inout self: AtomicI64, expected: i64, desired: i64) -> bool",
            "impl MutexI64 {",
            "fn with_lock(inout self: MutexI64, f: fn(i64) -> i64) -> i64",
            "fn with_add(inout self: MutexI64, delta: i64) -> i64",
            "impl ChannelI64 {",
            "fn send(inout self: ChannelI64, val: i64) -> bool",
            "fn close(inout self: ChannelI64)",
            "pub fn arc_atomic_fetch_sub(",
            "pub fn arc_atomic_store(",
            "pub fn arc_atomic_cas(",
            "pub fn arc_mutex_with_lock(",
        ):
            self.assertIn(required, sync_code, f"Missing in std/sync.fmx: {required}")

        # fetch_sub must use the runtime atomic subtraction, never `0 - delta`
        # (which would negate INT64_MIN with signed overflow UB in raw FFI).
        self.assertIn("fmx_atomic_fetch_sub", sync_code)
        self.assertNotIn("0 - delta", sync_code)

        # Hard boundaries: do not alter `arc_atomic_load` or `arc_chan_recv` signatures.
        self.assertIn(
            "pub fn arc_atomic_load(a: Arc[AtomicI64]) -> i64 using (Mem, FFI)",
            sync_code,
        )
        self.assertIn(
            "pub fn arc_chan_recv(inout a: Arc[ChannelI64]) -> OptionI64 using (Mem, FFI)",
            sync_code,
        )

        # Deprecated flat aliases must remain intact and documented.
        for alias in (
            "pub fn atomic_load(",
            "pub fn atomic_store(",
            "pub fn atomic_fetch_add(",
            "pub fn atomic_cas(",
            "pub fn mutex_with(",
            "pub fn mutex_with_add(",
            "pub fn chan_send(",
            "pub fn chan_close(",
            "pub fn arc_clone[T](",
            "pub fn arc_addr[T](",
            "pub fn arc_ptr[T](",
            "pub fn arc_get[T](",
            "pub fn arc_atomic_fetch_add(",
            "pub fn arc_mutex_with(",
            "pub fn arc_mutex_with_add(",
            "pub fn arc_chan_send(",
            "pub fn arc_chan_close(",
        ):
            self.assertIn(alias, sync_code, f"Missing legacy alias in std/sync.fmx: {alias}")
        self.assertIn("// Deprecated:", sync_src)

        # Forbidden ADR-12 patterns (matching test_stage1_sync_and_runtime_pools.py).
        for forbidden in (
            "MutexGuardI64",
            "pub fn mutex_lock",
            "spawn_atomic",
            "spawn_mutex",
            "spawn_chan",
            "pub fn spawn_i64",
            "fmx_thread_spawn_i64",
            " > 0",
        ):
            self.assertNotIn(forbidden, sync_code, f"Forbidden pattern in std/sync.fmx: {forbidden}")

    def test_slice_impl_blocks_and_freestanding_purity(self) -> None:
        slice_src = (STD_DIR / "slice.fmx").read_text(encoding="utf-8")
        slice_code = _strip_line_comments(slice_src)

        for required in (
            "impl SliceSpan {",
            "fn end(self: SliceSpan) -> usize",
            "fn is_empty(self: SliceSpan) -> bool",
            "fn contains(self: SliceSpan, idx: usize) -> bool",
            "fn subspan(self: SliceSpan, rel_start: usize, rel_len: usize) -> SliceSpan",
            "fn try_subspan(self: SliceSpan, rel_start: usize, rel_len: usize) -> SliceSpan ! SliceErr",
            "fn head(self: SliceSpan, count: usize) -> SliceSpan",
            "fn tail(self: SliceSpan, offset: usize) -> SliceSpan",
            "impl WindowIter {",
            "fn has_next(self: WindowIter) -> bool",
            "fn next(inout self: WindowIter) -> SliceSpan ! SliceErr",
            "impl ChunkIter {",
            "fn has_next(self: ChunkIter) -> bool",
            "fn has_exact_next(self: ChunkIter) -> bool",
            "fn next(inout self: ChunkIter) -> SliceSpan ! SliceErr",
            "fn next_exact(inout self: ChunkIter) -> SliceSpan ! SliceErr",
            "fn remainder(self: ChunkIter) -> SliceSpan",
            "pub fn slice_u8_read_u16_le(",
            "pub fn slice_u8_read_u16_be(",
            "pub fn slice_u8_write_u16_le(",
            "pub fn slice_u8_write_u16_be(",
        ):
            self.assertIn(required, slice_code, f"Missing in std/slice.fmx: {required}")

        # std/slice.fmx must stay pure freestanding Fermix (zero raw/extern "C").
        self.assertNotIn('extern "C"', slice_code)
        self.assertNotIn("raw(", slice_code)
        self.assertIn("// Deprecated:", slice_src)

    def test_io_fmtbuf_impl_block_and_explicit_io_caps(self) -> None:
        io_src = (STD_DIR / "io.fmx").read_text(encoding="utf-8")
        io_code = _strip_line_comments(io_src)

        for required in (
            "impl FmtBuf {",
            "fn len(inout self: FmtBuf) -> usize using (IO, FFI)",
            "fn clear(inout self: FmtBuf) using (IO, FFI)",
            "fn push_str(inout self: FmtBuf, s: str) using (IO, FFI)",
            "fn push_i64(inout self: FmtBuf, val: i64) using (IO, FFI)",
            "fn push_char(inout self: FmtBuf, ch: u8) using (IO, FFI)",
            "fn nl(inout self: FmtBuf) using (IO, FFI)",
            "fn kv_str(inout self: FmtBuf, key: str, val: str) using (IO, FFI)",
            "fn kv_i64(inout self: FmtBuf, key: str, val: i64) using (IO, FFI)",
            "fn kv_f64(inout self: FmtBuf, key: str, val: f64, decimals: u32) using (IO, FFI)",
            "fn as_cstr(inout self: FmtBuf) -> str using (IO, FFI)",
        ):
            self.assertIn(required, io_code, f"Missing in std/io.fmx: {required}")

        pub_fns = [line.strip() for line in io_src.splitlines() if line.strip().startswith("pub fn ")]
        self.assertTrue(pub_fns)
        for line in pub_fns:
            self.assertIn("IO", line, f"Missing explicit IO capability in std/io.fmx: {line}")
        self.assertIn("// Deprecated:", io_src)

    def test_std_modules_have_no_legacy_let_params(self) -> None:
        legacy_let_param = re.compile(r"(\(|,\s*)let\s+")
        for fname in ("sync.fmx", "slice.fmx", "io.fmx"):
            src = (STD_DIR / fname).read_text(encoding="utf-8")
            stripped = _strip_line_comments(src)
            self.assertIsNone(legacy_let_param.search(stripped), f"Legacy `let` param in std/{fname}")


class StdlibMethodE2ETests(unittest.TestCase):
    """End-to-end Stage-1 + C23 + ASan/UBSan execution tests for stdlib methods."""

    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_stdlib_methods_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _compile_and_run_sanitized(self, name: str, source: str) -> str:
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

        run = _run([str(bin_path)], env=asan_env(halt_on_error=True))
        self.assertEqual(run.returncode, 0, f"run failed for {name}:\n{run.stdout}\n{run.stderr}")
        return run.stdout

    def test_sync_impl_and_ufcs_methods_e2e(self) -> None:
        src = """module test_sync_methods;
import "__SYNC_PATH__";

fn main() -> i32 using (Mem, FFI, IO) {
    // 1. AtomicI64 inherent impl methods + legacy flat aliases
    var counter: AtomicI64 = atomic_new(10);
    let p1: i64 = counter.inout.fetch_add(5);
    let p2: i64 = counter.inout.fetch_sub(2);
    if p1 != 10 || p2 != 15 { return 1; }
    if !counter.inout.compare_exchange(13, 42) { return 2; }
    if counter.inout.compare_exchange(13, 99) { return 3; }
    if counter.load() != 42 { return 4; }
    counter.inout.store(7);
    if !counter.inout.cas(7, 9) || counter.load() != 9 { return 5; }
    if atomic_fetch_add(inout counter, 1) != 9 { return 6; }
    atomic_store(inout counter, 20);
    if !atomic_cas(inout counter, 20, 21) || counter.load() != 21 { return 7; }
    let c_ro: AtomicI64 = atomic_new(7);
    let v_ro: i64 = c_ro.load();
    if v_ro != 7 || c_ro.load() != 7 { return 20; }

    // fetch_sub with INT64_MIN delta must wrap without signed-overflow UB.
    let i64_min: i64 = -9223372036854775807 - 1;
    var edge: AtomicI64 = atomic_new(5);
    if edge.inout.fetch_sub(i64_min) != 5 { return 21; }
    if edge.load() != -9223372036854775803 { return 22; }
    if edge.inout.fetch_sub(i64_min) != -9223372036854775803 { return 23; }
    if edge.load() != 5 { return 24; }
    var edge_arc: Arc[AtomicI64] = arc_new.[AtomicI64](atomic_new(5));
    if arc_atomic_fetch_sub(inout edge_arc, i64_min) != 5 { return 25; }
    if arc_atomic_load(edge_arc) != -9223372036854775803 { return 26; }

    // 2. Arc[T] free helper calls + Arc[AtomicI64] helpers
    var ac: Arc[AtomicI64] = arc_new.[AtomicI64](atomic_new(100));
    var ac2: Arc[AtomicI64] = arc_clone(inout ac);
    if arc_addr(inout ac) == 0 || arc_addr(inout ac) != arc_addr(inout ac2) { return 8; }
    if arc_atomic_fetch_add(inout ac, 10) != 100 { return 9; }
    if arc_atomic_fetch_sub(inout ac2, 3) != 110 { return 10; }
    arc_atomic_store(inout ac, 50);
    if !arc_atomic_cas(inout ac2, 50, 77) { return 11; }
    if arc_atomic_load(ac) != 77 { return 12; }
    if arc_atomic_fetch_add(inout ac2, 3) != 77 || arc_atomic_load(ac) != 80 { return 13; }

    // 3. MutexI64 inherent impl methods + Arc[MutexI64] free helpers + legacy flat aliases
    var m: MutexI64 = mutex_new(10);
    let m1: i64 = m.inout.with_lock(fn(v: i64) -> i64 => v + 5);
    let m2: i64 = m.inout.with_add(2);
    let m3: i64 = mutex_with(inout m, fn(v: i64) -> i64 => v * 2);
    let m4: i64 = mutex_with_add(inout m, 1);
    if m1 != 15 || m2 != 17 || m3 != 34 || m4 != 35 { return 14; }

    var am: Arc[MutexI64] = arc_new.[MutexI64](mutex_new(4));
    let am1: i64 = arc_mutex_with_lock(inout am, fn(v: i64) -> i64 => v + 6);
    let am2: i64 = arc_mutex_with_add(inout am, 5);
    let am3: i64 = arc_mutex_with(inout am, fn(v: i64) -> i64 => v - 3);
    let am4: i64 = arc_mutex_with_add(inout am, 1);
    if am1 != 10 || am2 != 15 || am3 != 12 || am4 != 13 { return 15; }

    // 4. ChannelI64 send/close via impl methods + legacy flat aliases (`recv` deferred to #549 1A)
    var ch: ChannelI64 = chan_new(4);
    if !ch.inout.send(42) || !chan_send(inout ch, 43) { return 16; }
    let r1: bool = match chan_recv(inout ch) {
        OptionI64.Some(v) => v == 42,
        OptionI64.None => false,
    };
    let r2: bool = match chan_recv(inout ch) {
        OptionI64.Some(v) => v == 43,
        OptionI64.None => false,
    };
    if !r1 || !r2 { return 17; }
    ch.inout.close();
    chan_close(inout ch);

    var ach: Arc[ChannelI64] = arc_new.[ChannelI64](chan_new(4));
    if !arc_chan_send(inout ach, 99) || !arc_chan_send(inout ach, 100) { return 18; }
    let ar1: bool = match arc_chan_recv(inout ach) {
        OptionI64.Some(v) => v == 99,
        OptionI64.None => false,
    };
    let ar2: bool = match arc_chan_recv(inout ach) {
        OptionI64.Some(v) => v == 100,
        OptionI64.None => false,
    };
    if !ar1 || !ar2 { return 19; }
    arc_chan_close(inout ach);
    arc_chan_close(inout ach);

    @print("SYNC_METHODS_OK");
    return 0;
}
""".replace("__SYNC_PATH__", str(STD_DIR / "sync.fmx"))

        stdout = self._compile_and_run_sanitized("test_sync_methods", src)
        self.assertIn("SYNC_METHODS_OK", stdout)

    def test_slice_impl_and_u16_endian_e2e(self) -> None:
        src = """module test_slice_methods;
import "__SLICE_PATH__";

fn main() -> i32 using (IO) {
    let sp: SliceSpan = span_new(2, 10);
    if sp.end() != 12 || sp.is_empty() || !sp.contains(4) || sp.contains(12) { return 1; }
    let sub: SliceSpan = sp.subspan(1, 5);
    let hd: SliceSpan = sub.head(2);
    let tl: SliceSpan = sub.tail(2);
    if hd.start != 3 || hd.len != 2 || tl.start != 5 || tl.len != 3 { return 2; }
    let ts: SliceSpan = sp.try_subspan(2, 4) catch _e => SliceSpan.{ start: 0, len: 0 };
    if ts.start != 4 || ts.len != 4 { return 3; }

    var wit: WindowIter = windows_new(5, 3);
    var wcount: i64 = 0;
    while wit.has_next() {
        let _w: SliceSpan = wit.inout.next() catch _e => SliceSpan.{ start: 0, len: 0 };
        wcount += 1;
    }
    if wcount != 3 { return 4; }

    var cit: ChunkIter = chunks_new(7, 3);
    var exact_n: i64 = 0;
    while cit.has_exact_next() {
        let _c: SliceSpan = cit.inout.next_exact() catch _e => SliceSpan.{ start: 0, len: 0 };
        exact_n += 1;
    }
    if exact_n != 2 || !cit.has_next() { return 5; }
    let rem: SliceSpan = cit.remainder();
    let last: SliceSpan = cit.inout.next() catch _e => SliceSpan.{ start: 0, len: 0 };
    if rem.start != 6 || rem.len != 1 || last.start != 6 || last.len != 1 { return 6; }

    // Pure freestanding u16/u32/u64 endian reads & writes
    var buf: [u8; 16] = [0; 16];
    slice_u8_write_u16_le(inout buf, 0, 0x1234);
    slice_u8_write_u16_be(inout buf, 2, 0x5678);
    slice_u8_write_u32_be(inout buf, 4, 0xAABBCCDD);
    slice_u8_write_u64_be(inout buf, 8, 0x0102030405060708);
    if slice_u8_read_u16_le(buf, 0) != 0x1234 { return 7; }
    if slice_u8_read_u16_be(buf, 2) != 0x5678 { return 8; }
    if slice_u8_read_u32_be(buf, 4) != 0xAABBCCDD { return 9; }
    if slice_u8_read_u64_be(buf, 8) != 0x0102030405060708 { return 10; }

    @print("SLICE_METHODS_OK");
    return 0;
}
""".replace("__SLICE_PATH__", str(STD_DIR / "slice.fmx"))

        stdout = self._compile_and_run_sanitized("test_slice_methods", src)
        self.assertIn("SLICE_METHODS_OK", stdout)

    def test_fmtbuf_impl_and_legacy_aliases_e2e(self) -> None:
        src = """module test_fmtbuf_methods;
import "__COLLECTIONS_PATH__";
import "__IO_PATH__";

fn main() -> i32 using (IO, FFI) {
    var b: FmtBuf = fmt_new();
    b.inout.push_str("hi:");
    b.inout.push_i64(42);
    b.inout.nl();
    b.inout.kv_str("k", "v");
    b.inout.kv_i64("n", 7);
    b.inout.kv_f64("r", 1.5, 1);
    if b.inout.len() == 0 { return 1; }
    let _cstr: str = b.inout.as_cstr();
    b.inout.clear();
    if b.inout.len() != 0 { return 2; }

    // Legacy flat aliases remain intact and functional.
    fmt_kv_i64(inout b, "legacy", 99);
    if fmt_len(inout b) == 0 { return 3; }
    fmt_clear(inout b);
    if fmt_len(inout b) != 0 { return 4; }

    @print("FMTBUF_METHODS_OK");
    return 0;
}
""".replace("__COLLECTIONS_PATH__", str(STD_DIR / "collections.fmx")).replace(
            "__IO_PATH__", str(STD_DIR / "io.fmx")
        )

        stdout = self._compile_and_run_sanitized("test_fmtbuf_methods", src)
        self.assertIn("FMTBUF_METHODS_OK", stdout)


if __name__ == "__main__":
    unittest.main()
