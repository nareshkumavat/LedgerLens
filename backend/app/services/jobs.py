"""Background job management using the SQLite job table and BackgroundTasks."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import utcnow
from app.models import Document, Job, Transaction
from app.schemas.job import JobOut
from app.services.ingest import process_document
from app.services.storage import Storage

ACTIVE_JOB_STATES = ("queued", "running")


def enqueue_document_processing(session: Session, document_id: int) -> tuple[Job, bool]:
    """Create a processing job, or return the active job for the same document."""
    existing = session.scalars(
        select(Job)
        .where(
            Job.target_type == "document",
            Job.target_id == document_id,
            Job.job_type == "process_document",
            Job.state.in_(ACTIVE_JOB_STATES),
        )
        .order_by(Job.id)
    ).first()
    if existing is not None:
        return existing, False
    job = Job(
        job_type="process_document",
        target_type="document",
        target_id=document_id,
        state="queued",
        attempts=0,
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job, True


def run_document_job(
    session_factory,
    settings: Settings,
    storage: Storage,
    job_id: int,
) -> None:
    """Run one queued processing job in its own database session."""
    session = session_factory()
    try:
        job = session.get(Job, job_id)
        if job is None or job.state != "queued":
            return
        job.state = "running"
        job.started_at = utcnow()
        job.attempts = job.attempts + 1
        session.commit()

        try:
            outcome = process_document(session, settings, storage, job.target_id)
            job = session.get(Job, job_id)
            doc = session.get(Document, job.target_id) if job is not None else None
            if job is None:
                return
            if outcome.get("ok"):
                job.state = "completed"
                job.last_error = None
            else:
                job.state = "failed"
                job.last_error = outcome.get("error") or (
                    doc.error_message if doc is not None else "Processing failed."
                )
                if doc is not None and doc.status != "failed":
                    doc.status = "failed"
                    doc.error_message = job.last_error
                    doc.updated_at = utcnow()
            job.finished_at = utcnow()
            session.commit()
        except Exception as exc:  # unexpected failure: record a safe error, no trace
            session.rollback()
            job = session.get(Job, job_id)
            if job is None:
                return
            job.state = "failed"
            job.last_error = f"Processing failed ({type(exc).__name__})."
            job.finished_at = utcnow()
            doc = session.get(Document, job.target_id)
            if doc is not None:
                doc.status = "failed"
                doc.error_message = "Processing failed due to an unexpected extraction error."
                doc.updated_at = utcnow()
            session.commit()
    finally:
        session.close()


def job_to_out(session: Session, job: Job) -> JobOut:
    """Serialise a job with separate processing and reconciliation status fields."""
    processing_status = None
    reconciliation_status = None
    if job.target_type == "document":
        doc = session.get(Document, job.target_id)
        if doc is not None:
            processing_status = doc.status
            if doc.transaction_id is not None:
                transaction = session.get(Transaction, doc.transaction_id)
                if transaction is not None:
                    reconciliation_status = transaction.status
    return JobOut(
        id=job.id,
        job_type=job.job_type,
        target_type=job.target_type,
        target_id=job.target_id,
        state=job.state,
        attempts=job.attempts,
        last_error=job.last_error,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        processing_status=processing_status,
        reconciliation_status=reconciliation_status,
    )
