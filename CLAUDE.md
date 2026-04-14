# CLAUDE.md — Instructions for Claude Code

This file tells Claude Code how to work with this project. Read it before making any changes.

---

## Project Overview

OIG-Guardian is a three-agent AI pipeline that audits Texas Medicaid home health claims for billing errors before submission. The architecture is:

1. **Validator Agent** (`agents/validator.py`) — pure Python/pandas, no LLM, fast rule-based detection
2. **Explainer Agent** (`agents/explainer.py`) — calls Claude API to explain each flag in plain English
3. **Remediation Agent** (`agents/remediation.py`) — calls Claude API to suggest corrections and draft self-disclosure notes

The orchestrator (`agents/pipeline.py`) runs all three in sequence and writes JSON output to `data/processed/`.

---

## Tech Stack

- Python 3.11+
- pandas, numpy — data manipulation in validator
- anthropic — Claude API SDK for explainer and remediation agents
- fastapi, uvicorn — REST API layer
- streamlit — demo dashboard
- pytest — tests

---

## Key Design Decisions

### Validator is LLM-free
The validator must NOT call Claude. It uses deterministic pandas joins and boolean logic only. This keeps it fast, auditable, and reproducible. Every detection rule maps to a specific OIG error code (E1–E9).

### Human-in-the-loop always
The remediation agent outputs correction SUGGESTIONS as structured JSON. It never writes back to any database. All output is a report for human review.

### ground_truth_error column
`data/raw/claims.csv` has a `ground_truth_error` column. The validator must NOT read this column during detection — it is used only in `tests/test_validator.py` to compute precision/recall. Strip it from any demo data shown to users.

### Data files
`data/raw/` CSVs are gitignored if >50MB. Regenerate with `python scripts/generate_data.py`. The generator is fully deterministic (seed=42).

---

## File Responsibilities

| File | What it does | LLM? |
|------|-------------|------|
| `agents/validator.py` | Detects all 9 error types via pandas joins | No |
| `agents/explainer.py` | Takes flagged claims, returns natural language explanations | Yes — Claude |
| `agents/remediation.py` | Takes explained flags, returns correction JSON + draft note | Yes — Claude |
| `agents/pipeline.py` | Loads CSVs, runs all three agents, saves output | No |
| `api/main.py` | FastAPI app with /audit endpoint | No |
| `ui/app.py` | Streamlit dashboard showing audit results | No |
| `scripts/generate_data.py` | Generates all 6 CSVs with planted errors | No |
| `scripts/run_pipeline.py` | CLI entry point to run full pipeline | No |

---

## Error Codes Reference

| Code | What to detect | Tables needed |
|------|---------------|---------------|
| E1_INPATIENT_OVERLAP | service_date between admit and discharge | claims + patients |
| E2_POST_DEATH | service_date after date_of_death | claims + patients |
| E3_INCARCERATION | service_date in incarceration window | claims + patients |
| E4_CREDENTIAL_MISMATCH | modifier_1=TD but attendant license_type=LVN | claims + attendants |
| E5_UA_UNSUPPORTED | modifier_1=UA but no J95.1/Z99.11 in diagnosis_codes | claims + patients |
| E6_GHOST_CLOCKIN | claim_id in evv_logs but NOT in service_logs | evv_logs LEFT JOIN service_logs |
| E6B_EVV_OVERLAP | same attendant_id, overlapping time windows, different agency_id | evv_logs self-join |
| E7_EXCLUDED_STAFF | attendant on_exclusions_db=True OR on_emr=True | claims + attendants |
| E8_NO_AUTH | auth_number IS NULL for service codes requiring auth | claims |
| E9_UNSUPPORTED_UNITS | billed_units > documented_units + 0.5 tolerance | claims + service_logs |

---

## Claude API Usage

Model: `claude-sonnet-4-20250514`
Max tokens: 1024 per call
Temperature: 0 for remediation (deterministic), 0.3 for explainer (slightly varied phrasing)

Both agents receive structured JSON input and must return structured JSON output. Prompts are in `agents/explainer.py` and `agents/remediation.py`.

---

## Running Tests

```bash
pytest tests/ -v
```

Tests check precision and recall of the validator against ground_truth_error. Target: >95% recall, >90% precision.

---

## Common Tasks for Claude Code

- "Add a new error type" → add detection logic to `agents/validator.py`, add test to `tests/test_validator.py`
- "Update the Streamlit UI" → edit `ui/app.py`
- "Change Claude prompts" → edit system prompts in `agents/explainer.py` and `agents/remediation.py`
- "Add a new API endpoint" → edit `api/routers/claims.py` and register in `api/main.py`
- "Regenerate data with different params" → edit `scripts/generate_data.py` constants at the top
