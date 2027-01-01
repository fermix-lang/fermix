"""Regression tests for Wave 4 S5 runtime, std/sync, and std/slice safety hardening."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_C = REPO_ROOT / "runtime" / "fermix_std.c"
RUNTIME_DIR = REPO_ROOT / "runtime"
SYNC_FMX = REPO_ROOT / "std" / "sync.fmx"
SLICE_FMX = REPO_ROOT / "std" / "slice.fmx"


def _detect_cc_and_std() -> tuple[str, str]:
    for cc in ("gcc", "clang"):
        for std in ("-std=c23", "-std=c2x"):
            probe = subprocess.run(
                [cc, std, "-x", "c", "-c", "-", "-o", os.devnull],
                input="int main(void){return 0;}\n",
                text=True,
                capture_output=True,
                check=False,
            )
            if probe.returncode == 0:
                return cc, std
    raise RuntimeError("No C23/C2x compiler found")


def _find_fermix1() -> Path | None:
    for candidate in (
        REPO_ROOT / "build" / "fermix1",
        REPO_ROOT / "bootstrap" / "build" / "fermix1",
        Path("/tmp/fermix1"),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _asan_env() -> dict[str, str]:
    env = os.environ.copy()
    env["ASAN_OPTIONS"] = "detect_leaks=0:halt_on_error=1:abort_on_error=1"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


class RuntimeSyncSliceSafetyTests(unittest.TestCase):
    work_dir: tempfile.TemporaryDirectory[str]
    work: Path
    cc: str
    c_std: str
    fermix1: Path | None

    @classmethod
    def setUpClass(cls) -> None:
        cls.work_dir = tempfile.TemporaryDirectory(prefix="fmx_w4_s5_")
        cls.work = Path(cls.work_dir.name)
        cls.cc, cls.c_std = _detect_cc_and_std()
        cls.fermix1 = _find_fermix1()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.work_dir.cleanup()

    def _compile_c_harness(
        self,
        name: str,
        source: str,
        *,
        sanitizer: str = "address,undefined",
        extra_flags: tuple[str, ...] = (),
    ) -> Path:
        src_path = self.work / f"{name}.c"
        bin_path = self.work / name
        src_path.write_text(source, encoding="utf-8")
        res = subprocess.run(
            [
                self.cc,
                self.c_std,
                "-O1",
                "-g",
                f"-fsanitize={sanitizer}",
                "-fno-omit-frame-pointer",
                "-Wall",
                "-Wextra",
                "-Werror",
                *extra_flags,
                str(src_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"C compile failed for {name}:\n{res.stdout}\n{res.stderr}",
        )
        return bin_path

    def _tsan_supported(self) -> bool:
        if os.name == "nt":
            return False
        src_path = self.work / "tsan_probe.c"
        bin_path = self.work / "tsan_probe"
        src_path.write_text(
            "#include <pthread.h>\n"
            "static void *worker(void *arg) { return arg; }\n"
            "int main(void) {\n"
            "    pthread_t t;\n"
            "    if (pthread_create(&t, NULL, worker, NULL) != 0) return 1;\n"
            "    return pthread_join(t, NULL) == 0 ? 0 : 1;\n"
            "}\n",
            encoding="utf-8",
        )
        compile_res = subprocess.run(
            [
                self.cc,
                self.c_std,
                "-fsanitize=thread",
                "-pthread",
                str(src_path),
                "-o",
                str(bin_path),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        if compile_res.returncode != 0:
            return False
        run_res = subprocess.run(
            [str(bin_path)],
            text=True,
            capture_output=True,
            check=False,
        )
        return run_res.returncode == 0

    def _compile_run_fmx(self, name: str, source: str) -> subprocess.CompletedProcess[str]:
        assert self.fermix1 is not None
        fmx_path = self.work / f"{name}.fmx"
        c_path = self.work / f"{name}.c"
        bin_path = self.work / name
        fmx_path.write_text(source, encoding="utf-8")
        emit = subprocess.run(
            [str(self.fermix1), "emit", str(fmx_path), str(c_path)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(emit.returncode, 0, f"emit failed:\n{emit.stdout}\n{emit.stderr}")
        cc_args = [
            self.cc,
            self.c_std,
            "-O1",
            "-g",
            "-fwrapv",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            "-Wall",
            "-Wextra",
        ]
        probe = subprocess.run(
            [self.cc, self.c_std, "-x", "c", "-c", "-", "-o", os.devnull],
            input="int f(void){auto x = (struct { int a; }){1}; return x.a;}\n",
            text=True,
            capture_output=True,
            check=False,
        )
        if probe.returncode != 0:
            cc_args.append("-Dauto=__auto_type")
        else:
            cc_args.append("-Werror")
        cc = subprocess.run(
            [
                *cc_args,
                str(c_path),
                str(RUNTIME_C),
                f"-I{RUNTIME_DIR}",
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(bin_path),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(cc.returncode, 0, f"cc failed:\n{cc.stdout}\n{cc.stderr}")
        return subprocess.run(
            [str(bin_path)],
            env=_asan_env(),
            text=True,
            capture_output=True,
            check=False,
        )

    def test_sync_static_contracts(self) -> None:
        text = SYNC_FMX.read_text(encoding="utf-8")
        self.assertIn('fermix_trap("thread_scope_spawn exceeded THREAD_SCOPE_MAX")', text)
        self.assertNotIn("if s.count >= THREAD_SCOPE_MAX {\n        return;\n    }", text)
        self.assertIn("pub enum OptionI64", text)
        self.assertIn("fmx_chan_recv_opt", text)
        self.assertNotIn("fmx_chan_recv(", text)
        self.assertIn("pub fn chan_recv(inout ch: ChannelI64) -> OptionI64", text)
        self.assertIn("pub fn arc_chan_recv(inout a: Arc[ChannelI64]) -> OptionI64", text)
        for fn_name in (
            "arc_clone",
            "arc_ptr",
            "arc_get",
            "arc_atomic_load",
            "arc_atomic_fetch_add",
            "arc_mutex_with",
            "arc_mutex_with_add",
            "arc_chan_send",
            "arc_chan_recv",
            "arc_chan_close",
        ):
            idx = text.index(f"pub fn {fn_name}")
            body = text[idx : idx + 260]
            self.assertIn("if a.addr == 0", body, f"{fn_name} missing a.addr == 0 guard")

    def test_slice_static_overflow_guards(self) -> None:
        text = SLICE_FMX.read_text(encoding="utf-8")
        self.assertNotIn("idx < s.start + s.len", text)
        self.assertIn("(idx - s.start) < s.len", text)
        self.assertNotIn("w.pos = w.total_len + 1;", text)
        self.assertIn("if s.len > max_u - s.start", text)

    def test_runtime_int64_min_and_handle_lifecycle(self) -> None:
        harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fermix_std.h"

extern int64_t fmx_arc_ref_add(int64_t ref_addr, int64_t delta);

static void noop_worker(int64_t arg) {
    (void)arg;
}

int main(int argc, char **argv) {
    const char *mode = (argc > 1) ? argv[1] : "ok";

    if (strcmp(mode, "ok") == 0) {
        /* INT64_MIN and negative handles must not trigger signed overflow UB. */
        assert(fmx_str_len(INT64_MIN) == 0);
        assert(fmx_str_len(-1) == 0);
        assert(fmx_str_len(0) == 0);
        assert(fmx_str_byte_at(INT64_MIN, 0) == -1);
        fmx_str_free(INT64_MIN);
        fmx_str_free(-42);
        fmx_str_free(0);

        assert(fmx_ast_tag(INT64_MIN, 0) == -1);
        assert(fmx_ast_tag(-7, 0) == -1);
        fmx_ast_free(INT64_MIN);
        fmx_ast_free(-7);
        fmx_ast_free(0);

        /* Valid concurrency lifecycle */
        int64_t a = fmx_atomic_new(10);
        assert(fmx_atomic_fetch_add(a, 5) == 10);
        assert(fmx_atomic_load(a) == 15);
        assert(fmx_atomic_fetch_sub(a, 5) == 15);
        assert(fmx_atomic_load(a) == 10);
        fmx_atomic_free(a);

        /* INT64_MIN delta must subtract via atomic fetch_sub without signed UB. */
        int64_t edge = fmx_atomic_new(5);
        assert(fmx_atomic_fetch_sub(edge, INT64_MIN) == 5);
        assert(fmx_atomic_load(edge) == INT64_MIN + 5);
        assert(fmx_atomic_fetch_sub(edge, INT64_MIN) == INT64_MIN + 5);
        assert(fmx_atomic_load(edge) == 5);
        fmx_atomic_free(edge);

        int64_t min_edge = fmx_atomic_new(INT64_MIN);
        assert(fmx_atomic_fetch_sub(min_edge, INT64_MIN) == INT64_MIN);
        assert(fmx_atomic_load(min_edge) == 0);
        fmx_atomic_free(min_edge);

        int64_t m = fmx_mutex_new(20);
        assert(fmx_mutex_with_add(m, 7) == 27);
        fmx_mutex_free(m);

        int64_t ch = fmx_chan_new(4);
        int64_t ch_val = -1;
        assert(fmx_chan_send(ch, 0) == 1);
        assert(fmx_chan_send(ch, 99) == 1);
        assert(fmx_chan_recv_opt(ch, &ch_val) == 1 && ch_val == 0);
        assert(fmx_chan_recv(ch) == 99);
        fmx_chan_close(ch);
        ch_val = 123;
        assert(fmx_chan_recv_opt(ch, &ch_val) == 0 && ch_val == 0);
        assert(fmx_chan_recv_opt(ch, NULL) == 0);
        fmx_chan_free(ch);

        /* Thread join twice returns -1 safely instead of crashing. */
        int64_t tid = fmx_thread_spawn_i64(noop_worker, 1);
        assert(fmx_thread_join(tid) == 0);
        assert(fmx_thread_join(tid) == -1);
        assert(fmx_thread_join(INT64_MIN) == -1);
        printf("RUNTIME_OK\n");
        return 0;
    }

    if (strcmp(mode, "atomic_uaf") == 0) {
        int64_t a = fmx_atomic_new(1);
        fmx_atomic_free(a);
        (void)fmx_atomic_load(a);
        return 0;
    }
    if (strcmp(mode, "atomic_double_free") == 0) {
        int64_t a = fmx_atomic_new(1);
        fmx_atomic_free(a);
        fmx_atomic_free(a);
        return 0;
    }
    if (strcmp(mode, "mutex_wrong_kind") == 0) {
        int64_t a = fmx_atomic_new(1);
        (void)fmx_mutex_lock_get(a);
        return 0;
    }
    if (strcmp(mode, "chan_forged") == 0) {
        (void)fmx_chan_recv(INT64_MIN);
        return 0;
    }
    if (strcmp(mode, "chan_opt_forged") == 0) {
        int64_t v = 0;
        (void)fmx_chan_recv_opt(INT64_MIN, &v);
        return 0;
    }
    if (strcmp(mode, "mutex_double_free") == 0) {
        int64_t m = fmx_mutex_new(1);
        fmx_mutex_free(m);
        fmx_mutex_free(m);
        return 0;
    }
    if (strcmp(mode, "chan_double_free") == 0) {
        int64_t ch = fmx_chan_new(1);
        fmx_chan_free(ch);
        fmx_chan_free(ch);
        return 0;
    }
    if (strcmp(mode, "atomic_stale_reuse") == 0) {
        int64_t old = fmx_atomic_new(1);
        fmx_atomic_free(old);
        int64_t fresh = fmx_atomic_new(2);
        assert(fresh > 0 && fresh != old);
        assert(fmx_atomic_load(fresh) == 2);
        (void)fmx_atomic_load(old);
        return 0;
    }
    if (strcmp(mode, "mutex_stale_reuse") == 0) {
        int64_t old = fmx_mutex_new(1);
        fmx_mutex_free(old);
        int64_t fresh = fmx_mutex_new(2);
        assert(fresh > 0 && fresh != old);
        assert(fmx_mutex_lock_get(fresh) == 2);
        fmx_mutex_set_unlock(fresh, 3);
        (void)fmx_mutex_lock_get(old);
        return 0;
    }
    if (strcmp(mode, "chan_stale_reuse") == 0) {
        int64_t old = fmx_chan_new(1);
        fmx_chan_free(old);
        int64_t fresh = fmx_chan_new(2);
        assert(fresh > 0 && fresh != old);
        assert(fmx_chan_send(fresh, 7) == 1);
        assert(fmx_chan_recv(fresh) == 7);
        (void)fmx_chan_recv(old);
        return 0;
    }
    if (strcmp(mode, "arc_misaligned") == 0) {
        (void)fmx_arc_ref_add(3, 1);
        return 0;
    }
    return 2;
}
"""
        bin_path = self._compile_c_harness("runtime_safety", harness)
        ok = subprocess.run(
            [str(bin_path), "ok"],
            env=_asan_env(),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(ok.returncode, 0, f"ok failed:\n{ok.stdout}\n{ok.stderr}")
        self.assertIn("RUNTIME_OK", ok.stdout)

        trap_cases = [
            ("atomic_uaf", "invalid or freed AtomicI64 handle"),
            ("atomic_double_free", "invalid or double-freed AtomicI64 handle"),
            ("mutex_wrong_kind", "invalid or freed MutexI64 handle"),
            ("chan_forged", "invalid or freed ChannelI64 handle"),
            ("chan_opt_forged", "invalid or freed ChannelI64 handle"),
            ("mutex_double_free", "invalid or double-freed MutexI64 handle"),
            ("chan_double_free", "invalid or double-freed ChannelI64 handle"),
            ("atomic_stale_reuse", "invalid or freed AtomicI64 handle"),
            ("mutex_stale_reuse", "invalid or freed MutexI64 handle"),
            ("chan_stale_reuse", "invalid or freed ChannelI64 handle"),
            ("arc_misaligned", "invalid Arc refcount address"),
        ]
        for mode, expected_msg in trap_cases:
            res = subprocess.run(
                [str(bin_path), mode],
                env=_asan_env(),
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0, f"{mode} should trap")
            self.assertIn(expected_msg, res.stderr, f"{mode} missing trap msg: {res.stderr}")

    def test_concurrency_handles_survive_concurrent_free(self) -> None:
        harness = r"""
#if !defined(_WIN32)
#define _POSIX_C_SOURCE 200809L
#endif
#include <assert.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#if defined(_WIN32)
#include <windows.h>
#else
#include <sched.h>
#include <time.h>
#endif
#include "fermix_std.h"

static _Atomic int g_hook_armed = 0;
static _Atomic int g_hook_kind = 0;
static _Atomic int g_hook_entered = 0;
static _Atomic int g_hook_release = 0;

static void test_yield(void) {
#if defined(_WIN32)
    Sleep(0);
#else
    sched_yield();
#endif
}

static void test_sleep_ms(int ms) {
#if defined(_WIN32)
    Sleep((DWORD)ms);
#else
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (long)(ms % 1000) * 1000000L;
    (void)nanosleep(&ts, NULL);
#endif
}

void fmx_conc_test_hook(int kind) {
    if (!atomic_load_explicit(&g_hook_armed, memory_order_acquire)) {
        return;
    }
    if (atomic_load_explicit(&g_hook_kind, memory_order_acquire) != kind) {
        return;
    }
    atomic_store_explicit(&g_hook_entered, 1, memory_order_release);
    while (!atomic_load_explicit(&g_hook_release, memory_order_acquire)) {
        test_yield();
    }
}

static void hook_arm(int kind) {
    atomic_store_explicit(&g_hook_kind, kind, memory_order_relaxed);
    atomic_store_explicit(&g_hook_entered, 0, memory_order_relaxed);
    atomic_store_explicit(&g_hook_release, 0, memory_order_relaxed);
    atomic_store_explicit(&g_hook_armed, 1, memory_order_release);
}

static void hook_release(void) {
    atomic_store_explicit(&g_hook_armed, 0, memory_order_release);
    atomic_store_explicit(&g_hook_release, 1, memory_order_release);
}

typedef struct AtomicJob {
    int64_t handle;
    int64_t previous;
} AtomicJob;

static void atomic_worker(int64_t arg) {
    AtomicJob *job = (AtomicJob *)(intptr_t)arg;
    job->previous = fmx_atomic_fetch_add(job->handle, 7);
}

static void test_atomic_free_while_borrowed(void) {
    for (int i = 0; i < 64; ++i) {
        int64_t handle = fmx_atomic_new(10);
        AtomicJob job = { .handle = handle, .previous = -1 };
        hook_arm(1);
        int64_t tid = fmx_thread_spawn_i64(atomic_worker, (int64_t)(intptr_t)&job);
        assert(tid > 0);
        while (!atomic_load_explicit(&g_hook_entered, memory_order_acquire)) {
            test_yield();
        }
        fmx_atomic_free(handle);
        hook_release();
        assert(fmx_thread_join(tid) == 0);
        assert(job.previous == 10);
    }
}

typedef struct AtomicStressJob {
    int64_t handle;
} AtomicStressJob;

static void atomic_stress_worker(int64_t arg) {
    AtomicStressJob *job = (AtomicStressJob *)(intptr_t)arg;
    for (int i = 0; i < 2000; ++i) {
        (void)fmx_atomic_fetch_add(job->handle, 1);
    }
}

static void test_atomic_concurrent_operations(void) {
    int64_t handle = fmx_atomic_new(0);
    AtomicStressJob job = { .handle = handle };
    int64_t tids[4];
    for (int i = 0; i < 4; ++i) {
        tids[i] = fmx_thread_spawn_i64(atomic_stress_worker, (int64_t)(intptr_t)&job);
        assert(tids[i] > 0);
    }
    for (int i = 0; i < 4; ++i) {
        assert(fmx_thread_join(tids[i]) == 0);
    }
    assert(fmx_atomic_load(handle) == 8000);
    fmx_atomic_free(handle);
}

typedef struct MutexJob {
    int64_t handle;
    _Atomic int locked;
    _Atomic int release;
    _Atomic int unlocked;
} MutexJob;

static void mutex_worker(int64_t arg) {
    MutexJob *job = (MutexJob *)(intptr_t)arg;
    int64_t value = fmx_mutex_lock_get(job->handle);
    atomic_store_explicit(&job->locked, 1, memory_order_release);
    while (!atomic_load_explicit(&job->release, memory_order_acquire)) {
        test_yield();
    }
    fmx_mutex_set_unlock(job->handle, value + 1);
    atomic_store_explicit(&job->unlocked, 1, memory_order_release);
}

static void test_mutex_free_while_locked(void) {
    for (int i = 0; i < 64; ++i) {
        int64_t handle = fmx_mutex_new(5);
        MutexJob job;
        job.handle = handle;
        atomic_init(&job.locked, 0);
        atomic_init(&job.release, 0);
        atomic_init(&job.unlocked, 0);
        int64_t tid = fmx_thread_spawn_i64(mutex_worker, (int64_t)(intptr_t)&job);
        assert(tid > 0);
        while (!atomic_load_explicit(&job.locked, memory_order_acquire)) {
            test_yield();
        }
        fmx_mutex_free(handle);
        atomic_store_explicit(&job.release, 1, memory_order_release);
        assert(fmx_thread_join(tid) == 0);
        assert(atomic_load_explicit(&job.unlocked, memory_order_acquire) == 1);
    }
}

typedef struct ChanJob {
    int64_t handle;
    int mode;
    int64_t result;
    int64_t value;
} ChanJob;

static void chan_worker(int64_t arg) {
    ChanJob *job = (ChanJob *)(intptr_t)arg;
    if (job->mode == 0) {
        job->result = fmx_chan_recv_opt(job->handle, &job->value);
    } else {
        job->result = fmx_chan_send(job->handle, 99);
    }
}

static void test_channel_free_while_blocked(void) {
    for (int i = 0; i < 32; ++i) {
        int64_t handle = fmx_chan_new(1);
        ChanJob job = { .handle = handle, .mode = 0, .result = -1, .value = -1 };
        hook_arm(3);
        int64_t tid = fmx_thread_spawn_i64(chan_worker, (int64_t)(intptr_t)&job);
        assert(tid > 0);
        while (!atomic_load_explicit(&g_hook_entered, memory_order_acquire)) {
            test_yield();
        }
        hook_release();
        test_sleep_ms(1);
        fmx_chan_free(handle);
        assert(fmx_thread_join(tid) == 0);
        assert(job.result == 0);
        assert(job.value == 0);
    }
    for (int i = 0; i < 32; ++i) {
        int64_t handle = fmx_chan_new(1);
        assert(fmx_chan_send(handle, 1) == 1);
        ChanJob job = { .handle = handle, .mode = 1, .result = -1, .value = 0 };
        hook_arm(3);
        int64_t tid = fmx_thread_spawn_i64(chan_worker, (int64_t)(intptr_t)&job);
        assert(tid > 0);
        while (!atomic_load_explicit(&g_hook_entered, memory_order_acquire)) {
            test_yield();
        }
        hook_release();
        test_sleep_ms(1);
        fmx_chan_free(handle);
        assert(fmx_thread_join(tid) == 0);
        assert(job.result == 0);
    }
}

int main(void) {
    test_atomic_concurrent_operations();
    test_atomic_free_while_borrowed();
    test_mutex_free_while_locked();
    test_channel_free_while_blocked();
    printf("CONCURRENT_RUNTIME_OK\n");
    return 0;
}
"""
        asan_bin = self._compile_c_harness(
            "runtime_concurrency_asan",
            harness,
            extra_flags=("-DFMX_CONC_TEST_HOOK",),
        )
        ok = subprocess.run(
            [str(asan_bin)],
            env=_asan_env(),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(ok.returncode, 0, f"asan failed:\n{ok.stdout}\n{ok.stderr}")
        self.assertIn("CONCURRENT_RUNTIME_OK", ok.stdout)

        if self._tsan_supported():
            tsan_bin = self._compile_c_harness(
                "runtime_concurrency_tsan",
                harness,
                sanitizer="thread",
                extra_flags=("-DFMX_CONC_TEST_HOOK",),
            )
            tsan_env = os.environ.copy()
            tsan_env["TSAN_OPTIONS"] = "halt_on_error=1:second_deadlock_stack=1"
            tsan = subprocess.run(
                [str(tsan_bin)],
                env=tsan_env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(tsan.returncode, 0, f"tsan failed:\n{tsan.stdout}\n{tsan.stderr}")
            self.assertIn("CONCURRENT_RUNTIME_OK", tsan.stdout)

    def test_str_copy_cstr_snapshot_is_concurrent_safe(self) -> None:
        harness = r"""
#include <assert.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "fermix_std.h"

#define APPEND_COUNT 10000

static _Atomic int g_writer_done = 0;

static void append_worker(int64_t h) {
    for (int i = 0; i < APPEND_COUNT; ++i) {
        fmx_str_push_byte(h, 'a');
    }
    atomic_store_explicit(&g_writer_done, 1, memory_order_release);
}

int main(void) {
    int64_t h = fmx_str_from_cstr("seed");
    assert(h > 0);
    int64_t tid = fmx_thread_spawn_i64(append_worker, h);
    assert(tid > 0);

    char buf[64];
    int copies = 0;
    while (!atomic_load_explicit(&g_writer_done, memory_order_acquire)) {
        int64_t n = fmx_str_copy_cstr(h, buf, sizeof(buf));
        assert(n >= 4 && n <= 4 + APPEND_COUNT);
        size_t expected = ((size_t)n < sizeof(buf)) ? (size_t)n : (sizeof(buf) - 1);
        assert(strlen(buf) == expected);
        assert(buf[expected] == '\0');
        assert(memcmp(buf, "seed", 4) == 0);
        for (size_t i = 4; i < expected; ++i) {
            assert(buf[i] == 'a');
        }
        copies++;
    }
    assert(fmx_thread_join(tid) == 0);

    int64_t final_len = fmx_str_copy_cstr(h, buf, sizeof(buf));
    assert(final_len == 4 + APPEND_COUNT);
    assert(strlen(buf) == sizeof(buf) - 1);
    assert(fmx_str_copy_cstr(h, NULL, 0) == final_len);

    char full[APPEND_COUNT + 8];
    assert(fmx_str_copy_cstr(h, full, sizeof(full)) == final_len);
    assert(strlen(full) == (size_t)final_len);
    assert(memcmp(full, "seed", 4) == 0);
    assert(full[final_len - 1] == 'a');

    fmx_str_free(h);
    (void)copies;
    printf("STR_COPY_CONCURRENT_OK\n");
    return 0;
}
"""
        asan_bin = self._compile_c_harness("runtime_str_copy_asan", harness)
        ok = subprocess.run(
            [str(asan_bin)],
            env=_asan_env(),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(ok.returncode, 0, f"asan failed:\n{ok.stdout}\n{ok.stderr}")
        self.assertIn("STR_COPY_CONCURRENT_OK", ok.stdout)

        if self._tsan_supported():
            tsan_bin = self._compile_c_harness(
                "runtime_str_copy_tsan",
                harness,
                sanitizer="thread",
            )
            tsan_env = os.environ.copy()
            tsan_env["TSAN_OPTIONS"] = "halt_on_error=1:second_deadlock_stack=1"
            tsan = subprocess.run(
                [str(tsan_bin)],
                env=tsan_env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(tsan.returncode, 0, f"tsan failed:\n{tsan.stdout}\n{tsan.stderr}")
            self.assertIn("STR_COPY_CONCURRENT_OK", tsan.stdout)

    def test_slice_overflow_runtime(self) -> None:
        if self.fermix1 is None:
            self.skipTest("fermix1 compiler binary not available")
        src = f"""
import "{SLICE_FMX}";

fn main() -> i32 {{
    let max_u: usize = (-1 as i64) as usize;
    let sp: SliceSpan = span_new(max_u - 2, 10);
    if span_end(sp) != max_u {{
        return 1;
    }}
    if !span_contains(sp, max_u) {{
        return 2;
    }}
    if span_contains(sp, 0) {{
        return 3;
    }}
    var w: WindowIter = windows_with_step(max_u, 2, max_u);
    let first: SliceSpan = windows_next(inout w) catch _e => SliceSpan.{{ start: 0, len: 0 }};
    if first.start != 0 || first.len != 2 {{
        return 4;
    }}
    if windows_has_next(w) {{
        return 5;
    }}
    return 0;
}}
"""
        res = self._compile_run_fmx("slice_overflow", src)
        self.assertEqual(res.returncode, 0, f"slice_overflow failed:\n{res.stdout}\n{res.stderr}")

    def test_thread_scope_overflow_traps(self) -> None:
        if self.fermix1 is None:
            self.skipTest("fermix1 compiler binary not available")
        src = f"""
import "{SYNC_FMX}";

fn main() -> i32 using (Spawn, FFI) {{
    var scope: ThreadScope = thread_scope();
    var i: i64 = 0;
    while i <= THREAD_SCOPE_MAX {{
        let w: sink fn(i64) -> unit = sink fn(_x: i64) -> unit {{}};
        thread_scope_spawn(inout scope, sink w, i);
        i += 1;
    }}
    thread_scope_join(inout scope);
    return 0;
}}
"""
        res = self._compile_run_fmx("scope_overflow", src)
        self.assertNotEqual(res.returncode, 0, "17th spawn must fail closed")
        self.assertIn("thread_scope_spawn exceeded THREAD_SCOPE_MAX", res.stderr)

    def test_arc_null_handle_traps(self) -> None:
        if self.fermix1 is None:
            self.skipTest("fermix1 compiler binary not available")
        src = f"""
import "{SYNC_FMX}";

fn main() -> i32 using (Mem, FFI) {{
    var null_arc: Arc[i64] = Arc.[i64].{{ addr: 0 }};
    let v: i64 = arc_get.[i64](inout null_arc);
    if v == 0 {{
        return 0;
    }}
    return 1;
}}
"""
        res = self._compile_run_fmx("arc_null", src)
        self.assertNotEqual(res.returncode, 0, "arc_get on null Arc must trap")
        self.assertIn("null Arc handle", res.stderr)


if __name__ == "__main__":
    unittest.main()
