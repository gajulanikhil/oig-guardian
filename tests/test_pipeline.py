"""
tests/test_pipeline.py
-----------------------
Integration tests for the pipeline orchestrator.
Tests the validator-only path (no API key needed).

Run with:  pytest tests/test_pipeline.py -v
"""

import pytest
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from agents.pipeline import run_pipeline

DATA_DIR = "data/raw"


def test_pipeline_validator_only():
    """Full pipeline runs without API key when explain=False."""
    with tempfile.TemporaryDirectory() as tmp:
        result = run_pipeline(
            data_dir=DATA_DIR,
            output_dir=tmp,
            explain=False,
            remediate=False,
            verbose=False,
        )
    assert result["flags"] > 0, "Pipeline should detect at least one flag"
    assert "audit_report" in result


def test_audit_report_is_valid_json():
    """audit_report.json is valid JSON with expected structure."""
    with tempfile.TemporaryDirectory() as tmp:
        result = run_pipeline(
            data_dir=DATA_DIR,
            output_dir=tmp,
            explain=False,
            remediate=False,
            verbose=False,
        )
        with open(result["audit_report"]) as f:
            report = json.load(f)

    assert "run_timestamp" in report
    assert "total_flags" in report
    assert "flags" in report
    assert isinstance(report["flags"], list)
    assert report["total_flags"] == len(report["flags"])


def test_flag_count_matches_expected_range():
    """With 5000 claims at 15.8% error rate, expect 700-900 flags minimum."""
    with tempfile.TemporaryDirectory() as tmp:
        result = run_pipeline(
            data_dir=DATA_DIR,
            output_dir=tmp,
            explain=False,
            remediate=False,
            verbose=False,
        )
    # Allow some variance — validator may catch slightly more or fewer than planted
    assert 500 <= result["flags"] <= 1200, (
        f"Unexpected flag count: {result['flags']}. "
        "Check that data was generated correctly."
    )


def test_all_10_error_types_detected():
    """Every one of the 10 error codes should appear in output."""
    expected_codes = {
        "E1_INPATIENT_OVERLAP", "E2_POST_DEATH", "E3_INCARCERATION",
        "E4_CREDENTIAL_MISMATCH", "E5_UA_UNSUPPORTED", "E6_GHOST_CLOCKIN",
        "E6B_EVV_OVERLAP", "E7_EXCLUDED_STAFF", "E8_NO_AUTH", "E9_UNSUPPORTED_UNITS",
    }
    with tempfile.TemporaryDirectory() as tmp:
        result = run_pipeline(
            data_dir=DATA_DIR,
            output_dir=tmp,
            explain=False,
            remediate=False,
            verbose=False,
        )
        with open(result["audit_report"]) as f:
            report = json.load(f)

    detected_codes = {flag["error_code"] for flag in report["flags"]}
    missing = expected_codes - detected_codes
    assert not missing, f"These error types were not detected: {missing}"
