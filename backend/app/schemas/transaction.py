"""Request and response schemas for transactions and document suggestions."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class TransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    po_document_id: int | None = None
    grn_document_id: int | None = None
    invoice_document_id: int | None = None
    supplier_name: str | None = Field(default=None, max_length=255)
    tolerance_settings: dict[str, str] | None = None
    reference: str | None = Field(default=None, max_length=64)


class TransactionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    po_document_id: int | None = None
    grn_document_id: int | None = None
    invoice_document_id: int | None = None
    supplier_name: str | None = Field(default=None, max_length=255)
    tolerance_settings: dict[str, str] | None = None
    reference: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=500)


class TransactionDocumentOut(BaseModel):
    id: int
    original_filename: str
    document_type: str
    transaction_role: str | None
    processing_status: str
    extraction_status: str
    page_count: int | None


class RunSummaryOut(BaseModel):
    id: int
    ruleset_version: str
    extractor_version: str | None
    status: str
    result_status: str | None
    summary: dict | None
    created_at: datetime
    finished_at: datetime | None


class TransactionOut(BaseModel):
    id: int
    reference: str | None
    status: str
    supplier_name: str | None
    tolerance_settings: dict
    created_at: datetime
    updated_at: datetime
    po_document_id: int | None
    grn_document_id: int | None
    invoice_document_id: int | None
    missing_document_types: list[str]
    documents: list[TransactionDocumentOut]
    latest_run: RunSummaryOut | None = None


class TransactionList(BaseModel):
    items: list[TransactionOut]
    total: int
    limit: int
    offset: int


class SuggestionOut(BaseModel):
    document_id: int
    original_filename: str
    document_type: str
    processing_status: str
    extraction_status: str
    basis: str
    extracted_reference: str | None


class TransactionSuggestionsOut(BaseModel):
    po_document_id: int
    po_number: str | None
    grn: list[SuggestionOut]
    invoice: list[SuggestionOut]
