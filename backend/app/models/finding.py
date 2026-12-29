"""Findings model. The resource name is `findings`, never `discrepancies`."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, utcnow


class Finding(Base):
    __tablename__ = "findings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("reconciliation_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    wording_key: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str | None] = mapped_column(String(16), nullable=True)
    line_refs: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    compared_values: Mapped[dict | list | None] = mapped_column(JSON, nullable=True)
    # Potentially affected amount is a decimal string or NULL, never a float.
    potentially_affected_amount: Mapped[str | None] = mapped_column(String(32), nullable=True)
    evidence: Mapped[list | dict | None] = mapped_column(JSON, nullable=True)

    # Review fields are added later by the human review flow. The original
    # finding values above are never overwritten by a review decision.
    review_status: Mapped[str] = mapped_column(String(16), default="open")
    review_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped["ReconciliationRun"] = relationship(back_populates="findings")


from app.models.transaction import ReconciliationRun  # noqa: E402
