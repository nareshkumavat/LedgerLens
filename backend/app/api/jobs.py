"""Job status endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.errors import AppError
from app.models import Job
from app.schemas.job import JobOut
from app.services.jobs import job_to_out

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: Session = Depends(get_db)) -> JobOut:
    job = db.get(Job, job_id)
    if job is None:
        raise AppError(404, "job_not_found", "Job not found.")
    return job_to_out(db, job)
