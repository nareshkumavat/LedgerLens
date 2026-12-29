"""Human review route for findings. Original finding values are never changed."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import Settings
from app.database import utcnow
from app.errors import AppError
from app.models import Finding
from app.schemas.reconciliation import FindingOut, FindingReviewPatch
from app.services.audit import record_audit
from app.services.results import single_finding_out

router = APIRouter(prefix="/api/findings", tags=["findings"])


@router.patch("/{finding_id}", response_model=FindingOut)
def review_finding(
    finding_id: int,
    payload: FindingReviewPatch,
    request: Request,
    db: Session = Depends(get_db),
) -> FindingOut:
    settings: Settings = request.app.state.settings
    finding = db.get(Finding, finding_id)
    if finding is None:
        raise AppError(404, "finding_not_found", "Finding not found.")

    provided = payload.model_fields_set
    provided_reason = None
    if payload.reason is not None:
        provided_reason = payload.reason.strip() or None
    effective_decision = (
        payload.decision if "decision" in provided else finding.review_decision
    )
    effective_reason = (
        provided_reason if "reason" in provided else finding.review_reason
    )
    if effective_decision == "accepted_exception" and not effective_reason:
        raise AppError(
            422,
            "reason_required",
            "A review reason is required when an accepted exception is recorded.",
        )
    if not payload.reviewed and effective_decision == "accepted_exception":
        raise AppError(
            422,
            "invalid_review",
            "An accepted exception must be recorded as reviewed.",
        )

    before = {
        "review_status": finding.review_status,
        "review_decision": finding.review_decision,
        "review_reason": finding.review_reason,
        "reviewed_at": finding.reviewed_at.isoformat() if finding.reviewed_at else None,
        "reviewed_by": finding.reviewed_by,
    }
    now = utcnow()
    if payload.reviewed:
        finding.review_status = "reviewed"
        finding.reviewed_at = now
        finding.reviewed_by = settings.actor
    else:
        finding.review_status = "open"
        finding.reviewed_at = None
        finding.reviewed_by = None
    if "decision" in provided:
        finding.review_decision = payload.decision
    if "reason" in provided:
        finding.review_reason = provided_reason
    after = {
        "review_status": finding.review_status,
        "review_decision": finding.review_decision,
        "review_reason": finding.review_reason,
        "reviewed_at": finding.reviewed_at.isoformat() if finding.reviewed_at else None,
        "reviewed_by": finding.reviewed_by,
    }
    record_audit(
        db,
        "finding",
        str(finding.id),
        "finding_reviewed",
        before=before,
        after=after,
        reason=effective_reason,
        actor=settings.actor,
    )
    db.commit()
    db.refresh(finding)
    return single_finding_out(db, finding)
