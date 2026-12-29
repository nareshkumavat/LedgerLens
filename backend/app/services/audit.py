"""Audit helper. All writes use the single local-user actor."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.audit import AuditLog


def record_audit(
    session: Session,
    entity: str,
    entity_id: str,
    action: str,
    *,
    before=None,
    after=None,
    reason: str | None = None,
    actor: str = "Local user",
) -> AuditLog:
    row = AuditLog(
        entity=entity,
        entity_id=str(entity_id),
        action=action,
        before_value=before,
        after_value=after,
        actor=actor,
        reason=reason,
    )
    session.add(row)
    return row
