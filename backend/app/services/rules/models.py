"""Plain data models for the pure reconciliation rules engine.

No SQLAlchemy, file or network objects are used here so the rules can be tested
as pure functions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class FieldValue:
    value: str | None
    raw_value: str | None = None
    page: int | None = None
    bbox: list[float] | None = None
    validation_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuleLine:
    line_id: int
    row_index: int
    document_id: int
    page: int | None
    bbox: list[float] | None
    sku: str | None = None
    description: str | None = None
    unit: str | None = None
    quantity: Decimal | None = None
    ordered_qty: Decimal | None = None
    received_qty: Decimal | None = None
    accepted_qty: Decimal | None = None
    rejected_qty: Decimal | None = None
    unit_price: Decimal | None = None
    line_amount: Decimal | None = None
    tax_rate: Decimal | None = None
    validation_flags: tuple[str, ...] = ()

    def quantity_for(self, role: str) -> Decimal | None:
        if role == "grn":
            return self.accepted_qty if self.accepted_qty is not None else self.quantity
        return self.quantity


@dataclass(frozen=True)
class DocData:
    role: str  # "po", "grn", "invoice"
    document_id: int | None
    present: bool
    extracted: bool = True
    fields: dict[str, FieldValue] = field(default_factory=dict)
    lines: list[RuleLine] = field(default_factory=list)

    def value(self, name: str) -> str | None:
        item = self.fields.get(name)
        if item is None:
            return None
        if item.value is None or str(item.value).strip() == "":
            return None
        return str(item.value).strip()


@dataclass(frozen=True)
class EvidenceItem:
    role: str
    document_id: int | None
    page: int | None = None
    bbox: list[float] | None = None
    line_id: int | None = None
    row_index: int | None = None
    field_name: str | None = None

    def as_dict(self) -> dict:
        data: dict = {"role": self.role, "document_id": self.document_id}
        if self.page is not None:
            data["page"] = self.page
        if self.bbox is not None:
            data["bbox"] = self.bbox
        if self.line_id is not None:
            data["line_id"] = self.line_id
        if self.row_index is not None:
            data["row_index"] = self.row_index
        if self.field_name is not None:
            data["field_name"] = self.field_name
        return data


@dataclass
class MatchedGroup:
    po: RuleLine | None
    grn: RuleLine | None
    invoice: RuleLine | None
    po_grn_status: str | None  # auto / needs_review / None
    po_invoice_status: str | None  # auto / needs_review / None
    method: str | None = None
    score: str | None = None
    group_status: str = "auto"  # auto / needs_review / unmatched
    identity_ambiguous: bool | None = None


@dataclass(frozen=True)
class DuplicateInfo:
    other_document_id: int
    other_transaction_id: int | None
    other_transaction_reference: str | None
    supplier_name: str | None
    supplier_identifier: str | None
    invoice_number: str | None
    invoice_date: str | None
    stated_total: str | None
    supporting_indicators: tuple[str, ...]
    evidence: tuple[EvidenceItem, ...] = ()


@dataclass
class RuleFinding:
    category: str
    rule_id: str
    wording_key: str
    severity: str
    status_effect: str  # "Discrepancy" / "Needs review" / "Incomplete"
    line_refs: dict = field(default_factory=dict)
    compared_values: dict = field(default_factory=dict)
    potentially_affected_amount: str | None = None
    evidence: list[dict] = field(default_factory=list)


@dataclass
class ReconcileResult:
    status: str
    findings: list[RuleFinding] = field(default_factory=list)
