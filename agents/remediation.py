"""
agents/remediation.py
----------------------
Takes explained flags and produces:
  1. A structured correction suggestion (what fields to fix)
  2. A draft self-disclosure note the agency can attach if responding to an audit

NEVER writes back to any database. Output is a report for human review only.
"""

import os
import json
import anthropic
from dotenv import load_dotenv

load_dotenv()

CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")

SYSTEM_PROMPT = """You are a Texas Medicaid compliance advisor helping a home health agency correct billing errors before submitting claims to Medicaid.

You will receive a flagged claim with its error explanation. Your job is to produce:
1. A concrete correction suggestion — exactly what fields should be changed or what documentation must be obtained
2. A short self-disclosure draft — a professional note the agency can attach if this error is discovered in an audit

Respond ONLY with a valid JSON object with exactly these fields:
{
  "correction_type": "VOID_CLAIM | CORRECT_AND_RESUBMIT | OBTAIN_DOCUMENTATION | HOLD_FOR_REVIEW",
  "correction_steps": ["Step 1 as a clear action", "Step 2", "Step 3"],
  "field_changes": {"field_name": "corrected_value_or_instruction"},
  "self_disclosure_draft": "A 3-4 sentence professional note. Acknowledge the error factually, state it was identified during internal pre-submission review, describe the corrective action taken, and note the claim will not be submitted until the issue is resolved.",
  "estimated_risk_if_ignored": "One sentence estimating potential financial penalty range based on OIG settlement patterns."
}

correction_type guide:
- VOID_CLAIM: error cannot be corrected (patient deceased, incarcerated, inpatient on that date)
- CORRECT_AND_RESUBMIT: a field can be fixed (wrong modifier, wrong units)
- OBTAIN_DOCUMENTATION: service may be valid but paperwork is missing (no auth, no RN assessment)
- HOLD_FOR_REVIEW: needs human investigation before any action (EVV overlap, excluded staff)

Be specific. Reference actual values from the evidence. Do not use placeholder text like [INSERT DATE].
Do not include any text outside the JSON object."""


class RemediationAgent:
    def __init__(self):
        self.client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

    def remediate_batch(self, explained_flags: list[dict]) -> list[dict]:
        """Add remediation fields to each explained flag."""
        remediated = []
        for flag in explained_flags:
            result = self._remediate_one(flag)
            remediated.append({**flag, **result})
        return remediated

    def _remediate_one(self, flag: dict) -> dict:
        user_msg = f"""Claim ID: {flag['claim_id']}
Error code: {flag['error_code']}
Severity: {flag['severity']}
OIG Rule: {flag['oig_rule']}
Evidence: {json.dumps(flag['evidence'], indent=2)}
Plain explanation: {flag.get('plain_explanation', '')}
Recommended admin action: {flag.get('admin_action', '')}

Provide correction steps and a self-disclosure draft for this claim."""

        try:
            response = self.client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=1024,
                temperature=0,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_msg}]
            )
            text = response.content[0].text.strip()
            parsed = json.loads(text)
            return {
                "correction_type":           parsed.get("correction_type", "HOLD_FOR_REVIEW"),
                "correction_steps":          parsed.get("correction_steps", []),
                "field_changes":             parsed.get("field_changes", {}),
                "self_disclosure_draft":     parsed.get("self_disclosure_draft", ""),
                "estimated_risk_if_ignored": parsed.get("estimated_risk_if_ignored", ""),
            }
        except Exception as e:
            return {
                "correction_type":           "HOLD_FOR_REVIEW",
                "correction_steps":          [f"Manual review required — remediation unavailable: {str(e)}"],
                "field_changes":             {},
                "self_disclosure_draft":     "Internal review identified a potential billing error. Claim held pending manual review.",
                "estimated_risk_if_ignored": "Unknown — see OIG settlement history for this error type.",
            }
