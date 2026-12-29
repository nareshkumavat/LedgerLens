"""Concurrency and database-constraint tests for Phase 1C.2 atomic job enqueue."""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.api.documents as documents_api
from app.database import (
    ACTIVE_JOB_INDEX_NAME,
    DUPLICATE_ACTIVE_JOB_ERROR,
    create_db_engine,
    create_session_factory,
    ensure_active_job_unique_index,
    init_db,
)
from app.models import Job
from app.services.jobs import ACTIVE_JOB_STATES, enqueue_document_processing
from conftest import upload_pdf


def _make_file_db(tmp_path, name: str = "jobs.db"):
    db_path = tmp_path / name
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(engine)
    return engine, create_session_factory(engine)


def test_partial_unique_index_is_created_and_unique(tmp_path):
    engine, _ = _make_file_db(tmp_path)
    try:
        with engine.connect() as conn:
            indexes = conn.execute(text("PRAGMA index_list('jobs')")).mappings().all()
            match = [idx for idx in indexes if idx["name"] == ACTIVE_JOB_INDEX_NAME]
            assert len(match) == 1
            assert match[0]["unique"] == 1
            ddl = conn.execute(
                text("SELECT sql FROM sqlite_master WHERE type='index' AND name=:name"),
                {"name": ACTIVE_JOB_INDEX_NAME},
            ).scalar_one()
            assert "UNIQUE" in ddl.upper()
            assert "target_type" in ddl and "target_id" in ddl and "job_type" in ddl
            assert "WHERE" in ddl.upper() and "queued" in ddl and "running" in ddl
    finally:
        engine.dispose()


def test_concurrent_enqueue_same_target_creates_single_active_job(tmp_path):
    engine, session_factory = _make_file_db(tmp_path)
    try:
        thread_count = 8
        barrier = threading.Barrier(thread_count, timeout=10)
        results: list[tuple[int, bool]] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def worker():
            session = session_factory()
            try:
                barrier.wait()
                job, created = enqueue_document_processing(session, 42)
                with lock:
                    results.append((job.id, created))
            except BaseException as exc:  # pragma: no cover - surfaced by assertions below
                with lock:
                    errors.append(exc)
            finally:
                session.close()

        threads = [threading.Thread(target=worker) for _ in range(thread_count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
            assert not thread.is_alive(), "Worker thread did not finish within timeout."

        assert errors == []
        assert len(results) == thread_count
        created_flags = [created for _job_id, created in results]
        job_ids = {job_id for job_id, _created in results}
        assert created_flags.count(True) == 1
        assert created_flags.count(False) == thread_count - 1
        assert len(job_ids) == 1

        with session_factory() as session:
            active = session.scalars(
                select(Job).where(
                    Job.target_type == "document",
                    Job.target_id == 42,
                    Job.job_type == "process_document",
                    Job.state.in_(ACTIVE_JOB_STATES),
                )
            ).all()
            assert len(active) == 1
            assert active[0].id == next(iter(job_ids))
    finally:
        engine.dispose()


def test_concurrent_enqueue_different_targets_are_independent(tmp_path):
    engine, session_factory = _make_file_db(tmp_path)
    try:
        target_ids = [101, 102, 103, 104, 105, 106]
        barrier = threading.Barrier(len(target_ids), timeout=10)
        results: list[tuple[int, int, bool]] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def worker(doc_id: int):
            session = session_factory()
            try:
                barrier.wait()
                job, created = enqueue_document_processing(session, doc_id)
                with lock:
                    results.append((doc_id, job.id, created))
            except BaseException as exc:  # pragma: no cover - surfaced by assertions below
                with lock:
                    errors.append(exc)
            finally:
                session.close()

        threads = [threading.Thread(target=worker, args=(doc_id,)) for doc_id in target_ids]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
            assert not thread.is_alive(), "Worker thread did not finish within timeout."

        assert errors == []
        assert len(results) == len(target_ids)
        assert all(created for _doc_id, _job_id, created in results)
        assert len({job_id for _doc_id, job_id, _created in results}) == len(target_ids)
    finally:
        engine.dispose()


def test_different_job_types_for_same_target_remain_independent(tmp_path):
    engine, session_factory = _make_file_db(tmp_path)
    try:
        with session_factory() as session:
            job1, created = enqueue_document_processing(session, 7)
            assert created is True

            other = Job(
                job_type="other_job_type",
                target_type="document",
                target_id=7,
                state="queued",
                attempts=0,
            )
            session.add(other)
            session.commit()
            assert other.id != job1.id

            # Same non-default job_type still violates the partial unique index.
            dup_other = Job(
                job_type="other_job_type",
                target_type="document",
                target_id=7,
                state="running",
                attempts=1,
            )
            session.add(dup_other)
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
    finally:
        engine.dispose()


def test_completed_and_failed_jobs_do_not_block_new_active_job(tmp_path):
    engine, session_factory = _make_file_db(tmp_path)
    try:
        with session_factory() as session:
            job1, created1 = enqueue_document_processing(session, 55)
            assert created1 is True
            job1.state = "completed"
            session.commit()

            job2, created2 = enqueue_document_processing(session, 55)
            assert created2 is True
            assert job2.id != job1.id
            job2.state = "failed"
            session.commit()

            job3, created3 = enqueue_document_processing(session, 55)
            assert created3 is True
            assert job3.id not in (job1.id, job2.id)

            total = session.scalar(select(func.count()).select_from(Job))
            assert total == 3
    finally:
        engine.dispose()


def test_init_db_deduplicates_historical_active_jobs_and_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy.db"
    raw_engine = create_engine(f"sqlite:///{db_path}")
    try:
        # Build a legacy jobs table WITHOUT the partial unique index.
        with raw_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE jobs ("
                    "id INTEGER PRIMARY KEY, "
                    "job_type VARCHAR(32) NOT NULL, "
                    "target_type VARCHAR(32) NOT NULL, "
                    "target_id INTEGER NOT NULL, "
                    "state VARCHAR(16) NOT NULL, "
                    "attempts INTEGER NOT NULL, "
                    "last_error TEXT, "
                    "created_at DATETIME NOT NULL, "
                    "started_at DATETIME, "
                    "finished_at DATETIME"
                    ")"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO jobs (id, job_type, target_type, target_id, state, attempts, created_at) VALUES "
                    "(1, 'process_document', 'document', 10, 'queued', 0, '2026-01-01 00:00:00'),"
                    "(2, 'process_document', 'document', 10, 'running', 1, '2026-01-01 00:01:00'),"
                    "(3, 'process_document', 'document', 10, 'queued', 0, '2026-01-01 00:02:00'),"
                    "(4, 'process_document', 'document', 20, 'queued', 0, '2026-01-01 00:03:00'),"
                    "(5, 'process_document', 'document', 20, 'queued', 0, '2026-01-01 00:04:00'),"
                    "(6, 'process_document', 'document', 10, 'completed', 1, '2026-01-01 00:05:00')"
                )
            )
    finally:
        raw_engine.dispose()

    engine = create_db_engine(f"sqlite:///{db_path}")
    try:
        init_db(engine)

        with Session(engine) as session:
            # Zero rows deleted — full history preserved.
            assert session.scalar(select(func.count()).select_from(Job)) == 6
            # Doc 10: 'running' row (id 2) kept active; queued ids 1 and 3 marked failed.
            assert session.get(Job, 2).state == "running"
            for redundant_id in (1, 3):
                redundant = session.get(Job, redundant_id)
                assert redundant.state == "failed"
                assert redundant.last_error == DUPLICATE_ACTIVE_JOB_ERROR
                assert redundant.finished_at is not None
            # Doc 20: lowest queued id (4) kept active; id 5 marked failed.
            assert session.get(Job, 4).state == "queued"
            dup_20 = session.get(Job, 5)
            assert dup_20.state == "failed"
            assert dup_20.last_error == DUPLICATE_ACTIVE_JOB_ERROR
            # Terminal historical row untouched.
            assert session.get(Job, 6).state == "completed"

        # Repeated initialization and explicit helper call are idempotent.
        init_db(engine)
        assert ensure_active_job_unique_index(engine) == 0

        # Database constraint now rejects a second active job for doc 10.
        with Session(engine) as session:
            session.add(
                Job(
                    job_type="process_document",
                    target_type="document",
                    target_id=10,
                    state="queued",
                    attempts=0,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
    finally:
        engine.dispose()


def test_unrelated_integrity_error_propagates_and_rolls_back_session(tmp_path):
    engine, session_factory = _make_file_db(tmp_path)
    try:
        with session_factory() as session:
            with pytest.raises(IntegrityError):
                # target_id is NOT NULL -> unrelated integrity failure must propagate.
                enqueue_document_processing(session, None)  # type: ignore[arg-type]
            # Session must be rolled back and remain usable afterward.
            assert session.scalar(select(func.count()).select_from(Job)) == 0
    finally:
        engine.dispose()


def test_process_route_does_not_schedule_duplicate_background_task(client, app, monkeypatch):
    doc_id = upload_pdf(client, 1, "po").json()["id"]
    with app.state.session_factory() as session:
        existing, created = enqueue_document_processing(session, doc_id)
        assert created is True
        existing_id = existing.id

    scheduled = []

    def fake_run(_factory, _settings, _storage, job_id):
        scheduled.append(job_id)

    monkeypatch.setattr(documents_api, "run_document_job", fake_run)
    response = client.post(f"/api/documents/{doc_id}/process")
    assert response.status_code == 202
    assert response.json()["id"] == existing_id
    assert scheduled == []
