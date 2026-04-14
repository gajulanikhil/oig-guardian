"""
ui/app.py
----------
Streamlit dashboard for OIG-Guardian.
Shows audit results, error breakdown, and remediation reports.

Run with:  streamlit run ui/app.py
"""

import streamlit as st
import pandas as pd
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from agents.validator import Validator

st.set_page_config(
    page_title="OIG-Guardian",
    page_icon="🛡️",
    layout="wide",
)

# ── Sidebar ───────────────────────────────────────────────────────────
st.sidebar.title("🛡️ OIG-Guardian")
st.sidebar.caption("Texas Medicaid Pre-Submission Compliance Agent")
st.sidebar.divider()

data_dir = st.sidebar.text_input("Data directory", value="data/raw")
run_validator = st.sidebar.button("▶ Run Audit (Validator Only)", use_container_width=True)
st.sidebar.caption("Validator runs locally — no API key needed for this view.")

report_path = st.sidebar.text_input("Or load existing report JSON", placeholder="data/processed/remediation_report.json")
load_report = st.sidebar.button("📂 Load Report", use_container_width=True)

# ── Main ──────────────────────────────────────────────────────────────
st.title("OIG-Guardian — Billing Compliance Audit")
st.caption("Pre-submission error detection for Texas Medicaid home health claims")

flags_data = None

if run_validator:
    with st.spinner("Running validator against claim data..."):
        try:
            v = Validator(data_dir)
            flags = v.run()
            flags_data = [f.to_dict() for f in flags]
            st.success(f"Validator complete — {len(flags_data)} flags detected")
        except Exception as e:
            st.error(f"Error: {e}")

elif load_report and report_path and os.path.exists(report_path):
    with open(report_path) as f:
        report = json.load(f)
    flags_data = report.get("flags", [])
    st.success(f"Loaded {len(flags_data)} flags from report")

if flags_data:
    df = pd.DataFrame(flags_data)

    # ── KPI row ───────────────────────────────────────────────────────
    col1, col2, col3, col4 = st.columns(4)
    total = len(df)
    high  = len(df[df["severity"] == "HIGH"])
    med   = len(df[df["severity"] == "MEDIUM"])

    # Estimate overbill exposure
    overbill = 0.0
    for flag in flags_data:
        ev = flag.get("evidence", {})
        overbill += float(ev.get("estimated_overbill", 0) or 0)
        if flag["error_code"] in ("E1_INPATIENT_OVERLAP","E2_POST_DEATH","E3_INCARCERATION"):
            overbill += float(ev.get("billed_amount", 0) or 0)

    col1.metric("Total Flags", f"{total:,}")
    col2.metric("High Severity", f"{high:,}", delta=None)
    col3.metric("Medium Severity", f"{med:,}")
    col4.metric("Est. Overbill Exposure", f"${overbill:,.2f}")

    st.divider()

    # ── Error breakdown ───────────────────────────────────────────────
    st.subheader("Error breakdown")
    breakdown = df["error_code"].value_counts().reset_index()
    breakdown.columns = ["Error Code", "Count"]
    breakdown["% of Flags"] = (breakdown["Count"] / total * 100).round(1).astype(str) + "%"

    col_a, col_b = st.columns([1, 2])
    with col_a:
        st.dataframe(breakdown, hide_index=True, use_container_width=True)
    with col_b:
        st.bar_chart(breakdown.set_index("Error Code")["Count"])

    st.divider()

    # ── Flag table ────────────────────────────────────────────────────
    st.subheader("Flagged claims")

    # Filters
    col_f1, col_f2 = st.columns(2)
    with col_f1:
        error_filter = st.multiselect(
            "Filter by error code",
            options=sorted(df["error_code"].unique()),
            default=sorted(df["error_code"].unique()),
        )
    with col_f2:
        severity_filter = st.multiselect(
            "Filter by severity",
            options=["HIGH", "MEDIUM", "LOW"],
            default=["HIGH", "MEDIUM", "LOW"],
        )

    filtered = df[
        df["error_code"].isin(error_filter) &
        df["severity"].isin(severity_filter)
    ]

    st.caption(f"Showing {len(filtered):,} of {total:,} flags")

    display_df = filtered[["claim_id","error_code","severity","oig_rule"]].copy()
    display_df["oig_rule"] = display_df["oig_rule"].str[:80] + "..."

    # Color severity column
    def color_severity(val):
        colors = {"HIGH": "background-color: #FCEBEB", "MEDIUM": "background-color: #FAEEDA", "LOW": "background-color: #E1F5EE"}
        return colors.get(val, "")

    styled = display_df.style.applymap(color_severity, subset=["severity"])
    st.dataframe(styled, hide_index=True, use_container_width=True, height=400)

    # ── Detail view ───────────────────────────────────────────────────
    st.divider()
    st.subheader("Claim detail")
    selected_id = st.selectbox("Select a claim to inspect", options=filtered["claim_id"].tolist())
    if selected_id:
        record = next((f for f in flags_data if f["claim_id"] == selected_id), None)
        if record:
            c1, c2 = st.columns(2)
            with c1:
                st.markdown(f"**Claim:** `{record['claim_id']}`")
                st.markdown(f"**Error:** `{record['error_code']}`")
                st.markdown(f"**Severity:** `{record['severity']}`")
                st.markdown(f"**OIG Rule:**")
                st.info(record["oig_rule"])
            with c2:
                st.markdown("**Evidence:**")
                st.json(record["evidence"])

            if "plain_explanation" in record:
                st.markdown("**Explanation:**")
                st.write(record["plain_explanation"])
                st.markdown("**Recommended action:**")
                st.success(record["admin_action"])

            if "correction_type" in record:
                st.markdown("**Correction type:**")
                st.code(record["correction_type"])
                st.markdown("**Correction steps:**")
                for step in record.get("correction_steps", []):
                    st.write(f"• {step}")
                st.markdown("**Self-disclosure draft:**")
                st.text_area("Copy and attach to audit response", value=record.get("self_disclosure_draft",""), height=150)

else:
    st.info("Run the validator or load an existing report to see results.")
    st.markdown("""
    **Quick start:**
    1. Run `python scripts/generate_data.py` to generate synthetic claims data
    2. Click **Run Audit** in the sidebar
    3. Explore flagged claims and error breakdown
    """)
