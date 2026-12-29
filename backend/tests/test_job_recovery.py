"""Regression tests for Phase 1C.1: startup job recovery and failure-state correctness."""
from __future__ import annotations

from sqlalchemy.exc import OperationalError

from app.models import Document, ExtractedField, Job
import app.services.jobs as jobs_service
from app.services.jobs import (
    RESTART_INTERRUPTED_ERROR,
    enqueue_document_processing,
    recover_stale_jobs,
    run_document_job,
)
from conftest import upload_and_process, upload_pdf


def _seed_job(session, document_id: int, state: str, attempts: int = 0) -> int:
    job = Job(
        job_type="process_document",
        target_type="document",
        target_id=document_id,
        state=state,
        attempts=attempts,
        last_error="previous error" if state == "failed" else None,
    )
    session.add(job)
    session.commit()
    return job.id


def test_startup_recovers_queued_and_running_jobs_and_allows_re_enqueue(client_factory):
    # First app instance uploads and extracts documents, then leaves stale jobs behind.
    client1, settings, app1 = client_factory()
    queued_doc_id = upload_pdf(client1, 1, "po").json()["id"]
    val_doc_id = upload_pdf(client1, 1, "grn").json()["id"]
    ext_doc_id = upload_pdf(client1, 1, "invoice").json()["id"]
    reviewed_doc_id = upload_and_process(client1, 2, "invoice")
    deleted_doc_id = 999999

    with app1.state.session_factory() as session:
        # Leave committed extraction data on ext_doc_id and reviewed_doc_id to verify preservation.
        val_doc = session.get(Document, val_doc_id)
        val_doc.status = "validating"

        ext_doc = session.get(Document, ext_doc_id)
        ext_doc.status = "extracting"
        ext_doc.extraction_status = "extracted"
        session.add(
            ExtractedField(
                document_id=ext_doc_id,
                field_name="document_number",
                raw_value="OLD-INV-100",
                normalised_value="OLD-INV-100",
                page=1,
                method="native",
                needs_review=False,
            )
        )
        session.commit()

        queued_job_id = _seed_job(session, queued_doc_id, "queued", attempts=0)
        val_job_id = _seed_job(session, val_doc_id, "running", attempts=1)
        ext_job_id = _seed_job(session, ext_doc_id, "running", attempts=1)
        reviewed_job_id = _seed_job(session, reviewed_doc_id, "running", attempts=1)
        missing_doc_job_id = _seed_job(session, deleted_doc_id, "running", attempts=1)
        completed_job_id = _seed_job(session, reviewed_doc_id, "completed", attempts=1)
        failed_job_id = _seed_job(session, queued_doc_id, "failed", attempts=1)

        reviewed_field_count = len(session.get(Document, reviewed_doc_id).extracted_fields)
        assert reviewed_field_count > 0

    # Restart against the exact same isolated temporary data directory and SQLite database.
    client2, _settings2, app2 = client_factory(data_dir=settings.data_dir)
    with app2.state.session_factory() as session:
        # 1 & 2: queued and running jobs are marked failed with restart message.
        for jid in (queued_job_id, val_job_id, ext_job_id, reviewed_job_id, missing_doc_job_id):
            job = session.get(Job, jid)
            assert job is not None
            assert job.state == "failed"
            assert job.last_error == RESTART_INTERRUPTED_ERROR
            assert job.finished_at is not None

        # Unrelated terminal jobs are untouched.
        assert session.get(Job, completed_job_id).state == "completed"
        failed_job = session.get(Job, failed_job_id)
        assert failed_job.state == "failed"
        assert failed_job.last_error == "previous error"

        # 3 & 4: validating and extracting documents transition to failed.
        val_doc = session.get(Document, val_doc_id)
        assert val_doc.status == "failed"
        assert val_doc.error_message == RESTART_INTERRUPTED_ERROR

        ext_doc = session.get(Document, ext_doc_id)
        assert ext_doc.status == "failed"
        assert ext_doc.error_message == RESTART_INTERRUPTED_ERROR

        # 6: previously committed extraction data stays intact.
        assert ext_doc.extraction_status == "extracted"
        assert [f.raw_value for f in ext_doc.extracted_fields] == ["OLD-INV-100"]

        # Uploaded doc (not validating/extracting) is untouched.
        queued_doc = session.get(Document, queued_doc_id)
        assert queued_doc.status == "uploaded"

        # 5: awaiting_review doc is not changed by recovery, and its extraction stays intact.
        reviewed_doc = session.get(Document, reviewed_doc_id)
        assert reviewed_doc.status == "awaiting_review"
        assert reviewed_doc.extraction_status == "extracted"
        assert len(reviewed_doc.extracted_fields) == reviewed_field_count

    # 7: re-enqueueing after restart creates a brand-new job and completes successfully.
    requeue = client2.post(f"/api/documents/{val_doc_id}/process")
    assert requeue.status_code == 202
    new_job = requeue.json()
    assert new_job["id"] != val_job_id
    finished = client2.get(f"/api/jobs/{new_job['id']}").json()
    assert finished["state"] == "completed"
    assert finished["processing_status"] == "awaiting_review"

    # Recovery is idempotent when no active jobs remain.
    assert recover_stale_jobs(app2.state.session_factory) == {
        "jobs_recovered": 0,
        "documents_updated": 0,
    }


def test_exception_during_reprocess_preserves_previously_committed_extraction(
    client, settings, app, monkeypatch
):
    doc_id = upload_and_process(client, 1, "invoice")
    factory = app.state.session_factory
    storage = app.state.storage

    with factory() as session:
        doc = session.get(Document, doc_id)
        before_fields = {f.field_name: f.normalised_value for f in doc.extracted_fields}
        before_lines = len(doc.line_items)
        assert doc.status == "awaiting_review"
        assert doc.extraction_status == "extracted"
        job, created = enqueue_document_processing(session, doc_id)
        assert created is True
        job_id = job.id

    def fail_mid_reprocess(session, _settings, _storage, did):
        doc = session.get(Document, did)
        doc.status = "extracting"
        session.commit()
        raise RuntimeError("boom during reprocess")

    monkeypatch.setattr(jobs_service, "process_document", fail_mid_reprocess)
    run_document_job(factory, settings, storage, job_id)

    with factory() as session:
        job = session.get(Job, job_id)
        assert job.state == "failed"
        assert "RuntimeError" in job.last_error
        doc = session.get(Document, doc_id)
        assert doc.status == "failed"
        # Previously committed extraction state and data remain preserved.
        assert doc.extraction_status == "extracted"
        assert {f.field_name: f.normalised_value for f in doc.extracted_fields} == before_fields
        assert len(doc.line_items) == before_lines


def test_exception_before_validating_commit_keeps_awaiting_review_document(
    client, settings, app, monkeypatch
):
    doc_id = upload_and_process(client, 1, "po")
    factory = app.state.session_factory
    storage = app.state.storage

    with factory() as session:
        job, _ = enqueue_document_processing(session, doc_id)
        job_id = job.id

    def fail_immediately(_session, _settings, _storage, _did):
        raise RuntimeError("boom before status change")

    monkeypatch.setattr(jobs_service, "process_document", fail_immediately)
    run_document_job(factory, settings, storage, job_id)

    with factory() as session:
        job = session.get(Job, job_id)
        assert job.state == "failed"
        assert (
            job.last_error
            == "Processing failed (RuntimeError); any previously committed extraction data was preserved."
        )
        assert "after extraction completed" not in job.last_error.lower()
        doc = session.get(Document, doc_id)
        assert doc.status == "awaiting_review"
        assert doc.extraction_status == "extracted"


def test_exception_after_extraction_commit_does_not_mark_document_failed(
    client, settings, app, monkeypatch
):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    factory = app.state.session_factory
    storage = app.state.storage
    real_process = jobs_service.process_document

    # Sub-case A: exception raised inside process_document after it committed extraction.
    with factory() as session:
        job1, _ = enqueue_document_processing(session, doc_id)
        job1_id = job1.id

    def commit_then_raise(session, settings_, storage_, did):
        outcome = real_process(session, settings_, storage_, did)
        assert outcome["ok"] is True
        raise RuntimeError("post-commit boom")

    monkeypatch.setattr(jobs_service, "process_document", commit_then_raise)
    run_document_job(factory, settings, storage, job1_id)

    with factory() as session:
        job1 = session.get(Job, job1_id)
        assert job1.state == "failed"
        assert (
            job1.last_error
            == "Processing failed (RuntimeError); any previously committed extraction data was preserved."
        )
        doc = session.get(Document, doc_id)
        assert doc.status == "awaiting_review"
        assert doc.extraction_status == "extracted"
        assert doc.error_message is None

    # Sub-case B: process_document returns ok=True, then job-bookkeeping commit fails before persisting.
    monkeypatch.setattr(jobs_service, "process_document", real_process)
    with factory() as session:
        job2, _ = enqueue_document_processing(session, doc_id)
        job2_id = job2.id

    orig_session_factory = factory

    def failing_bookkeeping_factory():
        sess = orig_session_factory()
        orig_commit = sess.commit

        def fail_on_job_completion():
            is_completion = any(
                isinstance(obj, Job) and obj.id == job2_id and obj.state == "completed"
                for obj in sess.dirty
            )
            if is_completion:
                raise OperationalError("UPDATE jobs", {}, Exception("simulated lock"))
            return orig_commit()

        sess.commit = fail_on_job_completion
        return sess

    run_document_job(failing_bookkeeping_factory, settings, storage, job2_id)

    with factory() as session:
        job2 = session.get(Job, job2_id)
        assert job2.state == "failed"
        assert "Job bookkeeping failed" in job2.last_error
        doc = session.get(Document, doc_id)
        assert doc.status == "awaiting_review"
        assert doc.extraction_status == "extracted"
        assert doc.error_message is None


def test_uncertain_commit_does_not_overwrite_completed_job(client, settings, app):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    factory = app.state.session_factory
    storage = app.state.storage

    with factory() as session:
        job, _ = enqueue_document_processing(session, doc_id)
        job_id = job.id

    observed: dict = {}
    orig_session_factory = factory

    def uncertain_commit_factory():
        sess = orig_session_factory()
        orig_commit = sess.commit

        def commit_then_raise():
            is_completion = any(
                isinstance(obj, Job) and obj.id == job_id and obj.state == "completed"
                for obj in sess.dirty
            )
            result = orig_commit()
            if is_completion:
                # Simulate SQLite committing state="completed" before the caller
                # receives a commit-acknowledgement exception.
                with orig_session_factory() as check:
                    persisted = check.get(Job, job_id)
                    assert persisted.state == "completed"
                    observed["finished_at"] = persisted.finished_at
                    observed["last_error"] = persisted.last_error
                raise OperationalError("COMMIT", {}, Exception("simulated lost ack"))
            return result

        sess.commit = commit_then_raise
        return sess

    run_document_job(uncertain_commit_factory, settings, storage, job_id)

    assert "finished_at" in observed and observed["finished_at"] is not None
    with factory() as session:
        job = session.get(Job, job_id)
        assert job.state == "completed"
        assert job.finished_at == observed["finished_at"]
        assert job.last_error == observed["last_error"]
        assert job.last_error is None
        doc = session.get(Document, doc_id)
        assert doc.status == "awaiting_review"
        assert doc.extraction_status == "extracted"
        assert doc.error_message is None


def test_expected_unsuccessful_outcome_keeps_existing_behavior(
    client, settings, app, monkeypatch
):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    factory = app.state.session_factory
    storage = app.state.storage

    with factory() as session:
        job, _ = enqueue_document_processing(session, doc_id)
        job_id = job.id

    def unsuccessful(_session, _settings, _storage, _did):
        return {"ok": False, "error": "Simulated expected failure."}

    monkeypatch.setattr(jobs_service, "process_document", unsuccessful)
    run_document_job(factory, settings, storage, job_id)

    with factory() as session:
        job = session.get(Job, job_id)
        assert job.state == "failed"
        assert job.last_error == "Simulated expected failure."
        assert job.finished_at is not None
        doc = session.get(Document, doc_id)
        assert doc.status == "failed"
        assert doc.error_message == "Simulated expected failure."
