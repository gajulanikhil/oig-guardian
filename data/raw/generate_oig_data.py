"""
OIG-Guardian Synthetic Data Generator
======================================
Generates realistic Texas Medicaid home health billing data
with planted compliance errors across 6 relational CSV files.

Row targets:
  claims        ~5,000
  evv_logs      ~5,200  (slightly more than claims — EVV logs partial visits too)
  service_logs  ~4,600  (fewer — some claims lack documentation = E6/E9 errors)
  patients         200
  attendants       120
  agencies          20
  ─────────────────────
  Total         ~15,140

Error rate: ~12-15% of claims (realistic OIG audit finding rate)
"""

import pandas as pd
import numpy as np
import random
import uuid
from datetime import date, datetime, timedelta
from faker import Faker

fake = Faker("en_US")
Faker.seed(42)
random.seed(42)
np.random.seed(42)

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
N_AGENCIES   = 20
N_PATIENTS   = 200
N_ATTENDANTS = 120
N_CLAIMS     = 5000
DATE_START   = date(2024, 10, 1)
DATE_END     = date(2025, 9, 30)   # full fiscal year

# Error injection counts — targeting ~12-15% of claims
ERROR_COUNTS = {
    "E1_INPATIENT_OVERLAP":    90,   # 1.8%
    "E2_POST_DEATH":           60,   # 1.2%
    "E3_INCARCERATION":        45,   # 0.9%
    "E4_CREDENTIAL_MISMATCH": 110,   # 2.2%
    "E5_UA_UNSUPPORTED":       80,   # 1.6%
    "E6_GHOST_CLOCKIN":       100,   # 2.0%
    "E6B_EVV_OVERLAP":         60,   # 1.2% (attendant-level, spawns multiple EVV rows)
    "E7_EXCLUDED_STAFF":       70,   # 1.4%
    "E8_NO_AUTH":              80,   # 1.6%
    "E9_UNSUPPORTED_UNITS":    95,   # 1.9%
}
TOTAL_ERRORS = sum(ERROR_COUNTS.values())  # 790 error claims out of 5000 = 15.8%

# Texas Medicaid service codes relevant to home health
SERVICE_CODES = {
    "T1019": {"desc": "Personal care attendant", "requires_auth": True,  "unit_type": "15min"},
    "S5125": {"desc": "Attendant care", "requires_auth": True,  "unit_type": "15min"},
    "T1000": {"desc": "Private duty nursing (RN)", "requires_auth": True,  "unit_type": "hour", "rn_only": True},
    "T1001": {"desc": "Private duty nursing (LVN)", "requires_auth": True,  "unit_type": "hour"},
    "S9122": {"desc": "Home health aide", "requires_auth": False, "unit_type": "visit"},
    "G0299": {"desc": "Direct skilled nursing (RN)", "requires_auth": True,  "unit_type": "hour", "rn_only": True},
    "G0300": {"desc": "Direct skilled nursing (LVN)", "requires_auth": True,  "unit_type": "hour"},
    "T1002": {"desc": "RN services, up to 15 min", "requires_auth": False, "unit_type": "15min", "rn_only": True},
    "S9123": {"desc": "Nursing care, RN, per hour", "requires_auth": False, "unit_type": "hour", "rn_only": True},
}
# Modifier codes
RN_MODIFIER  = "TD"
LVN_MODIFIER = "U3"
UA_MODIFIER  = "UA"   # ventilator/trach premium
# ICD-10 codes required for UA modifier
UA_REQUIRED_DX = ["J95.1", "Z99.11"]
# Common home health diagnoses (non-ventilator)
COMMON_DX = [
    "I10","I25.10","E11.9","J44.1","M54.5","I63.9","G20","N18.3",
    "F03.90","I50.9","J96.11","M19.90","Z87.39","I48.91","E78.5",
]

DFW_CITIES = ["Dallas","Fort Worth","Irving","Plano","Arlington","Garland",
              "Mesquite","Carrollton","Richardson","Grand Prairie","McKinney",
              "Frisco","Denton","Lewisville","Allen","Euless","Bedford","Hurst"]

AGENCY_NAME_PARTS = [
    ("Lone Star","Premier","Frontier","Bluebonnet","Trinity","Cornerstone",
     "Texan","Sunrise","Heritage","Horizon","Crossroads","Lakeside",
     "Greenway","Pinnacle","Summit","Pathways","Legacy","Golden","Caring","Integrity"),
    ("Home Health","Care Services","Healthcare","Home Care","Nursing Services",
     "Medical Care","Health Solutions","Patient Care","Home Nursing","Care Group"),
]

def rand_date(start=DATE_START, end=DATE_END):
    delta = (end - start).days
    return start + timedelta(days=random.randint(0, delta))

def rand_npi():
    return str(random.randint(1000000000, 9999999999))

def rand_medicaid_id():
    return fake.numerify("##########-##")

def rand_license():
    return fake.bothify("TX-??-######").upper()

# ─────────────────────────────────────────────
# TABLE 1: AGENCIES
# ─────────────────────────────────────────────
def build_agencies():
    rows = []
    used_names = set()
    for i in range(1, N_AGENCIES + 1):
        while True:
            name = f"{random.choice(AGENCY_NAME_PARTS[0])} {random.choice(AGENCY_NAME_PARTS[1])}"
            if name not in used_names:
                used_names.add(name)
                break
        rows.append({
            "agency_id":              f"AGY-{i:02d}",
            "agency_name":            name + " LLC",
            "medicaid_provider_num":  fake.numerify("TX##########"),
            "city":                   random.choice(DFW_CITIES),
            "county":                 random.choice(["Dallas","Tarrant","Denton","Collin","Rockwall"]),
            "phone":                  fake.numerify("(###) ###-####"),
            "active":                 True,
            "enrolled_since":         rand_date(date(2005,1,1), date(2020,12,31)).isoformat(),
            "annual_claim_volume":    random.randint(200, 2000),
        })
    return pd.DataFrame(rows)

# ─────────────────────────────────────────────
# TABLE 2: PATIENTS
# ─────────────────────────────────────────────
def build_patients():
    rows = []
    # Reserve some patient IDs for specific errors
    # PAT-001..010  → inpatient stay (for E1)
    # PAT-011..016  → deceased (for E2)
    # PAT-017..021  → incarcerated (for E3)
    # PAT-022..025  → have UA-required diagnosis (for E5 valid reference)
    # PAT-026..200  → clean patients

    for i in range(1, N_PATIENTS + 1):
        pid = f"PAT-{i:03d}"
        dob = rand_date(date(1935,1,1), date(1985,12,31))
        gender = random.choice(["M","F"])
        name = fake.name_male() if gender == "M" else fake.name_female()

        # defaults
        inpatient_admit  = None
        inpatient_disch  = None
        date_of_death    = None
        incarc_start     = None
        incarc_end       = None
        diagnosis_codes  = random.sample(COMMON_DX, k=random.randint(2,5))

        if 1 <= i <= 10:
            # Has an inpatient stay window — used for E1
            admit = rand_date(date(2025,1,1), date(2025,6,30))
            stay  = random.randint(3, 21)
            inpatient_admit = admit
            inpatient_disch = admit + timedelta(days=stay)

        elif 11 <= i <= 16:
            # Deceased — used for E2
            date_of_death = rand_date(date(2025,2,1), date(2025,7,31))

        elif 17 <= i <= 21:
            # Incarcerated window — used for E3
            inc_start = rand_date(date(2025,1,1), date(2025,5,31))
            incarc_start = inc_start
            incarc_end   = inc_start + timedelta(days=random.randint(30,120))

        elif 22 <= i <= 25:
            # Legit UA diagnosis
            diagnosis_codes = diagnosis_codes[:2] + [random.choice(UA_REQUIRED_DX)]

        rows.append({
            "patient_id":             pid,
            "patient_name":           name,
            "gender":                 gender,
            "dob":                    dob.isoformat(),
            "age":                    (date(2025,9,30) - dob).days // 365,
            "medicaid_id":            rand_medicaid_id(),
            "primary_agency_id":      f"AGY-{random.randint(1,N_AGENCIES):02d}",
            "date_of_death":          date_of_death.isoformat() if date_of_death else None,
            "inpatient_admit_date":   inpatient_admit.isoformat() if inpatient_admit else None,
            "inpatient_discharge_date": inpatient_disch.isoformat() if inpatient_disch else None,
            "incarceration_start":    incarc_start.isoformat() if incarc_start else None,
            "incarceration_end":      incarc_end.isoformat() if incarc_end else None,
            "diagnosis_codes":        "|".join(diagnosis_codes),
            "plan_of_care_on_file":   random.choices([True, False], weights=[90,10])[0],
            "last_physician_visit":   rand_date(date(2024,10,1), date(2025,9,30)).isoformat(),
            "city":                   random.choice(DFW_CITIES),
            "zip":                    fake.numerify("7####"),
        })
    return pd.DataFrame(rows)

# ─────────────────────────────────────────────
# TABLE 3: ATTENDANTS
# ─────────────────────────────────────────────
def build_attendants(agency_ids):
    rows = []
    # Reserve slots:
    # ATT-001..006  → on exclusions DB (for E7)
    # ATT-007..012  → on EMR (for E7)
    # ATT-013..018  → LVN who will be billed as RN (for E4)
    # ATT-019..024  → work 2 agencies (for E6b overlap)
    # ATT-025..120  → clean

    for i in range(1, N_ATTENDANTS + 1):
        aid = f"ATT-{i:03d}"
        if i <= 12:
            license_type = random.choice(["RN","LVN"])
        elif 13 <= i <= 18:
            license_type = "LVN"   # will be billed as RN
        else:
            license_type = random.choices(["RN","LVN","PCA"], weights=[25,35,40])[0]

        on_exclusions = (1 <= i <= 6)
        on_emr        = (7 <= i <= 12)
        primary_agency = random.choice(agency_ids)

        # Dual-agency attendants
        secondary_agency = None
        if 19 <= i <= 24:
            other = [a for a in agency_ids if a != primary_agency]
            secondary_agency = random.choice(other)

        rows.append({
            "attendant_id":        aid,
            "attendant_name":      fake.name(),
            "license_type":        license_type,
            "license_number":      rand_license(),
            "npi":                 rand_npi(),
            "agency_id":           primary_agency,
            "secondary_agency_id": secondary_agency,
            "on_exclusions_db":    on_exclusions,
            "on_emr":              on_emr,
            "hire_date":           rand_date(date(2018,1,1), date(2024,6,30)).isoformat(),
            "background_check_date": rand_date(date(2018,1,1), date(2024,6,30)).isoformat(),
            "city":                random.choice(DFW_CITIES),
            "active":              True,
        })
    return pd.DataFrame(rows)

# ─────────────────────────────────────────────
# HELPERS TO PICK REALISTIC VALUES
# ─────────────────────────────────────────────
def pick_service_code(license_type):
    """Pick a plausible service code given the attendant's license."""
    if license_type == "RN":
        return random.choices(
            ["T1000","G0299","T1002","S9123","T1001","G0300"],
            weights=[30,20,15,15,10,10]
        )[0]
    elif license_type == "LVN":
        return random.choices(
            ["T1001","G0300","T1019","S5125"],
            weights=[35,25,25,15]
        )[0]
    else:  # PCA
        return random.choices(["T1019","S5125","S9122"], weights=[50,35,15])[0]

def pick_modifier(service_code, license_type, force_wrong=False):
    """Return (modifier_1, modifier_2)."""
    rn_codes = [c for c,v in SERVICE_CODES.items() if v.get("rn_only")]
    if service_code in rn_codes or license_type == "RN":
        m1 = LVN_MODIFIER if force_wrong else RN_MODIFIER
    elif license_type == "LVN":
        m1 = RN_MODIFIER if force_wrong else LVN_MODIFIER
    else:
        m1 = None
    return m1, None

def billed_units(service_code, variance=0.0):
    """Return units billed; variance > 0 inflates them."""
    base = {
        "T1019": random.choice([4,8,12,16]),   # 15-min units
        "S5125": random.choice([4,8,12,16]),
        "T1000": random.choice([2,4,6,8]),
        "T1001": random.choice([2,4,6,8]),
        "S9122": 1,
        "G0299": random.choice([2,4,6]),
        "G0300": random.choice([2,4,6]),
        "T1002": random.choice([2,4,8]),
        "S9123": random.choice([2,4,6]),
    }.get(service_code, 4)
    inflated = base * (1 + variance)
    return round(inflated, 2), base

def billed_amount(service_code, units):
    rate = {
        "T1019":5.20,"S5125":5.20,"T1000":32.50,"T1001":24.75,
        "S9122":85.00,"G0299":35.00,"G0300":26.50,"T1002":8.75,"S9123":35.00,
    }.get(service_code, 10.00)
    return round(rate * units, 2)

# ─────────────────────────────────────────────
# TABLE 4: CLAIMS  +  build error index
# ─────────────────────────────────────────────
def build_claims(patients_df, attendants_df, agency_ids):
    att = attendants_df.copy()
    pat = patients_df.copy()

    # Index special patient groups
    inpatient_pats   = pat[pat["inpatient_admit_date"].notna()]["patient_id"].tolist()
    deceased_pats    = pat[pat["date_of_death"].notna()]["patient_id"].tolist()
    incarc_pats      = pat[pat["incarceration_start"].notna()]["patient_id"].tolist()
    ua_valid_pats    = pat[pat["diagnosis_codes"].str.contains("J95|Z99.11", na=False)]["patient_id"].tolist()
    clean_pats       = pat[
        pat["inpatient_admit_date"].isna() &
        pat["date_of_death"].isna() &
        pat["incarceration_start"].isna()
    ]["patient_id"].tolist()

    # Index special attendant groups
    excl_atts    = att[att["on_exclusions_db"] | att["on_emr"]]["attendant_id"].tolist()
    lvn_atts     = att[(att["license_type"]=="LVN") & (att.index >= 12) & (att.index <= 17)]["attendant_id"].tolist()
    # fallback — any LVN works for E4
    any_lvn      = att[att["license_type"]=="LVN"]["attendant_id"].tolist()
    clean_atts   = att[~att["on_exclusions_db"] & ~att["on_emr"]]["attendant_id"].tolist()
    dual_atts    = att[att["secondary_agency_id"].notna()]["attendant_id"].tolist()

    # Build error claim ID pool
    error_pool = []
    for code, count in ERROR_COUNTS.items():
        error_pool.extend([code] * count)
    random.shuffle(error_pool)
    error_claim_ids = set(range(N_CLAIMS - len(error_pool), N_CLAIMS))  # last N claims are errors

    rows = []
    claim_error_map = {}  # claim_id → error_code

    for i in range(N_CLAIMS):
        cid = f"CLM-{i+1:05d}"
        is_error = i in error_claim_ids
        error_code = error_pool.pop(0) if is_error and error_pool else None

        # Choose patient & attendant based on error type
        if error_code == "E1_INPATIENT_OVERLAP":
            pid = random.choice(inpatient_pats)
            pr = pat[pat["patient_id"]==pid].iloc[0]
            admit  = date.fromisoformat(pr["inpatient_admit_date"])
            disch  = date.fromisoformat(pr["inpatient_discharge_date"])
            svc_date = rand_date(admit, disch - timedelta(days=1))
            aid = random.choice(clean_atts)

        elif error_code == "E2_POST_DEATH":
            pid = random.choice(deceased_pats)
            pr = pat[pat["patient_id"]==pid].iloc[0]
            dod = date.fromisoformat(pr["date_of_death"])
            svc_date = rand_date(dod + timedelta(days=1), min(dod + timedelta(days=60), DATE_END))
            aid = random.choice(clean_atts)

        elif error_code == "E3_INCARCERATION":
            pid = random.choice(incarc_pats)
            pr = pat[pat["patient_id"]==pid].iloc[0]
            inc_s = date.fromisoformat(pr["incarceration_start"])
            inc_e = date.fromisoformat(pr["incarceration_end"])
            svc_date = rand_date(inc_s, inc_e - timedelta(days=1))
            aid = random.choice(clean_atts)

        elif error_code == "E4_CREDENTIAL_MISMATCH":
            pid = random.choice(clean_pats)
            aid = random.choice(any_lvn)
            svc_date = rand_date()

        elif error_code == "E5_UA_UNSUPPORTED":
            # Pick a patient WITHOUT the UA diagnosis
            non_ua_pats = [p for p in clean_pats if p not in ua_valid_pats]
            pid = random.choice(non_ua_pats) if non_ua_pats else random.choice(clean_pats)
            aid = random.choice(clean_atts)
            svc_date = rand_date()

        elif error_code in ("E6_GHOST_CLOCKIN", "E6B_EVV_OVERLAP"):
            pid = random.choice(clean_pats)
            if error_code == "E6B_EVV_OVERLAP":
                aid = random.choice(dual_atts) if dual_atts else random.choice(clean_atts)
            else:
                aid = random.choice(clean_atts)
            svc_date = rand_date()

        elif error_code == "E7_EXCLUDED_STAFF":
            pid = random.choice(clean_pats)
            aid = random.choice(excl_atts)
            svc_date = rand_date()

        elif error_code == "E8_NO_AUTH":
            pid = random.choice(clean_pats)
            aid = random.choice(clean_atts)
            svc_date = rand_date()

        elif error_code == "E9_UNSUPPORTED_UNITS":
            pid = random.choice(clean_pats)
            aid = random.choice(clean_atts)
            svc_date = rand_date()

        else:
            # Clean claim
            pid = random.choice(clean_pats + inpatient_pats[:2])  # mostly clean patients
            aid = random.choice(clean_atts)
            svc_date = rand_date()

        att_row = att[att["attendant_id"]==aid].iloc[0]
        agency  = att_row["agency_id"]
        lic     = att_row["license_type"]
        svc_code = pick_service_code(lic)

        # Modifiers
        if error_code == "E4_CREDENTIAL_MISMATCH":
            m1, m2 = pick_modifier(svc_code, lic, force_wrong=True)  # bill as RN
        elif error_code == "E5_UA_UNSUPPORTED":
            m1, m2 = UA_MODIFIER, None  # slap UA on without qualifying diagnosis
        else:
            m1, m2 = pick_modifier(svc_code, lic)

        # Units
        inflate = random.uniform(0.3, 0.6) if error_code == "E9_UNSUPPORTED_UNITS" else 0.0
        b_units, d_units = billed_units(svc_code, variance=inflate)
        b_amount = billed_amount(svc_code, b_units)

        # Authorization
        needs_auth = SERVICE_CODES.get(svc_code, {}).get("requires_auth", False)
        if error_code == "E8_NO_AUTH" and needs_auth:
            auth_number = None
        else:
            auth_number = fake.bothify("AUTH-######") if needs_auth else None

        # RN assessment (required for PDN claims)
        pdn_codes = ["T1000","T1001","G0299","G0300","T1002","S9123"]
        needs_rn_assess = svc_code in pdn_codes
        if error_code in ("E8_NO_AUTH",) and needs_rn_assess:
            rn_assess = False
        else:
            # Some clean claims also randomly missing assessment — adds realism
            rn_assess = random.choices([True, False], weights=[88,12])[0] if needs_rn_assess else True

        rows.append({
            "claim_id":               cid,
            "patient_id":             pid,
            "attendant_id":           aid,
            "agency_id":              agency,
            "service_date":           svc_date.isoformat(),
            "service_code":           svc_code,
            "modifier_1":             m1,
            "modifier_2":             m2,
            "billed_units":           b_units,
            "documented_units_expected": d_units,   # internal ref for E9 detection
            "billed_amount":          b_amount,
            "place_of_service":       "HOME",
            "auth_number":            auth_number,
            "rn_assessment_on_file":  rn_assess,
            "physician_order_on_file": random.choices([True,False], weights=[92,8])[0],
            "claim_status":           "PENDING",
            "submission_batch":       f"BATCH-{random.randint(1,50):03d}",
            "ground_truth_error":     error_code,
        })
        claim_error_map[cid] = error_code

    df = pd.DataFrame(rows)
    return df, claim_error_map

# ─────────────────────────────────────────────
# TABLE 5: EVV_LOGS
# ─────────────────────────────────────────────
def build_evv_logs(claims_df, attendants_df, claim_error_map):
    att = attendants_df.copy()
    rows = []
    evv_id = 1

    for _, claim in claims_df.iterrows():
        cid    = claim["claim_id"]
        aid    = claim["attendant_id"]
        pid    = claim["patient_id"]
        agency = claim["agency_id"]
        svc_dt = date.fromisoformat(claim["service_date"])
        err    = claim_error_map.get(cid)

        # Determine start time — realistic home health visit hours
        hour  = random.randint(7, 17)
        minute= random.choice([0, 15, 30, 45])
        checkin = datetime(svc_dt.year, svc_dt.month, svc_dt.day, hour, minute)

        # Session duration in minutes — based on billed units
        units = claim["billed_units"]
        svc_code = claim["service_code"]
        if svc_code in ["T1019","S5125","T1002"]:
            # 15-min units → multiply by 15
            session_mins = int(units * 15)
        else:
            # hourly units
            session_mins = int(units * 60)

        # Clamp to reasonable range
        session_mins = max(30, min(session_mins, 480))
        checkout = checkin + timedelta(minutes=session_mins)

        # Ghost clock-in: checkin exists, no checkout, session_mins = 0
        if err == "E6_GHOST_CLOCKIN":
            checkout = None
            session_mins = 0

        rows.append({
            "evv_id":          f"EVV-{evv_id:05d}",
            "claim_id":        cid,
            "attendant_id":    aid,
            "patient_id":      pid,
            "agency_id":       agency,
            "checkin_datetime": checkin.isoformat(),
            "checkout_datetime": checkout.isoformat() if checkout else None,
            "gps_checkin_lat": round(random.uniform(32.5, 33.3), 6),
            "gps_checkin_lon": round(random.uniform(-97.5, -96.5), 6),
            "evv_method":      random.choice(["MOBILE_APP","MOBILE_APP","LANDLINE","FOBS"]),
            "session_minutes": session_mins,
            "evv_flag":        None,
        })
        evv_id += 1

        # E6B: overlapping session — same attendant, different agency, same time window
        if err == "E6B_EVV_OVERLAP":
            att_row = att[att["attendant_id"]==aid].iloc[0]
            sec_agency = att_row["secondary_agency_id"]
            if sec_agency:
                # Overlap: start 10-30 mins after first checkin
                overlap_start = checkin + timedelta(minutes=random.randint(10,30))
                overlap_end   = overlap_start + timedelta(minutes=random.randint(60,180))
                rows.append({
                    "evv_id":           f"EVV-{evv_id:05d}",
                    "claim_id":         f"CLM-OVERLAP-{evv_id}",  # phantom claim at other agency
                    "attendant_id":     aid,
                    "patient_id":       f"PAT-{random.randint(100,200):03d}",
                    "agency_id":        sec_agency,
                    "checkin_datetime": overlap_start.isoformat(),
                    "checkout_datetime": overlap_end.isoformat(),
                    "gps_checkin_lat":  round(random.uniform(32.5, 33.3), 6),
                    "gps_checkin_lon":  round(random.uniform(-97.5, -96.5), 6),
                    "evv_method":       "MOBILE_APP",
                    "session_minutes":  int((overlap_end - overlap_start).seconds / 60),
                    "evv_flag":         "OVERLAP_INJECTED",
                })
                evv_id += 1

    # Add ~200 orphan EVV rows (clocked in, no claim submitted) — adds realism
    for _ in range(200):
        svc_dt = rand_date()
        hour   = random.randint(7, 17)
        checkin = datetime(svc_dt.year, svc_dt.month, svc_dt.day, hour, random.choice([0,15,30,45]))
        sess   = random.randint(60, 240)
        rows.append({
            "evv_id":           f"EVV-{evv_id:05d}",
            "claim_id":         None,   # no claim linked
            "attendant_id":     f"ATT-{random.randint(1,N_ATTENDANTS):03d}",
            "patient_id":       f"PAT-{random.randint(1,N_PATIENTS):03d}",
            "agency_id":        f"AGY-{random.randint(1,N_AGENCIES):02d}",
            "checkin_datetime": checkin.isoformat(),
            "checkout_datetime": (checkin + timedelta(minutes=sess)).isoformat(),
            "gps_checkin_lat":  round(random.uniform(32.5, 33.3), 6),
            "gps_checkin_lon":  round(random.uniform(-97.5, -96.5), 6),
            "evv_method":       random.choice(["MOBILE_APP","LANDLINE","FOBS"]),
            "session_minutes":  sess,
            "evv_flag":         "NO_CLAIM_LINKED",
        })
        evv_id += 1

    return pd.DataFrame(rows)

# ─────────────────────────────────────────────
# TABLE 6: SERVICE_LOGS
# ─────────────────────────────────────────────
def build_service_logs(claims_df, claim_error_map):
    rows = []
    log_id = 1
    skip_errors = {"E6_GHOST_CLOCKIN"}  # these errors: no service log exists at all

    for _, claim in claims_df.iterrows():
        cid  = claim["claim_id"]
        err  = claim_error_map.get(cid)

        if err in skip_errors:
            continue  # Ghost clock-in = no documentation

        # E9: document fewer units than billed
        if err == "E9_UNSUPPORTED_UNITS":
            doc_units = claim["documented_units_expected"]  # original base units
        else:
            doc_units = claim["billed_units"]

        # Randomly drop ~5% of clean claims' logs too (missing documentation noise)
        if err is None and random.random() < 0.05:
            continue

        svc_dt = date.fromisoformat(claim["service_date"])
        tasks = random.sample([
            "bathing","feeding","dressing","medication administration",
            "wound care","vital signs","ambulation assistance","catheter care",
            "tube feeding","exercise therapy","bowel program","transfer assistance"
        ], k=random.randint(2,5))

        # Supervisor visit — roughly every 30 days
        sup_visit = None
        if random.random() < 0.15:
            sup_visit = (svc_dt - timedelta(days=random.randint(1,30))).isoformat()

        rows.append({
            "log_id":              f"LOG-{log_id:05d}",
            "claim_id":            cid,
            "patient_id":          claim["patient_id"],
            "attendant_id":        claim["attendant_id"],
            "service_date":        claim["service_date"],
            "documented_units":    doc_units,
            "tasks_performed":     ", ".join(tasks),
            "supervisor_visit_date": sup_visit,
            "note_signed":         random.choices([True,False], weights=[90,10])[0],
            "physician_order_ref": fake.bothify("PO-######") if claim["physician_order_on_file"] else None,
        })
        log_id += 1

    return pd.DataFrame(rows)

# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────
def main():
    import os
    out = "/mnt/user-data/outputs/oig_guardian_data"
    os.makedirs(out, exist_ok=True)

    print("Building agencies...")
    agencies_df = build_agencies()

    print("Building patients...")
    patients_df = build_patients()

    print("Building attendants...")
    attendants_df = build_attendants(agencies_df["agency_id"].tolist())

    print("Building claims...")
    claims_df, claim_error_map = build_claims(patients_df, attendants_df, agencies_df["agency_id"].tolist())

    print("Building EVV logs...")
    evv_df = build_evv_logs(claims_df, attendants_df, claim_error_map)

    print("Building service logs...")
    service_logs_df = build_service_logs(claims_df, claim_error_map)

    # Save
    agencies_df.to_csv(f"{out}/agencies.csv", index=False)
    patients_df.to_csv(f"{out}/patients.csv", index=False)
    attendants_df.to_csv(f"{out}/attendants.csv", index=False)
    claims_df.to_csv(f"{out}/claims.csv", index=False)
    evv_df.to_csv(f"{out}/evv_logs.csv", index=False)
    service_logs_df.to_csv(f"{out}/service_logs.csv", index=False)

    # Summary
    tables = {
        "agencies":     agencies_df,
        "patients":     patients_df,
        "attendants":   attendants_df,
        "claims":       claims_df,
        "evv_logs":     evv_df,
        "service_logs": service_logs_df,
    }
    total_rows = sum(len(df) for df in tables.values())
    total_cols = sum(len(df.columns) for df in tables.values())

    print("\n" + "="*55)
    print(f"{'TABLE':<20} {'ROWS':>8} {'COLS':>6}")
    print("-"*55)
    for name, df in tables.items():
        print(f"  {name:<18} {len(df):>8,} {len(df.columns):>6}")
    print("-"*55)
    print(f"  {'TOTAL':<18} {total_rows:>8,} {total_cols:>6}")
    print("="*55)

    # Error breakdown
    err_counts = claims_df[claims_df["ground_truth_error"].notna()]["ground_truth_error"].value_counts()
    total_err  = err_counts.sum()
    print(f"\nERROR BREAKDOWN ({total_err} / {N_CLAIMS} claims = {total_err/N_CLAIMS*100:.1f}%)")
    print("-"*40)
    for code, cnt in err_counts.items():
        print(f"  {code:<30} {cnt:>4}  ({cnt/N_CLAIMS*100:.1f}%)")
    print(f"\nFiles written to: {out}/")

if __name__ == "__main__":
    main()
