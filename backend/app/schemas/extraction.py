"""Request and response schemas for document extraction results."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ExtractedFieldOut(BaseModel):
    id: int
    field_name: str
    raw_value: str | None
    normalised_value: str | None
    corrected_value: str | None
    page: int | None
    bbox: list[float] | None
    source_text: str | None
    method: str
    confidence: float | None
    validation_flags: list[str] | None
    needs_review: bool
    corrected_by: str | None
    corrected_at: datetime | None

    model_config = {"from_attributes": True}


class LineItemOut(BaseModel):
    id: int
    row_index: int
    sku_raw: str | None
    sku_norm: str | None
    sku_corrected: str | None
    description_raw: str | None
    description_norm: str | None
    description_corrected: str | None
    unit_raw: str | None
    unit_norm: str | None
    unit_corrected: str | None
    quantity_raw: str | None
    quantity_norm: str | None
    quantity_corrected: str | None
    ordered_qty_raw: str | None
    ordered_qty_norm: str | None
    ordered_qty_corrected: str | None
    received_qty_raw: str | None
    received_qty_norm: str | None
    received_qty_corrected: str | None
    accepted_qty_raw: str | None
    accepted_qty_norm: str | None
    accepted_qty_corrected: str | None
    rejected_qty_raw: str | None
    rejected_qty_norm: str | None
    rejected_qty_corrected: str | None
    unit_price_raw: str | None
    unit_price_norm: str | None
    unit_price_corrected: str | None
    tax_rate_raw: str | None
    tax_rate_norm: str | None
    tax_rate_corrected: str | None
    line_amount_raw: str | None
    line_amount_norm: str | None
    line_amount_corrected: str | None
    page: int | None
    bbox: list[float] | None
    method: str
    confidence: float | None
    validation_flags: list[str] | None
    needs_review: bool
    corrected_by: str | None
    corrected_at: datetime | None
    conflicting_field_keys: list[str] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class ExtractionOut(BaseModel):
    document_id: int
    document_type: str
    processing_status: str
    reconciliation_status: str | None
    extraction_status: str
    extractor_version: str | None
    extraction_method: str | None
    needs_ocr: bool
    error_message: str | None
    extraction_warnings: list[str] | None
    fields: list[ExtractedFieldOut]
    line_items: list[LineItemOut]


class FieldCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str = Field(min_length=1, max_length=64)
    corrected_value: str | None = Field(default=None, max_length=2000)


class LineItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    sku: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=2000)
    unit: str | None = Field(default=None, max_length=16)
    quantity: str | None = Field(default=None, max_length=32)
    ordered_qty: str | None = Field(default=None, max_length=32)
    received_qty: str | None = Field(default=None, max_length=32)
    accepted_qty: str | None = Field(default=None, max_length=32)
    rejected_qty: str | None = Field(default=None, max_length=32)
    unit_price: str | None = Field(default=None, max_length=32)
    tax_rate: str | None = Field(default=None, max_length=16)
    line_amount: str | None = Field(default=None, max_length=32)


class ExtractionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[FieldCorrection] = Field(default_factory=list)
    line_items: list[LineItemPatch] = Field(default_factory=list)
    reason: str | None = Field(default=None, max_length=500)


class ConflictResolution(BaseModel):
    """Deliberate user choice for one reprocessing conflict."""

    model_config = ConfigDict(extra="forbid")

    target: Literal["field", "line_item"]
    field_name: str | None = Field(default=None, max_length=64)
    line_item_id: int | None = None
    key: str | None = Field(default=None, max_length=32)
    decision: Literal["keep_correction", "accept_extraction"]
    reason: str | None = Field(default=None, max_length=500)
