"""
agents/validator.py
--------------------
Rule-based billing error detector. NO LLM calls.
Runs deterministic pandas joins against the 6 data tables.

Returns a list of FlaggedClaim dicts, each with:
  - claim_id
  - error_code
  - severity        (HIGH / MEDIUM / LOW)
  - evidence        (dict of the exact values that triggered the flag)
  - oig_rule        (plain citation of the OIG rule violated)
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass, asdict
from typing import Optional
from datetime import date


SEVERITY = {
    "E1_INPATIENT_OVERLAP":    "HIGH",
    "E2_POST_DEATH":           "HIGH",
    "E3_INCARCERATION":        "HIGH",
    "E4_CREDENTIAL_MISMATCH":  "HIGH",
    "E5_UA_UNSUPPORTED":       "HIGH",
    "E6_GHOST_CLOCKIN":        "MEDIUM",
    "E6B_EVV_OVERLAP":         "HIGH",
    "E7_EXCLUDED_STAFF":       "HIGH",
    "E8_NO_AUTH":              "MEDIUM",
    "E9_UNSUPPORTED_UNITS":    "MEDIUM",
}

OIG_RULES = {
    "E1_INPATIENT_OVERLAP":    "Billing for home health services on a date when the patient was admitted to an inpatient facility. [OIG Common Billing Error — Billing Irregularities]",
    "E2_POST_DEATH":           "Billing for services rendered after the patient's recorded date of death. [OIG Common Billing Error — Billing Irregularities]",
    "E3_INCARCERATION":        "Billing for services rendered while the patient was incarcerated. [OIG Common Billing Error — Billing Irregularities]",
    "E4_CREDENTIAL_MISMATCH":  "TD modifier (RN rate) billed but service was performed by an LVN. [OIG Common Billing Error — Billing Irregularities / modifier misuse]",
    "E5_UA_UNSUPPORTED":       "UA modifier (ventilator/trach premium) applied without a qualifying ICD-10 diagnosis (J95.1 or Z99.11) in the patient record. [OIG Common Billing Error — Billing Irregularities]",
    "E6_GHOST_CLOCKIN":        "EVV clock-in record exists but no corresponding service log entry found — service not documented as performed. [OIG Common Billing Error — EVV falsification]",
    "E6B_EVV_OVERLAP":         "Attendant clocked in for two different clients at two different agencies during overlapping time windows — physically impossible. [OIG Fraud Hotline pattern — overlapping services]",
    "E7_EXCLUDED_STAFF":       "Claim submitted for services performed by a provider listed on the OIG Exclusions Database or Employee Misconduct Registry. [Texas Medicaid — provider enrollment requirement]",
    "E8_NO_AUTH":              "Service billed without a prior authorization number for a service code that requires pre-authorization. [OIG Common Billing Error — Documentation deficiencies]",
    "E9_UNSUPPORTED_UNITS":    "Billed units exceed documented units in the service log by more than the 0.5-unit tolerance. [OIG Common Billing Error — Documentation deficiencies]",
}

REQUIRES_AUTH = {"T1019", "S5125", "T1000", "T1001", "G0299", "G0300"}
UA_REQUIRED_DX = {"J95.1", "Z99.11"}
UNIT_TOLERANCE = 0.5


@dataclass
class FlaggedClaim:
    claim_id: str
    error_code: str
    severity: str
    oig_rule: str
    evidence: dict

    def to_dict(self):
        return asdict(self)


class Validator:
    """
    Load all 6 tables, run all 9 detection rules, return flagged claims.

    Usage:
        v = Validator("data/raw")
        flags = v.run()
    """

    def __init__(self, data_dir: str = "data/raw"):
        self.data_dir = data_dir
        self._load_data()

    def _load_data(self):
        d = self.data_dir
        self.claims       = pd.read_csv(f"{d}/claims.csv",       parse_dates=["service_date"])
        self.patients     = pd.read_csv(f"{d}/patients.csv")
        self.attendants   = pd.read_csv(f"{d}/attendants.csv")
        self.evv_logs     = pd.read_csv(f"{d}/evv_logs.csv",     parse_dates=["checkin_datetime", "checkout_datetime"])
        self.service_logs = pd.read_csv(f"{d}/service_logs.csv", parse_dates=["service_date"])
        self.agencies     = pd.read_csv(f"{d}/agencies.csv")

        # Drop ground truth — validator must not see it
        if "ground_truth_error" in self.claims.columns:
            self._ground_truth = self.claims["ground_truth_error"].copy()
            self.claims = self.claims.drop(columns=["ground_truth_error"])
        else:
            self._ground_truth = None

        # Parse date columns that aren't auto-parsed
        for col in ["inpatient_admit_date", "inpatient_discharge_date",
                    "date_of_death", "incarceration_start", "incarceration_end"]:
            if col in self.patients.columns:
                self.patients[col] = pd.to_datetime(self.patients[col], errors="coerce")

    def run(self) -> list[FlaggedClaim]:
        """Run all detection rules and return combined flag list."""
        flags = []
        flags.extend(self._e1_inpatient_overlap())
        flags.extend(self._e2_post_death())
        flags.extend(self._e3_incarceration())
        flags.extend(self._e4_credential_mismatch())
        flags.extend(self._e5_ua_unsupported())
        flags.extend(self._e6_ghost_clockin())
        flags.extend(self._e6b_evv_overlap())
        flags.extend(self._e7_excluded_staff())
        flags.extend(self._e8_no_auth())
        flags.extend(self._e9_unsupported_units())
        return flags

    # ── E1: Inpatient overlap ─────────────────────────────────────────
    def _e1_inpatient_overlap(self) -> list[FlaggedClaim]:
        flags = []
        merged = self.claims.merge(
            self.patients[["patient_id", "inpatient_admit_date", "inpatient_discharge_date"]],
            on="patient_id", how="left"
        )
        mask = (
            merged["inpatient_admit_date"].notna() &
            merged["inpatient_discharge_date"].notna() &
            (merged["service_date"] >= merged["inpatient_admit_date"]) &
            (merged["service_date"] <= merged["inpatient_discharge_date"])
        )
        for _, row in merged[mask].iterrows():
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E1_INPATIENT_OVERLAP",
                severity=SEVERITY["E1_INPATIENT_OVERLAP"],
                oig_rule=OIG_RULES["E1_INPATIENT_OVERLAP"],
                evidence={
                    "service_date": str(row["service_date"].date()),
                    "inpatient_admit_date": str(row["inpatient_admit_date"].date()),
                    "inpatient_discharge_date": str(row["inpatient_discharge_date"].date()),
                    "patient_id": row["patient_id"],
                    "billed_amount": row["billed_amount"],
                }
            ))
        return flags

    # ── E2: Post-death billing ────────────────────────────────────────
    def _e2_post_death(self) -> list[FlaggedClaim]:
        flags = []
        merged = self.claims.merge(
            self.patients[["patient_id", "date_of_death"]],
            on="patient_id", how="left"
        )
        mask = (
            merged["date_of_death"].notna() &
            (merged["service_date"] > merged["date_of_death"])
        )
        for _, row in merged[mask].iterrows():
            days_after = (row["service_date"] - row["date_of_death"]).days
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E2_POST_DEATH",
                severity=SEVERITY["E2_POST_DEATH"],
                oig_rule=OIG_RULES["E2_POST_DEATH"],
                evidence={
                    "service_date": str(row["service_date"].date()),
                    "date_of_death": str(row["date_of_death"].date()),
                    "days_after_death": days_after,
                    "patient_id": row["patient_id"],
                    "billed_amount": row["billed_amount"],
                }
            ))
        return flags

    # ── E3: Incarceration overlap ─────────────────────────────────────
    def _e3_incarceration(self) -> list[FlaggedClaim]:
        flags = []
        merged = self.claims.merge(
            self.patients[["patient_id", "incarceration_start", "incarceration_end"]],
            on="patient_id", how="left"
        )
        mask = (
            merged["incarceration_start"].notna() &
            (merged["service_date"] >= merged["incarceration_start"]) &
            (
                merged["incarceration_end"].isna() |
                (merged["service_date"] <= merged["incarceration_end"])
            )
        )
        for _, row in merged[mask].iterrows():
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E3_INCARCERATION",
                severity=SEVERITY["E3_INCARCERATION"],
                oig_rule=OIG_RULES["E3_INCARCERATION"],
                evidence={
                    "service_date": str(row["service_date"].date()),
                    "incarceration_start": str(row["incarceration_start"].date()),
                    "incarceration_end": str(row["incarceration_end"].date()) if pd.notna(row["incarceration_end"]) else "ongoing",
                    "patient_id": row["patient_id"],
                    "billed_amount": row["billed_amount"],
                }
            ))
        return flags

    # ── E4: RN/LVN credential mismatch ───────────────────────────────
    def _e4_credential_mismatch(self) -> list[FlaggedClaim]:
        flags = []
        merged = self.claims.merge(
            self.attendants[["attendant_id", "license_type"]],
            on="attendant_id", how="left"
        )
        mask = (
            (merged["modifier_1"] == "TD") &
            (merged["license_type"] == "LVN")
        )
        for _, row in merged[mask].iterrows():
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E4_CREDENTIAL_MISMATCH",
                severity=SEVERITY["E4_CREDENTIAL_MISMATCH"],
                oig_rule=OIG_RULES["E4_CREDENTIAL_MISMATCH"],
                evidence={
                    "modifier_billed": row["modifier_1"],
                    "attendant_license_type": row["license_type"],
                    "attendant_id": row["attendant_id"],
                    "service_code": row["service_code"],
                    "billed_amount": row["billed_amount"],
                    "rate_premium_risk": "TD modifier reimburses ~$7.75/unit more than U3",
                }
            ))
        return flags

    # ── E5: UA modifier unsupported ───────────────────────────────────
    def _e5_ua_unsupported(self) -> list[FlaggedClaim]:
        flags = []
        merged = self.claims.merge(
            self.patients[["patient_id", "diagnosis_codes"]],
            on="patient_id", how="left"
        )
        ua_claims = merged[merged["modifier_1"] == "UA"].copy()

        def has_ua_dx(dx_str):
            if pd.isna(dx_str):
                return False
            codes = set(dx_str.split("|"))
            return bool(codes & UA_REQUIRED_DX)

        mask = ~ua_claims["diagnosis_codes"].apply(has_ua_dx)
        for _, row in ua_claims[mask].iterrows():
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E5_UA_UNSUPPORTED",
                severity=SEVERITY["E5_UA_UNSUPPORTED"],
                oig_rule=OIG_RULES["E5_UA_UNSUPPORTED"],
                evidence={
                    "modifier_billed": "UA",
                    "patient_diagnosis_codes": row["diagnosis_codes"],
                    "required_codes": list(UA_REQUIRED_DX),
                    "patient_id": row["patient_id"],
                    "billed_amount": row["billed_amount"],
                }
            ))
        return flags

    # ── E6: Ghost clock-in ────────────────────────────────────────────
    def _e6_ghost_clockin(self) -> list[FlaggedClaim]:
        flags = []
        # Claims with an EVV entry but NO service log entry
        evv_claim_ids = set(
            self.evv_logs[self.evv_logs["claim_id"].notna()]["claim_id"].astype(str)
        )
        log_claim_ids = set(self.service_logs["claim_id"].astype(str))
        ghost_ids = evv_claim_ids - log_claim_ids

        ghost_claims = self.claims[self.claims["claim_id"].isin(ghost_ids)]
        evv_subset = self.evv_logs[self.evv_logs["claim_id"].isin(ghost_ids)]

        for _, row in ghost_claims.iterrows():
            evv_row = evv_subset[evv_subset["claim_id"] == row["claim_id"]]
            checkin = evv_row["checkin_datetime"].iloc[0] if len(evv_row) else None
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E6_GHOST_CLOCKIN",
                severity=SEVERITY["E6_GHOST_CLOCKIN"],
                oig_rule=OIG_RULES["E6_GHOST_CLOCKIN"],
                evidence={
                    "evv_checkin": str(checkin) if checkin else "unknown",
                    "evv_checkout": str(evv_row["checkout_datetime"].iloc[0]) if len(evv_row) and pd.notna(evv_row["checkout_datetime"].iloc[0]) else "missing",
                    "service_log_found": False,
                    "attendant_id": row["attendant_id"],
                    "billed_amount": row["billed_amount"],
                }
            ))
        return flags

    # ── E6B: Overlapping EVV sessions ─────────────────────────────────
    def _e6b_evv_overlap(self) -> list[FlaggedClaim]:
        flags = []
        evv = self.evv_logs[
            self.evv_logs["claim_id"].notna() &
            self.evv_logs["checkin_datetime"].notna() &
            self.evv_logs["checkout_datetime"].notna()
        ].copy()

        # Self-join on attendant_id, find time overlaps across different agencies
        overlap_claim_ids = set()
        for att_id, group in evv.groupby("attendant_id"):
            if len(group) < 2:
                continue
            sessions = group.sort_values("checkin_datetime").reset_index(drop=True)
            for i in range(len(sessions)):
                for j in range(i + 1, len(sessions)):
                    s1, s2 = sessions.iloc[i], sessions.iloc[j]
                    if s1["agency_id"] == s2["agency_id"]:
                        continue
                    # Overlap if s2 starts before s1 ends
                    if s2["checkin_datetime"] < s1["checkout_datetime"]:
                        overlap_claim_ids.add(str(s1["claim_id"]))
                        overlap_claim_ids.add(str(s2["claim_id"]))

                        flags.append(FlaggedClaim(
                            claim_id=str(s1["claim_id"]),
                            error_code="E6B_EVV_OVERLAP",
                            severity=SEVERITY["E6B_EVV_OVERLAP"],
                            oig_rule=OIG_RULES["E6B_EVV_OVERLAP"],
                            evidence={
                                "attendant_id": att_id,
                                "session_1_agency": s1["agency_id"],
                                "session_1_checkin": str(s1["checkin_datetime"]),
                                "session_1_checkout": str(s1["checkout_datetime"]),
                                "session_2_agency": s2["agency_id"],
                                "session_2_checkin": str(s2["checkin_datetime"]),
                                "overlap_minutes": int((s1["checkout_datetime"] - s2["checkin_datetime"]).seconds / 60),
                            }
                        ))
        return flags

    # ── E7: Excluded staff ────────────────────────────────────────────
    def _e7_excluded_staff(self) -> list[FlaggedClaim]:
        flags = []
        excluded = self.attendants[
            self.attendants["on_exclusions_db"] | self.attendants["on_emr"]
        ][["attendant_id", "on_exclusions_db", "on_emr"]]

        merged = self.claims.merge(excluded, on="attendant_id", how="inner")
        for _, row in merged.iterrows():
            registry = []
            if row["on_exclusions_db"]:
                registry.append("OIG Exclusions Database")
            if row["on_emr"]:
                registry.append("Employee Misconduct Registry")
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E7_EXCLUDED_STAFF",
                severity=SEVERITY["E7_EXCLUDED_STAFF"],
                oig_rule=OIG_RULES["E7_EXCLUDED_STAFF"],
                evidence={
                    "attendant_id": row["attendant_id"],
                    "listed_on": registry,
                    "service_date": str(row["service_date"].date()),
                    "billed_amount": row["billed_amount"],
                }
            ))
        return flags

    # ── E8: Missing prior authorization ──────────────────────────────
    def _e8_no_auth(self) -> list[FlaggedClaim]:
        flags = []
        mask = (
            self.claims["service_code"].isin(REQUIRES_AUTH) &
            self.claims["auth_number"].isna()
        )
        for _, row in self.claims[mask].iterrows():
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E8_NO_AUTH",
                severity=SEVERITY["E8_NO_AUTH"],
                oig_rule=OIG_RULES["E8_NO_AUTH"],
                evidence={
                    "service_code": row["service_code"],
                    "auth_number": None,
                    "service_date": str(row["service_date"].date()),
                    "billed_amount": row["billed_amount"],
                }
            ))
        return flags

    # ── E9: Unsupported units ─────────────────────────────────────────
    def _e9_unsupported_units(self) -> list[FlaggedClaim]:
        flags = []
        merged = self.claims.merge(
            self.service_logs[["claim_id", "documented_units"]],
            on="claim_id", how="inner"
        )
        mask = merged["billed_units"] > (merged["documented_units"] + UNIT_TOLERANCE)
        for _, row in merged[mask].iterrows():
            excess = round(row["billed_units"] - row["documented_units"], 2)
            flags.append(FlaggedClaim(
                claim_id=row["claim_id"],
                error_code="E9_UNSUPPORTED_UNITS",
                severity=SEVERITY["E9_UNSUPPORTED_UNITS"],
                oig_rule=OIG_RULES["E9_UNSUPPORTED_UNITS"],
                evidence={
                    "billed_units": row["billed_units"],
                    "documented_units": row["documented_units"],
                    "excess_units": excess,
                    "service_code": row["service_code"],
                    "billed_amount": row["billed_amount"],
                    "estimated_overbill": round(excess * 5.20, 2),
                }
            ))
        return flags
