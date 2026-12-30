"""Request and response schemas for documents."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DocumentType = Literal["purchase_order", "goods_received_note", "supplier_tax_invoice", "unknown"]


class DocumentOut(BaseModel):
    id: int
    original_filename: str
    media_type: str
    size_bytes: int
    page_count: int | None
    file_hash: str
    document_type: str
    predicted_document_type: str
    doc_type_source: str
    corrected_document_type: str | None
    classification_method: str
    classification_evidence: list[str] | None
    processing_status: str
    reconciliation_status: str | None
    extraction_status: str
    needs_ocr: bool
    extractor_version: str | None
    extraction_method: str | None = None
    error_message: str | None
    transaction_id: int | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_document(cls, doc, reconciliation_status: str | None = None) -> "DocumentOut":
        return cls(
            id=doc.id,
            original_filename=doc.original_filename,
            media_type=doc.media_type,
            size_bytes=doc.size_bytes,
            page_count=doc.page_count,
            file_hash=doc.file_hash,
            document_type=doc.document_type,
            predicted_document_type=doc.predicted_document_type,
            doc_type_source=doc.doc_type_source,
            corrected_document_type=doc.corrected_document_type,
            classification_method=doc.classification_method,
            classification_evidence=doc.classification_evidence,
            processing_status=doc.status,
            reconciliation_status=reconciliation_status,
            extraction_status=doc.extraction_status,
            needs_ocr=doc.needs_ocr,
            extractor_version=doc.extractor_version,
            extraction_method=doc.extraction_method,
            error_message=doc.error_message,
            transaction_id=doc.transaction_id,
            created_at=doc.created_at,
            updated_at=doc.updated_at,
        )


class DocumentList(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int


class DocumentTypePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_type: DocumentType
    reason: str | None = Field(default=None, max_length=500)
