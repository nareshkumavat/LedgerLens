"""Safety tests for backend/demo_env.py and verification of selected demo sample sets."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
SAMPLES_DIR = PROJECT_ROOT / "samples" / "demo_clean"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import demo_env  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


def _make_fake_project(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "repo"
    prod = root / "data"
    samples = root / "samples"
    demo = root / "demo_data"
    dist = root / "frontend" / "dist"
    prod.mkdir(parents=True)
    samples.mkdir(parents=True)
    dist.mkdir(parents=True)
    (prod / "sentinel_prod.txt").write_text("KEEP_PROD", encoding="utf-8")
    (samples / "sentinel_sample.pdf").write_bytes(b"%PDF-1.4 sample sentinel")
    (dist / "index.html").write_text("<!doctype html><title>LedgerLens</title>", encoding="utf-8")
    return root, prod, demo


def test_demo_init_creates_marker_and_subdirs(tmp_path: Path) -> None:
    root, prod, demo = _make_fake_project(tmp_path)
    out = demo_env.init_demo_dir(demo, project_root=root, production_dir=prod)
    assert out == demo.resolve()
    assert (demo / "uploads").is_dir()
    assert (demo / "pages").is_dir()
    marker = json.loads((demo / demo_env.MARKER_FILENAME).read_text(encoding="utf-8"))
    assert marker["app"] == demo_env.MARKER_APP
    assert marker["purpose"] == demo_env.MARKER_PURPOSE
    assert marker["schema_version"] == demo_env.MARKER_SCHEMA_VERSION


def test_demo_reset_requires_explicit_confirmation(tmp_path: Path) -> None:
    root, prod, demo = _make_fake_project(tmp_path)
    demo_env.init_demo_dir(demo, project_root=root, production_dir=prod)
    (demo / "app.db").write_bytes(b"sqlite")

    with pytest.raises(demo_env.DemoEnvError, match="confirm-demo-reset"):
        demo_env.reset_demo_dir(demo, confirm=False, project_root=root, production_dir=prod)
    assert (demo / "app.db").is_file()
    assert (prod / "sentinel_prod.txt").read_text(encoding="utf-8") == "KEEP_PROD"


@pytest.mark.parametrize(
    "bad_target_kind",
    [
        "production_dir",
        "production_nested",
        "samples_dir",
        "samples_nested",
        "project_root",
        "backend_dir",
        "traversal",
        "parent_of_root",
    ],
)
def test_demo_reset_rejects_unsafe_targets(tmp_path: Path, bad_target_kind: str) -> None:
    root, prod, _demo = _make_fake_project(tmp_path)
    (root / "backend").mkdir(parents=True, exist_ok=True)
    targets = {
        "production_dir": prod,
        "production_nested": prod / "sub",
        "samples_dir": root / "samples",
        "samples_nested": root / "samples" / "demo_clean",
        "project_root": root,
        "backend_dir": root / "backend",
        "traversal": str(root / "demo_data" / ".." / "data"),
        "parent_of_root": tmp_path,
    }
    with pytest.raises(demo_env.DemoEnvError):
        demo_env.reset_demo_dir(
            targets[bad_target_kind],
            confirm=True,
            project_root=root,
            production_dir=prod,
        )
    assert (prod / "sentinel_prod.txt").read_text(encoding="utf-8") == "KEEP_PROD"
    assert (root / "samples" / "sentinel_sample.pdf").is_file()


def test_demo_init_and_reset_refuse_unmarked_nonempty_dir(tmp_path: Path) -> None:
    root, prod, _demo = _make_fake_project(tmp_path)
    stranger = root / "other_folder"
    stranger.mkdir()
    sentinel = stranger / "important.txt"
    sentinel.write_text("DO_NOT_DELETE", encoding="utf-8")

    with pytest.raises(demo_env.DemoEnvError, match="without valid"):
        demo_env.init_demo_dir(stranger, project_root=root, production_dir=prod)
    with pytest.raises(demo_env.DemoEnvError, match="without valid"):
        demo_env.reset_demo_dir(stranger, confirm=True, project_root=root, production_dir=prod)
    assert sentinel.read_text(encoding="utf-8") == "DO_NOT_DELETE"


def test_demo_reset_clears_only_demo_dir_and_is_repeatable(tmp_path: Path) -> None:
    root, prod, demo = _make_fake_project(tmp_path)
    outside = tmp_path / "outside_sentinel.txt"
    outside.write_text("OUTSIDE_SAFE", encoding="utf-8")

    demo_env.init_demo_dir(demo, project_root=root, production_dir=prod)
    (demo / "app.db").write_bytes(b"db")
    (demo / "uploads" / "doc.pdf").write_bytes(b"%PDF")
    (demo / "reports").mkdir()
    (demo / "reports" / "rep.pdf").write_bytes(b"%PDF")

    s1 = demo_env.reset_demo_dir(demo, confirm=True, project_root=root, production_dir=prod)
    assert s1["existed"] is True
    assert "app.db" in s1["removed_entries"]
    assert not (demo / "app.db").exists()
    assert not (demo / "reports").exists()
    assert (demo / "uploads").is_dir() and list((demo / "uploads").iterdir()) == []
    assert (demo / "pages").is_dir() and list((demo / "pages").iterdir()) == []
    assert demo_env._has_valid_marker(demo)

    # Second confirmed reset is safe and idempotent.
    s2 = demo_env.reset_demo_dir(demo, confirm=True, project_root=root, production_dir=prod)
    assert s2["existed"] is True
    assert demo_env._has_valid_marker(demo)

    # Sentinels outside demo_data must survive completely untouched.
    assert (prod / "sentinel_prod.txt").read_text(encoding="utf-8") == "KEEP_PROD"
    assert (root / "samples" / "sentinel_sample.pdf").read_bytes() == b"%PDF-1.4 sample sentinel"
    assert outside.read_text(encoding="utf-8") == "OUTSIDE_SAFE"


def test_demo_reset_refuses_symlink_or_junction_inside_demo(tmp_path: Path) -> None:
    root, prod, demo = _make_fake_project(tmp_path)
    victim = tmp_path / "victim.txt"
    victim.write_text("SAFE", encoding="utf-8")
    demo_env.init_demo_dir(demo, project_root=root, production_dir=prod)

    link = demo / "escape_link.txt"
    try:
        link.symlink_to(victim)
    except OSError:
        # Windows without Developer Mode / symlink privilege: test mocked reparse detection.
        monkey_target = demo / "simulated_link"
        monkey_target.write_text("x", encoding="utf-8")
        orig = demo_env._is_reparse_or_symlink
        try:
            demo_env._is_reparse_or_symlink = lambda p: p == monkey_target or orig(p)  # type: ignore[assignment]
            with pytest.raises(demo_env.DemoEnvError, match="symlink or junction"):
                demo_env.reset_demo_dir(demo, confirm=True, project_root=root, production_dir=prod)
        finally:
            demo_env._is_reparse_or_symlink = orig  # type: ignore[assignment]
        assert victim.read_text(encoding="utf-8") == "SAFE"
        return

    with pytest.raises(demo_env.DemoEnvError, match="symlink or junction"):
        demo_env.reset_demo_dir(demo, confirm=True, project_root=root, production_dir=prod)
    assert victim.read_text(encoding="utf-8") == "SAFE"


def test_demo_start_uses_scoped_env_and_requires_frontend_build(tmp_path: Path) -> None:
    root, prod, demo = _make_fake_project(tmp_path)
    original_env_val = os.environ.get("LEDGERLENS_DATA_DIR")

    captured: dict[str, object] = {}

    def fake_runner(cmd, cwd, env):
        captured["cmd"] = cmd
        captured["cwd"] = cwd
        captured["env_data_dir"] = env.get("LEDGERLENS_DATA_DIR")
        captured["env_port"] = env.get("LEDGERLENS_PORT")
        return SimpleNamespace(returncode=0)

    rc = demo_env.start_demo(
        demo,
        port=8766,
        project_root=root,
        production_dir=prod,
        frontend_dist=root / "frontend" / "dist",
        runner=fake_runner,
    )
    assert rc == 0
    assert Path(str(captured["cmd"][1])).name == "run_local.py"
    assert "--port" in captured["cmd"] and "8766" in captured["cmd"]
    assert captured["env_data_dir"] == str(demo.resolve())
    assert captured["env_port"] == "8766"
    assert os.environ.get("LEDGERLENS_DATA_DIR") == original_env_val

    # Missing frontend build must fail clearly before starting the server.
    with pytest.raises(demo_env.DemoEnvError, match="frontend/dist/index.html"):
        demo_env.start_demo(
            demo,
            port=8766,
            project_root=root,
            production_dir=prod,
            frontend_dist=root / "missing_dist",
            runner=fake_runner,
        )

    # Production data directory must be rejected.
    with pytest.raises(demo_env.DemoEnvError, match="production data directory"):
        demo_env.start_demo(
            prod,
            port=8766,
            project_root=root,
            production_dir=prod,
            frontend_dist=root / "frontend" / "dist",
            runner=fake_runner,
        )


def test_demo_cli_exit_code_without_confirmation(tmp_path: Path) -> None:
    res = subprocess.run(
        [sys.executable, str(BACKEND_DIR / "demo_env.py"), "reset", "--data-dir", str(tmp_path / "d")],
        capture_output=True,
        text=True,
        cwd=str(PROJECT_ROOT),
    )
    assert res.returncode == 2
    assert "confirm-demo-reset" in res.stderr


def _run_sample_workflow(tmp_path: Path, prefix: str) -> tuple[dict, bytes]:
    settings = Settings(data_dir=tmp_path, allow_test_client=True)
    app = create_app(settings)
    try:
        client = TestClient(app, headers={"Origin": "http://testserver"})
        doc_ids: dict[str, int] = {}
        for role in ("po", "grn", "invoice"):
            pdf_path = SAMPLES_DIR / f"{prefix}_{role}.pdf"
            assert pdf_path.is_file(), f"Missing sample PDF: {pdf_path}"
            up = client.post(
                "/api/documents/upload",
                files={"file": (pdf_path.name, pdf_path.read_bytes(), "application/pdf")},
            )
            assert up.status_code == 201, up.text
            doc_id = up.json()["id"]
            proc = client.post(f"/api/documents/{doc_id}/process")
            assert proc.status_code == 202, proc.text
            job = client.get(f"/api/jobs/{proc.json()['id']}").json()
            assert job["state"] == "completed", job
            doc_ids[role] = doc_id

        tx = client.post(
            "/api/transactions",
            json={
                "po_document_id": doc_ids["po"],
                "grn_document_id": doc_ids["grn"],
                "invoice_document_id": doc_ids["invoice"],
                "reference": prefix.upper(),
            },
        )
        assert tx.status_code == 201, tx.text
        rec = client.post(f"/api/transactions/{tx.json()['id']}/reconcile")
        assert rec.status_code == 200, rec.text
        result = rec.json()
        rep = client.get(f"/api/reports/{result['run_id']}")
        assert rep.status_code == 200, rep.text
        return result, rep.content
    finally:
        app.state.engine.dispose()


@pytest.mark.skipif(
    not (SAMPLES_DIR / "txn_0001_po.pdf").is_file()
    or not (SAMPLES_DIR / "txn_0007_po.pdf").is_file(),
    reason="Generated demo sample PDFs are not present (run tools/generate_samples.py).",
)
def test_selected_exhibition_demo_samples_match_documented_outcomes(tmp_path: Path) -> None:
    matched, matched_pdf = _run_sample_workflow(tmp_path / "clean", "txn_0001")
    assert matched["status"] == "Matched"
    assert matched["findings"] == []
    assert matched["summary"]["total_findings"] == 0
    assert matched["summary"]["total_potentially_affected_amount"] == "0.00"
    assert len(matched["item_matches"]) == 4
    with pymupdf.open(stream=matched_pdf, filetype="pdf") as pdf:
        matched_text = "\n".join(page.get_text("text") for page in pdf)
    assert "Matched" in matched_text
    assert "All findings require human verification." in matched_text

    discrepancy, discrepancy_pdf = _run_sample_workflow(tmp_path / "disc", "txn_0007")
    assert discrepancy["status"] == "Discrepancy"
    assert len(discrepancy["findings"]) == 1
    finding = discrepancy["findings"][0]
    assert finding["rule_id"] == "quantity_exceeds_received"
    assert finding["compared_values"]["ordered_qty"] == "72"
    assert finding["compared_values"]["accepted_qty"] == "69"
    assert finding["compared_values"]["invoiced_qty"] == "72"
    assert finding["compared_values"]["difference"] == "3"
    assert finding["potentially_affected_amount"] == "2460.00"
    assert {e["role"] for e in finding["evidence"]} == {"po", "grn", "invoice"}
    with pymupdf.open(stream=discrepancy_pdf, filetype="pdf") as pdf:
        disc_text = "\n".join(page.get_text("text") for page in pdf)
    assert "Discrepancy" in disc_text
    assert "2460.00" in disc_text
    assert "All findings require human verification." in disc_text
