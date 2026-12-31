#!/usr/bin/env python3
"""Contract tests for the thin SARIF 2.1.0 adapter (scripts/diag_to_sarif.py)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "scripts" / "diag_to_sarif.py"


def _run_adapter(
    stdin_text: str | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, str(ADAPTER), *(extra_args or [])]
    return subprocess.run(
        cmd,
        input=stdin_text,
        text=True,
        capture_output=True,
        check=False,
    )


def _assert_valid_sarif_2_1_0(tc: unittest.TestCase, sarif: object) -> None:
    """Validate structural conformance against SARIF 2.1.0 core schema rules."""
    tc.assertIsInstance(sarif, dict)
    assert isinstance(sarif, dict)
    tc.assertEqual(sarif.get("$schema"), "https://json.schemastore.org/sarif-2.1.0.json")
    tc.assertEqual(sarif.get("version"), "2.1.0")
    runs = sarif.get("runs")
    tc.assertIsInstance(runs, list)
    assert isinstance(runs, list)
    tc.assertGreaterEqual(len(runs), 1)
    for run in runs:
        tc.assertIsInstance(run, dict)
        driver = run.get("tool", {}).get("driver")
        tc.assertIsInstance(driver, dict)
        tc.assertIsInstance(driver.get("name"), str)
        tc.assertTrue(driver["name"])
        rules = driver.get("rules")
        tc.assertIsInstance(rules, list)
        rule_ids: list[str] = []
        for rule in rules:
            tc.assertIsInstance(rule, dict)
            rid = rule.get("id")
            tc.assertIsInstance(rid, str)
            tc.assertTrue(rid)
            rule_ids.append(rid)
        tc.assertEqual(len(rule_ids), len(set(rule_ids)), "SARIF rule IDs must be unique")
        declared_rules = set(rule_ids)
        results = run.get("results")
        tc.assertIsInstance(results, list)
        for result in results:
            tc.assertIsInstance(result, dict)
            tc.assertIn(result.get("ruleId"), declared_rules)
            tc.assertIn(result.get("level"), {"error", "warning", "note", "none"})
            msg = result.get("message")
            tc.assertIsInstance(msg, dict)
            tc.assertIsInstance(msg.get("text"), str)
            if "locations" in result:
                locs = result["locations"]
                tc.assertIsInstance(locs, list)
                for loc in locs:
                    phys = loc.get("physicalLocation")
                    tc.assertIsInstance(phys, dict)
                    if "artifactLocation" in phys:
                        tc.assertIsInstance(phys["artifactLocation"].get("uri"), str)
                    if "region" in phys:
                        region = phys["region"]
                        tc.assertIsInstance(region, dict)
                        sl = region.get("startLine")
                        tc.assertIsInstance(sl, int)
                        tc.assertNotIsInstance(sl, bool)
                        tc.assertGreaterEqual(sl, 1)
                        if "startColumn" in region:
                            sc = region["startColumn"]
                            tc.assertIsInstance(sc, int)
                            tc.assertNotIsInstance(sc, bool)
                            tc.assertGreaterEqual(sc, 1)
                        if "endLine" in region:
                            el = region["endLine"]
                            tc.assertIsInstance(el, int)
                            tc.assertNotIsInstance(el, bool)
                            tc.assertGreaterEqual(el, sl)
                        if "endColumn" in region:
                            ec = region["endColumn"]
                            tc.assertIsInstance(ec, int)
                            tc.assertNotIsInstance(ec, bool)
                            tc.assertGreaterEqual(ec, 1)
                            if ("endLine" not in region or region["endLine"] == sl) and "startColumn" in region:
                                tc.assertGreaterEqual(ec, region["startColumn"])
            if "relatedLocations" in result:
                related = result["relatedLocations"]
                tc.assertIsInstance(related, list)
                tc.assertEqual([r.get("id") for r in related], list(range(1, len(related) + 1)))
            if "properties" in result:
                tc.assertIsInstance(result["properties"], dict)


class TestSarifAdapter(unittest.TestCase):
    def test_flat_stage1_array_conversion(self) -> None:
        payload = [
            {
                "file": "app.fmx",
                "severity": "error",
                "line": 12,
                "col": 5,
                "end_col": 11,
                "code": "E2001",
                "function": "main",
                "message": "type mismatch",
                "hint": "expected i64",
                "fix_id": "cast_i64",
            },
            {
                "file": "app.fmx",
                "severity": "warning",
                "line": 20,
                "col": 1,
                "end_col": 4,
                "code": "E2001",
                "function": "helper",
                "message": "duplicate code check",
                "hint": None,
                "fix_id": "none",
            },
        ]
        proc = _run_adapter(json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sarif = json.loads(proc.stdout)
        _assert_valid_sarif_2_1_0(self, sarif)
        self.assertEqual(sarif["$schema"], "https://json.schemastore.org/sarif-2.1.0.json")
        self.assertEqual(sarif["version"], "2.1.0")
        run = sarif["runs"][0]
        self.assertEqual(run["tool"]["driver"]["name"], "fermix")
        self.assertEqual(run["tool"]["driver"]["rules"], [{"id": "E2001"}])
        self.assertEqual(len(run["results"]), 2)

        first = run["results"][0]
        self.assertEqual(first["ruleId"], "E2001")
        self.assertEqual(first["level"], "error")
        self.assertEqual(first["message"]["text"], "type mismatch")
        phys = first["locations"][0]["physicalLocation"]
        self.assertEqual(phys["artifactLocation"]["uri"], "app.fmx")
        self.assertEqual(
            phys["region"],
            {"startLine": 12, "startColumn": 5, "endColumn": 11},
        )
        self.assertEqual(
            first["properties"],
            {"fix_id": "cast_i64", "hint": "expected i64", "function": "main"},
        )

        second = run["results"][1]
        self.assertEqual(second["level"], "warning")
        self.assertEqual(second["properties"], {"function": "helper"})

    def test_spec_envelope_conversion(self) -> None:
        payload = {
            "file": "memory.fmx",
            "diagnostics": [
                {
                    "code": "E0101",
                    "severity": "error",
                    "message": "expected `;` after statement",
                    "span": {
                        "start": 42,
                        "end": 43,
                        "start_line": 3,
                        "start_col": 15,
                        "end_line": 3,
                        "end_col": 16,
                    },
                    "labels": [],
                    "help": "insert `;`",
                }
            ],
        }
        proc = _run_adapter(json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sarif = json.loads(proc.stdout)
        _assert_valid_sarif_2_1_0(self, sarif)
        run = sarif["runs"][0]
        self.assertEqual(run["tool"]["driver"]["rules"], [{"id": "E0101"}])
        result = run["results"][0]
        self.assertEqual(result["ruleId"], "E0101")
        self.assertEqual(result["level"], "error")
        phys = result["locations"][0]["physicalLocation"]
        self.assertEqual(phys["artifactLocation"]["uri"], "memory.fmx")
        self.assertEqual(
            phys["region"],
            {"startLine": 3, "startColumn": 15, "endLine": 3, "endColumn": 16},
        )
        self.assertEqual(result["properties"], {"hint": "insert `;`"})
        self.assertNotIn("relatedLocations", result)

    def test_empty_diagnostics_list(self) -> None:
        for payload in ([], {"file": "empty.fmx", "diagnostics": []}):
            proc = _run_adapter(json.dumps(payload))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            sarif = json.loads(proc.stdout)
            run = sarif["runs"][0]
            self.assertEqual(run["tool"]["driver"]["rules"], [])
            self.assertEqual(run["results"], [])

    def test_severity_mapping(self) -> None:
        payload = [
            {"severity": "error", "code": "E1", "message": "e"},
            {"severity": "fatal", "code": "E2", "message": "f"},
            {"severity": "warning", "code": "W1", "message": "w"},
            {"severity": "info", "code": "I1", "message": "i"},
            {"severity": "note", "code": "N1", "message": "n"},
            {"severity": "help", "code": "H1", "message": "h"},
        ]
        proc = _run_adapter(json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sarif = json.loads(proc.stdout)
        levels = [r["level"] for r in sarif["runs"][0]["results"]]
        self.assertEqual(levels, ["error", "error", "warning", "note", "note", "note"])

    def test_file_input_and_output_flags(self) -> None:
        payload = [
            {
                "file": "sample.fmx",
                "severity": "error",
                "line": 1,
                "col": 1,
                "end_col": 2,
                "code": "E4002",
                "message": "mutation in observe",
                "hint": "remove assignment",
                "fix_id": "remove_mut",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            in_path = Path(tmp) / "diags.json"
            out_path = Path(tmp) / "diags.sarif.json"
            in_path.write_text(json.dumps(payload), encoding="utf-8")
            proc = _run_adapter(extra_args=["--input", str(in_path), "--output", str(out_path)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            sarif = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(sarif["runs"][0]["results"][0]["properties"]["fix_id"], "remove_mut")

    def test_malformed_json_and_invalid_top_level_fail_closed(self) -> None:
        for bad_input in ("{not-json", '"hello"', "123", '{"missing_key": []}', "[123]"):
            proc = _run_adapter(bad_input)
            self.assertNotEqual(proc.returncode, 0, f"expected failure for {bad_input!r}")
            self.assertTrue(proc.stderr.strip(), f"expected stderr message for {bad_input!r}")

    def test_out_of_process_analyzer_pipe_smoke(self) -> None:
        analyzer_code = (
            "import json, sys\n"
            "data = json.load(sys.stdin)\n"
            "filtered = [d for d in data if d.get('severity') == 'error']\n"
            "json.dump(filtered, sys.stdout)\n"
        )
        raw_diags = [
            {
                "file": "mod.fmx",
                "severity": "warning",
                "line": 2,
                "col": 1,
                "end_col": 5,
                "code": "W0001",
                "message": "unused binding",
                "hint": "prefix with _",
                "fix_id": "none",
            },
            {
                "file": "mod.fmx",
                "severity": "error",
                "line": 9,
                "col": 3,
                "end_col": 10,
                "code": "E3001",
                "message": "capability missing",
                "hint": "add using(FFI)",
                "fix_id": "add_cap",
            },
        ]
        analyzer_proc = subprocess.run(
            [sys.executable, "-c", analyzer_code],
            input=json.dumps(raw_diags),
            text=True,
            capture_output=True,
            check=True,
        )
        sarif_proc = _run_adapter(analyzer_proc.stdout)
        self.assertEqual(sarif_proc.returncode, 0, sarif_proc.stderr)
        sarif = json.loads(sarif_proc.stdout)
        results = sarif["runs"][0]["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["ruleId"], "E3001")
        self.assertEqual(results[0]["properties"]["fix_id"], "add_cap")
        _assert_valid_sarif_2_1_0(self, sarif)

    def test_external_analyzer_consumes_fmx_env_v1_envelope_to_sarif(self) -> None:
        """E2E acceptance test: external pure analyzer validates FMX-ENV-V1 wire envelope
        (schema, ir_ver, abi_hash, hir_cfg_lowered, payload_len, FNV-1a-32 checksum),
        rejects tampered/bypass envelopes fail-closed, emits canonical diagnostics JSON,
        and pipes through diag_to_sarif.py to valid SARIF 2.1.0 (docs/ANALYZER_CONTRACT.md).
        """
        fnv_offset = 0x811C9DC5
        fnv_prime = 0x01000193
        u32_mask = 0xFFFFFFFF

        def fnv1a_32(data: bytes) -> int:
            h = fnv_offset
            for b in data:
                h = ((h ^ b) * fnv_prime) & u32_mask
            return h

        def make_envelope(
            payload: str,
            *,
            schema: str = "fcore_v2_hir_cfg",
            ir_ver: str = "2",
            abi_hash: str = "1a2b3c4d",
            hir_cfg_lowered: str = "1",
            payload_len: int | None = None,
            checksum: str | None = None,
        ) -> str:
            raw = payload.encode("utf-8")
            plen = len(raw) if payload_len is None else payload_len
            csum = f"{fnv1a_32(raw):08x}" if checksum is None else checksum
            return (
                f"; FMX-ENV-V1 schema={schema} ir_ver={ir_ver} "
                f"abi_hash={abi_hash} hir_cfg_lowered={hir_cfg_lowered} "
                f"payload_len={plen} checksum={csum}\n{payload}"
            )

        analyzer_script = r"""
import json, re, sys

ENV_RE = re.compile(
    r"^; FMX-ENV-V1 schema=(?P<schema>\S+) ir_ver=(?P<ir_ver>\S+) "
    r"abi_hash=(?P<abi_hash>[0-9a-f]{8}) hir_cfg_lowered=(?P<lowered>[01]) "
    r"payload_len=(?P<plen>[0-9]+) checksum=(?P<csum>[0-9a-f]{8})\n"
)

raw = sys.stdin.read()
m = ENV_RE.match(raw)
if m is None:
    sys.stderr.write("BAD_ENVELOPE\n")
    sys.exit(7)
if m.group("schema") != "fcore_v2_hir_cfg" or m.group("ir_ver") != "2":
    sys.stderr.write("BAD_SCHEMA\n")
    sys.exit(5)
if m.group("lowered") != "1":
    sys.stderr.write("BYPASS\n")
    sys.exit(6)

payload = raw[m.end():]
payload_bytes = payload.encode("utf-8")
if len(payload_bytes) != int(m.group("plen")):
    sys.stderr.write("BAD_ENVELOPE_LEN\n")
    sys.exit(7)

h = 0x811C9DC5
for b in payload_bytes:
    h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
if f"{h:08x}" != m.group("csum"):
    sys.stderr.write("BAD_CHECKSUM\n")
    sys.exit(8)

for line in payload.splitlines():
    stripped = line.lstrip(" \t\r")
    if stripped.startswith(";"):
        if stripped.startswith("; hir_cfg_bypass=1") or stripped.startswith("; lowering_boundary=bypass"):
            sys.stderr.write("BYPASS_MARKER\n")
            sys.exit(6)
    elif stripped:
        break

diags = []
for lineno, line in enumerate(payload.splitlines(), start=1):
    if "effect_call[FFI]" in line:
        diags.append({
            "code": "A9001",
            "severity": "warning",
            "message": "external audit: FFI effect boundary crossed",
            "span": {"start_line": lineno, "start_col": 1, "end_line": lineno, "end_col": len(line) + 1},
            "labels": [],
            "help": "confirm capability contract",
            "fix_id": "none",
        })

json.dump({"file": "audit_target.fcore2", "diagnostics": diags}, sys.stdout)
"""

        sample_payload = (
            "type[0] = i64\n"
            "fn_sig[0] main() -> i32\n"
            "effect_call[FFI] host_log\n"
        )
        valid_env = make_envelope(sample_payload)
        ok_proc = subprocess.run(
            [sys.executable, "-c", analyzer_script],
            input=valid_env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
        sarif_proc = _run_adapter(ok_proc.stdout)
        self.assertEqual(sarif_proc.returncode, 0, sarif_proc.stderr)
        sarif = json.loads(sarif_proc.stdout)
        _assert_valid_sarif_2_1_0(self, sarif)
        results = sarif["runs"][0]["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["ruleId"], "A9001")
        self.assertEqual(results[0]["level"], "warning")
        self.assertEqual(
            results[0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"],
            "audit_target.fcore2",
        )
        self.assertEqual(
            results[0]["locations"][0]["physicalLocation"]["region"]["startLine"],
            3,
        )
        self.assertEqual(
            results[0]["properties"],
            {"hint": "confirm capability contract"},
        )

        # Fail-closed checks for tampered, malformed, wrong-schema, and bypass envelopes.
        bad_cases = [
            ("leading_comment", "; unverified\n" + valid_env, 7),
            ("uppercase_checksum", make_envelope(sample_payload, checksum=f"{fnv1a_32(sample_payload.encode()):08X}"), 7),
            ("bad_schema", make_envelope(sample_payload, schema="fcore_v1"), 5),
            ("bad_ir_ver", make_envelope(sample_payload, ir_ver="1"), 5),
            ("bad_length", make_envelope(sample_payload, payload_len=len(sample_payload.encode()) + 1), 7),
            ("bad_checksum", make_envelope(sample_payload, checksum="00000000"), 8),
            ("hir_cfg_lowered_0", make_envelope(sample_payload, hir_cfg_lowered="0"), 6),
            ("resigned_bypass_marker", make_envelope("; hir_cfg_bypass=1\n" + sample_payload), 6),
        ]
        for label, bad_env, expected_rc in bad_cases:
            with self.subTest(case=label):
                proc = subprocess.run(
                    [sys.executable, "-c", analyzer_script],
                    input=bad_env,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, expected_rc, f"{label}: {proc.stderr}")
                self.assertTrue(proc.stderr.strip(), f"{label} should report error")


    def test_spec_labels_emit_related_locations_and_uri_fallback(self) -> None:
        payload = {
            "file": "memory.fmx",
            "diagnostics": [
                {
                    "code": "E1004",
                    "severity": "error",
                    "message": "conflicting borrow",
                    "span": {
                        "start_line": 10,
                        "start_col": 5,
                        "end_line": 10,
                        "end_col": 12,
                    },
                    "labels": [
                        {
                            "span": {
                                "start_line": 4,
                                "start_col": 9,
                                "end_line": 4,
                                "end_col": 15,
                            },
                            "message": "first borrow occurs here",
                        },
                        {
                            "span": {
                                "file": "span_file.fmx",
                                "start_line": 7,
                                "start_col": 2,
                            },
                            "message": "",
                        },
                        {
                            "file": "override.fmx",
                            "span": {
                                "file": "ignored.fmx",
                                "start_line": 2,
                                "start_col": 1,
                            },
                            "message": "cross-file alias",
                        },
                    ],
                    "help": "shorten first borrow",
                    "fix_id": "none",
                }
            ],
        }
        proc = _run_adapter(json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sarif = json.loads(proc.stdout)
        _assert_valid_sarif_2_1_0(self, sarif)
        result = sarif["runs"][0]["results"][0]
        self.assertEqual(result["properties"], {"hint": "shorten first borrow"})
        related = result["relatedLocations"]
        self.assertEqual(len(related), 3)
        self.assertEqual([r["id"] for r in related], [1, 2, 3])
        self.assertEqual(
            [r["physicalLocation"]["artifactLocation"]["uri"] for r in related],
            ["memory.fmx", "span_file.fmx", "override.fmx"],
        )
        self.assertEqual(
            related[0]["physicalLocation"]["region"],
            {"startLine": 4, "startColumn": 9, "endLine": 4, "endColumn": 15},
        )
        self.assertEqual(related[0]["message"], {"text": "first borrow occurs here"})
        self.assertNotIn("message", related[1])
        self.assertEqual(related[2]["message"], {"text": "cross-file alias"})

    def test_region_rejects_bool_and_inverted_end_line_column_leak(self) -> None:
        payload = [
            {
                "file": "bad_span.fmx",
                "severity": "error",
                "code": "E2001",
                "message": "inverted multi-line span",
                "span": {
                    "start_line": 5,
                    "start_col": 1,
                    "end_line": 3,
                    "end_col": 10,
                },
            },
            {
                "file": "bool_span.fmx",
                "severity": "warning",
                "code": "W0001",
                "message": "boolean line should be ignored",
                "span": {
                    "start_line": True,
                    "start_col": False,
                },
            },
        ]
        proc = _run_adapter(json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        results = json.loads(proc.stdout)["runs"][0]["results"]
        self.assertEqual(
            results[0]["locations"][0]["physicalLocation"]["region"],
            {"startLine": 5, "startColumn": 1},
        )
        self.assertNotIn("region", results[1]["locations"][0]["physicalLocation"])

    def test_invalid_labels_and_spans_fail_closed(self) -> None:
        bad_payloads = [
            {"file": "a.fmx", "diagnostics": [{"code": "E1", "labels": "nope"}]},
            {"file": "a.fmx", "diagnostics": [{"code": "E1", "labels": ["bad"]}]},
            {"file": "a.fmx", "diagnostics": [{"code": "E1", "labels": [{"message": "no span"}]}]},
            {"file": "a.fmx", "diagnostics": [{"code": "E1", "labels": [{"span": {"start_line": 0}}]}]},
            {"file": "a.fmx", "diagnostics": [{"code": "E1", "labels": [{"span": {"start_line": True}}]}]},
            {
                "file": "a.fmx",
                "diagnostics": [
                    {"code": "E1", "labels": [{"span": {"start_line": 5, "end_line": 4}}]}
                ],
            },
            {
                "file": "a.fmx",
                "diagnostics": [
                    {
                        "code": "E1",
                        "labels": [
                            {"span": {"start_line": 3, "start_col": 10, "end_line": 3, "end_col": 5}}
                        ],
                    }
                ],
            },
            {
                "file": "a.fmx",
                "diagnostics": [
                    {"code": "E1", "labels": [{"span": {"start_line": 1}, "message": 42}]}
                ],
            },
        ]
        for payload in bad_payloads:
            proc = _run_adapter(json.dumps(payload))
            self.assertNotEqual(proc.returncode, 0, f"expected fail-closed for {payload!r}")
            self.assertTrue(proc.stderr.strip(), f"expected stderr for {payload!r}")

    def test_empty_file_string_falls_back_to_default_file(self) -> None:
        payload = {
            "file": "default.fmx",
            "diagnostics": [
                {
                    "file": "",
                    "code": "E1001",
                    "severity": "error",
                    "message": "empty diag file should fall back",
                    "span": {"start_line": 2, "start_col": 1},
                    "labels": [
                        {
                            "file": "",
                            "span": {"start_line": 1, "start_col": 1},
                            "message": "label falls back to default",
                        }
                    ],
                }
            ],
        }
        proc = _run_adapter(json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sarif = json.loads(proc.stdout)
        _assert_valid_sarif_2_1_0(self, sarif)
        result = sarif["runs"][0]["results"][0]
        self.assertEqual(
            result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"],
            "default.fmx",
        )
        self.assertEqual(
            result["relatedLocations"][0]["physicalLocation"]["artifactLocation"]["uri"],
            "default.fmx",
        )

    def test_empty_file_string_falls_back_to_span_file(self) -> None:
        payload = {
            "file": "default.fmx",
            "diagnostics": [
                {
                    "file": "",
                    "code": "E1002",
                    "severity": "warning",
                    "message": "empty diag file should prefer span file",
                    "span": {
                        "file": "span_target.fmx",
                        "start_line": 5,
                        "start_col": 3,
                    },
                    "labels": [
                        {
                            "span": {"start_line": 6, "start_col": 1},
                            "message": "inherits resolved span URI",
                        }
                    ],
                }
            ],
        }
        proc = _run_adapter(json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sarif = json.loads(proc.stdout)
        _assert_valid_sarif_2_1_0(self, sarif)
        result = sarif["runs"][0]["results"][0]
        self.assertEqual(
            result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"],
            "span_target.fmx",
        )
        self.assertEqual(
            result["relatedLocations"][0]["physicalLocation"]["artifactLocation"]["uri"],
            "span_target.fmx",
        )

    def test_empty_envelope_file_omits_artifact_location(self) -> None:
        payload = {
            "file": "",
            "diagnostics": [
                {
                    "code": "E1003",
                    "severity": "error",
                    "message": "no usable file URI",
                    "span": {"start_line": 4, "start_col": 2},
                    "labels": [
                        {
                            "file": "",
                            "span": {"start_line": 1, "start_col": 1},
                            "message": "also no usable URI",
                        }
                    ],
                }
            ],
        }
        proc = _run_adapter(json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sarif = json.loads(proc.stdout)
        _assert_valid_sarif_2_1_0(self, sarif)
        result = sarif["runs"][0]["results"][0]
        phys = result["locations"][0]["physicalLocation"]
        self.assertNotIn("artifactLocation", phys)
        self.assertEqual(phys["region"], {"startLine": 4, "startColumn": 2})
        rel_phys = result["relatedLocations"][0]["physicalLocation"]
        self.assertNotIn("artifactLocation", rel_phys)
        self.assertEqual(rel_phys["region"], {"startLine": 1, "startColumn": 1})


if __name__ == "__main__":
    unittest.main()
