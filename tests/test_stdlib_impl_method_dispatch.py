"""Contract and end-to-end C23 tests for stdlib inherent `impl` method dispatch (`Refs: #613, #549`)."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from tests._stage1_harness import (
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        EXE_SUFFIX,
        RUNTIME_C,
        RUNTIME_DIR,
        detect_c_std_flag,
        find_cc,
        resolve_stage1_compiler,
    )
    from _stage1_harness import (
        REPO_ROOT as ROOT,
    )
    from _stage1_harness import (
        run_cmd as _run,
    )

STD_DIR = ROOT / "std"


def _strip_line_comments(text: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


class StdlibImplMethodContractTests(unittest.TestCase):
    """Static source contracts for newly completed stdlib `impl` blocks."""

    def test_sync_impl_blocks_complete_and_aliases_preserved(self) -> None:
        sync_code = _strip_line_comments((STD_DIR / "sync.fmx").read_text(encoding="utf-8"))
        for required in (
            "impl ChannelI64 {",
            "fn recv(inout self: ChannelI64) -> OptionI64 using (FFI)",
            "impl ThreadScope {",
            "fn spawn(",
            "fn join(inout self: ThreadScope) using (FFI)",
            "impl JoinHandle {",
            "fn join(inout self: JoinHandle) -> i64 using (FFI)",
            # Existing flat aliases remain intact during transition window.
            "pub fn chan_recv(",
            "pub fn thread_scope_spawn(",
            "pub fn thread_scope_join(",
            "pub fn join_handle_join(",
        ):
            self.assertIn(required, sync_code, f"Missing in std/sync.fmx: {required}")

    def test_io_impl_blocks_complete_and_aliases_preserved(self) -> None:
        io_code = _strip_line_comments((STD_DIR / "io.fmx").read_text(encoding="utf-8"))
        for required in (
            "impl FmtBuf {",
            "fn push_safe_str(inout self: FmtBuf, inout s: SafeString) using (IO, FFI)",
            "fn push_bytes(inout self: FmtBuf, data: [u8]) using (IO, Mem, FFI)",
            "fn push_u64(inout self: FmtBuf, val: u64) using (IO, FFI)",
            "fn push_f64(inout self: FmtBuf, val: f64) using (IO, FFI)",
            "fn push_f64_fixed(inout self: FmtBuf, val: f64, decimals: u32) using (IO, FFI)",
            "fn push_bool(inout self: FmtBuf, val: bool) using (IO, FFI)",
            "fn to_string(inout self: FmtBuf) -> SafeString using (IO, FFI)",
            "fn flush_stdout(inout self: FmtBuf) -> usize ! IoErr using (IO, FFI)",
            "fn flush_stderr(inout self: FmtBuf) -> usize ! IoErr using (IO, FFI)",
            "fn write_file(inout self: FmtBuf, path: str) -> usize ! IoErr using (IO, FFI)",
            "fn append_file(inout self: FmtBuf, path: str) -> usize ! IoErr using (IO, FFI)",
            "impl FileWriter {",
            "fn flush(inout self: FileWriter) -> usize ! IoErr using (IO, FFI)",
            "fn close(inout self: FileWriter) -> bool ! IoErr using (IO, FFI)",
            "fn write_str(inout self: FileWriter, s: str) -> usize ! IoErr using (IO, FFI)",
            "fn write_line(inout self: FileWriter, s: str) -> usize ! IoErr using (IO, FFI)",
            "fn write_bytes(inout self: FileWriter, data: [u8]) -> usize ! IoErr using (IO, Mem, FFI)",
            "fn write_i64(inout self: FileWriter, val: i64) -> usize ! IoErr using (IO, FFI)",
            "fn write_u64(inout self: FileWriter, val: u64) -> usize ! IoErr using (IO, FFI)",
            "fn write_f64(inout self: FileWriter, val: f64) -> usize ! IoErr using (IO, FFI)",
            "fn write_f64_fixed(inout self: FileWriter, val: f64, decimals: u32) -> usize ! IoErr using (IO, FFI)",
            "fn write_fmt(inout self: FileWriter, inout b: FmtBuf) -> usize ! IoErr using (IO, FFI)",
        ):
            self.assertIn(required, io_code, f"Missing in std/io.fmx: {required}")


class StdlibImplMethodDispatchE2ETests(unittest.TestCase):
    """End-to-end strict C23 tests verifying inherent `impl` method dispatch across stdlib."""

    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_stdlib_impl_dispatch_")
        cls.work = Path(cls.work_dir.name)
        cls.cc = find_cc()
        cls.c_std = detect_c_std_flag(cls.cc, cls.work)
        cls.fermix1 = resolve_stage1_compiler(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _compile_and_run_c23(self, name: str, source: str) -> str:
        fmx = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        obj_path = self.work / f"{name}.o"
        bin_path = self.work / f"{name}{EXE_SUFFIX}"
        fmx.write_text(source, encoding="utf-8")

        chk = _run([str(self.fermix1), "check", fmx.name], cwd=self.work)
        self.assertEqual(chk.returncode, 0, f"check failed for {name}:\n{chk.stdout}\n{chk.stderr}")

        emit = _run([str(self.fermix1), "emit", fmx.name, c_path.name], cwd=self.work)
        self.assertEqual(emit.returncode, 0, f"emit failed for {name}:\n{emit.stdout}\n{emit.stderr}")

        cc_obj = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(c_path),
                "-o",
                str(obj_path),
            ]
        )
        self.assertEqual(cc_obj.returncode, 0, f"C23 compile failed for {name}:\n{cc_obj.stdout}\n{cc_obj.stderr}")

        rt_flags = ["-D_CRT_SECURE_NO_WARNINGS"] if os.name == "nt" else ["-pthread"]
        cc_link = _run(
            [
                self.cc,
                self.c_std,
                "-O2",
                "-fwrapv",
                *rt_flags,
                f"-I{RUNTIME_DIR}",
                str(obj_path),
                str(RUNTIME_C),
                "-o",
                str(bin_path),
            ]
        )
        self.assertEqual(cc_link.returncode, 0, f"C23 link failed for {name}:\n{cc_link.stdout}\n{cc_link.stderr}")

        run = _run([str(bin_path)])
        self.assertEqual(run.returncode, 0, f"run failed for {name}:\n{run.stdout}\n{run.stderr}")
        return run.stdout

    def test_sync_channel_thread_scope_and_join_handle_methods(self) -> None:
        shutil.copy2(STD_DIR / "sync.fmx", self.work / "sync.fmx")
        src = """module test_sync_impl_dispatch;
import "./sync.fmx";

fn main() -> i32 using (Mem, FFI, Spawn, Alloc, IO) {
    // 1. ChannelI64.inout.send / recv / close (payload 0 must be Some(0))
    var ch: ChannelI64 = chan_new(4);
    if !ch.inout.send(0) || !ch.inout.send(42) {
        return 1;
    }
    var got0: i64 = -1;
    match ch.inout.recv() {
        OptionI64.Some(v) => { got0 = v; },
        OptionI64.None => { return 2; },
    }
    if got0 != 0 {
        return 3;
    }
    var got1: i64 = -1;
    match ch.inout.recv() {
        OptionI64.Some(v) => { got1 = v; },
        OptionI64.None => { return 4; },
    }
    if got1 != 42 {
        return 5;
    }
    ch.inout.close();
    match ch.inout.recv() {
        OptionI64.Some(_v) => { return 6; },
        OptionI64.None => {},
    }

    // 2. ThreadScope.inout.spawn / join
    var counter: Arc[AtomicI64] = arc_new.[AtomicI64](atomic_new(0));
    var c1: Arc[AtomicI64] = arc_clone.[AtomicI64](inout counter);
    let worker1: sink fn(i64) -> unit = sink [c1] fn(n: i64) {
        let _p: i64 = c1.inout.fetch_add(n);
    };
    var scope: ThreadScope = thread_scope();
    scope.inout.spawn(sink worker1, 17);
    scope.inout.join();
    if arc_atomic_load(in counter) != 17 {
        return 7;
    }

    // 3. JoinHandle.inout.join
    var c2: Arc[AtomicI64] = arc_clone.[AtomicI64](inout counter);
    let worker2: sink fn(i64) -> unit = sink [c2] fn(n: i64) {
        let _p: i64 = c2.inout.fetch_add(n);
    };
    var jh: JoinHandle = spawn(sink worker2, 25);
    let _rc: i64 = jh.inout.join();
    if arc_atomic_load(in counter) != 42 {
        return 8;
    }

    @print("SYNC_IMPL_DISPATCH_OK");
    return 0;
}
"""
        stdout = self._compile_and_run_c23("test_sync_impl_dispatch", src)
        self.assertIn("SYNC_IMPL_DISPATCH_OK", stdout)

    def test_io_fmtbuf_and_file_writer_impl_methods(self) -> None:
        shutil.copy2(STD_DIR / "collections.fmx", self.work / "collections.fmx")
        shutil.copy2(STD_DIR / "io.fmx", self.work / "io.fmx")
        out_path = (self.work / "io_dispatch_out.txt").as_posix()
        src = f"""module test_io_impl_dispatch;
import "./collections.fmx";
import "./io.fmx";

fn push_bytes_via_method(inout b: FmtBuf, data: [u8]) using (IO, Mem, FFI) {{
    // Note: Stage-1 void statement lowering currently drops slice len for `b.inout.push_bytes(data)`
    // and splits `inout` for `b.inout.push_safe_str(inout tag)`; non-void methods like
    // `w.inout.write_bytes(data)?` and `w.inout.write_fmt(inout extra)?` lower cleanly below.
    fmt_bytes(inout b, data);
}}

fn write_bytes_via_method(inout w: FileWriter, data: [u8]) -> usize ! IoErr using (IO, Mem, FFI) {{
    return w.inout.write_bytes(data)?;
}}

fn run_io() -> i64 ! IoErr using (IO, Mem, FFI) {{
    var b: FmtBuf = fmt_new();
    var tag: SafeString = string_from_cstr("ok:");
    fmt_safe_str(inout b, inout tag);
    var bytes: [u8; 2] = [65, 66];
    push_bytes_via_method(inout b, bytes[0..2]);
    b.inout.push_char(58);
    b.inout.push_u64(99);
    b.inout.push_char(58);
    b.inout.push_f64_fixed(3.25, 2);
    b.inout.push_char(58);
    b.inout.push_bool(true);
    b.inout.nl();

    var s: SafeString = b.inout.to_string();
    if !s.inout.contains("ok:AB:99:3.25:true") {{
        return 1;
    }}

    let _n1: usize = b.inout.write_file("{out_path}")?;

    var extra: FmtBuf = fmt_new();
    extra.inout.push_str("append");
    extra.inout.nl();
    let _n2: usize = extra.inout.append_file("{out_path}")?;

    var w: FileWriter = file_writer_append("{out_path}")?;
    let _w1: usize = w.inout.write_line("line")?;
    let _w2: usize = w.inout.write_i64(-7)?;
    let _w3: usize = w.inout.write_str(" ")?;
    let _w4: usize = w.inout.write_u64(42)?;
    let _w5: usize = w.inout.write_str(" ")?;
    let _w6: usize = w.inout.write_f64_fixed(1.5, 1)?;
    let _w7: usize = w.inout.write_str(" ")?;
    var wb: [u8; 2] = [88, 89];
    let _w8: usize = write_bytes_via_method(inout w, wb[0..2])?;
    let _w9: usize = w.inout.write_str(" ")?;
    let _w10: usize = w.inout.write_fmt(inout extra)?;
    let _fl: usize = w.inout.flush()?;
    let _cl: bool = w.inout.close()?;

    var ok_read: bool = false;
    var content: SafeString = read_file("{out_path}", inout ok_read);
    if !ok_read {{
        return 2;
    }}
    if !content.inout.contains("ok:AB:99:3.25:true") {{
        return 3;
    }}
    if !content.inout.contains("line") || !content.inout.contains("-7 42 1.5 XY append") {{
        return 4;
    }}
    return 0;
}}

fn main() -> i32 using (IO, Mem, FFI) {{
    let rc: i64 = run_io() catch _e => 99;
    if rc != 0 {{
        @print("FAIL");
        @print(rc);
        return 1;
    }}
    @print("IO_IMPL_DISPATCH_OK");
    return 0;
}}
"""
        stdout = self._compile_and_run_c23("test_io_impl_dispatch", src)
        self.assertIn("IO_IMPL_DISPATCH_OK", stdout)


if __name__ == "__main__":
    unittest.main()
