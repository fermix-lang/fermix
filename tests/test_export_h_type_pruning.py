"""Contract tests for transitive public ABI type pruning in `export-h` and `emit --lib`.

Verifies:
1. Unexported internal structs, enums, type aliases, BitSets, and internal
   Result typedefs — including unreachable structs that reference exported
   structs — are pruned from generated `.h` headers for both `export-h` and
   `emit --lib`, and both commands produce identical headers.
2. Directly referenced and transitively nested types (out-of-order struct
   definitions, fixed arrays, pointers, slices, BitSets, enums, resilient
   handles, and self-referential pointer structs) are retained in `.h` in valid
   topological dependency order.
3. Internal-only types referenced by `resilient` struct private fields or
   internal functions stay in `.c` for `emit --lib` and never leak into `.h`.
4. Standalone C callers `#include`ing the generated `.h` and linking the
   generated `.c` compile with `-Wall -Wextra -Wpedantic -Werror` and run
   correctly under both C23 and C11 (caller in `-std=c11`, library `.c` in
   `-std=c23`), and `.h` contains no unguarded C23-only syntax.
5. Modules with only primitive `export "C"` signatures or zero `export "C"`
   signatures prune all internal structs from `.h`.
"""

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
RUNTIME_C = ROOT / "runtime" / "fermix_std.c"
RUNTIME_INC = ROOT / "runtime"


def _find_compiler() -> str:
    env_cc = os.environ.get("CC")
    if env_cc and shutil.which(env_cc):
        return env_cc
    for candidate in ("clang", "gcc"):
        if shutil.which(candidate):
            return candidate
    raise RuntimeError("No C compiler (clang or gcc) found on PATH")


def _resolve_stage1(work: Path, cc: str) -> Path:
    for env_key in ("FERMIX1_BIN", "FERMIX_STAGE1_BIN", "FERMIX_COMPILER"):
        env_bin = os.environ.get(env_key)
        if env_bin and Path(env_bin).is_file():
            return Path(env_bin)

    exe_suffix = ".exe" if os.name == "nt" else ""
    seed_bin = work / f"seed_fermix1{exe_suffix}"
    flags = [
        cc,
        "-std=c23",
        "-O1",
        "-fwrapv",
        *(["-D_CRT_SECURE_NO_WARNINGS", "-DFMX_SINGLE_THREADED", "-Wl,/stack:16777216"] if os.name == "nt" else ["-pthread"]),
        f"-I{RUNTIME_INC}",
        str(SEED_C),
        str(RUNTIME_C),
        "-o",
        str(seed_bin),
    ]
    subprocess.run(flags, cwd=ROOT, check=True)
    return seed_bin


def _strip_preprocessor_guards(text: str) -> str:
    """Return lines that are not inside `#if ... __STDC_VERSION__ >= 202311L` blocks."""
    out: list[str] = []
    skip_depth = 0
    in_c23_block = False
    for line in text.splitlines():
        stripped = line.strip()
        if not in_c23_block:
            if stripped.startswith("#if") and "202311L" in stripped:
                in_c23_block = True
                skip_depth = 1
                continue
            out.append(line)
        else:
            if stripped.startswith("#if"):
                skip_depth += 1
            elif stripped.startswith(("#elif", "#else")):
                if skip_depth == 1:
                    in_c23_block = False
                    skip_depth = 0
            elif stripped.startswith("#endif"):
                skip_depth -= 1
                if skip_depth == 0:
                    in_c23_block = False
    return "\n".join(out)


def _assert_no_unguarded_c23_syntax(tc: unittest.TestCase, h_text: str) -> None:
    non_c23 = _strip_preprocessor_guards(h_text)
    for token_pat, desc in (
        (r"\[\[\s*maybe_unused\s*\]\]", "unguarded [[maybe_unused]]"),
        (r"\[\[\s*noreturn\s*\]\]", "unguarded [[noreturn]]"),
        (r"\bnullptr\b", "C23 nullptr"),
        (r"\bconstexpr\b", "C23 constexpr"),
        (r"\btypeof\s*\(", "C23 typeof"),
        (r"\bstatic_assert\s*\(", "C23 static_assert keyword"),
        (r"\balignof\s*\(", "C23 alignof keyword"),
    ):
        tc.assertIsNone(
            re.search(token_pat, non_c23),
            f"Header contains {desc} outside C23 guard:\n{h_text}",
        )


COOKIE_API_FMX = """\
module cookie_prune_demo;

enum InternalKind {
    Scratch = 0,
    Temp = 1,
}

enum InternalFlag {
    Dirty = 0,
    Pinned = 1,
}

enum InternalErr {
    BadTmp = 1,
}

struct TempCookie {
    kind: InternalKind,
    flags: BitSet[InternalFlag, u32],
    score: i64,
}

struct InternalScratch {
    slots: [i32; 4],
    tag: u32,
}

type InternalAlias = TempCookie;

struct UnusedWrapper {
    req: ExportedReq,
    temp: TempCookie,
}

struct SecretOpaqueField {
    hidden_code: u64,
}

// Deliberately declared before its dependencies (`NestedPair`, `DeepLeaf`, `CookieSlot`, `CookieMode`, `CookieFlag`).
pub frozen struct ExportedReq {
    pair: NestedPair,
    slots: [CookieSlot; 2],
    mode: CookieMode,
    flags: BitSet[CookieFlag, u32],
}

frozen struct NestedPair {
    leaf: DeepLeaf,
    weight: i32,
}

frozen struct DeepLeaf {
    id: u32,
}

frozen struct CookieSlot {
    port: u16,
    active: u8,
}

enum CookieMode {
    Exact = 0,
    Domain = 1,
}

enum CookieFlag {
    Secure = 0,
    HttpOnly = 1,
}

struct CookieView {
    code: u32,
}

frozen struct ExportedRes {
    total: i64,
    mode: CookieMode,
}

struct ExportedNode {
    val: i32,
    next: *var ExportedNode,
}

resilient struct SessionHandle {
    pub id: u64,
    secret: SecretOpaqueField,
}

fn internal_helper(s: InternalScratch) -> i64 {
    let tmp: TempCookie = TempCookie.{
        kind: InternalKind.Temp,
        flags: 0,
        score: (s.slots[0] as i64) + (s.tag as i64),
    };
    let wrapped: InternalAlias = tmp;
    return wrapped.score;
}

fn internal_fallible(x: i32) -> i32 ! InternalErr {
    if x < 0 {
        fail InternalErr.BadTmp;
    }
    return x + 1;
}

export "C" fn eval_cookie_req(req: ExportedReq, views: Slice[CookieView]) -> ExportedRes {
    let sc: InternalScratch = InternalScratch.{ slots: [1, 2, 3, 4], tag: 5 };
    var acc: i64 = internal_helper(sc);
    acc += (req.pair.leaf.id as i64) + (req.pair.weight as i64);
    acc += (req.slots[0].port as i64) + (req.slots[1].port as i64);
    acc += (req.flags.raw() as i64);
    if views.len > 0 {
        acc += (views[0].code as i64);
    }
    let _ok: i32 = internal_fallible(1) catch { 0 };
    return ExportedRes.{ total: acc, mode: req.mode };
}

export "C" fn walk_node_sum(node: *ExportedNode) -> i32 {
    if node == @null_ptr.[ExportedNode]() {
        return 0;
    }
    return 1;
}

export "C" fn session_id_of(@byref sess: SessionHandle) -> u64 {
    return sess.id;
}
"""

PRIMITIVE_ONLY_FMX = """\
module prim_only_prune;

struct HiddenPair {
    a: i32,
    b: i32,
}

enum HiddenMode {
    Fast = 0,
    Safe = 1,
}

type HiddenAlias = HiddenPair;

struct HiddenOuter {
    inner: HiddenPair,
    mode: HiddenMode,
}

fn hidden_sum(o: HiddenOuter) -> i32 {
    let _a: HiddenAlias = o.inner;
    return o.inner.a + o.inner.b;
}

export "C" fn add_i32(x: i32, y: i32) -> i32 {
    let o: HiddenOuter = HiddenOuter.{
        inner: HiddenPair.{ a: x, b: y },
        mode: HiddenMode.Fast,
    };
    return hidden_sum(o);
}
"""

NO_EXPORT_FMX = """\
module zero_export_prune;

struct InternalOnlyA {
    x: i32,
}

struct InternalOnlyB {
    a: InternalOnlyA,
}

enum InternalOnlyEnum {
    One = 1,
}

fn internal_compute(b: InternalOnlyB) -> i32 {
    return b.a.x + 1;
}
"""


class TestExportHTypePruning(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="fmx_hdr_type_prune_")
        cls.work = Path(cls._tmpdir.name)
        cls.cc = _find_compiler()
        cls.fermix = _resolve_stage1(cls.work, cls.cc)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _emit_pair(self, stem: str, source: str) -> tuple[Path, Path, Path, str, str, str]:
        src_path = self.work / f"{stem}.fmx"
        export_h_path = self.work / f"{stem}_export.h"
        lib_prefix = self.work / stem
        lib_h_path = self.work / f"{stem}.h"
        lib_c_path = self.work / f"{stem}.c"
        src_path.write_text(source, encoding="utf-8")

        res_exp = subprocess.run(
            [str(self.fermix), "export-h", str(src_path), "-o", str(export_h_path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_exp.returncode, 0, msg=f"export-h failed:\n{res_exp.stderr}\n{res_exp.stdout}")

        # Use forward slashes so Windows `emit --lib` extracts the basename cleanly for `#include "<stem>.h"`.
        res_lib = subprocess.run(
            [str(self.fermix), "emit", "--lib", src_path.as_posix(), lib_prefix.as_posix()],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_lib.returncode, 0, msg=f"emit --lib failed:\n{res_lib.stderr}\n{res_lib.stdout}")

        return (
            export_h_path,
            lib_h_path,
            lib_c_path,
            export_h_path.read_text(encoding="utf-8"),
            lib_h_path.read_text(encoding="utf-8"),
            lib_c_path.read_text(encoding="utf-8"),
        )

    def test_prunes_internal_types_and_keeps_transitive_closure_in_order(self) -> None:
        _exp_h, lib_h, lib_c, exp_text, h_text, c_text = self._emit_pair("cookie_prune_demo", COOKIE_API_FMX)

        self.assertEqual(exp_text, h_text, msg="export-h and emit --lib headers must match")
        _assert_no_unguarded_c23_syntax(self, h_text)

        # Unexported internal types (including unreachable wrapper & resilient private field) must be absent from .h.
        for leaked in (
            "TempCookie",
            "InternalScratch",
            "UnusedWrapper",
            "InternalKind",
            "InternalFlag",
            "InternalFlag_BIT_",
            "InternalAlias",
            "InternalErr",
            "__fmx_res_i32_InternalErr",
            "SecretOpaqueField",
        ):
            self.assertNotIn(leaked, h_text, msg=f"Internal symbol {leaked!r} leaked into .h:\n{h_text}")

        # Internal types must still be emitted in .c for emit --lib.
        for kept_in_c in (
            "TempCookie",
            "InternalScratch",
            "InternalKind",
            "InternalAlias",
            "InternalErr",
            "__fmx_res_i32_InternalErr",
            "SecretOpaqueField",
            "struct SessionHandle",
        ):
            self.assertIn(kept_in_c, c_text, msg=f"Internal symbol {kept_in_c!r} missing from .c:\n{c_text}")

        # Directly referenced and transitively nested types must stay in .h.
        for required_in_h in (
            "typedef uint32_t CookieMode;",
            "typedef uint32_t CookieFlag;",
            "#define CookieFlag_BIT_Secure",
            "#define CookieFlag_BIT_HttpOnly",
            "typedef struct DeepLeaf",
            "typedef struct NestedPair",
            "typedef struct CookieSlot",
            "typedef struct ExportedReq",
            "typedef struct CookieView",
            "typedef struct ExportedRes",
            "typedef struct ExportedNode",
            "typedef struct SessionHandle SessionHandle;",
            "FMX_EXPORT ExportedRes eval_cookie_req(",
            "FMX_EXPORT int32_t walk_node_sum(",
            "FMX_EXPORT uint64_t session_id_of(",
        ):
            self.assertIn(required_in_h, h_text, msg=f"Required decl {required_in_h!r} missing from .h:\n{h_text}")

        # Topological order: dependencies must be defined before dependents.
        self.assertLess(h_text.index("DeepLeaf"), h_text.index("typedef struct NestedPair"))
        self.assertLess(h_text.index("typedef struct NestedPair"), h_text.index("typedef struct ExportedReq"))
        self.assertLess(h_text.index("typedef struct CookieSlot"), h_text.index("typedef struct ExportedReq"))
        self.assertLess(h_text.index("typedef uint32_t CookieMode;"), h_text.index("typedef struct ExportedReq"))

        # Standalone caller compiling against .h under both C23 and C11 with -Wall -Wextra -Wpedantic -Werror.
        caller_c = self.work / "cookie_caller.c"
        caller_c.write_text(
            f'#include "{lib_h.name}"\n'
            "int main(void) {\n"
            "    ExportedReq req = {\n"
            "        .pair = { .leaf = { .id = 10u }, .weight = 20 },\n"
            "        .slots = { { .port = 80u, .active = 1u }, { .port = 443u, .active = 1u } },\n"
            "        .mode = CookieMode_Domain,\n"
            "        .flags = CookieFlag_BIT_Secure | CookieFlag_BIT_HttpOnly,\n"
            "    };\n"
            "    CookieView views[1] = { { .code = 7u } };\n"
            "    ExportedRes res = eval_cookie_req(req, views, 1u);\n"
            "    /* 1 + 5 (scratch) + 10 + 20 + 80 + 443 + 3 (flags) + 7 (view) = 569 */\n"
            "    if (res.total != 569 || res.mode != CookieMode_Domain) return 1;\n"
            "    ExportedNode n = { .val = 1, .next = NULL };\n"
            "    if (walk_node_sum(&n) != 1 || walk_node_sum(NULL) != 0) return 2;\n"
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
        )

        # Compile generated .c under C23 strict warnings.
        lib_obj = self.work / "cookie_prune_demo.o"
        c_comp = subprocess.run(
            [
                self.cc,
                "-std=c23",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Wpedantic",
                "-Werror",
                f"-I{self.work}",
                f"-I{RUNTIME_INC}",
                "-c",
                str(lib_c),
                "-o",
                str(lib_obj),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(c_comp.returncode, 0, msg=f"lib .c compile failed:\n{c_comp.stderr}\n{c_text}")

        for caller_std in ("-std=c23", "-std=c11"):
            with self.subTest(caller_std=caller_std):
                caller_obj = self.work / f"cookie_caller_{caller_std[5:]}.o"
                exe_suffix = ".exe" if os.name == "nt" else ""
                exe = self.work / f"cookie_caller_{caller_std[5:]}{exe_suffix}"
                cc_caller = subprocess.run(
                    [
                        self.cc,
                        caller_std,
                        "-O2",
                        "-Wall",
                        "-Wextra",
                        "-Wpedantic",
                        "-Werror",
                        f"-I{self.work}",
                        "-c",
                        str(caller_c),
                        "-o",
                        str(caller_obj),
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    cc_caller.returncode,
                    0,
                    msg=f"caller {caller_std} compile failed:\n{cc_caller.stderr}\n{h_text}",
                )
                link_res = subprocess.run(
                    [
                        self.cc,
                        caller_std,
                        "-O2",
                        str(caller_obj),
                        str(lib_obj),
                        *([] if os.name == "nt" else ["-pthread"]),
                        "-o",
                        str(exe),
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(link_res.returncode, 0, msg=f"link {caller_std} failed:\n{link_res.stderr}")
                run_res = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True, check=False)
                self.assertEqual(run_res.returncode, 0, msg=f"run {caller_std} failed (rc={run_res.returncode}): {run_res.stderr}")

    def test_primitive_only_exports_prune_all_internal_types(self) -> None:
        _exp_h, _lib_h, lib_c, exp_text, h_text, c_text = self._emit_pair("prim_only_prune", PRIMITIVE_ONLY_FMX)
        self.assertEqual(exp_text, h_text)
        _assert_no_unguarded_c23_syntax(self, h_text)

        for leaked in ("HiddenPair", "HiddenMode", "HiddenAlias", "HiddenOuter", "<stdatomic.h>", "fmx_str_t", "FmxClosure"):
            self.assertNotIn(leaked, h_text, msg=f"{leaked!r} leaked into primitive-only .h:\n{h_text}")
        self.assertIn("FMX_EXPORT int32_t add_i32(int32_t x, int32_t y);", h_text)
        self.assertIn("HiddenPair", c_text)
        self.assertIn("HiddenOuter", c_text)

        obj = self.work / "prim_only_prune.o"
        comp = subprocess.run(
            [self.cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Wpedantic", "-Werror", f"-I{self.work}", "-c", str(lib_c), "-o", str(obj)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(comp.returncode, 0, msg=f"prim_only_prune.c failed:\n{comp.stderr}")

    def test_zero_exports_prune_all_internal_types(self) -> None:
        _exp_h, _lib_h, lib_c, exp_text, h_text, c_text = self._emit_pair("zero_export_prune", NO_EXPORT_FMX)
        self.assertEqual(exp_text, h_text)
        _assert_no_unguarded_c23_syntax(self, h_text)

        for leaked in ("InternalOnlyA", "InternalOnlyB", "InternalOnlyEnum", "<stdatomic.h>", "fmx_str_t", "FmxClosure"):
            self.assertNotIn(leaked, h_text, msg=f"{leaked!r} leaked into zero-export .h:\n{h_text}")
        self.assertIn("InternalOnlyA", c_text)
        self.assertIn("InternalOnlyB", c_text)

        obj = self.work / "zero_export_prune.o"
        comp = subprocess.run(
            [self.cc, "-std=c23", "-O2", "-Wall", "-Wextra", "-Wpedantic", "-Werror", f"-I{self.work}", "-c", str(lib_c), "-o", str(obj)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(comp.returncode, 0, msg=f"zero_export_prune.c failed:\n{comp.stderr}")


if __name__ == "__main__":
    unittest.main()
