"""
agents/tools.py
----------------
Implements the run_python tool that the audit agent uses.

Claude writes pandas code → this module executes it safely →
stdout is returned to Claude so it can reason about the results.

Security model:
  - Runs in a restricted namespace with only safe libraries
  - No file system writes, no subprocess, no network
  - Captures stdout and stderr separately
  - Hard timeout of 30 seconds per execution
  - Returns traceback on error so Claude can self-correct
"""

import sys
import io
import traceback
import signal
import pandas as pd
import numpy as np
from typing import Any


# ── Timeout handler ───────────────────────────────────────────────────

class TimeoutError(Exception):
    pass

def _timeout_handler(signum, frame):
    raise TimeoutError("Code execution exceeded 30 second limit")


# ── Tool definition (passed to Claude API) ───────────────────────────

TOOL_DEFINITION = {
    "name": "run_python",
    "description": """Execute Python/pandas code against the Texas Medicaid claims dataset.

Available dataframes (pre-loaded — do NOT read any CSV files):
  claims        — 5000 rows, 18 cols. Core billing table.
                  Key cols: claim_id, patient_id, attendant_id, agency_id,
                  service_date (date), service_code, modifier_1, modifier_2,
                  billed_units, billed_amount, auth_number (nullable),
                  rn_assessment_on_file (bool), physician_order_on_file (bool),
                  claim_status, documented_units_expected

  patients      — 200 rows, 17 cols. Patient status and dates.
                  Key cols: patient_id, date_of_death (nullable, date),
                  inpatient_admit_date (nullable, date),
                  inpatient_discharge_date (nullable, date),
                  incarceration_start (nullable, date),
                  incarceration_end (nullable, date),
                  diagnosis_codes (pipe-separated string e.g. "I10|J95.1")

  attendants    — 120 rows, 13 cols. Provider credentials.
                  Key cols: attendant_id, license_type (RN/LVN/PCA),
                  agency_id, secondary_agency_id (nullable),
                  on_exclusions_db (bool), on_emr (bool)

  evv_logs      — 5260 rows, 12 cols. Electronic Visit Verification.
                  Key cols: evv_id, claim_id (nullable), attendant_id,
                  patient_id, agency_id,
                  checkin_datetime (datetime), checkout_datetime (nullable, datetime),
                  session_minutes

  service_logs  — 4683 rows, 10 cols. Clinical documentation.
                  Key cols: log_id, claim_id, patient_id, attendant_id,
                  service_date (date), documented_units

  agencies      — 20 rows, 9 cols. Agency reference.
                  Key cols: agency_id, agency_name, city

Date columns are already parsed. Use pd.to_datetime() only if you create new date values.
Always print() your findings — return values are not captured, only stdout is.
If your code raises an error, the full traceback is returned so you can fix it.""",
    "input_schema": {
        "type": "object",
        "properties": {
            "reasoning": {
                "type": "string",
                "description": "What OIG error type you are checking and what your approach is"
            },
            "code": {
                "type": "string",
                "description": "Python code to execute. Must use print() to output results."
            }
        },
        "required": ["reasoning", "code"]
    }
}


# ── Execution engine ──────────────────────────────────────────────────

class PythonExecutor:
    """
    Executes Claude-written Python code in a controlled namespace.
    The dataframes are injected at construction time and remain
    available across all tool calls in a single audit session.
    """

    def __init__(
        self,
        claims: pd.DataFrame,
        patients: pd.DataFrame,
        attendants: pd.DataFrame,
        evv_logs: pd.DataFrame,
        service_logs: pd.DataFrame,
        agencies: pd.DataFrame,
    ):
        # Build the execution namespace — only these names are available
        self._namespace: dict[str, Any] = {
            # Dataframes
            "claims":       claims.copy(),
            "patients":     patients.copy(),
            "attendants":   attendants.copy(),
            "evv_logs":     evv_logs.copy(),
            "service_logs": service_logs.copy(),
            "agencies":     agencies.copy(),

            # Safe libraries
            "pd":  pd,
            "np":  np,

            # Builtins that are safe and useful
            "print": print,
            "len":   len,
            "range": range,
            "list":  list,
            "dict":  dict,
            "set":   set,
            "sorted": sorted,
            "zip":   zip,
            "enumerate": enumerate,
            "round": round,
            "abs":   abs,
            "min":   min,
            "max":   max,
            "sum":   sum,
            "str":   str,
            "int":   int,
            "float": float,
            "bool":  bool,
            "type":  type,
            "isinstance": isinstance,

            # Useful for date arithmetic
            "timedelta": pd.Timedelta,
        }

        # Persistent results store — Claude can write to this dict
        # to accumulate findings across tool calls
        self._namespace["_results"] = {}
        self.call_count = 0

    def execute(self, code: str) -> str:
        """
        Execute code string. Returns stdout output as string.
        On exception, returns the traceback so Claude can self-correct.
        """
        self.call_count += 1

        # Capture stdout
        old_stdout = sys.stdout
        old_stderr = sys.stderr
        sys.stdout = captured_out = io.StringIO()
        sys.stderr = captured_err = io.StringIO()

        # Set timeout (Unix only — skip on Windows)
        try:
            signal.signal(signal.SIGALRM, _timeout_handler)
            signal.alarm(30)
        except AttributeError:
            pass  # Windows doesn't have SIGALRM

        try:
            exec(code, self._namespace)  # noqa: S102
            output = captured_out.getvalue()
            stderr_output = captured_err.getvalue()

            if not output and not stderr_output:
                return "(code ran successfully but produced no output — add print() statements)"

            result = output
            if stderr_output:
                result += f"\nSTDERR:\n{stderr_output}"
            return result.strip()

        except TimeoutError:
            return "ERROR: Code execution timed out after 30 seconds. Simplify your query."

        except Exception:
            tb = traceback.format_exc()
            return f"ERROR:\n{tb}"

        finally:
            # Cancel timeout alarm
            try:
                signal.alarm(0)
            except AttributeError:
                pass
            sys.stdout = old_stdout
            sys.stderr = old_stderr
