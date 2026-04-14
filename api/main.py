"""
api/main.py
------------
FastAPI application. Exposes REST endpoints for the OIG-Guardian pipeline.

Endpoints:
  POST /audit          — run full pipeline on uploaded CSV batch
  GET  /audit/{run_id} — retrieve results of a previous run
  GET  /health         — health check
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from api.routers import claims

app = FastAPI(
    title="OIG-Guardian API",
    description="Texas Medicaid Pre-Submission Compliance Agent",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(claims.router, prefix="/api/v1", tags=["claims"])


@app.get("/health")
def health():
    return {"status": "ok", "service": "oig-guardian"}
