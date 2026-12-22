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


if __name__ == "__main__":
    unittest.main()
