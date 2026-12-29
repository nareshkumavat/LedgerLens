"""Transaction, reconciliation run and item match models.

The schema allows one PO to be linked to several GRNs and invoices. Reconciliation
behaviour is not implemented in Phase 2A, but the relationships and key fields exist.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, utcnow


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Optional display label from the caller, for example "TXN-0001".
    reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Reconciliation status vocabulary: Matched, Discrepancy, Needs review, Incomplete.
    status: Mapped[str] = mapped_column(String(32), default="Incomplete")
    supplier_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tolerance_settings: Mapped[dict | None] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    documents: Mapped[list["Document"]] = relationship(back_populates="transaction")
    runs: Mapped[list["ReconciliationRun"]] = relationship(
        back_populates="transaction",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ReconciliationRun.id",
    )


class ReconciliationRun(Base):
    __tablename__ = "reconciliation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ruleset_version: Mapped[str] = mapped_column(String(16), nullable=False)
    extractor_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    # Overall result of this run: Matched, Discrepancy, Needs review, Incomplete.
    result_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Snapshot counts and total potentially affected amount (decimal string).
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    transaction: Mapped["Transaction"] = relationship(back_populates="runs")
    findings: Mapped[list["Finding"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Finding.id",
    )
    item_matches: Mapped[list["ItemMatch"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ItemMatch.id",
    )


class ItemMatch(Base):
    __tablename__ = "item_matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("reconciliation_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    po_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("line_items.id", ondelete="SET NULL"), nullable=True, index=True
    )
    grn_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("line_items.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invoice_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("line_items.id", ondelete="SET NULL"), nullable=True, index=True
    )
    method: Mapped[str | None] = mapped_column(String(16), nullable=True)  # sku/desc_exact/fuzzy/manual
    # Similarity score is not money. Stored as a decimal string to avoid REAL columns.
    score: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="auto")  # auto/needs_review/approved/rejected
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped["ReconciliationRun"] = relationship(back_populates="item_matches")


from app.models.document import Document  # noqa: E402
from app.models.finding import Finding  # noqa: E402
