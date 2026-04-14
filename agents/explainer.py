"""
agents/explainer.py
--------------------
Takes a list of FlaggedClaim dicts from the Validator and calls Claude
to produce plain-English explanations targeted at a billing admin
(not a data scientist).

Returns a list of ExplainedFlag dicts adding:
  - plain_explanation   (what went wrong, in 2-3 sentences)
  - admin_action        (what the billing admin should do right now)
  - risk_level_reason   (why this severity)
"""

import os
import json
import anthropic
from dotenv import load_dotenv

load_dotenv()

CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")

SYSTEM_PROMPT = """You are a Texas Medicaid compliance specialist reviewing flagged billing claims for a home health agency.

Your job is to explain billing errors to a non-technical billing administrator in plain, clear language. 
Do NOT use jargon. Write as if you are talking to a billing coordinator who understands their job but is not a compliance lawyer.

For each flagged claim, you will receive:
- The error code and OIG rule violated
- The specific evidence values that triggered the flag

You must respond with ONLY a valid JSON object with exactly these three fields:
{
  "plain_explanation": "2-3 sentences explaining what the problem is and why it matters. Be specific — reference the actual dates, values, or names from the evidence.",
  "admin_action": "One clear sentence telling the billing admin what to do before this claim is submitted. Start with an action verb.",
  "risk_level_reason": "One sentence explaining why this is HIGH/MEDIUM/LOW severity in terms of financial or legal risk."
}

Do not include any text outside the JSON object. Do not use markdown backticks."""


class Explainer:
    def __init__(self):
        self.client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

    def explain_batch(self, flags: list[dict], batch_size: int = 10) -> list[dict]:
        """
        Explain a list of flagged claims. Batches calls to avoid rate limits.
        Returns the original flags with explanation fields added.
        """
        explained = []
        for flag in flags:
            result = self._explain_one(flag)
            explained.append({**flag, **result})
        return explained

    def _explain_one(self, flag: dict) -> dict:
        user_msg = f"""Error code: {flag['error_code']}
Severity: {flag['severity']}
OIG Rule: {flag['oig_rule']}
Evidence: {json.dumps(flag['evidence'], indent=2)}

Explain this billing error for the billing administrator."""

        try:
            response = self.client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=1024,
                temperature=0.3,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_msg}]
            )
            text = response.content[0].text.strip()
            parsed = json.loads(text)
            return {
                "plain_explanation": parsed.get("plain_explanation", ""),
                "admin_action":      parsed.get("admin_action", ""),
                "risk_level_reason": parsed.get("risk_level_reason", ""),
            }
        except Exception as e:
            return {
                "plain_explanation": f"Explanation unavailable: {str(e)}",
                "admin_action":      "Review this claim manually before submission.",
                "risk_level_reason": f"Severity: {flag['severity']}",
            }
