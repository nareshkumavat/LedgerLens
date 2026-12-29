"""API tests for human review of findings. Original finding values stay fixed."""
from __future__ import annotations

from sqlalchemy import select

from app.models import AuditLog, Finding
from conftest import upload_and_process


def _reconciled_transaction_with_finding(client):
    ids = {key: upload_and_process(client, 7, key) for key in ("po", "grn", "invoice")}
    created = client.post(
        "/api/transactions",
        json={
            "po_document_id": ids["po"],
            "grn_document_id": ids["grn"],
            "invoice_document_id": ids["invoice"],
            "reference": "TXN-0007",
        },
    )
    assert created.status_code == 201, created.text
    tid = created.json()["id"]
    result = client.post(f"/api/transactions/{tid}/reconcile")
    assert result.status_code == 200, result.text
    body = result.json()
    assert len(body["findings"]) == 1
    return tid, body["run_id"], body["findings"][0]


def _original_projection(finding: dict) -> dict:
    return {
        "id": finding["id"],
        "run_id": finding["run_id"],
        "category": finding["category"],
        "rule_id": finding["rule_id"],
        "wording_key": finding["wording_key"],
        "severity": finding["severity"],
        "explanation": finding["explanation"],
        "line_refs": finding["line_refs"],
        "compared_values": finding["compared_values"],
        "potentially_affected_amount": finding["potentially_affected_amount"],
        "evidence": finding["evidence"],
        "created_at": finding["created_at"],
    }


def test_accepted_exception_requires_a_reason(client):
    tid, _, finding = _reconciled_transaction_with_finding(client)
    url = f"/api/findings/{finding['id']}"

    missing = client.patch(
        url, json={"reviewed": True, "decision": "accepted_exception"}
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "reason_required"

    blank = client.patch(
        url,
        json={"reviewed": True, "decision": "accepted_exception", "reason": "   "},
    )
    assert blank.status_code == 422
    assert blank.json()["error"]["code"] == "reason_required"

    results = client.get(f"/api/transactions/{tid}/results").json()
    unchanged = results["findings"][0]
    assert unchanged["review_status"] == "open"
    assert unchanged["review_decision"] is None
    assert unchanged["review_history"] == []


def test_review_records_history_and_keeps_original_values(client, app):
    tid, run_id, finding = _reconciled_transaction_with_finding(client)
    original = _original_projection(finding)
    url = f"/api/findings/{finding['id']}"

    accepted = client.patch(
        url,
        json={
            "reviewed": True,
            "decision": "accepted_exception",
            "reason": "Short delivery recorded in GRN.",
        },
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["review_status"] == "reviewed"
    assert body["review_decision"] == "accepted_exception"
    assert body["review_reason"] == "Short delivery recorded in GRN."
    assert body["reviewed_by"] == "Local user"
    assert body["reviewed_at"] is not None
    assert len(body["review_history"]) == 1
    event = body["review_history"][0]
    assert event["action"] == "finding_reviewed"
    assert event["actor"] == "Local user"
    assert event["reason"] == "Short delivery recorded in GRN."
    assert event["after_value"]["review_decision"] == "accepted_exception"
    assert event["before_value"]["review_status"] == "open"
    assert _original_projection(body) == original

    changed = client.patch(
        url,
        json={
            "reviewed": True,
            "decision": "false_positive",
            "reason": "GRN entry was corrected later.",
        },
    )
    assert changed.status_code == 200
    cbody = changed.json()
    assert cbody["review_decision"] == "false_positive"
    assert cbody["review_reason"] == "GRN entry was corrected later."
    assert len(cbody["review_history"]) == 2
    assert cbody["review_history"][1]["before_value"]["review_decision"] == "accepted_exception"
    assert cbody["review_history"][1]["after_value"]["review_decision"] == "false_positive"
    assert _original_projection(cbody) == original

    # A reason-only patch keeps the existing decision and status.
    reason_only = client.patch(
        url, json={"reason": "Updated the review note."}
    )
    assert reason_only.status_code == 200
    rbody = reason_only.json()
    assert rbody["review_status"] == "reviewed"
    assert rbody["review_decision"] == "false_positive"
    assert rbody["review_reason"] == "Updated the review note."
    assert len(rbody["review_history"]) == 3
    assert _original_projection(rbody) == original

    results = client.get(f"/api/transactions/{tid}/results")
    assert results.status_code == 200
    rjson = results.json()
    assert rjson["run_id"] == run_id
    assert rjson["transaction"]["status"] == "Discrepancy"
    assert rjson["summary"]["reviewed_findings"] == 1
    assert rjson["summary"]["open_findings"] == 0
    result_finding = rjson["findings"][0]
    assert result_finding["review_status"] == "reviewed"
    assert len(result_finding["review_history"]) == 3
    assert _original_projection(result_finding) == original

    with app.state.session_factory() as session:
        row = session.get(Finding, finding["id"])
        assert row.review_status == "reviewed"
        assert row.review_decision == "false_positive"
        assert row.review_reason == "Updated the review note."
        assert row.reviewed_by == "Local user"
        assert row.compared_values["difference"] == "3"
        assert row.potentially_affected_amount == "2460.00"
        audits = session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity == "finding",
                AuditLog.entity_id == str(finding["id"]),
            )
            .order_by(AuditLog.id)
        ).all()
        assert len(audits) == 3
        assert all(
            item.action == "finding_reviewed" and item.actor == "Local user"
            for item in audits
        )


def test_unknown_finding_returns_404(client):
    response = client.patch("/api/findings/999999", json={"reviewed": True})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "finding_not_found"
