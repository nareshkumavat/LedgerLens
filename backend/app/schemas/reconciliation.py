"""Request and response schemas for reconciliation results and findings."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.transaction import TransactionOut


class ReviewEventOut(BaseModel):
    action: str
    before_value: dict | list | None
    after_value: dict | list | None
    reason: str | None
    actor: str
    timestamp: datetime


class FindingOut(BaseModel):
    id: int
    run_id: int
    category: str
    rule_id: str
    wording_key: str
    severity: str | None
    explanation: str
    line_refs: dict | list | None
    compared_values: dict | list | None
    potentially_affected_amount: str | None
    evidence: list | dict | None
    review_status: str
    review_decision: str | None
    review_reason: str | None
    reviewed_at: datetime | None
    reviewed_by: str | None
    created_at: datetime
    review_history: list[ReviewEventOut] = Field(default_factory=list)


class MatchedLineOut(BaseModel):
    line_id: int
    document_id: int
    role: str | None
    row_index: int
    sku: str | None
    description: str | None
    unit: str | None
    quantity: str | None
    unit_price: str | None
    line_amount: str | None
    page: int | None
    bbox: list[float] | None


class ItemMatchOut(BaseModel):
    id: int
    po_line_id: int | None
    grn_line_id: int | None
    invoice_line_id: int | None
    method: str | None
    score: str | None
    status: str
    po_row: int | None
    grn_row: int | None
    invoice_row: int | None
    po: MatchedLineOut | None
    grn: MatchedLineOut | None
    invoice: MatchedLineOut | None


class ResultSummaryOut(BaseModel):
    total_findings: int
    open_findings: int
    reviewed_findings: int
    by_category: dict[str, int]
    total_potentially_affected_amount: str


class ReconciliationResultOut(BaseModel):
    transaction: TransactionOut
    run_id: int
    ruleset_version: str
    extractor_version: str | None
    status: str
    created_at: datetime
    finished_at: datetime | None
    disclaimer: str
    summary: ResultSummaryOut
    findings: list[FindingOut]
    item_matches: list[ItemMatchOut]
    # Source documents that were deleted after the run was saved.
    missing_source_document_ids: list[int] = Field(default_factory=list)


class FindingReviewPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewed: bool = True
    decision: Literal["false_positive", "accepted_exception"] | None = None
    reason: str | None = Field(default=None, max_length=1000)
