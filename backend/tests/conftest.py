"""Shared fixtures for Phase 2A backend tests.

Tests use temporary databases and temporary file storage only. The generated
sample PDFs in samples/demo_clean are read as inputs and never modified.
"""
from __future__ import annotations

import json
import sys
from contextlib import ExitStack
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

SAMPLES_DIR = PROJECT_ROOT / "samples"
PDF_DIR = SAMPLES_DIR / "demo_clean"
GT_DIR = SAMPLES_DIR / "ground_truth"
SPEC_DIR = SAMPLES_DIR / "specs"


def load_gt(txn_no: int) -> dict:
    return json.loads((GT_DIR / f"txn_{txn_no:04d}.json").read_text(encoding="utf-8"))


def load_spec(txn_no: int) -> dict:
    return json.loads((SPEC_DIR / f"txn_{txn_no:04d}.json").read_text(encoding="utf-8"))


def pdf_path(txn_no: int, doc_key: str) -> Path:
    return PDF_DIR / f"txn_{txn_no:04d}_{doc_key}.pdf"


def pdf_bytes(txn_no: int, doc_key: str) -> bytes:
    return pdf_path(txn_no, doc_key).read_bytes()


def upload_pdf(client: TestClient, txn_no: int, doc_key: str, filename: str | None = None):
    path = pdf_path(txn_no, doc_key)
    name = filename or path.name
    return client.post(
        "/api/documents/upload",
        files={"file": (name, path.read_bytes(), "application/pdf")},
    )


def upload_and_process(client: TestClient, txn_no: int, doc_key: str) -> int:
    """Upload one synthetic sample PDF and run extraction through the API."""
    upload = upload_pdf(client, txn_no, doc_key)
    assert upload.status_code == 201, upload.text
    doc_id = upload.json()["id"]
    process = client.post(f"/api/documents/{doc_id}/process")
    assert process.status_code == 202, process.text
    job = client.get(f"/api/jobs/{process.json()['id']}")
    assert job.status_code == 200
    assert job.json()["state"] == "completed", job.text
    return doc_id


@pytest.fixture(scope="session")
def png_bytes() -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    return pix.tobytes("png")


@pytest.fixture(scope="session")
def jpeg_bytes() -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    return pix.tobytes("jpeg")


@pytest.fixture(scope="session")
def blank_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def make_multipage_pdf(page_count: int) -> bytes:
    doc = pymupdf.open()
    for _ in range(page_count):
        doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def client_factory(tmp_path):
    """Create temporary FastAPI apps with temporary data folders."""
    stack = ExitStack()
    counter = {"n": 0}

    def _create(**overrides):
        counter["n"] += 1
        overrides.setdefault("data_dir", tmp_path / f"data_{counter['n']}")
        overrides.setdefault("frontend_dist", tmp_path / "no_frontend")
        overrides.setdefault("allow_test_client", True)
        overrides.setdefault("require_origin_for_mutations", False)
        settings = Settings(**overrides)
        app = create_app(settings)
        client = stack.enter_context(TestClient(app))
        stack.callback(app.state.engine.dispose)
        return client, settings, app

    yield _create
    stack.close()


@pytest.fixture
def api(client_factory):
    client, settings, app = client_factory()
    return client, settings, app


@pytest.fixture
def client(api):
    return api[0]


@pytest.fixture
def settings(api):
    return api[1]


@pytest.fixture
def app(api):
    return api[2]
