"""Background job management using the SQLite job table and BackgroundTasks."""
from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import utcnow
from app.models import Document, Job, Transaction
from app.schemas.job import JobOut
from app.services.ingest import process_document
from app.services.storage import Storage

ACTIVE_JOB_STATES = ("queued", "running")
STUCK_DOCUMENT_STATES = ("validating", "extracting")
INTERRUPTABLE_DOCUMENT_STATES = ("uploaded", "validating", "extracting")
RESTART_INTERRUPTED_ERROR = (
    "Processing was interrupted by an application restart. "
    "You can process this document again."
)


def _find_active_job(session: Session, document_id: int) -> Job | None:
    return session.scalars(
        select(Job)
        .where(
            Job.target_type == "document",
            Job.target_id == document_id,
            Job.job_type == "process_document",
            Job.state.in_(ACTIVE_JOB_STATES),
        )
        .order_by(Job.id)
    ).first()


def enqueue_document_processing(session: Session, document_id: int) -> tuple[Job, bool]:
    """Create a processing job, or return the active job for the same document.

    Enforces at-most-one active job atomically via the SQLite partial unique
    index on (target_type, target_id, job_type) WHERE state IN ('queued', 'running').
    Unrelated integrity or database errors are rolled back and propagated.
    """
    insert_stmt = (
        sqlite_insert(Job)
        .values(
            job_type="process_document",
            target_type="document",
            target_id=document_id,
            state="queued",
            attempts=0,
            created_at=utcnow(),
        )
        .on_conflict_do_nothing(
            index_elements=["target_type", "target_id", "job_type"],
            index_where=text("state IN ('queued', 'running')"),
        )
        .returning(Job.id)
    )
    for _ in range(3):
        try:
            inserted_id = session.execute(insert_stmt).scalar_one_or_none()
            if inserted_id is not None:
                session.commit()
                job = session.get(Job, inserted_id)
                if job is not None:
                    return job, True
                continue
            # Conflict with an existing active row: rollback any stale read snapshot
            # so the SELECT sees the committed winner.
            session.rollback()
            existing = _find_active_job(session, document_id)
            if existing is not None:
                return existing, False
            # The winning job transitioned out of active states between INSERT and SELECT.
        except Exception:
            session.rollback()
            raise
    raise RuntimeError("Could not enqueue or locate an active processing job.")


def recover_stale_jobs(session_factory) -> dict[str, int]:
    """Fail leftover queued/running jobs left behind by a previous process.

    Only document targets currently in 'validating' or 'extracting' are moved
    to 'failed'. Documents in any other state and all previously committed
    extraction data remain untouched. Missing/deleted documents are skipped.
    """
    now = utcnow()
    with session_factory() as session:
        stale_jobs = session.scalars(
            select(Job)
            .where(Job.state.in_(ACTIVE_JOB_STATES))
            .order_by(Job.id)
        ).all()
        if not stale_jobs:
            return {"jobs_recovered": 0, "documents_updated": 0}

        recovered_doc_ids: set[int] = set()
        for job in stale_jobs:
            job.state = "failed"
            job.last_error = RESTART_INTERRUPTED_ERROR
            job.finished_at = now
            if job.target_type == "document" and job.job_type == "process_document":
                recovered_doc_ids.add(job.target_id)

        documents_updated = 0
        for doc_id in sorted(recovered_doc_ids):
            doc = session.get(Document, doc_id)
            if doc is None:
                continue
            if doc.status in STUCK_DOCUMENT_STATES:
                doc.status = "failed"
                doc.error_message = RESTART_INTERRUPTED_ERROR
                doc.updated_at = now
                documents_updated += 1

        session.commit()
        return {
            "jobs_recovered": len(stale_jobs),
            "documents_updated": documents_updated,
        }


def _record_job_exception(
    session_factory,
    job_id: int,
    exc: Exception,
    *,
    extraction_committed: bool,
) -> None:
    """Persist a job failure in a fresh session without clobbering committed extraction."""
    error_session = session_factory()
    try:
        job = error_session.get(Job, job_id)
        if job is None or job.state not in ACTIVE_JOB_STATES:
            return
        job.state = "failed"
        job.finished_at = utcnow()
        if extraction_committed:
            job.last_error = f"Job bookkeeping failed ({type(exc).__name__})."
        else:
            doc = (
                error_session.get(Document, job.target_id)
                if job.target_type == "document"
                else None
            )
            if doc is not None and doc.status == "awaiting_review":
                job.last_error = (
                    f"Processing failed ({type(exc).__name__}); "
                    "any previously committed extraction data was preserved."
                )
            else:
                job.last_error = f"Processing failed ({type(exc).__name__})."
                if doc is not None and doc.status in INTERRUPTABLE_DOCUMENT_STATES:
                    doc.status = "failed"
                    doc.error_message = (
                        "Processing failed due to an unexpected extraction error."
                    )
                    doc.updated_at = utcnow()
        error_session.commit()
    except Exception:
        error_session.rollback()
        raise
    finally:
        error_session.close()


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
        except Exception as exc:  # unexpected failure during extraction
            session.rollback()
            _record_job_exception(
                session_factory,
                job_id,
                exc,
                extraction_committed=False,
            )
            return

        # process_document() has already committed its own transaction. Handle
        # job-bookkeeping errors separately so committed extraction results are
        # never overwritten with doc.status = "failed".
        try:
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
        except Exception as exc:
            session.rollback()
            _record_job_exception(
                session_factory,
                job_id,
                exc,
                extraction_committed=bool(outcome.get("ok")),
            )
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
