"""Pure unit tests for reconciliation ruleset v1 (no database, no files)."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from app.services.rules import (
    DocData,
    DuplicateInfo,
    EvidenceItem,
    FieldValue,
    MatchedGroup,
    RuleLine,
    render_explanation,
    run_rules,
)

TWO = Decimal("0.01")
DOC_IDS = {"po": 1, "grn": 2, "invoice": 3}


def _field(value: str | None) -> FieldValue:
    return FieldValue(
        value=value,
        raw_value=value,
        page=1,
        bbox=[10.0, 20.0, 100.0, 32.0],
        validation_flags=(),
    )


def _line(
    role: str,
    line_id: int,
    *,
    sku: str = "SKU-1",
    description: str = "Item One",
    unit: str = "NOS",
    qty: str | None = "10",
    price: str | None = "100.00",
    amount: str | None = None,
    row: int = 0,
) -> RuleLine:
    quantity = Decimal(qty) if qty is not None else None
    unit_price = Decimal(price) if price is not None else None
    if amount is not None:
        line_amount = Decimal(amount)
    elif quantity is not None and unit_price is not None:
        line_amount = (quantity * unit_price).quantize(TWO, rounding=ROUND_HALF_UP)
    else:
        line_amount = None
    return RuleLine(
        line_id=line_id,
        row_index=row,
        document_id=DOC_IDS[role],
        page=1,
        bbox=[10.0, 40.0, 500.0, 54.0],
        sku=sku,
        description=description,
        unit=unit,
        quantity=quantity if role != "grn" else None,
        ordered_qty=quantity if role == "grn" else None,
        accepted_qty=quantity if role == "grn" else None,
        unit_price=unit_price,
        line_amount=line_amount,
    )


def _doc(
    role: str,
    lines: list[RuleLine],
    *,
    currency: str = "INR",
    stated_total: str | None = None,
    present: bool = True,
    extracted: bool = True,
    missing_field: str | None = None,
) -> DocData:
    if not present:
        return DocData(role=role, document_id=None, present=False, extracted=False)
    subtotal = sum((line.line_amount or Decimal("0") for line in lines), Decimal("0"))
    tax = (subtotal * Decimal("0.09")).quantize(TWO, rounding=ROUND_HALF_UP)
    correct_total = (subtotal + tax + tax).quantize(TWO, rounding=ROUND_HALF_UP)
    numbers = {"po": "PO-FIX-001", "grn": "GRN-FIX-001", "invoice": "INV-FIX-001"}
    fields = {
        "document_number": _field(numbers[role]),
        "document_date": _field("2027-01-05"),
        "currency": _field(currency),
        "supplier_name": _field("Sample Supplier"),
        "supplier_gstin": _field("33AAHFC3456P1Z5"),
        "taxable_subtotal": _field(f"{subtotal:.2f}"),
        "cgst": _field(f"{tax:.2f}"),
        "sgst": _field(f"{tax:.2f}"),
        "stated_total": _field(stated_total if stated_total is not None else f"{correct_total:.2f}"),
    }
    if role in ("grn", "invoice"):
        fields["po_reference"] = _field("PO-FIX-001")
    if missing_field is not None:
        fields[missing_field] = FieldValue(value=None, raw_value=None, page=None, bbox=None)
    return DocData(
        role=role,
        document_id=DOC_IDS[role],
        present=True,
        extracted=extracted,
        fields=fields,
        lines=lines,
    )


def _group(po, grn, invoice, status="auto") -> MatchedGroup:
    return MatchedGroup(
        po=po,
        grn=grn,
        invoice=invoice,
        po_grn_status=status if status != "unmatched" and grn is not None else None,
        po_invoice_status=status if status != "unmatched" and invoice is not None else None,
        method="sku" if status == "auto" else None,
        score="100.00" if status == "auto" else None,
        group_status=status,
    )


def _clean_case(
    *,
    po_qty="10",
    grn_qty="10",
    inv_qty="10",
    po_price="100.00",
    inv_price="100.00",
    po_amount=None,
    inv_amount=None,
    unit_po="NOS",
    unit_grn="NOS",
    unit_inv="NOS",
    invoice_stated_total=None,
    po_stated_total=None,
    currency="INR",
    missing_field=None,
    grn_present=True,
    invoice_present=True,
    group_status="auto",
):
    po = _line("po", 1, qty=po_qty, price=po_price, amount=po_amount, unit=unit_po)
    grn = _line("grn", 2, qty=grn_qty, price=po_price, unit=unit_grn)
    inv = _line("invoice", 3, qty=inv_qty, price=inv_price, amount=inv_amount, unit=unit_inv)
    docs = {
        "po": _doc("po", [po], currency=currency, stated_total=po_stated_total),
        "grn": _doc("grn", [grn], currency=currency, present=grn_present),
        "invoice": _doc(
            "invoice",
            [inv],
            currency=currency,
            stated_total=invoice_stated_total,
            present=invoice_present,
            missing_field=missing_field,
        ),
    }
    groups = [_group(po, grn if grn_present else None, inv if invoice_present else None, group_status)]
    return docs, groups


def _rule_ids(result):
    return [finding.rule_id for finding in result.findings]


def test_clean_three_way_match_is_matched():
    docs, groups = _clean_case()
    result = run_rules(docs, groups)
    assert result.status == "Matched"
    assert result.findings == []


def test_quantity_over_received_and_amount():
    docs, groups = _clean_case(po_qty="12", grn_qty="10", inv_qty="12")
    result = run_rules(docs, groups)
    assert result.status == "Discrepancy"
    assert _rule_ids(result) == ["quantity_exceeds_received"]
    finding = result.findings[0]
    assert finding.category == "quantity_mismatch"
    assert finding.line_refs["product_key"] == "SKU-1"
    assert finding.line_refs["po_row"] == 0
    assert finding.line_refs["invoice_row"] == 0
    assert finding.compared_values == {
        "ordered_qty": "12",
        "accepted_qty": "10",
        "invoiced_qty": "12",
        "difference": "2",
    }
    assert finding.potentially_affected_amount == "200.00"
    assert len(finding.evidence) == 3
    for item in finding.evidence:
        assert item["document_id"] in DOC_IDS.values()
        assert item["page"] == 1
        assert len(item["bbox"]) == 4


def test_quantity_over_ordered_and_tolerance():
    docs, groups = _clean_case(po_qty="10", grn_qty="12", inv_qty="12")
    result = run_rules(docs, groups)
    assert result.status == "Discrepancy"
    assert _rule_ids(result) == ["quantity_exceeds_ordered"]
    finding = result.findings[0]
    assert finding.compared_values["difference"] == "2"
    assert finding.potentially_affected_amount == "200.00"

    # Tolerance: difference 1 is not flagged at tolerance 1; difference 2 is.
    docs, groups = _clean_case(po_qty="12", grn_qty="10", inv_qty="11")
    assert run_rules(docs, groups, quantity_tolerance=Decimal("1")).status == "Matched"
    docs, groups = _clean_case(po_qty="12", grn_qty="10", inv_qty="12")
    tolerant = run_rules(docs, groups, quantity_tolerance=Decimal("1"))
    assert _rule_ids(tolerant) == ["quantity_exceeds_received"]


def test_unit_price_mismatch_and_price_tolerance():
    docs, groups = _clean_case(po_price="100.00", inv_price="110.50")
    result = run_rules(docs, groups)
    assert result.status == "Discrepancy"
    assert _rule_ids(result) == ["unit_price_mismatch"]
    finding = result.findings[0]
    assert finding.category == "price_mismatch"
    assert finding.compared_values == {
        "po_unit_price": "100.00",
        "invoice_unit_price": "110.50",
        "difference_per_unit": "10.50",
        "invoiced_qty": "10",
    }
    assert finding.potentially_affected_amount == "105.00"

    # Price tolerance 1.00: difference 0.50 is not flagged; difference 1.50 is.
    docs, groups = _clean_case(po_price="100.00", inv_price="100.50")
    assert run_rules(docs, groups, price_tolerance=Decimal("1.00")).status == "Matched"
    docs, groups = _clean_case(po_price="100.00", inv_price="101.50")
    assert _rule_ids(run_rules(docs, groups, price_tolerance=Decimal("1.00"))) == [
        "unit_price_mismatch"
    ]

    # Lower invoice price is a difference, but has no positive exposure amount.
    docs, groups = _clean_case(po_price="100.00", inv_price="90.00")
    lower = run_rules(docs, groups)
    assert _rule_ids(lower) == ["unit_price_mismatch"]
    assert lower.findings[0].compared_values["difference_per_unit"] == "-10.00"
    assert lower.findings[0].potentially_affected_amount is None


def test_line_amount_arithmetic_and_rounding_policy():
    docs, groups = _clean_case(inv_amount="1005.00", inv_price="100.00", inv_qty="10")
    result = run_rules(docs, groups)
    line_findings = [f for f in result.findings if f.rule_id == "line_amount_arithmetic_error"]
    assert len(line_findings) == 1
    finding = line_findings[0]
    assert finding.category == "arithmetic"
    assert finding.compared_values["document_role"] == "invoice"
    assert finding.compared_values["line_amount"] == "1005.00"
    assert finding.compared_values["expected_line_amount"] == "1000.00"
    assert finding.compared_values["difference"] == "5.00"
    assert finding.potentially_affected_amount == "5.00"
    assert result.status == "Discrepancy"

    # ROUND_HALF_UP to paise: 3 x 0.335 = 1.005 -> 1.01.
    po = _line("po", 1, qty="3", price="0.335", amount="1.01")
    grn = _line("grn", 2, qty="3", price="0.335", amount="1.01")
    inv_ok = _line("invoice", 3, qty="3", price="0.335", amount="1.01")
    docs_ok = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", [grn]),
        "invoice": _doc("invoice", [inv_ok]),
    }
    ok_result = run_rules(docs_ok, [_group(po, grn, inv_ok)])
    assert "line_amount_arithmetic_error" not in _rule_ids(ok_result)

    inv_bad = _line("invoice", 3, qty="3", price="0.335", amount="1.00")
    docs_bad = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", [grn]),
        "invoice": _doc("invoice", [inv_bad]),
    }
    bad_result = run_rules(docs_bad, [_group(po, grn, inv_bad)])
    bad = [f for f in bad_result.findings if f.rule_id == "line_amount_arithmetic_error"]
    assert len(bad) == 1
    assert bad[0].compared_values["expected_line_amount"] == "1.01"
    assert bad[0].compared_values["difference"] == "-0.01"
    assert bad[0].potentially_affected_amount == "0.01"


def test_document_total_arithmetic_checks_invoice_and_po():
    docs, groups = _clean_case(invoice_stated_total="1200.00")
    result = run_rules(docs, groups)
    assert _rule_ids(result) == ["invoice_total_arithmetic_error"]
    finding = result.findings[0]
    assert finding.compared_values == {
        "stated_total": "1200.00",
        "correct_total": "1180.00",
        "taxable_subtotal": "1000.00",
        "total_tax": "180.00",
        "difference": "20.00",
    }
    assert finding.potentially_affected_amount == "20.00"
    assert finding.category == "arithmetic"
    assert any(item.get("field_name") == "stated_total" for item in finding.evidence)

    docs, groups = _clean_case(po_stated_total="1190.00")
    po_result = run_rules(docs, groups)
    assert _rule_ids(po_result) == ["po_total_arithmetic_error"]
    assert po_result.findings[0].potentially_affected_amount == "10.00"


def test_missing_invoice_line_and_extra_invoice_line():
    po1 = _line("po", 1, sku="A-1", description="Item A", qty="10", price="100.00", row=0)
    po2 = _line(
        "po", 2, sku="B-1", description="Item B", qty="5", price="20.00", row=1
    )
    grn1 = _line("grn", 3, sku="A-1", description="Item A", qty="10", price="100.00", row=0)
    grn2 = _line("grn", 4, sku="B-1", description="Item B", qty="5", price="20.00", row=1)
    inv1 = _line("invoice", 5, sku="A-1", description="Item A", qty="10", price="100.00", row=0)
    docs = {
        "po": _doc("po", [po1, po2]),
        "grn": _doc("grn", [grn1, grn2]),
        "invoice": _doc("invoice", [inv1]),
    }
    groups = [
        _group(po1, grn1, inv1),
        _group(po2, grn2, None, status="unmatched"),
    ]
    result = run_rules(docs, groups)
    assert result.status == "Discrepancy"
    assert _rule_ids(result) == ["missing_invoice_line"]
    finding = result.findings[0]
    assert finding.category == "unmatched_item"
    assert finding.line_refs["product_key"] == "B-1"
    assert finding.line_refs["po_row"] == 1
    assert finding.line_refs["grn_row"] == 1
    assert finding.line_refs["invoice_row"] is None
    assert finding.compared_values == {
        "ordered_qty": "5",
        "accepted_qty": "5",
        "invoiced_qty": "0",
        "unbilled_accepted_qty": "5",
    }
    assert finding.potentially_affected_amount is None

    # Extra invoice line.
    inv_extra = _line(
        "invoice", 6, sku="X-9", description="Extra Item", qty="96", price="250.00", row=1
    )
    docs_extra = {
        "po": _doc("po", [po1]),
        "grn": _doc("grn", [grn1]),
        "invoice": _doc("invoice", [inv1, inv_extra]),
    }
    groups_extra = [
        _group(po1, grn1, inv1),
        _group(None, None, inv_extra, status="unmatched"),
    ]
    extra = run_rules(docs_extra, groups_extra)
    assert extra.status == "Discrepancy"
    assert _rule_ids(extra) == ["extra_invoice_line"]
    finding = extra.findings[0]
    assert finding.line_refs["invoice_row"] == 1
    assert finding.compared_values == {
        "invoiced_qty": "96",
        "unit_price": "250.00",
        "line_amount": "24000.00",
    }
    assert finding.potentially_affected_amount == "24000.00"


def test_missing_grn_line_is_needs_review_without_delivery_conclusion():
    po = _line("po", 1)
    inv = _line("invoice", 2)
    docs = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", []),
        "invoice": _doc("invoice", [inv]),
    }
    result = run_rules(docs, [_group(po, None, inv)])
    assert result.status == "Needs review"
    assert _rule_ids(result) == ["missing_grn_line"]
    finding = result.findings[0]
    assert finding.status_effect == "Needs review"
    assert finding.potentially_affected_amount is None
    explanation = render_explanation(finding.wording_key, finding.compared_values)
    assert "pending" not in explanation.lower() or "recorded elsewhere" in explanation.lower()


def test_missing_document_is_incomplete():
    docs, groups = _clean_case(grn_present=False)
    result = run_rules(docs, groups)
    assert result.status == "Incomplete"
    assert _rule_ids(result) == ["missing_document"]
    finding = result.findings[0]
    assert finding.category == "missing_document"
    assert finding.status_effect == "Incomplete"
    assert finding.compared_values == {
        "missing_document_type": "grn",
        "present_document_types": ["po", "invoice"],
    }
    assert finding.potentially_affected_amount is None
    assert finding.evidence  # evidence from the present documents


def test_ambiguous_match_is_needs_review_without_amount_rules():
    po = _line("po", 1, sku="AAA-1")
    grn = _line("grn", 2, sku="AAA-1")
    inv = _line("invoice", 3, sku="BBB-2")
    docs, _ = _clean_case()
    docs = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", [grn]),
        "invoice": _doc("invoice", [inv]),
    }
    result = run_rules(docs, [_group(po, grn, inv, status="needs_review")])
    assert result.status == "Needs review"
    assert _rule_ids(result) == ["ambiguous_item_match"]
    finding = result.findings[0]
    assert finding.category == "unmatched_item"
    assert finding.compared_values["reason"] == "conflicting SKU"
    assert finding.potentially_affected_amount is None


def test_incompatible_units_are_needs_review_and_no_amount():
    docs, groups = _clean_case(
        po_qty="12", grn_qty="10", inv_qty="12", unit_inv="BOX"
    )
    result = run_rules(docs, groups)
    assert result.status == "Needs review"
    assert _rule_ids(result) == ["incompatible_units"]
    finding = result.findings[0]
    assert finding.category == "unit_mismatch"
    assert finding.compared_values == {
        "po_unit": "NOS",
        "grn_unit": "NOS",
        "invoice_unit": "BOX",
        "ordered_qty": "12",
        "accepted_qty": "10",
        "invoiced_qty": "12",
    }
    assert finding.potentially_affected_amount is None


def test_quantity_and_price_on_same_line_do_not_double_count_amount():
    docs, groups = _clean_case(
        po_qty="12", grn_qty="10", inv_qty="12", po_price="100.00", inv_price="110.00"
    )
    result = run_rules(docs, groups)
    assert result.status == "Discrepancy"
    by_rule = {finding.rule_id: finding for finding in result.findings}
    assert set(by_rule) == {"quantity_exceeds_received", "unit_price_mismatch"}
    quantity = by_rule["quantity_exceeds_received"]
    price = by_rule["unit_price_mismatch"]
    # Invoice value 12 x 110 = 1320; baseline 10 x 100 = 1000; exposure 320 once.
    assert quantity.potentially_affected_amount == "320.00"
    assert price.potentially_affected_amount is None
    assert price.compared_values["amount_reported_under"] == "quantity_exceeds_received"
    total = sum(
        Decimal(finding.potentially_affected_amount)
        for finding in result.findings
        if finding.potentially_affected_amount is not None
    )
    assert total == Decimal("320.00")
    assert total != Decimal("420.00")  # would be 200 (excess units) + 220 (price diff)


def test_missing_field_currency_and_not_extracted_cases():
    docs, groups = _clean_case(missing_field="supplier_gstin")
    result = run_rules(docs, groups)
    assert result.status == "Needs review"
    assert _rule_ids(result) == ["missing_important_field"]
    assert result.findings[0].compared_values == {
        "document_role": "invoice",
        "document_type": "invoice",
        "field_name": "supplier_gstin",
    }

    docs, groups = _clean_case(
        po_qty="12", grn_qty="10", inv_qty="12", currency="USD"
    )
    currency_result = run_rules(docs, groups)
    assert currency_result.status == "Needs review"
    rules = {finding.rule_id: finding for finding in currency_result.findings}
    assert "currency_mismatch" in rules
    assert "quantity_exceeds_received" in rules
    assert rules["quantity_exceeds_received"].status_effect == "Needs review"
    assert rules["quantity_exceeds_received"].potentially_affected_amount is None
    assert "invoice_total_arithmetic_error" not in rules

    po = _line("po", 1)
    grn = _line("grn", 2)
    inv = _line("invoice", 3)
    not_extracted_docs = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", [grn]),
        "invoice": _doc("invoice", [inv], extracted=False),
    }
    not_extracted = run_rules(not_extracted_docs, [_group(po, grn, inv)])
    assert not_extracted.status == "Needs review"
    assert _rule_ids(not_extracted) == ["document_not_extracted"]


def test_duplicate_invoice_alert_is_needs_review_and_safe_wording():
    docs, groups = _clean_case()
    duplicate = DuplicateInfo(
        other_document_id=99,
        other_transaction_id=25,
        other_transaction_reference="TXN-0025",
        supplier_name="Sample Supplier",
        supplier_identifier="33AAHFC3456P1Z5",
        invoice_number="INV-FIX-001",
        invoice_date="05-01-2027",
        stated_total="1180.00",
        supporting_indicators=(
            "supplier identifier",
            "normalized invoice number",
            "invoice date",
            "total amount",
        ),
        evidence=(
            EvidenceItem(
                role="invoice",
                document_id=3,
                page=1,
                bbox=[1.0, 2.0, 3.0, 4.0],
                field_name="document_number",
            ),
        ),
    )
    result = run_rules(docs, groups, duplicate=duplicate)
    assert result.status == "Needs review"
    assert _rule_ids(result) == ["potential_duplicate_invoice"]
    finding = result.findings[0]
    assert finding.category == "potential_duplicate"
    assert finding.compared_values["duplicate_of_transaction"] == "TXN-0025"
    assert finding.compared_values["supporting_indicators"] == [
        "supplier identifier",
        "normalized invoice number",
        "invoice date",
        "total amount",
    ]
    assert finding.potentially_affected_amount is None
    explanation = render_explanation(finding.wording_key, finding.compared_values)
    assert "not proof of fraud" in explanation
    assert "requires human review" in explanation
    assert "TXN-0025" in explanation


def test_explanations_are_deterministic_and_use_safe_wording():
    cases = [
        _clean_case(po_qty="12", grn_qty="10", inv_qty="12"),
        _clean_case(po_price="100.00", inv_price="110.00"),
        _clean_case(invoice_stated_total="1200.00"),
        _clean_case(grn_present=False),
        _clean_case(inv_qty="12", unit_inv="BOX"),
    ]
    forbidden = ("overcharge", "confirmed loss", "fraudulent", "definitely fraud")
    for docs, groups in cases:
        result = run_rules(docs, groups)
        for finding in result.findings:
            first = render_explanation(
                finding.wording_key,
                finding.compared_values,
                finding.potentially_affected_amount,
            )
            second = render_explanation(
                finding.wording_key,
                finding.compared_values,
                finding.potentially_affected_amount,
            )
            assert first == second
            assert len(first) > 20
            for word in forbidden:
                assert word not in first.lower()
            for value in (
                finding.potentially_affected_amount,
            ):
                if value:
                    assert value.lstrip("-") in first
