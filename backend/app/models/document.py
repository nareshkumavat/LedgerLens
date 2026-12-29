"""Document, extracted field and line-item models.

Raw, normalised and corrected values are separate columns. Financial values are
stored as decimal strings, never as floating-point numbers.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, utcnow


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Upload metadata. original_filename is display-only and never used as a path.
    original_filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    storage_key: Mapped[str] = mapped_column(String(80), unique=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Classification. document_type is the effective value; the predicted value
    # and any user correction stay separate so the prediction is never lost.
    document_type: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    predicted_document_type: Mapped[str] = mapped_column(String(32), default="unknown")
    doc_type_source: Mapped[str] = mapped_column(String(16), default="predicted")
    corrected_document_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    classification_method: Mapped[str] = mapped_column(String(32), default="keyword")
    classification_evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Processing state (separate from reconciliation status on Transaction).
    status: Mapped[str] = mapped_column(String(32), default="uploaded", index=True)
    extraction_status: Mapped[str] = mapped_column(String(32), default="not_started")
    needs_ocr: Mapped[bool] = mapped_column(Boolean, default=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    extractor_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    extraction_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    extraction_warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Original native text, kept unchanged.
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Denormalised header values used later by duplicate-invoice lookup.
    supplier_identifier: Mapped[str | None] = mapped_column(String(32), nullable=True)
    document_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    document_number_norm: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    transaction: Mapped["Transaction | None"] = relationship(back_populates="documents")
    extracted_fields: Mapped[list["ExtractedField"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ExtractedField.id",
    )
    line_items: Mapped[list["LineItem"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="LineItem.row_index",
    )

    __table_args__ = (
        Index(
            "ix_documents_duplicate_lookup",
            "document_type",
            "supplier_identifier",
            "document_number_norm",
        ),
    )


class ExtractedField(Base):
    __tablename__ = "extracted_fields"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)

    raw_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    normalised_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    corrected_value: Mapped[str | None] = mapped_column(Text, nullable=True)

    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    method: Mapped[str] = mapped_column(String(16), default="native")
    # Native text extraction gives no statistical confidence score, so this is NULL.
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    validation_flags: Mapped[list | None] = mapped_column(JSON, nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)

    corrected_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    document: Mapped["Document"] = relationship(back_populates="extracted_fields")

    __table_args__ = (
        UniqueConstraint("document_id", "field_name", name="uq_extracted_fields_document_field"),
    )


class LineItem(Base):
    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)

    sku_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sku_norm: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sku_corrected: Mapped[str | None] = mapped_column(String(64), nullable=True)

    description_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_norm: Mapped[str | None] = mapped_column(Text, nullable=True)
    description_corrected: Mapped[str | None] = mapped_column(Text, nullable=True)

    unit_raw: Mapped[str | None] = mapped_column(String(16), nullable=True)
    unit_norm: Mapped[str | None] = mapped_column(String(16), nullable=True)
    unit_corrected: Mapped[str | None] = mapped_column(String(16), nullable=True)

    quantity_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quantity_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quantity_corrected: Mapped[str | None] = mapped_column(String(32), nullable=True)

    ordered_qty_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ordered_qty_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ordered_qty_corrected: Mapped[str | None] = mapped_column(String(32), nullable=True)

    received_qty_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    received_qty_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    received_qty_corrected: Mapped[str | None] = mapped_column(String(32), nullable=True)

    accepted_qty_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    accepted_qty_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    accepted_qty_corrected: Mapped[str | None] = mapped_column(String(32), nullable=True)

    rejected_qty_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rejected_qty_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rejected_qty_corrected: Mapped[str | None] = mapped_column(String(32), nullable=True)

    unit_price_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unit_price_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unit_price_corrected: Mapped[str | None] = mapped_column(String(32), nullable=True)

    tax_rate_raw: Mapped[str | None] = mapped_column(String(16), nullable=True)
    tax_rate_norm: Mapped[str | None] = mapped_column(String(16), nullable=True)
    tax_rate_corrected: Mapped[str | None] = mapped_column(String(16), nullable=True)

    line_amount_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    line_amount_norm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    line_amount_corrected: Mapped[str | None] = mapped_column(String(32), nullable=True)

    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)
    method: Mapped[str] = mapped_column(String(16), default="native")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    validation_flags: Mapped[list | None] = mapped_column(JSON, nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)

    corrected_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped["Document"] = relationship(back_populates="line_items")

    __table_args__ = (
        UniqueConstraint("document_id", "row_index", name="uq_line_items_document_row"),
    )


from app.models.transaction import Transaction  # noqa: E402  (type annotation only)
