"""Ruleset v1: deterministic three-way reconciliation rules.

Pure functions only: this module receives plain data models and returns
findings. It does not touch the database, files, network or any LLM. All money
and quantity arithmetic uses Python Decimal with ROUND_HALF_UP to paise.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.services.rules.models import (
    DocData,
    DuplicateInfo,
    EvidenceItem,
    MatchedGroup,
    ReconcileResult,
    RuleFinding,
    RuleLine,
)
from app.utils.money import parse_decimal

RULESET_VERSION = "v1"
TWO_PLACES = Decimal("0.01")
ZERO = Decimal("0")

ROLES = ("po", "grn", "invoice")
ROLE_LABELS = {"po": "purchase order", "grn": "GRN", "invoice": "invoice"}
QUANTITY_PRICE_RULES = (
    "quantity_exceeds_received",
    "quantity_exceeds_ordered",
    "unit_price_mismatch",
)

REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "po": ("document_number", "document_date", "currency"),
    "grn": ("document_number", "document_date", "po_reference", "currency"),
    "invoice": (
        "document_number",
        "document_date",
        "supplier_gstin",
        "currency",
        "taxable_subtotal",
        "stated_total",
    ),
}
BLOCKED_FIELD_FLAGS = {
    "missing_value",
    "value_not_available",
    "date_unparsed",
    "amount_unparsed",
}
TAX_FIELDS = ("cgst", "sgst", "igst")


def money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP):.2f}"


def qty(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value.normalize(), "f")
    return "0" if text in ("", "-0") else text


def _unit(value: str | None) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).upper().split())
    return text or None


def _severity(status_effect: str) -> str:
    return "high" if status_effect == "Discrepancy" else "medium"


def _usable_field(doc: DocData, name: str) -> str | None:
    item = doc.fields.get(name)
    if item is None:
        return None
    if item.value is None or str(item.value).strip() == "":
        return None
    if any(flag in BLOCKED_FIELD_FLAGS for flag in item.validation_flags):
        return None
    return str(item.value).strip()


NUMERIC_HEADER_FIELDS = (
    "taxable_subtotal",
    "cgst",
    "sgst",
    "igst",
    "stated_total",
    "other_charges",
    "discounts",
)


def _invalid_numeric_field_value(doc: DocData, name: str) -> str | None:
    """Return raw text when a numeric header field is non-empty yet unparseable."""
    value = _usable_field(doc, name)
    if value is None:
        return None
    try:
        parse_decimal(value, name)
        return None
    except ValueError:
        return value


def _field_decimal(doc: DocData, name: str) -> Decimal | None:
    value = _usable_field(doc, name)
    if value is None:
        return None
    try:
        return parse_decimal(value, name)
    except ValueError:
        return None


def _line_evidence(role: str, line: RuleLine) -> EvidenceItem:
    return EvidenceItem(
        role=role,
        document_id=line.document_id,
        page=line.page,
        bbox=line.bbox,
        line_id=line.line_id,
        row_index=line.row_index,
    )


def _field_evidence(doc: DocData, names: tuple[str, ...] | list[str]) -> list[dict]:
    items: list[dict] = []
    for name in names:
        field = doc.fields.get(name)
        if field is None:
            continue
        items.append(
            EvidenceItem(
                role=doc.role,
                document_id=doc.document_id,
                page=field.page,
                bbox=field.bbox,
                field_name=name,
            ).as_dict()
        )
    return items


def _header_evidence(doc: DocData) -> list[dict]:
    return _field_evidence(doc, ("document_number", "document_date", "stated_total"))


def _document_ids(*docs: DocData | None) -> dict[str, int | None]:
    result: dict[str, int | None] = {}
    for doc in docs:
        if doc is not None and doc.document_id is not None:
            result[doc.role] = doc.document_id
    return result


def _line_refs(
    po: RuleLine | None,
    grn: RuleLine | None,
    invoice: RuleLine | None,
    *,
    product_key: str | None,
    document_ids: dict[str, int | None] | None = None,
) -> dict:
    return {
        "product_key": product_key,
        "po_row": po.row_index if po is not None else None,
        "grn_row": grn.row_index if grn is not None else None,
        "invoice_row": invoice.row_index if invoice is not None else None,
        "po_line_id": po.line_id if po is not None else None,
        "grn_line_id": grn.line_id if grn is not None else None,
        "invoice_line_id": invoice.line_id if invoice is not None else None,
        "document_ids": document_ids or {},
    }


def _evidence_dicts(*items: tuple[str, RuleLine | None]) -> list[dict]:
    evidence: list[dict] = []
    for role, line in items:
        if line is not None:
            evidence.append(_line_evidence(role, line).as_dict())
    return evidence


def _arithmetic_findings(
    role: str,
    line: RuleLine | None,
    quantity: Decimal | None,
    po: RuleLine | None,
    grn: RuleLine | None,
    invoice: RuleLine | None,
    document_ids: dict[str, int | None],
    *,
    monetary: bool,
) -> list[RuleFinding]:
    """Check line_amount = quantity x unit_price with the rounding policy."""
    if line is None or quantity is None or line.unit_price is None or line.line_amount is None:
        return []
    expected = (quantity * line.unit_price).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if line.line_amount == expected:
        return []
    difference = (line.line_amount - expected).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    compared = {
        "document_role": role,
        "quantity": qty(quantity),
        "unit_price": money(line.unit_price),
        "line_amount": money(line.line_amount),
        "expected_line_amount": money(expected),
        "difference": money(difference),
    }
    product_key = (po.sku if po is not None else None) or (invoice.sku if invoice is not None else None)
    return [
        RuleFinding(
            category="arithmetic",
            rule_id="line_amount_arithmetic_error",
            wording_key="line_amount_arithmetic_error",
            severity="high",
            status_effect="Discrepancy",
            line_refs=_line_refs(po, grn, invoice, product_key=product_key, document_ids=document_ids),
            compared_values=compared,
            potentially_affected_amount=money(abs(difference)) if monetary else None,
            evidence=[_line_evidence(role, line).as_dict()],
        )
    ]


def _missing_line_value(
    role_text: str,
    detail: str,
    po: RuleLine | None,
    grn: RuleLine | None,
    invoice: RuleLine | None,
    *,
    product_key: str | None,
    document_ids: dict[str, int | None],
    evidence: list[dict],
    extra_compared: dict | None = None,
) -> RuleFinding:
    compared = {"document_role": role_text, "detail": detail}
    if extra_compared:
        compared.update(extra_compared)
    return RuleFinding(
        category="missing_information",
        rule_id="missing_line_value",
        wording_key="missing_line_value",
        severity="medium",
        status_effect="Needs review",
        line_refs=_line_refs(po, grn, invoice, product_key=product_key, document_ids=document_ids),
        compared_values=compared,
        potentially_affected_amount=None,
        evidence=evidence,
    )


def _missing_role_fields(roles: list[str]) -> tuple[str, dict]:
    """Return document_role string and optional document_roles list for multi-role gaps."""
    if len(roles) > 1:
        return ", ".join(roles), {"document_roles": list(roles)}
    return roles[0], {}


def _missing_document_findings(docs: dict[str, DocData]) -> ReconcileResult:
    present_roles = [
        role for role in ROLES if docs.get(role) is not None and docs[role].present
    ]
    missing_roles = [
        role for role in ROLES if docs.get(role) is None or not docs[role].present
    ]
    present_evidence: list[dict] = []
    for role in present_roles:
        present_evidence.extend(_header_evidence(docs[role]))
    findings: list[RuleFinding] = []
    for role in missing_roles:
        document_ids = _document_ids(*(docs[r] for r in present_roles))
        findings.append(
            RuleFinding(
                category="missing_document",
                rule_id="missing_document",
                wording_key="missing_document",
                severity="medium",
                status_effect="Incomplete",
                line_refs={"document_ids": document_ids},
                compared_values={
                    "missing_document_type": role,
                    "present_document_types": present_roles,
                },
                potentially_affected_amount=None,
                evidence=present_evidence,
            )
        )
    return ReconcileResult(status="Incomplete", findings=findings)


def _duplicate_finding(
    duplicate: DuplicateInfo,
    invoice_doc: DocData,
) -> RuleFinding:
    other_reference = duplicate.other_transaction_reference
    if other_reference is None and duplicate.other_transaction_id is not None:
        other_reference = f"Transaction {duplicate.other_transaction_id}"
    if other_reference is None:
        other_reference = f"Document {duplicate.other_document_id}"
    compared = {
        "supplier_name": duplicate.supplier_name,
        "supplier_gstin": duplicate.supplier_identifier,
        "invoice_number": duplicate.invoice_number,
        "invoice_date": duplicate.invoice_date,
        "stated_total": duplicate.stated_total,
        "duplicate_of_transaction": other_reference,
        "supporting_indicators": list(duplicate.supporting_indicators),
    }
    evidence = [item.as_dict() for item in duplicate.evidence]
    if not evidence:
        evidence = _header_evidence(invoice_doc)
    return RuleFinding(
        category="potential_duplicate",
        rule_id="potential_duplicate_invoice",
        wording_key="potential_duplicate_invoice",
        severity="medium",
        status_effect="Needs review",
        line_refs={
            "invoice_document_id": invoice_doc.document_id,
            "duplicate_of_document_id": duplicate.other_document_id,
            "document_ids": {
                "invoice": invoice_doc.document_id,
                "duplicate_of": duplicate.other_document_id,
            },
        },
        compared_values=compared,
        potentially_affected_amount=None,
        evidence=evidence,
    )


def _combine_status(findings: list[RuleFinding]) -> str:
    effects = {finding.status_effect for finding in findings}
    if "Incomplete" in effects:
        return "Incomplete"
    if "Discrepancy" in effects:
        return "Discrepancy"
    if "Needs review" in effects:
        return "Needs review"
    return "Matched"


def _assign_line_exposure(
    group_findings: list[RuleFinding],
    po: RuleLine,
    grn: RuleLine | None,
    invoice: RuleLine,
) -> None:
    """Assign one potentially affected amount per line group, never twice.

    Consistent method: invoiced value (invoiced qty x invoiced price) minus the
    value of the confirmed baseline units (smallest of invoiced, ordered and
    accepted quantities) at the agreed PO unit price. The result is floored at
    zero. The full line exposure goes to the first finding in a fixed priority
    order; other findings on the same line group keep their difference values
    but have no amount, so totals do not double-count.
    """
    relevant = [f for f in group_findings if f.rule_id in QUANTITY_PRICE_RULES]
    if not relevant:
        return
    if (
        invoice.quantity is None
        or invoice.unit_price is None
        or po.quantity is None
        or po.unit_price is None
    ):
        return
    baseline_units = [invoice.quantity, po.quantity]
    if grn is not None and grn.accepted_qty is not None:
        baseline_units.append(grn.accepted_qty)
    baseline_qty = min(baseline_units)
    exposure = invoice.quantity * invoice.unit_price - baseline_qty * po.unit_price
    exposure = exposure.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if exposure <= ZERO:
        return
    primary = next(f for f in relevant if f.rule_id == relevant[0].rule_id)
    primary.potentially_affected_amount = money(exposure)
    for finding in relevant:
        if finding is primary:
            continue
        finding.potentially_affected_amount = None
        finding.compared_values = dict(finding.compared_values)
        finding.compared_values["amount_reported_under"] = primary.rule_id
        finding.compared_values["amount_not_repeated"] = True


def run_rules(
    docs: dict[str, DocData],
    groups: list[MatchedGroup],
    *,
    quantity_tolerance: Decimal = ZERO,
    price_tolerance: Decimal = ZERO,
    duplicate: DuplicateInfo | None = None,
) -> ReconcileResult:
    """Run ruleset v1 and return findings with an overall reconciliation status."""
    if quantity_tolerance < ZERO:
        quantity_tolerance = ZERO
    if price_tolerance < ZERO:
        price_tolerance = ZERO

    missing_roles = [
        role for role in ROLES if docs.get(role) is None or not docs[role].present
    ]
    if missing_roles:
        return _missing_document_findings(docs)

    findings: list[RuleFinding] = []

    # --- Extraction completeness ---------------------------------------------
    not_extracted = [role for role in ROLES if not docs[role].extracted]
    if not_extracted:
        for role in not_extracted:
            doc = docs[role]
            document_type = _usable_field(doc, "document_type") or role
            findings.append(
                RuleFinding(
                    category="missing_information",
                    rule_id="document_not_extracted",
                    wording_key="document_not_extracted",
                    severity="medium",
                    status_effect="Needs review",
                    line_refs={"document_ids": _document_ids(doc)},
                    compared_values={
                        "document_role": role,
                        "document_type": document_type,
                    },
                    potentially_affected_amount=None,
                    evidence=[],
                )
            )
        return ReconcileResult(status="Needs review", findings=findings)

    # --- Important header fields ----------------------------------------------
    for role in ROLES:
        doc = docs[role]
        for field_name in REQUIRED_FIELDS[role]:
            if _usable_field(doc, field_name) is None:
                findings.append(
                    RuleFinding(
                        category="missing_information",
                        rule_id="missing_important_field",
                        wording_key="missing_important_field",
                        severity="medium",
                        status_effect="Needs review",
                        line_refs={"document_ids": _document_ids(doc)},
                        compared_values={
                            "document_role": role,
                            "document_type": role,
                            "field_name": field_name,
                        },
                        potentially_affected_amount=None,
                        evidence=[],
                    )
                )

    # --- Currency guard: never compare unlike currencies ----------------------
    currencies = {role: _usable_field(docs[role], "currency") for role in ROLES}
    present_currencies = {value.upper() for value in currencies.values() if value}
    monetary = present_currencies <= {"INR"} and len(present_currencies) <= 1
    if not monetary:
        findings.append(
            RuleFinding(
                category="missing_information",
                rule_id="currency_mismatch",
                wording_key="currency_mismatch",
                severity="medium",
                status_effect="Needs review",
                line_refs={"document_ids": _document_ids(*(docs[r] for r in ROLES))},
                compared_values={"currencies": currencies},
                potentially_affected_amount=None,
                evidence=[],
            )
        )

    # --- Line groups -----------------------------------------------------------
    for group in groups:
        po, grn, invoice = group.po, group.grn, group.invoice
        document_ids = _document_ids(docs["po"], docs["grn"], docs["invoice"])

        is_ambiguous = (
            group.identity_ambiguous
            if group.identity_ambiguous is not None
            else group.group_status == "needs_review"
        )
        if is_ambiguous and po is not None and invoice is not None:
            conflicting = (
                _unit(po.sku) is not None
                and _unit(invoice.sku) is not None
                and _unit(po.sku) != _unit(invoice.sku)
            )
            reason = (
                "conflicting SKU"
                if conflicting
                else "close or duplicate description candidates"
            )
            product_key = po.sku
            findings.append(
                RuleFinding(
                    category="unmatched_item",
                    rule_id="ambiguous_item_match",
                    wording_key="ambiguous_item_match",
                    severity="medium",
                    status_effect="Needs review",
                    line_refs=_line_refs(
                        po, grn, invoice, product_key=product_key, document_ids=document_ids
                    ),
                    compared_values={
                        "po_row": po.row_index,
                        "grn_row": grn.row_index if grn is not None else None,
                        "invoice_row": invoice.row_index,
                        "po_sku": po.sku,
                        "invoice_sku": invoice.sku,
                        "po_description": po.description,
                        "invoice_description": invoice.description,
                        "reason": reason,
                    },
                    potentially_affected_amount=None,
                    evidence=_evidence_dicts(("po", po), ("grn", grn), ("invoice", invoice)),
                )
            )
            # Independent within-document arithmetic does not require a confirmed match.
            findings.extend(
                _arithmetic_findings(
                    "po", po, po.quantity, po, None, None, _document_ids(docs["po"]), monetary=monetary
                )
            )
            if grn is not None:
                findings.extend(
                    _arithmetic_findings(
                        "grn",
                        grn,
                        grn.accepted_qty,
                        None,
                        grn,
                        None,
                        _document_ids(docs["grn"]),
                        monetary=monetary,
                    )
                )
            findings.extend(
                _arithmetic_findings(
                    "invoice",
                    invoice,
                    invoice.quantity,
                    None,
                    None,
                    invoice,
                    _document_ids(docs["invoice"]),
                    monetary=monetary,
                )
            )
            continue

        if invoice is None and po is None and grn is not None:
            findings.append(
                RuleFinding(
                    category="unmatched_item",
                    rule_id="unmatched_grn_line",
                    wording_key="unmatched_grn_line",
                    severity="medium",
                    status_effect="Needs review",
                    line_refs=_line_refs(
                        None, grn, None, product_key=grn.sku, document_ids=document_ids
                    ),
                    compared_values={
                        "grn_row": grn.row_index,
                        "sku": grn.sku,
                        "description": grn.description,
                        "accepted_qty": qty(grn.accepted_qty),
                    },
                    potentially_affected_amount=None,
                    evidence=_evidence_dicts(("grn", grn)),
                )
            )
            # Independent within-document arithmetic does not require a PO or invoice line.
            findings.extend(
                _arithmetic_findings(
                    "grn",
                    grn,
                    grn.accepted_qty,
                    None,
                    grn,
                    None,
                    _document_ids(docs["grn"]),
                    monetary=monetary,
                )
            )
            continue

        if invoice is not None and po is None:
            # Extra invoice line: billed line with no PO or GRN match.
            amount_value: Decimal | None
            if invoice.line_amount is not None:
                amount_value = invoice.line_amount
            elif invoice.quantity is not None and invoice.unit_price is not None:
                amount_value = (invoice.quantity * invoice.unit_price).quantize(
                    TWO_PLACES, rounding=ROUND_HALF_UP
                )
            else:
                amount_value = None
            evidence = _evidence_dicts(("invoice", invoice))
            if amount_value is None:
                findings.append(
                    _missing_line_value(
                        "invoice",
                        "line_amount",
                        None,
                        None,
                        invoice,
                        product_key=None,
                        document_ids=document_ids,
                        evidence=evidence,
                    )
                )
            status_effect = "Discrepancy" if (monetary and amount_value is not None) else "Needs review"
            findings.append(
                RuleFinding(
                    category="unmatched_item",
                    rule_id="extra_invoice_line",
                    wording_key="extra_invoice_line",
                    severity=_severity(status_effect),
                    status_effect=status_effect,
                    line_refs=_line_refs(
                        None, None, invoice, product_key=None, document_ids=document_ids
                    ),
                    compared_values={
                        "invoiced_qty": qty(invoice.quantity),
                        "unit_price": money(invoice.unit_price),
                        "line_amount": money(invoice.line_amount),
                    },
                    potentially_affected_amount=(
                        money(amount_value) if (monetary and amount_value is not None) else None
                    ),
                    evidence=evidence,
                )
            )
            findings.extend(
                _arithmetic_findings(
                    "invoice",
                    invoice,
                    invoice.quantity,
                    None,
                    None,
                    invoice,
                    document_ids,
                    monetary=monetary,
                )
            )
            continue

        if po is not None and invoice is None:
            # Missing invoice line: PO/GRN item not billed on the invoice.
            if grn is not None:
                compared = {
                    "ordered_qty": qty(po.quantity),
                    "accepted_qty": qty(grn.accepted_qty),
                    "invoiced_qty": "0",
                    "unbilled_accepted_qty": qty(grn.accepted_qty),
                }
                evidence = _evidence_dicts(("po", po), ("grn", grn))
            else:
                compared = {
                    "ordered_qty": qty(po.quantity),
                    "accepted_qty": None,
                    "invoiced_qty": "0",
                    "unbilled_accepted_qty": None,
                    "grn_line_present": False,
                }
                evidence = _evidence_dicts(("po", po))
            findings.append(
                RuleFinding(
                    category="unmatched_item",
                    rule_id="missing_invoice_line",
                    wording_key="missing_invoice_line",
                    severity="high",
                    status_effect="Discrepancy",
                    line_refs=_line_refs(
                        po, grn, None, product_key=po.sku, document_ids=document_ids
                    ),
                    compared_values=compared,
                    potentially_affected_amount=None,
                    evidence=evidence,
                )
            )
            if grn is None:
                findings.append(
                    RuleFinding(
                        category="unmatched_item",
                        rule_id="missing_grn_line",
                        wording_key="missing_grn_line",
                        severity="medium",
                        status_effect="Needs review",
                        line_refs=_line_refs(
                            po, None, None, product_key=po.sku, document_ids=document_ids
                        ),
                        compared_values={
                            "ordered_qty": qty(po.quantity),
                            "accepted_qty": "0",
                            "invoiced_qty": "0",
                        },
                        potentially_affected_amount=None,
                        evidence=_evidence_dicts(("po", po)),
                    )
                )
            # Independent within-document arithmetic does not require an invoice line.
            findings.extend(
                _arithmetic_findings(
                    "po", po, po.quantity, po, None, None, _document_ids(docs["po"]), monetary=monetary
                )
            )
            if grn is not None:
                findings.extend(
                    _arithmetic_findings(
                        "grn",
                        grn,
                        grn.accepted_qty,
                        None,
                        grn,
                        None,
                        _document_ids(docs["grn"]),
                        monetary=monetary,
                    )
                )
            continue

        # --- PO line matched to an invoice line ---------------------------------
        assert po is not None and invoice is not None
        evidence = _evidence_dicts(("po", po), ("grn", grn), ("invoice", invoice))
        product_key = po.sku
        group_findings: list[RuleFinding] = []

        po_unit = _unit(po.unit)
        grn_unit = _unit(grn.unit) if grn is not None else None
        invoice_unit = _unit(invoice.unit)
        missing_unit = (
            po_unit is None
            or invoice_unit is None
            or (grn is not None and grn_unit is None)
        )
        if grn is None:
            group_findings.append(
                RuleFinding(
                    category="unmatched_item",
                    rule_id="missing_grn_line",
                    wording_key="missing_grn_line",
                    severity="medium",
                    status_effect="Needs review",
                    line_refs=_line_refs(
                        po, None, invoice, product_key=product_key, document_ids=document_ids
                    ),
                    compared_values={
                        "ordered_qty": qty(po.quantity),
                        "accepted_qty": "0",
                        "invoiced_qty": qty(invoice.quantity),
                    },
                    potentially_affected_amount=None,
                    evidence=_evidence_dicts(("po", po), ("invoice", invoice)),
                )
            )
        units_ok = True
        if missing_unit:
            units_ok = False
            missing_unit_roles: list[str] = []
            if po_unit is None:
                missing_unit_roles.append("po")
            if grn is not None and grn_unit is None:
                missing_unit_roles.append("grn")
            if invoice_unit is None:
                missing_unit_roles.append("invoice")
            role_text, role_extra = _missing_role_fields(missing_unit_roles)
            extra_compared = {
                "po_unit": po_unit,
                "grn_unit": grn_unit,
                "invoice_unit": invoice_unit,
            }
            extra_compared.update(role_extra)
            group_findings.append(
                _missing_line_value(
                    role_text,
                    "unit",
                    po,
                    grn,
                    invoice,
                    product_key=product_key,
                    document_ids=document_ids,
                    evidence=evidence,
                    extra_compared=extra_compared,
                )
            )
        elif len({po_unit, invoice_unit} | ({grn_unit} if grn is not None else set())) > 1:
            units_ok = False
            iu_compared = {
                "po_unit": po_unit,
                "grn_unit": grn_unit,
                "invoice_unit": invoice_unit,
                "ordered_qty": qty(po.quantity),
                "accepted_qty": qty(grn.accepted_qty) if grn is not None else None,
                "invoiced_qty": qty(invoice.quantity),
            }
            if grn is None:
                iu_compared["grn_line_present"] = False
            group_findings.append(
                RuleFinding(
                    category="unit_mismatch",
                    rule_id="incompatible_units",
                    wording_key="incompatible_units",
                    severity="medium",
                    status_effect="Needs review",
                    line_refs=_line_refs(
                        po, grn, invoice, product_key=product_key, document_ids=document_ids
                    ),
                    compared_values=iu_compared,
                    potentially_affected_amount=None,
                    evidence=evidence,
                )
            )

        if units_ok:
            missing_detail: list[str] = []
            missing_detail_roles: list[str] = []
            if po.quantity is None:
                missing_detail.append("po ordered quantity")
            if po.unit_price is None:
                missing_detail.append("po unit price")
            if po.quantity is None or po.unit_price is None:
                missing_detail_roles.append("po")
            if grn is not None and grn.accepted_qty is None:
                missing_detail.append("grn accepted quantity")
                missing_detail_roles.append("grn")
            if invoice.quantity is None:
                missing_detail.append("invoice quantity")
            if invoice.unit_price is None:
                missing_detail.append("invoice unit price")
            if invoice.quantity is None or invoice.unit_price is None:
                missing_detail_roles.append("invoice")
            if missing_detail:
                role_text, role_extra = _missing_role_fields(missing_detail_roles)
                extra_compared = {
                    "missing_fields": missing_detail,
                    "po_row": po.row_index,
                    "invoice_row": invoice.row_index,
                }
                extra_compared.update(role_extra)
                group_findings.append(
                    _missing_line_value(
                        role_text,
                        ", ".join(missing_detail),
                        po,
                        grn,
                        invoice,
                        product_key=product_key,
                        document_ids=document_ids,
                        evidence=evidence,
                        extra_compared=extra_compared,
                    )
                )

            # Quantity reconciliation against GRN accepted quantity (when present).
            if (
                grn is not None
                and po.quantity is not None
                and grn.accepted_qty is not None
                and invoice.quantity is not None
            ):
                over_received = invoice.quantity - grn.accepted_qty
                if over_received > quantity_tolerance:
                    group_findings.append(
                        RuleFinding(
                            category="quantity_mismatch",
                            rule_id="quantity_exceeds_received",
                            wording_key="quantity_exceeds_received",
                            severity="high",
                            status_effect="Discrepancy",
                            line_refs=_line_refs(
                                po, grn, invoice, product_key=product_key, document_ids=document_ids
                            ),
                            compared_values={
                                "ordered_qty": qty(po.quantity),
                                "accepted_qty": qty(grn.accepted_qty),
                                "invoiced_qty": qty(invoice.quantity),
                                "difference": qty(over_received),
                            },
                            potentially_affected_amount=None,
                            evidence=evidence,
                        )
                    )

            # Quantity reconciliation against PO ordered quantity (independent of GRN).
            if po.quantity is not None and invoice.quantity is not None:
                over_ordered = invoice.quantity - po.quantity
                if over_ordered > quantity_tolerance:
                    qo_compared = {
                        "ordered_qty": qty(po.quantity),
                        "accepted_qty": (
                            qty(grn.accepted_qty) if grn is not None else None
                        ),
                        "invoiced_qty": qty(invoice.quantity),
                        "difference": qty(over_ordered),
                    }
                    if grn is None:
                        qo_compared["grn_line_present"] = False
                    group_findings.append(
                        RuleFinding(
                            category="quantity_mismatch",
                            rule_id="quantity_exceeds_ordered",
                            wording_key="quantity_exceeds_ordered",
                            severity="high",
                            status_effect="Discrepancy",
                            line_refs=_line_refs(
                                po, grn, invoice, product_key=product_key, document_ids=document_ids
                            ),
                            compared_values=qo_compared,
                            potentially_affected_amount=None,
                            evidence=evidence,
                        )
                    )

            # Price reconciliation: invoice unit price against PO unit price.
            if po.unit_price is not None and invoice.unit_price is not None:
                price_difference = invoice.unit_price - po.unit_price
                if abs(price_difference) > price_tolerance:
                    group_findings.append(
                        RuleFinding(
                            category="price_mismatch",
                            rule_id="unit_price_mismatch",
                            wording_key="unit_price_mismatch",
                            severity="high",
                            status_effect="Discrepancy",
                            line_refs=_line_refs(
                                po, grn, invoice, product_key=product_key, document_ids=document_ids
                            ),
                            compared_values={
                                "po_unit_price": money(po.unit_price),
                                "invoice_unit_price": money(invoice.unit_price),
                                "difference_per_unit": money(price_difference),
                                "invoiced_qty": qty(invoice.quantity),
                            },
                            potentially_affected_amount=None,
                            evidence=evidence,
                        )
                    )

            if monetary:
                _assign_line_exposure(group_findings, po, grn, invoice)
            else:
                for finding in group_findings:
                    if finding.rule_id in QUANTITY_PRICE_RULES and finding.status_effect == "Discrepancy":
                        finding.status_effect = "Needs review"
                        finding.severity = "medium"
                        finding.potentially_affected_amount = None

        findings.extend(group_findings)

        # Line arithmetic for all three lines in the matched group.
        findings.extend(
            _arithmetic_findings(
                "po", po, po.quantity, po, grn, invoice, document_ids, monetary=monetary
            )
        )
        if grn is not None:
            findings.extend(
                _arithmetic_findings(
                    "grn",
                    grn,
                    grn.accepted_qty,
                    po,
                    grn,
                    invoice,
                    document_ids,
                    monetary=monetary,
                )
            )
        findings.extend(
            _arithmetic_findings(
                "invoice",
                invoice,
                invoice.quantity,
                po,
                grn,
                invoice,
                document_ids,
                monetary=monetary,
            )
        )

    # --- Legacy / unparseable numeric header fields ---------------------------
    for role in ROLES:
        doc = docs[role]
        if not doc.present or not doc.extracted:
            continue
        for field_name in NUMERIC_HEADER_FIELDS:
            invalid_val = _invalid_numeric_field_value(doc, field_name)
            if invalid_val is None:
                continue
            findings.append(
                RuleFinding(
                    category="missing_information",
                    rule_id="invalid_numeric_field",
                    wording_key="invalid_numeric_field",
                    severity="medium",
                    status_effect="Needs review",
                    line_refs={"document_ids": _document_ids(doc)},
                    compared_values={
                        "document_role": role,
                        "document_type": role,
                        "field_name": field_name,
                        "invalid_value": invalid_val,
                    },
                    potentially_affected_amount=None,
                    evidence=_field_evidence(doc, (field_name,)),
                )
            )

    # --- Document-level totals arithmetic -------------------------------------
    if monetary:
        for role in ROLES:
            doc = docs[role]
            subtotal = _field_decimal(doc, "taxable_subtotal")
            stated = _field_decimal(doc, "stated_total")
            if subtotal is None or stated is None:
                continue
            tax_total = ZERO
            tax_invalid = False
            for tax_field in TAX_FIELDS:
                if tax_field not in doc.fields:
                    continue
                value = _field_decimal(doc, tax_field)
                if value is None:
                    tax_invalid = True
                    break
                tax_total += value
            if tax_invalid:
                continue
            if (
                _invalid_numeric_field_value(doc, "other_charges") is not None
                or _invalid_numeric_field_value(doc, "discounts") is not None
            ):
                continue
            other_charges = _field_decimal(doc, "other_charges") or ZERO
            discounts = _field_decimal(doc, "discounts") or ZERO
            correct_total = (subtotal + tax_total + other_charges - discounts).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            difference = (stated - correct_total).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            if difference == ZERO:
                continue
            rule_id = {
                "invoice": "invoice_total_arithmetic_error",
                "po": "po_total_arithmetic_error",
                "grn": "grn_total_arithmetic_error",
            }[role]
            compared = {
                "stated_total": money(stated),
                "correct_total": money(correct_total),
                "taxable_subtotal": money(subtotal),
                "total_tax": money(tax_total),
                "difference": money(difference),
            }
            if other_charges != ZERO:
                compared["other_charges"] = money(other_charges)
            if discounts != ZERO:
                compared["discounts"] = money(discounts)
            findings.append(
                RuleFinding(
                    category="arithmetic",
                    rule_id=rule_id,
                    wording_key=rule_id,
                    severity="high",
                    status_effect="Discrepancy",
                    line_refs={"document_ids": _document_ids(doc)},
                    compared_values=compared,
                    potentially_affected_amount=money(abs(difference)),
                    evidence=_field_evidence(
                        doc, ("stated_total", "taxable_subtotal", "cgst", "sgst", "igst")
                    ),
                )
            )

    # --- Duplicate invoice alert ----------------------------------------------
    if duplicate is not None and docs.get("invoice") is not None:
        findings.append(_duplicate_finding(duplicate, docs["invoice"]))

    return ReconcileResult(status=_combine_status(findings), findings=findings)
