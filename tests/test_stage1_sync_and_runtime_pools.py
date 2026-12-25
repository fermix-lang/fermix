"""Contract tests for sound `std/sync.fmx` concurrency and thread-safe runtime pools."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

try:
    from tests._stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        asan_env,
        run_cmd as _run,
    )
except ModuleNotFoundError:
    from _stage1_harness import (
        REPO_ROOT as ROOT,
        RUNTIME_C,
        RUNTIME_DIR,
        Stage1TestCase,
        asan_env,
        run_cmd as _run,
    )


class Stage1SyncAndRuntimePoolTests(Stage1TestCase):
    work_prefix = "fmx_sync_pools_"
    detect_c_std = True

    def _check(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        return self.check_fmx(name, source)

    def _compile_run(
        self,
        name: str,
        fmx_path: Path,
        sanitizer: str,
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        c_path = self.work / f"{name}_{sanitizer}.c"
        bin_path = self.work / f"{name}_{sanitizer}"
        emit = self.run_fmx("emit", str(fmx_path), str(c_path))
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        c_text = c_path.read_text(encoding="utf-8")
        cc = _run(
            [
                self.cc,
                self.c_std,
                "-O1",
                "-g",
                "-fwrapv",
                f"-fsanitize={sanitizer}",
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
        if cc.returncode != 0:
            return cc, c_text
        run = _run([str(bin_path)], env=asan_env(halt_on_error=True))
        return run, c_text

    def test_sync_surface_is_scoped_and_has_no_dangling_spawn_or_guard(self) -> None:
        sync_src = (ROOT / "std" / "sync.fmx").read_text(encoding="utf-8")
        stripped = "\n".join(line.split("//", 1)[0] for line in sync_src.splitlines())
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
            self.assertNotIn(forbidden, stripped)
        for required in (
            "pub fn mutex_with",
            "pub enum OptionI64",
            "pub struct Arc[T]",
            "pub fn thread_scope",
            "pub fn thread_scope_spawn",
            "fmx_thread_spawn_owned",
            "fmx_chan_recv_opt",
            "!= 0",
        ):
            self.assertIn(required, stripped)

    def test_example_passes_check_and_sanitized_concurrent_run(self) -> None:
        example = ROOT / "examples" / "concurrency_safe.fmx"
        chk = _run([str(self.fermix1), "check", str(example)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        asan_run, c_text = self._compile_run("concurrency_safe", example, "address,undefined")
        self.assertEqual(
            asan_run.returncode,
            0,
            f"ASan+UBSan run failed:\n{asan_run.stdout}\n{asan_run.stderr}",
        )
        self.assertIn("concurrency_safe OK", asan_run.stdout)
        self.assertIn("20000", asan_run.stdout)
        self.assertIn("8000", asan_run.stdout)
        self.assertIn("5050", asan_run.stdout)
        # No object-pointer cast of a function pointer at the C ABI boundary.
        self.assertNotIn("(void *)(uintptr_t)", c_text)

        tsan_run, _ = self._compile_run("concurrency_safe", example, "thread")
        if tsan_run.returncode != 0 and "unrecognized argument" in (tsan_run.stderr or ""):
            self.skipTest("ThreadSanitizer runtime unavailable on host")
        self.assertEqual(
            tsan_run.returncode,
            0,
            f"TSan run failed:\n{tsan_run.stdout}\n{tsan_run.stderr}",
        )
        self.assertNotIn("WARNING: ThreadSanitizer", tsan_run.stderr)

    def test_runtime_string_and_ast_pools_are_thread_safe(self) -> None:
        src = """module pool_stress;
import "__SYNC_PATH__";

extern "C" fn fmx_str_new() -> i64;
extern "C" fn fmx_str_push_i64(h: i64, val: i64);
extern "C" fn fmx_str_len(h: i64) -> i64;
extern "C" fn fmx_str_free(h: i64);
extern "C" fn fmx_ast_new() -> i64;
extern "C" fn fmx_ast_push(a: i64, tag: i64, x: i64, y: i64, z: i64) -> i64;
extern "C" fn fmx_ast_tag(a: i64, n: i64) -> i64;
extern "C" fn fmx_ast_free(a: i64);

fn pool_worker(arg: i64) -> i64 using (FFI) {
    var acc: i64 = arg;
    var i: i64 = 0;
    while i < 2000 {
        var h: i64 = 0;
        raw(FFI) {
            h = fmx_str_new();
            fmx_str_push_i64(h, i);
        }
        var ln: i64 = 0;
        raw(FFI) {
            ln = fmx_str_len(h);
            fmx_str_free(h);
        }
        var a: i64 = 0;
        raw(FFI) {
            a = fmx_ast_new();
        }
        var n: i64 = 0;
        raw(FFI) {
            n = fmx_ast_push(a, 7, i, 0, 0);
        }
        var tg: i64 = 0;
        raw(FFI) {
            tg = fmx_ast_tag(a, n);
            fmx_ast_free(a);
        }
        acc += ln + tg;
        i += 1;
    }
    return acc;
}

fn main() -> i32 using (Spawn, FFI, IO) {
    var scope = thread_scope();
    let w0: sink fn(i64) -> unit = sink fn(arg: i64) {
        let r: i64 = pool_worker(arg);
        if r < 0 { @print("bad"); }
    };
    let w1: sink fn(i64) -> unit = sink fn(arg: i64) {
        let r: i64 = pool_worker(arg);
        if r < 0 { @print("bad"); }
    };
    thread_scope_spawn(inout scope, sink w0, 0);
    thread_scope_spawn(inout scope, sink w1, 1);
    thread_scope_join(inout scope);
    @print("pool_stress_ok");
    return 0;
}
"""
        fmx = self.work / "pool_stress.fmx"
        fmx.write_text(src.replace("__SYNC_PATH__", str(ROOT / "std" / "sync.fmx")), encoding="utf-8")
        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        asan_run, _ = self._compile_run("pool_stress", fmx, "address,undefined")
        self.assertEqual(
            asan_run.returncode,
            0,
            f"ASan+UBSan pool stress failed:\n{asan_run.stdout}\n{asan_run.stderr}",
        )
        self.assertIn("pool_stress_ok", asan_run.stdout)

        tsan_run, _ = self._compile_run("pool_stress", fmx, "thread")
        if tsan_run.returncode != 0 and "unrecognized argument" in (tsan_run.stderr or ""):
            self.skipTest("ThreadSanitizer runtime unavailable on host")
        self.assertEqual(
            tsan_run.returncode,
            0,
            f"TSan pool stress failed:\n{tsan_run.stdout}\n{tsan_run.stderr}",
        )
        self.assertNotIn("WARNING: ThreadSanitizer", tsan_run.stderr)

    def test_runtime_pool_locking_modes_are_thread_safe(self) -> None:
        harness = """\
#include "fermix_std.h"
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>

static void pool_worker(int64_t seed) {
    int64_t i = 0;
    while (i < 1200) {
        int64_t s = fmx_str_new();
        assert(s > 0);
        fmx_str_push_i64(s, seed + i);
        assert(fmx_str_len(s) >= 0);
        fmx_str_free(s);
        int64_t a = fmx_ast_new();
        assert(a > 0);
        int64_t n = fmx_ast_push(a, 3, i, seed, 0);
        assert(n >= 0);
        assert(fmx_ast_tag(a, n) == 3);
        fmx_ast_free(a);
        i += 1;
    }
}

#ifndef USE_FMX_SPAWN
static void *pthread_worker(void *raw) {
    pool_worker((int64_t)(intptr_t)raw);
    return NULL;
}
#endif

int main(void) {
#ifdef USE_FMX_SPAWN
    int64_t t0 = fmx_thread_spawn_i64(pool_worker, 1);
    int64_t t1 = fmx_thread_spawn_i64(pool_worker, 2);
    assert(t0 != 0 && t1 != 0);
    assert(fmx_thread_join(t0) == 0);
    assert(fmx_thread_join(t1) == 0);
#else
    pthread_t th0;
    pthread_t th1;
    assert(pthread_create(&th0, NULL, pthread_worker, (void *)(intptr_t)1) == 0);
    assert(pthread_create(&th1, NULL, pthread_worker, (void *)(intptr_t)2) == 0);
    assert(pthread_join(th0, NULL) == 0);
    assert(pthread_join(th1, NULL) == 0);
#endif
    pool_worker(0);
    puts("ok");
    return 0;
}
"""
        harness_c = self.work / "pool_lock_modes.c"
        harness_c.write_text(harness, encoding="utf-8")
        modes = (
            ("default_library_safe", []),
            ("fmx_single_threaded", ["-DFMX_SINGLE_THREADED", "-DUSE_FMX_SPAWN"]),
        )
        for mode, extra in modes:
            bin_path = self.work / f"pool_lock_modes_{mode}"
            cc = _run(
                [
                    self.cc,
                    self.c_std,
                    "-O1",
                    "-g",
                    "-fwrapv",
                    "-fsanitize=thread",
                    "-fno-omit-frame-pointer",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    *extra,
                    str(harness_c),
                    str(RUNTIME_C),
                    f"-I{RUNTIME_DIR}",
                    *([] if os.name == "nt" else ["-pthread"]),
                    "-o",
                    str(bin_path),
                ]
            )
            if cc.returncode != 0 and "unrecognized argument" in (cc.stderr or ""):
                self.skipTest("ThreadSanitizer runtime unavailable on host")
            self.assertEqual(cc.returncode, 0, f"{mode} compile failed:\n{cc.stdout}\n{cc.stderr}")
            run = _run([str(bin_path)], env=asan_env(halt_on_error=True))
            self.assertEqual(run.returncode, 0, f"{mode} run failed:\n{run.stdout}\n{run.stderr}")
            self.assertEqual(run.stdout.strip(), "ok")
            self.assertNotIn("WARNING: ThreadSanitizer", run.stderr)

    def test_channel_recv_option_zero_payload(self) -> None:
        src = """module chan_recv_option_zero;
import "__SYNC_PATH__";

fn main() -> i32 using (Spawn, FFI, Mem, Alloc) {
    // 1. Direct ChannelI64: payload 0 must arrive as OptionI64.Some(0), never None.
    var direct: ChannelI64 = chan_new(4);
    if !chan_send(inout direct, 0) { return 1; }
    if !chan_send(inout direct, 42) { return 2; }
    if !chan_send(inout direct, 0) { return 3; }
    if !chan_send(inout direct, -7) { return 4; }
    chan_close(inout direct);

    let first_is_zero: bool = match chan_recv(inout direct) {
        OptionI64.Some(v) => v == 0,
        OptionI64.None => false,
    };
    if !first_is_zero { return 5; }

    var direct_count: i64 = 0;
    var direct_sum: i64 = 0;
    while let OptionI64.Some(item) = chan_recv(inout direct) {
        direct_count += 1;
        direct_sum += item;
    }
    if direct_count != 3 || direct_sum != 35 { return 6; }

    let direct_closed: bool = match chan_recv(inout direct) {
        OptionI64.Some(_) => false,
        OptionI64.None => true,
    };
    if !direct_closed { return 7; }

    // 2. Threaded Arc[ChannelI64]: three 0 payloads interleaved across threads.
    var ch: Arc[ChannelI64] = arc_new.[ChannelI64](chan_new(4));
    var pch: Arc[ChannelI64] = arc_clone.[ChannelI64](inout ch);
    let w_producer: sink fn(i64) -> unit = sink [pch] fn(_arg: i64) {
        arc_chan_send(inout pch, 0);
        arc_chan_send(inout pch, 10);
        arc_chan_send(inout pch, 0);
        arc_chan_send(inout pch, 32);
        arc_chan_send(inout pch, 0);
        arc_chan_close(inout pch);
    };
    var producer: JoinHandle = spawn(sink w_producer, 0);

    var count: i64 = 0;
    var sum: i64 = 0;
    while let OptionI64.Some(item) = arc_chan_recv(inout ch) {
        count += 1;
        sum += item;
    }
    join_handle_join(inout producer);

    if count != 5 || sum != 42 { return 8; }

    let arc_closed: bool = match arc_chan_recv(inout ch) {
        OptionI64.Some(_) => false,
        OptionI64.None => true,
    };
    if !arc_closed { return 9; }
    return 0;
}
"""
        fmx = self.work / "chan_recv_option_zero.fmx"
        fmx.write_text(
            src.replace("__SYNC_PATH__", str(ROOT / "std" / "sync.fmx")),
            encoding="utf-8",
        )
        chk = _run([str(self.fermix1), "check", str(fmx)])
        self.assertEqual(chk.returncode, 0, f"check failed:\n{chk.stdout}\n{chk.stderr}")

        asan_run, _ = self._compile_run("chan_recv_option_zero", fmx, "address,undefined")
        self.assertEqual(
            asan_run.returncode,
            0,
            f"ASan+UBSan channel Option test failed:\n{asan_run.stdout}\n{asan_run.stderr}",
        )

    def test_negative_escape_and_capability_diagnostics(self) -> None:
        cases = (
            (
                "missing_spawn_cap",
                "E5002",
                """module missing_spawn_cap;
import "__SYNC_PATH__";
fn main() -> i32 using (FFI) {
    let w: sink fn(i64) -> unit = sink fn(_a: i64) { };
    let h = spawn(sink w, 0);
    return 0;
}
""",
            ),
            (
                "non_send_capture",
                "E5001",
                """module non_send_capture;
import "__SYNC_PATH__";
fn main() -> i32 using (Spawn, FFI, Alloc) {
    let p: *u8 = @null_ptr.[u8]();
    spawn(sink [p] fn(_a: i64) { }, 0);
    return 0;
}
""",
            ),
            (
                "use_after_sink",
                "E1002",
                """module use_after_sink;
import "__SYNC_PATH__";
fn main() -> i32 using (Alloc) {
    var x: i64 = 1;
    let w: sink fn(i64) -> unit = sink [x] fn(_a: i64) { };
    let y: i64 = x;
    return 0;
}
""",
            ),
        )
        for name, expected_code, source in cases:
            proc = self._check(name, source.replace("__SYNC_PATH__", str(ROOT / "std" / "sync.fmx")))
            combined = f"{proc.stdout}\n{proc.stderr}"
            self.assertNotEqual(proc.returncode, 0, f"{name} unexpectedly passed check")
            self.assertIn(expected_code, combined, f"{name} missing {expected_code}:\n{combined}")


if __name__ == "__main__":
    unittest.main()
