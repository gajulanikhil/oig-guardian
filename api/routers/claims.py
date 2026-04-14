"""api/routers/claims.py — /audit endpoints"""

import uuid
from fastapi import APIRouter, HTTPException
from api.models import AuditRequest, AuditResponse
from agents.pipeline import run_pipeline

router = APIRouter()


@router.post("/audit", response_model=AuditResponse)
def run_audit(request: AuditRequest):
    """Run the full OIG-Guardian pipeline on claim data."""
    run_id = str(uuid.uuid4())[:8]
    try:
        result = run_pipeline(
            data_dir=request.data_dir,
            output_dir=f"data/processed/{run_id}",
            explain=request.explain,
            remediate=request.remediate,
            verbose=False,
        )
        return AuditResponse(
            run_id=run_id,
            status="complete",
            summary=result.get("summary"),
            report_path=result.get("remediation_report"),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/audit/{run_id}")
def get_audit(run_id: str):
    """Retrieve results of a previous audit run."""
    import json, os
    path = f"data/processed/{run_id}/remediation_report.json"
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    with open(path) as f:
        return json.load(f)
