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


def test_missing_grn_unit_and_qty_attribute_to_grn_role():
    # Missing GRN unit only -> attributed to "grn".
    po = _line("po", 1, unit="NOS")
    grn = _line("grn", 2, unit="")
    inv = _line("invoice", 3, unit="NOS")
    docs = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", [grn]),
        "invoice": _doc("invoice", [inv]),
    }
    res_unit = run_rules(docs, [_group(po, grn, inv)])
    assert _rule_ids(res_unit) == ["missing_line_value"]
    unit_finding = res_unit.findings[0]
    assert unit_finding.compared_values["document_role"] == "grn"
    assert unit_finding.compared_values["grn_unit"] is None
    assert "on the grn line" in render_explanation(
        unit_finding.wording_key, unit_finding.compared_values
    )
    assert {item["role"] for item in unit_finding.evidence} == {"po", "grn", "invoice"}

    # Missing PO unit only -> still attributed to "po".
    po_no_unit = _line("po", 1, unit="")
    grn_ok = _line("grn", 2, unit="NOS")
    res_po_unit = run_rules(
        {
            "po": _doc("po", [po_no_unit]),
            "grn": _doc("grn", [grn_ok]),
            "invoice": _doc("invoice", [inv]),
        },
        [_group(po_no_unit, grn_ok, inv)],
    )
    assert res_po_unit.findings[0].compared_values["document_role"] == "po"

    # Missing invoice unit only -> still attributed to "invoice".
    inv_no_unit = _line("invoice", 3, unit="")
    res_inv_unit = run_rules(
        {
            "po": _doc("po", [po]),
            "grn": _doc("grn", [grn_ok]),
            "invoice": _doc("invoice", [inv_no_unit]),
        },
        [_group(po, grn_ok, inv_no_unit)],
    )
    assert res_inv_unit.findings[0].compared_values["document_role"] == "invoice"

    # Missing GRN accepted_qty only -> attributed to "grn".
    grn_no_qty = _line("grn", 2, qty=None, unit="NOS")
    res_qty = run_rules(
        {
            "po": _doc("po", [po]),
            "grn": _doc("grn", [grn_no_qty]),
            "invoice": _doc("invoice", [inv]),
        },
        [_group(po, grn_no_qty, inv)],
    )
    missing_qty_findings = [f for f in res_qty.findings if f.rule_id == "missing_line_value"]
    assert len(missing_qty_findings) == 1
    qty_finding = missing_qty_findings[0]
    assert qty_finding.compared_values["document_role"] == "grn"
    assert qty_finding.compared_values["missing_fields"] == ["grn accepted quantity"]
    assert "on the grn line" in render_explanation(
        qty_finding.wording_key, qty_finding.compared_values
    )


def test_description_match_with_incompatible_units_reports_incompatible_units_and_keeps_line_arithmetic():
    from app.services.reconcile import build_match_groups

    po = _line(
        "po", 1, sku=None, description="Copper Wire 2.5 sq mm", unit="MTR", qty="10", price="100.00"
    )
    grn = _line(
        "grn", 2, sku=None, description="Copper Wire 2.5 sq mm", unit="MTR", qty="10", price="100.00"
    )
    # Different unit (BOX) + higher qty & price + its own line arithmetic error (12*120=1440 vs 1500).
    inv = _line(
        "invoice",
        3,
        sku=None,
        description="Copper Wire 2.5 sq mm",
        unit="BOX",
        qty="12",
        price="120.00",
        amount="1500.00",
    )
    docs = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", [grn]),
        "invoice": _doc("invoice", [inv]),
    }
    groups = build_match_groups([po], [grn], [inv], fuzzy_threshold=80.0, fuzzy_margin=5.0)
    assert len(groups) == 1
    assert groups[0].method == "desc_exact"
    assert groups[0].group_status == "needs_review"

    result = run_rules(docs, groups)
    rules = _rule_ids(result)
    assert "incompatible_units" in rules
    assert "ambiguous_item_match" not in rules
    # Never compare quantities or cross-document unit prices across incompatible units.
    assert "quantity_exceeds_received" not in rules
    assert "quantity_exceeds_ordered" not in rules
    assert "unit_price_mismatch" not in rules
    # Independent within-document arithmetic check MUST still run.
    assert "line_amount_arithmetic_error" in rules
    arith = next(f for f in result.findings if f.rule_id == "line_amount_arithmetic_error")
    assert arith.compared_values["document_role"] == "invoice"
    assert arith.compared_values["expected_line_amount"] == "1440.00"
    assert arith.compared_values["line_amount"] == "1500.00"


def test_ambiguous_match_with_incompatible_units_stays_ambiguous():
    from app.services.reconcile import build_match_groups

    po1 = _line("po", 1, sku=None, description="SS Washer M10", unit="NOS", row=0)
    po2 = _line("po", 2, sku=None, description="SS Washer M10", unit="NOS", row=1)
    grn1 = _line("grn", 3, sku=None, description="SS Washer M10", unit="NOS", row=0)
    grn2 = _line("grn", 4, sku=None, description="SS Washer M10", unit="NOS", row=1)
    inv1 = _line("invoice", 5, sku=None, description="SS Washer M10", unit="BOX", row=0)
    inv2 = _line("invoice", 6, sku=None, description="SS Washer M10", unit="BOX", row=1)
    docs = {
        "po": _doc("po", [po1, po2]),
        "grn": _doc("grn", [grn1, grn2]),
        "invoice": _doc("invoice", [inv1, inv2]),
    }
    groups = build_match_groups(
        [po1, po2], [grn1, grn2], [inv1, inv2], fuzzy_threshold=80.0, fuzzy_margin=5.0
    )
    result = run_rules(docs, groups)
    assert result.status == "Needs review"
    assert _rule_ids(result) == ["ambiguous_item_match", "ambiguous_item_match"]


def test_compatible_units_description_match_reconciles_normally():
    from app.services.reconcile import build_match_groups

    po = _line(
        "po", 1, sku=None, description="Stainless Steel Rod 12 mm", unit="KG", qty="100", price="250.00"
    )
    grn = _line(
        "grn", 2, sku=None, description="SS Rod 12mm", unit="KG", qty="95", price="250.00"
    )
    inv = _line(
        "invoice", 3, sku=None, description="SS Rod 12mm", unit="KG", qty="100", price="250.00"
    )
    docs = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", [grn]),
        "invoice": _doc("invoice", [inv]),
    }
    groups = build_match_groups([po], [grn], [inv], fuzzy_threshold=80.0, fuzzy_margin=5.0)
    assert len(groups) == 1
    assert groups[0].group_status == "auto"
    result = run_rules(docs, groups)
    assert result.status == "Discrepancy"
    assert _rule_ids(result) == ["quantity_exceeds_received"]
    assert result.findings[0].potentially_affected_amount == "1250.00"


def test_missing_grn_line_po_vs_invoice_quantity_checks():
    def _run(po_qty: str, inv_qty: str, *, po_price="250.00", inv_price="250.00", unit_inv="KG", inv_amount=None):
        po = _line("po", 1, unit="KG", qty=po_qty, price=po_price)
        inv = _line("invoice", 2, unit=unit_inv, qty=inv_qty, price=inv_price, amount=inv_amount)
        docs = {"po": _doc("po", [po]), "grn": _doc("grn", []), "invoice": _doc("invoice", [inv])}
        return run_rules(docs, [_group(po, None, inv)])

    # Equal: only missing_grn_line.
    equal = _run("100", "100")
    assert equal.status == "Needs review"
    assert _rule_ids(equal) == ["missing_grn_line"]

    # Less than PO: only missing_grn_line.
    less = _run("100", "80")
    assert less.status == "Needs review"
    assert _rule_ids(less) == ["missing_grn_line"]

    # Greater than PO: missing_grn_line preserved + quantity_exceeds_ordered detected.
    greater = _run("100", "120")
    assert greater.status == "Discrepancy"
    by_rule = {f.rule_id: f for f in greater.findings}
    assert set(by_rule) == {"missing_grn_line", "quantity_exceeds_ordered"}
    q = by_rule["quantity_exceeds_ordered"]
    assert q.compared_values == {
        "ordered_qty": "100",
        "accepted_qty": None,
        "invoiced_qty": "120",
        "difference": "20",
        "grn_line_present": False,
    }
    assert q.potentially_affected_amount == "5000.00"
    assert by_rule["missing_grn_line"].potentially_affected_amount is None

    # Greater than PO + price mismatch: single-count exposure (no double counting).
    both = _run("100", "120", po_price="250.00", inv_price="260.00")
    by_rule = {f.rule_id: f for f in both.findings}
    assert set(by_rule) == {"missing_grn_line", "quantity_exceeds_ordered", "unit_price_mismatch"}
    # 120 * 260 - 100 * 250 = 31200 - 25000 = 6200.00 once.
    assert by_rule["quantity_exceeds_ordered"].potentially_affected_amount == "6200.00"
    assert by_rule["unit_price_mismatch"].potentially_affected_amount is None
    assert (
        by_rule["unit_price_mismatch"].compared_values["amount_reported_under"]
        == "quantity_exceeds_ordered"
    )
    total = sum(
        Decimal(f.potentially_affected_amount)
        for f in both.findings
        if f.potentially_affected_amount is not None
    )
    assert total == Decimal("6200.00")

    # Missing GRN line + incompatible units: block cross-doc qty/price, keep independent arithmetic.
    incompat = _run("100", "120", unit_inv="BOX", inv_amount="31000.00")
    assert incompat.status == "Discrepancy"
    rules = _rule_ids(incompat)
    assert "missing_grn_line" in rules
    assert "incompatible_units" in rules
    assert "quantity_exceeds_ordered" not in rules
    assert "unit_price_mismatch" not in rules
    assert "line_amount_arithmetic_error" in rules


def test_missing_value_explanation_wording_avoids_none():
    # 1. Missing GRN document.
    docs_missing_doc, groups_missing_doc = _clean_case(grn_present=False)
    res_missing_doc = run_rules(docs_missing_doc, groups_missing_doc)
    assert res_missing_doc.status == "Incomplete"
    text_missing_doc = render_explanation(
        res_missing_doc.findings[0].wording_key,
        res_missing_doc.findings[0].compared_values,
        res_missing_doc.findings[0].potentially_affected_amount,
    )
    assert "None" not in text_missing_doc
    assert "grn" in text_missing_doc.lower()

    # 2. Existing GRN document with missing line: quantity_exceeds_ordered & incompatible_units & missing_invoice_line.
    po = _line("po", 1, unit="KG", qty="100", price="250.00")
    inv = _line("invoice", 2, unit="KG", qty="120", price="250.00")
    res_missing_line = run_rules(
        {"po": _doc("po", [po]), "grn": _doc("grn", []), "invoice": _doc("invoice", [inv])},
        [_group(po, None, inv)],
    )
    q_finding = next(f for f in res_missing_line.findings if f.rule_id == "quantity_exceeds_ordered")
    q_text = render_explanation(
        q_finding.wording_key, q_finding.compared_values, q_finding.potentially_affected_amount
    )
    assert "None" not in q_text
    assert "no corresponding grn line" in q_text.lower()

    inv_box = _line("invoice", 2, unit="BOX", qty="120", price="250.00")
    res_incompat_no_grn = run_rules(
        {"po": _doc("po", [po]), "grn": _doc("grn", []), "invoice": _doc("invoice", [inv_box])},
        [_group(po, None, inv_box)],
    )
    iu_finding = next(f for f in res_incompat_no_grn.findings if f.rule_id == "incompatible_units")
    iu_text = render_explanation(
        iu_finding.wording_key, iu_finding.compared_values, iu_finding.potentially_affected_amount
    )
    assert "None" not in iu_text
    assert "no corresponding grn line" in iu_text.lower()

    res_missing_inv = run_rules(
        {"po": _doc("po", [po]), "grn": _doc("grn", []), "invoice": _doc("invoice", [])},
        [_group(po, None, None, status="unmatched")],
    )
    mi_finding = next(f for f in res_missing_inv.findings if f.rule_id == "missing_invoice_line")
    mi_text = render_explanation(
        mi_finding.wording_key, mi_finding.compared_values, mi_finding.potentially_affected_amount
    )
    assert "None" not in mi_text
    assert "no corresponding grn line" in mi_text.lower()

    # 3. Existing GRN line with missing accepted_qty.
    grn_no_qty = _line("grn", 3, unit="KG", qty=None, price="250.00")
    res_no_qty = run_rules(
        {"po": _doc("po", [po]), "grn": _doc("grn", [grn_no_qty]), "invoice": _doc("invoice", [inv])},
        [_group(po, grn_no_qty, inv)],
    )
    q_no_qty = next(f for f in res_no_qty.findings if f.rule_id == "quantity_exceeds_ordered")
    q_no_qty_text = render_explanation(
        q_no_qty.wording_key, q_no_qty.compared_values, q_no_qty.potentially_affected_amount
    )
    assert "None" not in q_no_qty_text
    assert "does not contain an accepted quantity" in q_no_qty_text.lower()

    # 4. Missing GRN unit (via missing_line_value and direct incompatible_units render).
    grn_no_unit = _line("grn", 3, unit="", qty="100", price="250.00")
    res_no_unit = run_rules(
        {"po": _doc("po", [po]), "grn": _doc("grn", [grn_no_unit]), "invoice": _doc("invoice", [inv])},
        [_group(po, grn_no_unit, inv)],
    )
    mu_finding = next(f for f in res_no_unit.findings if f.rule_id == "missing_line_value")
    mu_text = render_explanation(
        mu_finding.wording_key, mu_finding.compared_values, mu_finding.potentially_affected_amount
    )
    assert "None" not in mu_text
    assert "on the grn line" in mu_text.lower()

    iu_missing_unit_text = render_explanation(
        "incompatible_units",
        {"invoice_unit": "BOX", "po_unit": "KG", "grn_unit": None},
    )
    assert "None" not in iu_missing_unit_text
    assert "grn unit is missing" in iu_missing_unit_text.lower()

    # 5. Normal complete GRN values keep exact recorded quantities and units.
    docs_ok, groups_ok = _clean_case(po_qty="10", grn_qty="12", inv_qty="12")
    res_ok = run_rules(docs_ok, groups_ok)
    q_ok = next(f for f in res_ok.findings if f.rule_id == "quantity_exceeds_ordered")
    assert "The GRN records 12 accepted units." in render_explanation(
        q_ok.wording_key, q_ok.compared_values, q_ok.potentially_affected_amount
    )
    docs_u, groups_u = _clean_case(po_qty="12", grn_qty="10", inv_qty="12", unit_inv="BOX")
    res_u = run_rules(docs_u, groups_u)
    iu_ok = next(f for f in res_u.findings if f.rule_id == "incompatible_units")
    iu_ok_text = render_explanation(
        iu_ok.wording_key, iu_ok.compared_values, iu_ok.potentially_affected_amount
    )
    assert "PO unit (NOS) and GRN unit (NOS)" in iu_ok_text


def test_ambiguous_match_runs_independent_line_arithmetic():
    # 1. Ambiguous invoice-to-PO match (conflicting SKU) with wrong invoice arithmetic (10*100 vs 1500).
    po = _line("po", 1, sku="AAA-1", qty="10", price="100.00")
    grn = _line("grn", 2, sku="AAA-1", qty="10", price="100.00")
    inv_bad = _line("invoice", 3, sku="BBB-2", qty="10", price="100.00", amount="1500.00")
    docs = {
        "po": _doc("po", [po]),
        "grn": _doc("grn", [grn]),
        "invoice": _doc("invoice", [inv_bad]),
    }
    res_po_inv = run_rules(
        docs,
        [MatchedGroup(po=po, grn=grn, invoice=inv_bad, po_grn_status="auto", po_invoice_status="needs_review", group_status="needs_review", identity_ambiguous=True)],
    )
    rules = _rule_ids(res_po_inv)
    assert rules.count("ambiguous_item_match") == 1
    assert rules.count("line_amount_arithmetic_error") == 1
    assert "quantity_exceeds_received" not in rules
    assert "quantity_exceeds_ordered" not in rules
    assert "unit_price_mismatch" not in rules
    arith = next(f for f in res_po_inv.findings if f.rule_id == "line_amount_arithmetic_error")
    assert arith.compared_values["document_role"] == "invoice"
    assert arith.compared_values["expected_line_amount"] == "1000.00"
    assert arith.compared_values["line_amount"] == "1500.00"
    assert arith.potentially_affected_amount == "500.00"
    assert len(arith.evidence) == 1
    assert arith.evidence[0]["role"] == "invoice"
    assert arith.evidence[0]["document_id"] == DOC_IDS["invoice"]

    # 2. Ambiguous PO-to-GRN match (identity_ambiguous=True) with wrong invoice arithmetic.
    res_grn_amb = run_rules(
        docs,
        [MatchedGroup(po=po, grn=grn, invoice=inv_bad, po_grn_status="needs_review", po_invoice_status="auto", group_status="needs_review", identity_ambiguous=True)],
    )
    rules_grn = _rule_ids(res_grn_amb)
    assert rules_grn.count("ambiguous_item_match") == 1
    assert rules_grn.count("line_amount_arithmetic_error") == 1

    # 3. Ambiguous match with correct arithmetic -> only ambiguous_item_match.
    inv_ok = _line("invoice", 3, sku="BBB-2", qty="10", price="100.00")
    res_ok = run_rules(
        {"po": _doc("po", [po]), "grn": _doc("grn", [grn]), "invoice": _doc("invoice", [inv_ok])},
        [MatchedGroup(po=po, grn=grn, invoice=inv_ok, po_grn_status="auto", po_invoice_status="needs_review", group_status="needs_review", identity_ambiguous=True)],
    )
    assert res_ok.status == "Needs review"
    assert _rule_ids(res_ok) == ["ambiguous_item_match"]

    # 4. Missing document still returns Incomplete without crash.
    docs_missing, groups_missing = _clean_case(grn_present=False)
    res_missing = run_rules(docs_missing, groups_missing)
    assert res_missing.status == "Incomplete"
    assert _rule_ids(res_missing) == ["missing_document"]

    # 5. Incompatible units combined with ambiguous match + wrong invoice line arithmetic.
    inv_bad_box = _line("invoice", 3, sku="BBB-2", unit="BOX", qty="10", price="100.00", amount="1500.00")
    res_combo = run_rules(
        {"po": _doc("po", [po]), "grn": _doc("grn", [grn]), "invoice": _doc("invoice", [inv_bad_box])},
        [MatchedGroup(po=po, grn=grn, invoice=inv_bad_box, po_grn_status="auto", po_invoice_status="needs_review", group_status="needs_review", identity_ambiguous=True)],
    )
    combo_rules = _rule_ids(res_combo)
    assert "ambiguous_item_match" in combo_rules
    assert "line_amount_arithmetic_error" in combo_rules
    assert "incompatible_units" not in combo_rules
    assert "quantity_exceeds_received" not in combo_rules
    assert "unit_price_mismatch" not in combo_rules


def test_missing_unit_multiple_roles_reported():
    def _check_units(po_unit: str, grn_unit: str, inv_unit: str):
        po = _line("po", 1, unit=po_unit)
        grn = _line("grn", 2, unit=grn_unit)
        inv = _line("invoice", 3, unit=inv_unit)
        docs = {"po": _doc("po", [po]), "grn": _doc("grn", [grn]), "invoice": _doc("invoice", [inv])}
        res = run_rules(docs, [_group(po, grn, inv)])
        assert _rule_ids(res) == ["missing_line_value"]
        f = res.findings[0]
        return f, render_explanation(f.wording_key, f.compared_values, f.potentially_affected_amount)

    # Single roles.
    f_po, t_po = _check_units("", "NOS", "NOS")
    assert f_po.compared_values["document_role"] == "po"
    assert "on the po line" in t_po

    f_grn, t_grn = _check_units("NOS", "", "NOS")
    assert f_grn.compared_values["document_role"] == "grn"
    assert "on the grn line" in t_grn

    f_inv, t_inv = _check_units("NOS", "NOS", "")
    assert f_inv.compared_values["document_role"] == "invoice"
    assert "on the invoice line" in t_inv

    # PO and GRN both missing unit.
    f_po_grn, t_po_grn = _check_units("", "", "NOS")
    assert f_po_grn.compared_values["document_role"] == "po, grn"
    assert f_po_grn.compared_values["document_roles"] == ["po", "grn"]
    assert "po and grn lines" in t_po_grn

    # All three missing unit.
    f_all, t_all = _check_units("", "", "")
    assert f_all.compared_values["document_role"] == "po, grn, invoice"
    assert f_all.compared_values["document_roles"] == ["po", "grn", "invoice"]
    assert "po, grn and invoice lines" in t_all

    # Multiple missing qty fields preserve missing_fields and report all affected roles.
    po_nq = _line("po", 1, unit="NOS", qty=None)
    grn_nq = _line("grn", 2, unit="NOS", qty=None)
    inv_ok = _line("invoice", 3, unit="NOS", qty="10")
    res_nq = run_rules(
        {"po": _doc("po", [po_nq]), "grn": _doc("grn", [grn_nq]), "invoice": _doc("invoice", [inv_ok])},
        [_group(po_nq, grn_nq, inv_ok)],
    )
    f_nq = next(f for f in res_nq.findings if f.rule_id == "missing_line_value")
    assert f_nq.compared_values["document_role"] == "po, grn"
    assert f_nq.compared_values["document_roles"] == ["po", "grn"]
    assert f_nq.compared_values["missing_fields"] == [
        "po ordered quantity",
        "grn accepted quantity",
    ]
    assert "po and grn lines" in render_explanation(
        f_nq.wording_key, f_nq.compared_values, f_nq.potentially_affected_amount
    )


def test_missing_invoice_line_runs_independent_po_and_grn_arithmetic():
    # 1. Incorrect PO line arithmetic only -> missing_invoice_line + PO line_amount_arithmetic_error.
    po_bad = _line("po", 1, sku="SKU-1", qty="10", price="100.00", amount="1200.00")
    po_ok = _line("po", 1, sku="SKU-1", qty="10", price="100.00")
    grn_bad = _line("grn", 2, sku="SKU-1", qty="10", price="100.00", amount="1300.00")
    grn_ok = _line("grn", 2, sku="SKU-1", qty="10", price="100.00")

    res_po = run_rules(
        {"po": _doc("po", [po_bad]), "grn": _doc("grn", [grn_ok]), "invoice": _doc("invoice", [])},
        [_group(po_bad, grn_ok, None, status="unmatched")],
    )
    rules_po = _rule_ids(res_po)
    assert rules_po.count("missing_invoice_line") == 1
    assert rules_po.count("line_amount_arithmetic_error") == 1
    assert "quantity_exceeds_received" not in rules_po
    assert "quantity_exceeds_ordered" not in rules_po
    assert "unit_price_mismatch" not in rules_po
    po_arith = next(f for f in res_po.findings if f.rule_id == "line_amount_arithmetic_error")
    assert po_arith.compared_values["document_role"] == "po"
    assert po_arith.compared_values["expected_line_amount"] == "1000.00"
    assert po_arith.compared_values["line_amount"] == "1200.00"
    assert po_arith.potentially_affected_amount == "200.00"
    assert po_arith.line_refs["document_ids"] == {"po": DOC_IDS["po"]}
    assert po_arith.line_refs["grn_line_id"] is None
    assert po_arith.line_refs["invoice_line_id"] is None
    assert len(po_arith.evidence) == 1
    assert po_arith.evidence[0]["role"] == "po"
    assert po_arith.evidence[0]["document_id"] == DOC_IDS["po"]

    # 2. Incorrect GRN line arithmetic only -> missing_invoice_line + GRN line_amount_arithmetic_error.
    res_grn = run_rules(
        {"po": _doc("po", [po_ok]), "grn": _doc("grn", [grn_bad]), "invoice": _doc("invoice", [])},
        [_group(po_ok, grn_bad, None, status="unmatched")],
    )
    rules_grn = _rule_ids(res_grn)
    assert rules_grn.count("missing_invoice_line") == 1
    assert rules_grn.count("line_amount_arithmetic_error") == 1
    grn_arith = next(f for f in res_grn.findings if f.rule_id == "line_amount_arithmetic_error")
    assert grn_arith.compared_values["document_role"] == "grn"
    assert grn_arith.compared_values["expected_line_amount"] == "1000.00"
    assert grn_arith.compared_values["line_amount"] == "1300.00"
    assert grn_arith.potentially_affected_amount == "300.00"
    assert grn_arith.line_refs["document_ids"] == {"grn": DOC_IDS["grn"]}
    assert grn_arith.line_refs["po_line_id"] is None
    assert grn_arith.line_refs["invoice_line_id"] is None
    assert len(grn_arith.evidence) == 1
    assert grn_arith.evidence[0]["role"] == "grn"
    assert grn_arith.evidence[0]["document_id"] == DOC_IDS["grn"]

    # 3. Both PO and GRN incorrect -> both emitted with isolated evidence, no duplicates.
    res_both = run_rules(
        {"po": _doc("po", [po_bad]), "grn": _doc("grn", [grn_bad]), "invoice": _doc("invoice", [])},
        [_group(po_bad, grn_bad, None, status="unmatched")],
    )
    rules_both = _rule_ids(res_both)
    assert rules_both.count("missing_invoice_line") == 1
    assert rules_both.count("line_amount_arithmetic_error") == 2
    assert "quantity_exceeds_received" not in rules_both
    assert "quantity_exceeds_ordered" not in rules_both
    assert "unit_price_mismatch" not in rules_both
    arith_by_role = {
        f.compared_values["document_role"]: f
        for f in res_both.findings
        if f.rule_id == "line_amount_arithmetic_error"
    }
    assert set(arith_by_role) == {"po", "grn"}
    assert arith_by_role["po"].evidence[0]["document_id"] == DOC_IDS["po"]
    assert arith_by_role["grn"].evidence[0]["document_id"] == DOC_IDS["grn"]

    # 4. Both PO and GRN correct -> only missing_invoice_line (unchanged behavior).
    res_ok = run_rules(
        {"po": _doc("po", [po_ok]), "grn": _doc("grn", [grn_ok]), "invoice": _doc("invoice", [])},
        [_group(po_ok, grn_ok, None, status="unmatched")],
    )
    assert res_ok.status == "Discrepancy"
    assert _rule_ids(res_ok) == ["missing_invoice_line"]
    assert res_ok.findings[0].severity == "high"
    assert res_ok.findings[0].status_effect == "Discrepancy"
    assert res_ok.findings[0].potentially_affected_amount is None

    # 5. Missing GRN line (GRN doc present, no line) + bad PO -> PO arithmetic runs, no fabricated GRN finding.
    res_no_grn_line = run_rules(
        {"po": _doc("po", [po_bad]), "grn": _doc("grn", []), "invoice": _doc("invoice", [])},
        [_group(po_bad, None, None, status="unmatched")],
    )
    rules_no_grn_line = _rule_ids(res_no_grn_line)
    assert rules_no_grn_line.count("missing_invoice_line") == 1
    assert rules_no_grn_line.count("missing_grn_line") == 1
    assert rules_no_grn_line.count("line_amount_arithmetic_error") == 1
    assert (
        next(f for f in res_no_grn_line.findings if f.rule_id == "line_amount_arithmetic_error")
        .compared_values["document_role"]
        == "po"
    )

    # 6. Missing invoice line AND missing GRN document -> Incomplete with missing_document only.
    res_missing_grn_doc = run_rules(
        {
            "po": _doc("po", [po_bad]),
            "grn": _doc("grn", [], present=False),
            "invoice": _doc("invoice", []),
        },
        [],
    )
    assert res_missing_grn_doc.status == "Incomplete"
    assert _rule_ids(res_missing_grn_doc) == ["missing_document"]
    assert res_missing_grn_doc.findings[0].compared_values["missing_document_type"] == "grn"


def test_unmatched_grn_line_runs_independent_grn_arithmetic():
    # 1. Standalone GRN line with incorrect arithmetic -> unmatched_grn_line + GRN line_amount_arithmetic_error.
    grn_bad = _line("grn", 2, sku="SKU-G", qty="10", price="100.00", amount="1250.00")
    res_bad = run_rules(
        {"po": _doc("po", []), "grn": _doc("grn", [grn_bad]), "invoice": _doc("invoice", [])},
        [_group(None, grn_bad, None, status="unmatched")],
    )
    rules_bad = _rule_ids(res_bad)
    assert rules_bad.count("unmatched_grn_line") == 1
    assert rules_bad.count("line_amount_arithmetic_error") == 1
    assert "quantity_exceeds_received" not in rules_bad
    assert "quantity_exceeds_ordered" not in rules_bad
    assert "unit_price_mismatch" not in rules_bad
    assert res_bad.status == "Discrepancy"

    arith = next(f for f in res_bad.findings if f.rule_id == "line_amount_arithmetic_error")
    assert arith.compared_values["document_role"] == "grn"
    assert arith.compared_values["quantity"] == "10"
    assert arith.compared_values["unit_price"] == "100.00"
    assert arith.compared_values["expected_line_amount"] == "1000.00"
    assert arith.compared_values["line_amount"] == "1250.00"
    assert arith.compared_values["difference"] == "250.00"
    assert arith.potentially_affected_amount == "250.00"
    assert arith.line_refs["document_ids"] == {"grn": DOC_IDS["grn"]}
    assert arith.line_refs["po_line_id"] is None
    assert arith.line_refs["grn_line_id"] == grn_bad.line_id
    assert arith.line_refs["invoice_line_id"] is None
    assert len(arith.evidence) == 1
    assert arith.evidence[0]["role"] == "grn"
    assert arith.evidence[0]["document_id"] == DOC_IDS["grn"]

    # Existing standalone GRN finding behavior unchanged.
    unmatched = next(f for f in res_bad.findings if f.rule_id == "unmatched_grn_line")
    assert unmatched.severity == "medium"
    assert unmatched.status_effect == "Needs review"
    assert unmatched.potentially_affected_amount is None

    # 2. Standalone GRN line with correct arithmetic -> only unmatched_grn_line.
    grn_ok = _line("grn", 2, sku="SKU-G", qty="10", price="100.00")
    res_ok = run_rules(
        {"po": _doc("po", []), "grn": _doc("grn", [grn_ok]), "invoice": _doc("invoice", [])},
        [_group(None, grn_ok, None, status="unmatched")],
    )
    assert res_ok.status == "Needs review"
    assert _rule_ids(res_ok) == ["unmatched_grn_line"]

    # 3. Missing optional financial values -> no fabricated arithmetic finding or error.
    grn_no_price = _line("grn", 2, sku="SKU-G", qty="10", price=None)
    grn_no_qty = _line("grn", 3, sku="SKU-G2", qty=None, price="100.00")
    res_missing_vals = run_rules(
        {
            "po": _doc("po", []),
            "grn": _doc("grn", [grn_no_price, grn_no_qty]),
            "invoice": _doc("invoice", []),
        },
        [
            _group(None, grn_no_price, None, status="unmatched"),
            _group(None, grn_no_qty, None, status="unmatched"),
        ],
    )
    assert res_missing_vals.status == "Needs review"
    assert _rule_ids(res_missing_vals) == ["unmatched_grn_line", "unmatched_grn_line"]




