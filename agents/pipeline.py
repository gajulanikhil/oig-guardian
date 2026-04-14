"""
agents/pipeline.py
-------------------
Orchestrates the full three-agent audit pipeline:
  Validator → Explainer → Remediation

Writes output to data/processed/
"""

import os
import json
import time
from datetime import datetime
from pathlib import Path

from agents.validator import Validator
from agents.explainer import Explainer
from agents.remediation import RemediationAgent


def run_pipeline(
    data_dir: str = "data/raw",
    output_dir: str = "data/processed",
    explain: bool = True,
    remediate: bool = True,
    verbose: bool = True,
) -> dict:
    """
    Full pipeline run.

    Args:
        data_dir:    Directory containing the 6 CSV files
        output_dir:  Where to write audit_report.json and remediation_report.json
        explain:     Whether to call Claude for explanations (costs API tokens)
        remediate:   Whether to call Claude for remediation (costs API tokens)
        verbose:     Print progress to stdout

    Returns:
        Summary dict with counts and output file paths
    """
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now().isoformat()

    # ── Stage 1: Validator ────────────────────────────────────────────
    if verbose:
        print(f"\n[1/3] Running Validator Agent...")
    t0 = time.time()
    validator = Validator(data_dir)
    flags = validator.run()
    flags_dicts = [f.to_dict() for f in flags]
    t1 = time.time()

    if verbose:
        print(f"      → {len(flags_dicts)} flags detected in {t1-t0:.2f}s")
        from collections import Counter
        breakdown = Counter(f["error_code"] for f in flags_dicts)
        for code, count in sorted(breakdown.items()):
            print(f"         {code:<30} {count}")

    # Save raw validator output
    audit_report = {
        "run_timestamp": run_ts,
        "data_dir": data_dir,
        "total_flags": len(flags_dicts),
        "flags": flags_dicts,
    }
    audit_path = f"{output_dir}/audit_report.json"
    with open(audit_path, "w") as f:
        json.dump(audit_report, f, indent=2, default=str)

    if not explain:
        return {"flags": len(flags_dicts), "audit_report": audit_path}

    # ── Stage 2: Explainer ────────────────────────────────────────────
    if verbose:
        print(f"\n[2/3] Running Explainer Agent (Claude API)...")
        print(f"      → Explaining {len(flags_dicts)} flags...")
    t2 = time.time()
    explainer = Explainer()
    explained = explainer.explain_batch(flags_dicts)
    t3 = time.time()

    if verbose:
        print(f"      → Done in {t3-t2:.2f}s ({(t3-t2)/max(len(flags_dicts),1):.2f}s/flag)")

    if not remediate:
        explained_path = f"{output_dir}/explained_report.json"
        with open(explained_path, "w") as f:
            json.dump({"run_timestamp": run_ts, "flags": explained}, f, indent=2, default=str)
        return {"flags": len(flags_dicts), "audit_report": audit_path, "explained_report": explained_path}

    # ── Stage 3: Remediation ──────────────────────────────────────────
    if verbose:
        print(f"\n[3/3] Running Remediation Agent (Claude API)...")
        print(f"      → Generating corrections for {len(explained)} flags...")
    t4 = time.time()
    remediation_agent = RemediationAgent()
    remediated = remediation_agent.remediate_batch(explained)
    t5 = time.time()

    if verbose:
        print(f"      → Done in {t5-t4:.2f}s")

    # Save final remediation report
    remediation_path = f"{output_dir}/remediation_report.json"
    remediation_report = {
        "run_timestamp": run_ts,
        "data_dir": data_dir,
        "total_flags": len(remediated),
        "summary": _build_summary(remediated),
        "flags": remediated,
    }
    with open(remediation_path, "w") as f:
        json.dump(remediation_report, f, indent=2, default=str)

    total_time = t5 - t0
    if verbose:
        print(f"\n{'='*55}")
        print(f"  Pipeline complete in {total_time:.1f}s")
        print(f"  Flags detected:    {len(remediated)}")
        s = remediation_report["summary"]
        print(f"  HIGH severity:     {s['high_count']}")
        print(f"  MEDIUM severity:   {s['medium_count']}")
        print(f"  Void recommended:  {s['void_count']}")
        print(f"  Estimated overbill: ${s['estimated_overbill_total']:,.2f}")
        print(f"  Output: {remediation_path}")
        print(f"{'='*55}\n")

    return {
        "flags": len(remediated),
        "audit_report": audit_path,
        "remediation_report": remediation_path,
        "summary": remediation_report["summary"],
    }


def _build_summary(remediated: list[dict]) -> dict:
    from collections import Counter
    severities = Counter(f["severity"] for f in remediated)
    corrections = Counter(f.get("correction_type", "UNKNOWN") for f in remediated)

    total_overbill = 0.0
    for f in remediated:
        ev = f.get("evidence", {})
        total_overbill += float(ev.get("estimated_overbill", 0) or 0)
        if f["error_code"] in ("E1_INPATIENT_OVERLAP","E2_POST_DEATH","E3_INCARCERATION"):
            total_overbill += float(ev.get("billed_amount", 0) or 0)

    return {
        "high_count":              severities.get("HIGH", 0),
        "medium_count":            severities.get("MEDIUM", 0),
        "low_count":               severities.get("LOW", 0),
        "void_count":              corrections.get("VOID_CLAIM", 0),
        "correct_resubmit_count":  corrections.get("CORRECT_AND_RESUBMIT", 0),
        "obtain_docs_count":       corrections.get("OBTAIN_DOCUMENTATION", 0),
        "hold_count":              corrections.get("HOLD_FOR_REVIEW", 0),
        "estimated_overbill_total": round(total_overbill, 2),
        "error_code_breakdown":    dict(Counter(f["error_code"] for f in remediated)),
    }
