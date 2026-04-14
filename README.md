# OIG-Guardian 🛡️
### Texas Medicaid Pre-Submission Compliance Agent

A multi-agent AI system that acts as an automated billing auditor for Texas home health agencies — catching compliance errors **before** claims reach Medicaid, protecting agencies from HHSC-OIG investigations and costly settlements.

> Built for the UTD MS BAIA Agentic AI & Process Automation course.

---

## The Problem

The Texas HHSC-OIG recovered **$95.7 million** in a single quarter (Dec 2025–Feb 2026). Home health agencies are the #1 provider type under investigation. Small DFW agencies lack the technology to catch billing errors pre-submission — errors that are well-documented, repeatable, and **detectable by an agent**.

---

## Architecture: Three-Agent Pipeline

```
Claim Batch (CSV / API)
        │
        ▼
┌─────────────────┐
│  Validator Agent │  ← Python rules engine + pandas cross-joins
│  (agents/validator.py) │    Detects all 9 OIG error types
└────────┬────────┘
         │  flagged_claims[]
         ▼
┌─────────────────┐
│  Explainer Agent │  ← Claude API (claude-sonnet-4-20250514)
│  (agents/explainer.py) │   Plain-English reasoning per flag
└────────┬────────┘
         │  audit_report[]
         ▼
┌──────────────────────┐
│  Remediation Agent    │  ← Claude API
│  (agents/remediation.py) │  Correction suggestions + self-disclosure drafts
└────────┬─────────────┘
         │
         ▼
   audit_report.json  +  remediation_report.json
```

---

## Error Types Detected

| Code | Description | Tables Joined |
|------|-------------|---------------|
| E1 | Inpatient overlap billing | claims ↔ patients |
| E2 | Post-death billing | claims ↔ patients |
| E3 | Incarceration overlap | claims ↔ patients |
| E4 | RN/LVN credential mismatch (TD modifier) | claims ↔ attendants |
| E5 | UA modifier unsupported (no vent/trach dx) | claims ↔ patients |
| E6 | Ghost clock-in (EVV with no service log) | evv_logs ↔ service_logs |
| E6B | Overlapping EVV sessions across agencies | evv_logs self-join |
| E7 | Excluded/EMR staff billing | claims ↔ attendants |
| E8 | Missing prior authorization | claims |
| E9 | Billed units exceed documented units | claims ↔ service_logs |

---

## Quickstart

```bash
# 1. Clone and enter
git clone https://github.com/YOUR_USERNAME/oig-guardian.git
cd oig-guardian

# 2. Create virtual environment
python -m venv venv
source venv/bin/activate       # Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Set your Anthropic API key
cp .env.example .env
# Edit .env and add: ANTHROPIC_API_KEY=sk-ant-...

# 5. Generate synthetic data
python scripts/generate_data.py

# 6. Run the full agent pipeline
python scripts/run_pipeline.py

# 7. Launch the Streamlit dashboard
streamlit run ui/app.py
```

---

## Project Structure

```
oig-guardian/
├── agents/
│   ├── validator.py        # Rule-based error detection (9 error types)
│   ├── explainer.py        # Claude API — plain-English flag explanations
│   ├── remediation.py      # Claude API — correction suggestions
│   └── pipeline.py         # Orchestrates all three agents
├── api/
│   ├── main.py             # FastAPI app — claim submission endpoint
│   ├── models.py           # Pydantic schemas
│   └── routers/
│       └── claims.py       # /submit, /audit, /report routes
├── data/
│   ├── raw/                # Generated CSVs (gitignored if large)
│   └── processed/          # Agent output JSONs
├── ui/
│   └── app.py              # Streamlit dashboard
├── scripts/
│   ├── generate_data.py    # Synthetic data generator (15k+ rows)
│   └── run_pipeline.py     # End-to-end pipeline runner
├── tests/
│   ├── test_validator.py   # Unit tests for each error type
│   └── test_pipeline.py    # Integration tests
├── notebooks/
│   └── eda.ipynb           # Exploratory analysis of synthetic data
├── .env.example
├── requirements.txt
├── CLAUDE.md               # Instructions for Claude Code
└── README.md
```

---

## Team

| Member | Responsibility |
|--------|----------------|
| TBD | Validator Agent + synthetic data |
| TBD | Explainer + Remediation Agents (Claude API) |
| TBD | FastAPI backend + Streamlit UI + presentation |

---

## Business Model

Subscription SaaS targeting DFW home health agencies:
- **Tier 1** — Self-serve audit tool: $199/mo
- **Tier 2** — Managed compliance reports + audit response drafts: $499/mo

The cost of one prevented settlement (~$147K average) funds **24+ years** of Tier 2 subscription.

---

## Data Sources

- **Synthetic data**: Generated via `scripts/generate_data.py` (15,283 rows, 15.8% error rate)
- **OIG error reference**: [Texas HHSC-OIG Common Billing Errors](https://oig.hhs.texas.gov/about-us/news/common-billing-errors-home-health-care)
- **Legal analysis**: [Holland & Knight, April 2026](https://www.hklaw.com/en/insights/publications/2026/04/lessons-from-the-oig-common-billing-errors)

---

## Disclaimer

This tool is a pre-submission compliance aid, not legal advice. All data is synthetic. No real patient, provider, or agency data is used. For actual compliance issues, consult qualified healthcare compliance counsel.
