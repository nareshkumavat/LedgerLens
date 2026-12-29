"""Response schema for background jobs.

processing_status (document workflow state) and reconciliation_status (transaction
result state) are separate fields and never share one vocabulary.
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class JobOut(BaseModel):
    id: int
    job_type: str
    target_type: str
    target_id: int
    state: str
    attempts: int
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    processing_status: str | None
    reconciliation_status: str | None
