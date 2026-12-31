"""Regression tests for SQLite WAL concurrency and server-side 500 error logging."""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import Settings
from app.database import SQLITE_BUSY_TIMEOUT_MS
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PDF = REPO_ROOT / "samples" / "demo_clean" / "txn_0001_invoice.pdf"


def test_file_backed_sqlite_uses_wal_and_busy_timeout(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", allow_test_client=True)
    app = create_app(settings)
    try:
        with app.state.engine.connect() as conn:
            journal_mode = conn.execute(text("PRAGMA journal_mode")).scalar_one()
            busy_timeout = conn.execute(text("PRAGMA busy_timeout")).scalar_one()
            foreign_keys = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
        assert str(journal_mode).lower() == "wal"
        assert int(busy_timeout) == SQLITE_BUSY_TIMEOUT_MS
        assert int(foreign_keys) == 1
    finally:
        app.state.engine.dispose()


def test_wal_allows_job_and_extraction_reads_during_active_write_transaction(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    settings = Settings(data_dir=data_dir, allow_test_client=True)
    app = create_app(settings)
    try:
        client = TestClient(app, headers={"Origin": "http://testserver"})
        upload = client.post(
            "/api/documents/upload",
            files={"file": (SAMPLE_PDF.name, SAMPLE_PDF.read_bytes(), "application/pdf")},
        )
        assert upload.status_code == 201, upload.text
        doc_id = upload.json()["id"]

        proc = client.post(f"/api/documents/{doc_id}/process")
        assert proc.status_code == 202, proc.text
        job_id = proc.json()["id"]

        # Hold a write transaction (BEGIN IMMEDIATE) on a separate SQLite connection
        # and verify concurrent read endpoints succeed immediately under WAL mode.
        writer = sqlite3.connect(str(data_dir / "app.db"), isolation_level=None)
        writer.execute("BEGIN IMMEDIATE")
        try:
            writer.execute(
                "UPDATE documents SET error_message = NULL WHERE id = ?",
                (doc_id,),
            )
            r_job = client.get(f"/api/jobs/{job_id}")
            r_ext = client.get(f"/api/documents/{doc_id}/extraction")
            assert r_job.status_code == 200, r_job.text
            assert r_ext.status_code == 200, r_ext.text
        finally:
            writer.execute("ROLLBACK")
            writer.close()
    finally:
        app.state.engine.dispose()


def test_unhandled_500_logs_traceback_server_side_without_leaking_to_client(
    tmp_path: Path, caplog, monkeypatch
) -> None:
    from app.api import jobs as jobs_api

    def _boom(*_args, **_kwargs):
        raise RuntimeError("secret-internal-boom-marker")

    settings = Settings(data_dir=tmp_path / "data", allow_test_client=True)
    app = create_app(settings)
    try:
        client = TestClient(
            app,
            headers={"Origin": "http://testserver"},
            raise_server_exceptions=False,
        )
        upload = client.post(
            "/api/documents/upload",
            files={"file": (SAMPLE_PDF.name, SAMPLE_PDF.read_bytes(), "application/pdf")},
        )
        assert upload.status_code == 201
        proc = client.post(f"/api/documents/{upload.json()['id']}/process")
        assert proc.status_code == 202
        job_id = proc.json()["id"]

        monkeypatch.setattr(jobs_api, "job_to_out", _boom)
        with caplog.at_level(logging.ERROR, logger="app.main"):
            resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 500
        assert resp.json() == {
            "error": {
                "code": "internal_error",
                "message": "An unexpected internal error occurred.",
            }
        }
        assert "secret-internal-boom-marker" not in resp.text
        assert "Traceback" not in resp.text
        assert any(
            "secret-internal-boom-marker" in (record.getMessage() + (record.exc_text or ""))
            or (record.exc_info and "secret-internal-boom-marker" in str(record.exc_info[1]))
            for record in caplog.records
        )
    finally:
        app.state.engine.dispose()
