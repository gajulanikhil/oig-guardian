"""api/models.py — Pydantic request/response schemas"""

from pydantic import BaseModel
from typing import Optional


class AuditRequest(BaseModel):
    data_dir: str = "data/raw"
    explain: bool = True
    remediate: bool = True


class AuditSummary(BaseModel):
    run_timestamp: str
    total_flags: int
    high_count: int
    medium_count: int
    void_count: int
    estimated_overbill_total: float
    error_code_breakdown: dict


class AuditResponse(BaseModel):
    run_id: str
    status: str
    summary: Optional[AuditSummary] = None
    report_path: Optional[str] = None
