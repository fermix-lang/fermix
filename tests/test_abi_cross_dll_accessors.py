"""Tests for Issue #547 Phase 2: cross-DLL-safe VWT/PWT accessor functions.

Verifies:
1. Exported C headers declare `FMX_EXPORT const fermix_vwt_t *fmx_get_vwt_<mod>_<Type>(void);`
   and `FMX_EXPORT const FmxPwt_<mod>_<Iface> *fmx_get_pwt_<mod>_<Iface>_for_<Type>(void);`
   and compile cleanly under `-std=c89`, `-std=c99`, and `-std=c23`.
2. A shared library built with `-fPIC -shared` exports both the legacy `const` data
   symbols and the cross-DLL-safe accessor functions, and a separate C consumer binary
   resolves non-NULL pointers via the accessors that match the exported symbols and
   execute VWT/PWT operations cleanly at runtime.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_C = ROOT / "bootstrap" / "seed" / "fermix1.c"
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"
CC = os.environ.get("CC", "gcc")


def _resolve_compiler(work: Path) -> Path:
    for env_key in ("FERMIX_COMPILER", "FERMIX1_BIN", "FERMIX_STAGE1_BIN"):
        env_bin = os.environ.get(env_key)
        if env_bin and Path(env_bin).is_file():
            return Path(env_bin)

    stage1 = work / "stage1_bin"
    subprocess.run(
        [CC, "-std=c23", "-O1", "-fwrapv", f"-I{RUNTIME_INC}", str(SEED_C), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(stage1)],
        cwd=ROOT,
        check=True,
    )
    stage2_c = work / "stage2.c"
    subprocess.run([str(stage1), "bootstrap/stage1/fermix1.fmx", str(stage2_c)], cwd=ROOT, check=True)
    stage2 = work / "stage2_bin"
    subprocess.run(
        [CC, "-std=c23", "-O1", "-fwrapv", f"-I{RUNTIME_INC}", str(stage2_c), str(RUNTIME_C), *([] if os.name == "nt" else ["-pthread"]), "-o", str(stage2)],
        cwd=ROOT,
        check=True,
    )
    return stage2


FIXTURE_FMX = """\
module cross_dll_demo;

resilient struct Handle {
    value: i64,
    tag: i32,
}

pub interface Meter {
    fn read(self, scale: i64) -> i64;
}

impl Meter for Handle {
    fn read(self, scale: i64) -> i64 {
        return self.value * scale + (self.tag as i64);
    }
}

@export("C") pub fn handle_get_value(@byref h: Handle) -> i64 {
    return h.value;
}

@export("C") pub fn handle_set(inout h: Handle, v: i64, t: i32) {
    h.value = v;
    h.tag = t;
}
"""

FIXTURE_DYN_FMX = """\
module cross_dll_dyn;

pub interface Scaler {
    fn scale(self, x: i64) -> i64;
}

struct Factor {
    k: i64,
}

impl Scaler for Factor {
    fn scale(self, x: i64) -> i64 {
        return self.k * x;
    }
}

fn call_scaler(s: dyn Scaler, x: i64) -> i64 {
    return s.scale(x);
}

@export("C") pub fn scale_with_factor(k: i64, x: i64) -> i64 {
    let f: Factor = Factor.{ k: k };
    return call_scaler(f, x);
}
"""


class TestAbiCrossDllAccessors(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_cross_dll_")
        cls.work = Path(cls._tmpdir.name)
        cls.fermix = _resolve_compiler(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _compile_lib(self, name: str, src_text: str) -> tuple[Path, Path, Path]:
        fmx = self.work / f"{name}.fmx"
        fmx.write_text(src_text, encoding="utf-8")
        hdr = self.work / f"{name}.h"
        c_file = self.work / f"{name}.c"
        so_file = self.work / f"lib{name}.so"

        prefix = self.work / name
        res_lib = subprocess.run(
            [str(self.fermix), "emit", "--lib", str(fmx), str(prefix)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_lib.returncode, 0, msg=f"emit --lib failed:\n{res_lib.stderr}")

        res_so = subprocess.run(
            [
                CC,
                "-std=c23",
                "-O1",
                "-fwrapv",
                "-fPIC",
                "-shared",
                f"-I{self.work}",
                f"-I{RUNTIME_INC}",
                str(c_file),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(so_file),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_so.returncode, 0, msg=f"shared library build failed:\n{res_so.stderr}")
        return hdr, c_file, so_file

    def test_vwt_and_pwt_accessors_headers_and_shared_lib_runtime(self) -> None:
        hdr, _c_file, so_file = self._compile_lib("cross_dll_demo", FIXTURE_FMX)
        hdr_text = hdr.read_text(encoding="utf-8")

        # Both legacy const data symbols and new accessor functions must be declared.
        self.assertIn("FMX_EXPORT extern const fermix_vwt_t fmx_vwt_cross_dll_demo_Handle;", hdr_text)
        self.assertIn("FMX_EXPORT const fermix_vwt_t *fmx_get_vwt_cross_dll_demo_Handle(void);", hdr_text)
        self.assertIn(
            "FMX_EXPORT extern const FmxPwt_cross_dll_demo_Meter fmx_pwt_cross_dll_demo_Meter_for_Handle;",
            hdr_text,
        )
        self.assertIn(
            "FMX_EXPORT const FmxPwt_cross_dll_demo_Meter *fmx_get_pwt_cross_dll_demo_Meter_for_Handle(void);",
            hdr_text,
        )

        # Header must compile cleanly under C89, C99, and C23.
        stub_c = self.work / "hdr_check.c"
        stub_c.write_text('#include "cross_dll_demo.h"\nint main(void) { return 0; }\n', encoding="utf-8")
        for std in ("c89", "c99", "c23"):
            res = subprocess.run(
                [CC, f"-std={std}", "-Wall", "-Wextra", "-Werror", f"-I{self.work}", "-c", str(stub_c), "-o", str(self.work / f"hdr_{std}.o")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, msg=f"header failed under -std={std}:\n{res.stderr}")

        # Separate C consumer links against the shared library and verifies runtime behavior.
        consumer_c = self.work / "consumer_demo.c"
        consumer_c.write_text(
            """\
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "cross_dll_demo.h"

int main(void) {
    const fermix_vwt_t *vwt = fmx_get_vwt_cross_dll_demo_Handle();
    const FmxPwt_cross_dll_demo_Meter *pwt = fmx_get_pwt_cross_dll_demo_Meter_for_Handle();
    uint8_t *buf;
    int64_t got;

    if (!vwt || !pwt) {
        fprintf(stderr, "accessor returned NULL\\n");
        return 1;
    }
    if (vwt != &fmx_vwt_cross_dll_demo_Handle) {
        fprintf(stderr, "VWT accessor mismatch\\n");
        return 2;
    }
    if (pwt != &fmx_pwt_cross_dll_demo_Meter_for_Handle) {
        fprintf(stderr, "PWT accessor mismatch\\n");
        return 3;
    }
    if (vwt->header.abi_magic != FERMIX_VWT_MAGIC || vwt->header.abi_major != FERMIX_ABI_MAJOR || vwt->header.struct_bytes < (uint32_t)sizeof(fermix_vwt_t) || vwt->_pad0 != 0U || vwt->_pad1 != 0U || vwt->reserved[0] != 0U || vwt->reserved[1] != 0U || vwt->size == 0U) {
        fprintf(stderr, "invalid VWT header\\n");
        return 4;
    }
    if (!fmx_pwt_validate_cross_dll_demo_Meter(&pwt->header)) {
        fprintf(stderr, "invalid PWT header\\n");
        return 5;
    }

    buf = (uint8_t *)calloc(1U, (size_t)vwt->size);
    if (!buf) {
        return 6;
    }
    vwt->init_default(buf);
    if (handle_get_value((const Handle *)buf) != 0) {
        free(buf);
        return 7;
    }
    handle_set((Handle *)buf, 21, 5);
    got = fmx_pwt_call_cross_dll_demo_Meter_read(&pwt->header, buf, 2);
    vwt->destroy(buf);
    free(buf);

    if (got != 47) {
        fprintf(stderr, "expected 47, got %lld\\n", (long long)got);
        return 8;
    }
    return 0;
}
""",
            encoding="utf-8",
        )
        consumer_bin = self.work / "consumer_demo"
        res_link = subprocess.run(
            [
                CC,
                "-std=c99",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{self.work}",
                str(consumer_c),
                str(so_file),
                f"-Wl,-rpath,{self.work}",
                "-o",
                str(consumer_bin),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_link.returncode, 0, msg=f"consumer link failed:\n{res_link.stderr}")
        res_run = subprocess.run([str(consumer_bin)], capture_output=True, text=True)
        self.assertEqual(res_run.returncode, 0, msg=f"consumer failed:\n{res_run.stderr}")

    def test_dyn_interface_pwt_accessor_shared_lib(self) -> None:
        fmx = self.work / "cross_dll_dyn.fmx"
        fmx.write_text(FIXTURE_DYN_FMX, encoding="utf-8")
        hdr = self.work / "cross_dll_dyn.h"
        c_file = self.work / "cross_dll_dyn.c"
        so_file = self.work / "libcross_dll_dyn.so"

        res_h = subprocess.run(
            [str(self.fermix), "export-h", str(fmx), "-o", str(hdr)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_h.returncode, 0, msg=f"export-h failed:\n{res_h.stderr}")

        res_emit = subprocess.run(
            [str(self.fermix), "emit", str(fmx), str(c_file)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_emit.returncode, 0, msg=f"emit failed:\n{res_emit.stderr}")

        res_so = subprocess.run(
            [
                CC,
                "-std=c23",
                "-O1",
                "-fwrapv",
                "-fPIC",
                "-shared",
                f"-I{RUNTIME_INC}",
                str(c_file),
                str(RUNTIME_C),
                *([] if os.name == "nt" else ["-pthread"]),
                "-o",
                str(so_file),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_so.returncode, 0, msg=f"shared library build failed:\n{res_so.stderr}")

        hdr_text = hdr.read_text(encoding="utf-8")
        self.assertIn(
            "FMX_EXPORT extern const FmxPwt_cross_dll_dyn_Scaler fmx_pwt_cross_dll_dyn_Scaler_for_Factor;",
            hdr_text,
        )
        self.assertIn(
            "FMX_EXPORT const FmxPwt_cross_dll_dyn_Scaler *fmx_get_pwt_cross_dll_dyn_Scaler_for_Factor(void);",
            hdr_text,
        )

        # Verify shared library actually exports fmx_get_pwt_cross_dll_dyn_Scaler_for_Factor.
        nm_res = subprocess.run(["nm", "-D", "--defined-only", str(so_file)], capture_output=True, text=True)
        self.assertEqual(nm_res.returncode, 0, msg=nm_res.stderr)
        self.assertIn("fmx_get_pwt_cross_dll_dyn_Scaler_for_Factor", nm_res.stdout)


if __name__ == "__main__":
    unittest.main()
