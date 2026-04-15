"""
agents/audit_agent.py
----------------------
The real agentic core of OIG-Guardian.

Claude receives the dataset schema + OIG error reference.
Claude autonomously writes pandas code, executes it via run_python,
sees the results, decides what to check next, and iterates
until it is confident it has found all billing errors.

No detection rules are hardcoded here. Claude figures out
the pandas joins and logic itself.
"""

import os
import json
import re
import pandas as pd
import anthropic
from dotenv import load_dotenv

from agents.tools import PythonExecutor, TOOL_DEFINITION

load_dotenv()

AUDIT_MODEL = os.getenv("AUDIT_MODEL", "claude-opus-4-5")
MAX_ITERATIONS = 30      # hard cap on tool calls per audit run
MAX_TOKENS = 4096


# ─────────────────────────────────────────────────────────────────────
# System prompt — this is what makes the agent smart
# ─────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are an expert Texas Medicaid billing compliance auditor.

You have been given access to a home health agency's pre-submission claim batch via the run_python tool.
Your job is to find ALL billing compliance errors before these claims are submitted to Medicaid.

## Your approach
Use the run_python tool to write and execute pandas code against the dataset.
Think step by step. After each tool call, analyze the results and decide what to check next.
Work through ALL 10 error types systematically. Do not skip any.
You may run multiple checks per error type if your first attempt is inconclusive.
Fix your code if it errors — read the traceback, correct the issue, retry.

## Data schema (dataframes already loaded)

claims (5000 rows):
  claim_id, patient_id, attendant_id, agency_id
  service_date (date), service_code (str), modifier_1 (str, nullable), modifier_2 (str, nullable)
  billed_units (float), billed_amount (float), documented_units_expected (float)
  auth_number (str, nullable — NULL means no prior auth on file)
  rn_assessment_on_file (bool), physician_order_on_file (bool)
  claim_status (all "PENDING")

patients (200 rows):
  patient_id, patient_name, dob, medicaid_id
  date_of_death (date, nullable)
  inpatient_admit_date (date, nullable), inpatient_discharge_date (date, nullable)
  incarceration_start (date, nullable), incarceration_end (date, nullable)
  diagnosis_codes (pipe-separated string e.g. "I10|E11.9|J95.1")

attendants (120 rows):
  attendant_id, license_type (RN / LVN / PCA)
  agency_id (primary), secondary_agency_id (nullable — some attendants work 2 agencies)
  on_exclusions_db (bool), on_emr (bool)

evv_logs (5260 rows):
  evv_id, claim_id (nullable), attendant_id, patient_id, agency_id
  checkin_datetime (datetime), checkout_datetime (nullable datetime)
  session_minutes (float)

service_logs (4683 rows):
  log_id, claim_id, patient_id, attendant_id
  service_date (date), documented_units (float)

agencies (20 rows):
  agency_id, agency_name, city

## OIG error types to detect

E1_INPATIENT_OVERLAP
  Definition: Home health service billed on a date when the patient was admitted to an inpatient facility.
  How to detect: JOIN claims to patients on patient_id. Flag rows where service_date falls between
  inpatient_admit_date and inpatient_discharge_date (inclusive).

E2_POST_DEATH
  Definition: Service billed after the patient's recorded date of death.
  How to detect: JOIN claims to patients. Flag rows where service_date > date_of_death.

E3_INCARCERATION
  Definition: Service billed while the patient was incarcerated.
  How to detect: JOIN claims to patients. Flag rows where service_date falls between
  incarceration_start and incarceration_end. If incarceration_end is null, patient is still incarcerated.

E4_CREDENTIAL_MISMATCH
  Definition: Claim billed with TD modifier (RN rate) but the attending provider is an LVN.
  How to detect: JOIN claims to attendants on attendant_id. Flag rows where modifier_1 == "TD"
  but attendants.license_type == "LVN".

E5_UA_UNSUPPORTED
  Definition: UA modifier (ventilator/tracheostomy premium reimbursement) applied without a
  qualifying diagnosis in the patient record.
  How to detect: JOIN claims to patients. Flag rows where modifier_1 == "UA" but the patient's
  diagnosis_codes string does not contain "J95.1" (tracheostomy) or "Z99.11" (ventilator dependence).

E6_GHOST_CLOCKIN
  Definition: An EVV clock-in entry exists for a claim, but there is no corresponding service log —
  meaning the attendant clocked in but no documentation of service was ever created.
  How to detect: Find claim_ids that appear in evv_logs but do NOT appear in service_logs.
  Those claims have EVV entries with no supporting documentation.

E6B_EVV_OVERLAP
  Definition: The same attendant is clocked in at two different agencies during overlapping time
  windows — physically impossible.
  How to detect: In evv_logs, find rows where the same attendant_id has two sessions with
  different agency_ids whose checkin/checkout windows overlap.
  Overlap condition: session2.checkin_datetime < session1.checkout_datetime (and session2 starts after session1).

E7_EXCLUDED_STAFF
  Definition: Claim submitted for services performed by a provider on the OIG Exclusions Database
  or Employee Misconduct Registry.
  How to detect: JOIN claims to attendants. Flag rows where on_exclusions_db == True or on_emr == True.

E8_NO_AUTH
  Definition: Service billed without prior authorization for a service code that requires it.
  Service codes requiring prior auth: T1019, S5125, T1000, T1001, G0299, G0300
  How to detect: Filter claims to those service codes and flag rows where auth_number is null/NaN.

E9_UNSUPPORTED_UNITS
  Definition: Billed units exceed documented units in the service log by more than a 0.5-unit tolerance.
  How to detect: JOIN claims to service_logs on claim_id. Flag rows where
  billed_units > documented_units + 0.5.

## Severity levels
HIGH:   E1, E2, E3, E4, E5, E6B, E7  (impossible or credential fraud — high settlement risk)
MEDIUM: E6, E8, E9                    (documentation gaps — correctable)

## When you are done
After checking all 10 error types, produce your final audit report as a JSON block.
You MUST include this exact JSON structure in your final message (inside ```json ``` fences):

```json
{
  "audit_complete": true,
  "checks_performed": ["E1 inpatient overlap", "E2 post-death", "...list all you ran"],
  "total_flags": <integer>,
  "flags": [
    {
      "claim_id": "CLM-XXXXX",
      "error_code": "E1_INPATIENT_OVERLAP",
      "severity": "HIGH",
      "oig_rule": "One sentence describing the OIG rule violated",
      "evidence": {
        "key_field": "value that proves the error"
      }
    }
  ]
}
```

Important rules:
- Include every flagged claim_id in the flags list
- evidence must contain the specific values that prove the error (dates, amounts, IDs)
- Do not produce the final report until you have run at least one tool call per error type
- If a tool call errors, fix and retry before moving on
- Do not include the ground_truth_error column in your analysis — detect errors independently
"""


# ─────────────────────────────────────────────────────────────────────
# Audit Agent
# ─────────────────────────────────────────────────────────────────────

class AuditAgent:
    """
    The core agentic auditor. Claude writes and runs pandas code
    against the claims dataset, iterating until it finds all errors.
    """

    def __init__(self, data_dir: str = "data/raw"):
        self.client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
        self._load_data(data_dir)
        self.executor = PythonExecutor(
            claims=self.claims,
            patients=self.patients,
            attendants=self.attendants,
            evv_logs=self.evv_logs,
            service_logs=self.service_logs,
            agencies=self.agencies,
        )

    def _load_data(self, data_dir: str):
        self.claims       = pd.read_csv(f"{data_dir}/claims.csv",       parse_dates=["service_date"])
        self.patients     = pd.read_csv(f"{data_dir}/patients.csv")
        self.attendants   = pd.read_csv(f"{data_dir}/attendants.csv")
        self.evv_logs     = pd.read_csv(f"{data_dir}/evv_logs.csv",     parse_dates=["checkin_datetime","checkout_datetime"])
        self.service_logs = pd.read_csv(f"{data_dir}/service_logs.csv", parse_dates=["service_date"])
        self.agencies     = pd.read_csv(f"{data_dir}/agencies.csv")

        # Parse patient date columns
        for col in ["date_of_death","inpatient_admit_date","inpatient_discharge_date",
                    "incarceration_start","incarceration_end"]:
            if col in self.patients.columns:
                self.patients[col] = pd.to_datetime(self.patients[col], errors="coerce")

        # Drop ground truth from what Claude sees — it must earn its findings
        if "ground_truth_error" in self.claims.columns:
            self.claims = self.claims.drop(columns=["ground_truth_error"])

    def run(self, verbose: bool = True) -> dict:
        """
        Run the full agentic audit loop.

        Returns the parsed audit report dict with flags list.
        """
        messages = [
            {
                "role": "user",
                "content": (
                    f"I need you to audit this claim batch for Texas Medicaid compliance errors.\n\n"
                    f"Dataset summary:\n"
                    f"  - {len(self.claims):,} pending claims across {self.claims['agency_id'].nunique()} agencies\n"
                    f"  - Date range: {self.claims['service_date'].min().date()} to {self.claims['service_date'].max().date()}\n"
                    f"  - {len(self.patients):,} patients, {len(self.attendants):,} attendants\n\n"
                    f"Please systematically check all 10 OIG error types and produce a complete audit report."
                )
            }
        ]

        iteration = 0
        final_report = None

        if verbose:
            print(f"\n{'='*60}")
            print(f"  OIG-Guardian Audit Agent starting")
            print(f"  Model: {AUDIT_MODEL}")
            print(f"  Claims to audit: {len(self.claims):,}")
            print(f"{'='*60}")

        while iteration < MAX_ITERATIONS:
            iteration += 1

            if verbose:
                print(f"\n[Iteration {iteration}] Calling Claude...")

            response = self.client.messages.create(
                model=AUDIT_MODEL,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=[TOOL_DEFINITION],
                messages=messages,
            )

            # Add assistant response to history
            messages.append({"role": "assistant", "content": response.content})

            if verbose:
                self._print_response_summary(response, iteration)

            # ── Check if Claude is done ───────────────────────────
            if response.stop_reason == "end_turn":
                # Extract the JSON report from Claude's final message
                final_text = " ".join(
                    block.text for block in response.content
                    if hasattr(block, "text")
                )
                final_report = self._extract_json_report(final_text)
                if final_report:
                    if verbose:
                        print(f"\n  Agent complete after {iteration} iterations")
                        print(f"  Flags found: {final_report.get('total_flags', len(final_report.get('flags', [])))}")
                    break
                else:
                    if verbose:
                        print("  Warning: end_turn but no JSON report found. Prompting Claude to produce report...")
                    messages.append({
                        "role": "user",
                        "content": "You stopped without producing the final JSON audit report. Please produce it now using the required format."
                    })
                    continue

            # ── Handle tool use ───────────────────────────────────
            if response.stop_reason == "tool_use":
                tool_results = []

                for block in response.content:
                    if block.type != "tool_use":
                        continue

                    tool_name = block.name
                    tool_input = block.input
                    reasoning = tool_input.get("reasoning", "")
                    code = tool_input.get("code", "")

                    if verbose:
                        print(f"  Tool: {tool_name}")
                        print(f"  Reasoning: {reasoning[:100]}...")

                    if tool_name == "run_python":
                        result = self.executor.execute(code)

                        if verbose:
                            preview = result[:300].replace("\n", " ")
                            print(f"  Result preview: {preview}{'...' if len(result) > 300 else ''}")

                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": result,
                        })
                    else:
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": f"Unknown tool: {tool_name}",
                        })

                # Feed all tool results back to Claude
                messages.append({"role": "user", "content": tool_results})

        # ── Handle max iterations reached ─────────────────────────
        if final_report is None:
            if verbose:
                print(f"\n  Warning: reached max iterations ({MAX_ITERATIONS}). Requesting final report...")

            messages.append({
                "role": "user",
                "content": (
                    f"You have used {MAX_ITERATIONS} tool calls. "
                    "Please now produce your final JSON audit report with all flags found so far."
                )
            })
            response = self.client.messages.create(
                model=AUDIT_MODEL,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=[TOOL_DEFINITION],
                messages=messages,
            )
            final_text = " ".join(
                block.text for block in response.content
                if hasattr(block, "text")
            )
            final_report = self._extract_json_report(final_text) or {
                "audit_complete": False,
                "error": "Agent did not produce a valid report",
                "checks_performed": [],
                "total_flags": 0,
                "flags": [],
            }

        final_report["iterations_used"] = iteration
        final_report["tool_calls_used"] = self.executor.call_count
        return final_report

    # ── Helpers ───────────────────────────────────────────────────────

    def _extract_json_report(self, text: str) -> dict | None:
        """Extract the JSON audit report from Claude's final message."""
        # Try fenced JSON block first
        match = re.search(r"```json\s*(\{.*?\})\s*```", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass

        # Try raw JSON object
        match = re.search(r'\{\s*"audit_complete".*\}', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass

        return None

    def _print_response_summary(self, response, iteration: int):
        """Print a concise summary of Claude's response for verbose mode."""
        for block in response.content:
            if hasattr(block, "text") and block.text:
                preview = block.text[:200].replace("\n", " ")
                print(f"  Claude: {preview}{'...' if len(block.text) > 200 else ''}")
            elif hasattr(block, "type") and block.type == "tool_use":
                print(f"  → Calling tool: {block.name}")
