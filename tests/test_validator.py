"""
tests/test_validator.py
------------------------
Unit tests for each of the 9 error detection rules in the Validator agent.
Uses ground_truth_error column from claims.csv to measure precision & recall.

Run with:  pytest tests/test_validator.py -v

Targets:
  Recall    > 95%   (catch at least 95% of planted errors)
  Precision > 90%   (at most 10% false positives)
"""

import pytest
import pandas as pd
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from agents.validator import Validator

DATA_DIR = "data/raw"


@pytest.fixture(scope="module")
def validator():
    return Validator(DATA_DIR)


@pytest.fixture(scope="module")
def ground_truth():
    df = pd.read_csv(f"{DATA_DIR}/claims.csv")
    return df.set_index("claim_id")["ground_truth_error"]


@pytest.fixture(scope="module")
def all_flags(validator):
    return validator.run()


@pytest.fixture(scope="module")
def flags_by_code(all_flags):
    result = {}
    for f in all_flags:
        result.setdefault(f.error_code, set()).add(f.claim_id)
    return result


# ── Helper ────────────────────────────────────────────────────────────

def compute_metrics(detected_ids: set, ground_truth: pd.Series, error_code: str):
    """Return precision, recall, TP, FP, FN for one error type."""
    true_positives_set = set(ground_truth[ground_truth == error_code].index)
    tp = len(detected_ids & true_positives_set)
    fp = len(detected_ids - true_positives_set)
    fn = len(true_positives_set - detected_ids)
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall    = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    return precision, recall, tp, fp, fn


# ── Per-error tests ───────────────────────────────────────────────────

@pytest.mark.parametrize("error_code", [
    "E1_INPATIENT_OVERLAP",
    "E2_POST_DEATH",
    "E3_INCARCERATION",
    "E4_CREDENTIAL_MISMATCH",
    "E5_UA_UNSUPPORTED",
    "E6_GHOST_CLOCKIN",
    "E6B_EVV_OVERLAP",
    "E7_EXCLUDED_STAFF",
    "E8_NO_AUTH",
    "E9_UNSUPPORTED_UNITS",
])
def test_recall_above_95(error_code, flags_by_code, ground_truth):
    detected = flags_by_code.get(error_code, set())
    precision, recall, tp, fp, fn = compute_metrics(detected, ground_truth, error_code)
    print(f"\n{error_code}: P={precision:.2%} R={recall:.2%} TP={tp} FP={fp} FN={fn}")
    assert recall >= 0.95, (
        f"{error_code}: recall {recall:.2%} below 95% threshold. "
        f"Missed {fn} errors (FN). Detected {tp}/{tp+fn}."
    )


@pytest.mark.parametrize("error_code", [
    "E1_INPATIENT_OVERLAP",
    "E2_POST_DEATH",
    "E3_INCARCERATION",
    "E4_CREDENTIAL_MISMATCH",
    "E5_UA_UNSUPPORTED",
    "E6_GHOST_CLOCKIN",
    "E6B_EVV_OVERLAP",
    "E7_EXCLUDED_STAFF",
    "E8_NO_AUTH",
    "E9_UNSUPPORTED_UNITS",
])
def test_precision_above_90(error_code, flags_by_code, ground_truth):
    detected = flags_by_code.get(error_code, set())
    precision, recall, tp, fp, fn = compute_metrics(detected, ground_truth, error_code)
    assert precision >= 0.90, (
        f"{error_code}: precision {precision:.2%} below 90% threshold. "
        f"{fp} false positives out of {tp+fp} detections."
    )


# ── Structural tests ──────────────────────────────────────────────────

def test_flags_have_required_fields(all_flags):
    required = {"claim_id", "error_code", "severity", "oig_rule", "evidence"}
    for flag in all_flags:
        missing = required - set(flag.to_dict().keys())
        assert not missing, f"Flag {flag.claim_id} missing fields: {missing}"


def test_all_severities_are_valid(all_flags):
    valid = {"HIGH", "MEDIUM", "LOW"}
    for flag in all_flags:
        assert flag.severity in valid, f"Invalid severity '{flag.severity}' on {flag.claim_id}"


def test_evidence_is_dict(all_flags):
    for flag in all_flags:
        assert isinstance(flag.evidence, dict), f"Evidence not a dict on {flag.claim_id}"
        assert len(flag.evidence) > 0, f"Empty evidence on {flag.claim_id}"


def test_no_duplicate_flags_per_error(all_flags):
    """Same claim_id should not be flagged twice for the same error_code."""
    seen = set()
    for flag in all_flags:
        key = (flag.claim_id, flag.error_code)
        assert key not in seen, f"Duplicate flag: {key}"
        seen.add(key)


def test_overall_recall_across_all_errors(all_flags, ground_truth):
    """At least 93% of ALL planted errors must be detected."""
    detected_ids = {f.claim_id for f in all_flags}
    total_errors = ground_truth.notna().sum()
    caught = sum(1 for cid, code in ground_truth.items()
                 if pd.notna(code) and cid in detected_ids)
    overall_recall = caught / total_errors if total_errors > 0 else 0
    print(f"\nOverall recall: {caught}/{total_errors} = {overall_recall:.2%}")
    assert overall_recall >= 0.93, (
        f"Overall recall {overall_recall:.2%} below 93% target. "
        f"Caught {caught} of {total_errors} planted errors."
    )


# ── Quick smoke test (no data needed) ────────────────────────────────

def test_validator_instantiates():
    v = Validator(DATA_DIR)
    assert v.claims is not None
    assert len(v.claims) > 0


def test_ground_truth_stripped_from_validator():
    """Validator must not expose ground_truth_error column during detection."""
    v = Validator(DATA_DIR)
    assert "ground_truth_error" not in v.claims.columns
