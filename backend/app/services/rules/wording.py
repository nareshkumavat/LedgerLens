"""Deterministic explanation templates for findings.

Templates only fill real compared values into fixed text. There is no LLM and
no free-form explanation. Wording avoids fraud claims and confirmed losses.
"""
from __future__ import annotations

_DEFAULT_AMOUNT = "not calculated"


def _amount(values: dict) -> str:
    amount = values.get("potentially_affected_amount") or values.get("amount")
    if amount and str(amount) != "0.00":
        return f"INR {amount}"
    return _DEFAULT_AMOUNT


def _text(key: str, values: dict, amount: str | None) -> str:
    data = dict(values)
    data["amount_text"] = amount or _DEFAULT_AMOUNT
    data.setdefault("difference", "0")
    if not data.get("supporting_indicator_text"):
        indicators = data.get("supporting_indicators") or []
        if isinstance(indicators, (list, tuple)):
            data["supporting_indicator_text"] = ", ".join(str(item) for item in indicators)
        else:
            data["supporting_indicator_text"] = str(indicators)
    if not data.get("present_document_text"):
        present = data.get("present_document_types") or []
        if isinstance(present, (list, tuple)):
            data["present_document_text"] = ", ".join(str(item) for item in present)
        else:
            data["present_document_text"] = str(present)
    templates = {
        "quantity_exceeds_received": (
            "The invoice quantity ({invoiced_qty}) is higher than the accepted quantity "
            "recorded in the GRN ({accepted_qty}) by {difference} units. The PO ordered "
            "{ordered_qty} units. Verify whether the excess quantity was received "
            "separately or is still pending. Potentially affected amount: {amount_text}."
        ),
        "quantity_exceeds_ordered": (
            "The invoice quantity ({invoiced_qty}) is higher than the PO ordered quantity "
            "({ordered_qty}) by {difference} units. The GRN records {accepted_qty} accepted "
            "units. Verify the extra quantity with the supplier. Potentially affected "
            "amount: {amount_text}."
        ),
        "unit_price_mismatch": (
            "The invoice unit price (INR {invoice_unit_price}) differs from the agreed "
            "PO unit price (INR {po_unit_price}) by INR {difference_per_unit} per unit "
            "for {invoiced_qty} units. Verify whether an approved price variation exists. "
            "Potentially affected amount: {amount_text}."
        ),
        "missing_invoice_line": (
            "The invoice has no line for this item. The PO ordered {ordered_qty} units "
            "and the GRN recorded {accepted_qty} accepted units. Verify whether the item "
            "is billed separately. No potentially affected amount is calculated."
        ),
        "extra_invoice_line": (
            "The invoice includes a line for {invoiced_qty} units at INR {unit_price} per "
            "unit that has no matching PO or GRN line. Verify this line with the supplier. "
            "Potentially affected amount: {amount_text}."
        ),
        "invoice_total_arithmetic_error": (
            "The invoice stated total (INR {stated_total}) differs from the total "
            "recomputed from the taxable subtotal (INR {taxable_subtotal}) and total tax "
            "(INR {total_tax}): INR {correct_total}. Difference: INR {difference}."
        ),
        "po_total_arithmetic_error": (
            "The purchase order stated total (INR {stated_total}) differs from the total "
            "recomputed from the taxable subtotal (INR {taxable_subtotal}) and total tax "
            "(INR {total_tax}): INR {correct_total}. Difference: INR {difference}."
        ),
        "grn_total_arithmetic_error": (
            "The GRN stated total (INR {stated_total}) differs from the total recomputed "
            "from the taxable subtotal (INR {taxable_subtotal}) and total tax "
            "(INR {total_tax}): INR {correct_total}. Difference: INR {difference}."
        ),
        "line_amount_arithmetic_error": (
            "For the {document_role} line, the printed line amount (INR {line_amount}) "
            "differs from quantity times unit price (INR {expected_line_amount}). "
            "Difference: INR {difference}."
        ),
        "incompatible_units": (
            "The invoice unit ({invoice_unit}) is not compatible with the PO unit "
            "({po_unit}) and GRN unit ({grn_unit}). Quantity and price comparisons for "
            "this line need human review. No amount is calculated."
        ),
        "potential_duplicate_invoice": (
            "This invoice has the same supplier identifier ({supplier_gstin}) and "
            "normalized invoice number ({invoice_number}) as an earlier stored invoice "
            "({duplicate_of_transaction}). Supporting indicators: "
            "{supporting_indicator_text}. This is a potential duplicate alert that "
            "requires human review. It is not proof of fraud."
        ),
        "missing_document": (
            "A required {missing_document_type} document is missing from this "
            "transaction. Present documents: {present_document_text}. Reconciliation "
            "status is Incomplete."
        ),
        "ambiguous_item_match": (
            "The match between PO row {po_row} and invoice row {invoice_row} needs human "
            "confirmation ({reason}). No quantity or price comparison was made for this line."
        ),
        "missing_grn_line": (
            "The PO line has no matching GRN line. Ordered: {ordered_qty} units; "
            "invoiced: {invoiced_qty} units. Verify whether the delivery is recorded "
            "elsewhere before drawing a conclusion."
        ),
        "unmatched_grn_line": (
            "A GRN line has no matching PO or invoice line. Verify this receipt against "
            "the purchase order."
        ),
        "missing_important_field": (
            "The {document_role} {document_type} is missing an important value: "
            "{field_name}. Checks that need this value require human review."
        ),
        "document_not_extracted": (
            "The {document_role} document has not been extracted successfully. Process "
            "the document before relying on reconciliation results."
        ),
        "missing_line_value": (
            "A line value needed for comparison is missing on the {document_role} line "
            "({detail}). Checks for this line require human review."
        ),
        "currency_mismatch": (
            "The documents do not use one supported currency (INR only). Monetary "
            "comparisons need human review."
        ),
    }
    template = templates.get(key)
    if template is None:
        return "The rule {key} reported a difference. Review the compared values and the source evidence.".format(
            key=key
        )
    try:
        return template.format(**data)
    except KeyError:
        return "The rule {key} reported a difference. Review the compared values and the source evidence.".format(
            key=key
        )


def render_explanation(wording_key: str, compared_values: dict, amount: str | None = None) -> str:
    """Fill the fixed template for a finding with its real compared values."""
    values = dict(compared_values or {})
    amount_text = _DEFAULT_AMOUNT
    if amount:
        amount_text = f"INR {amount}"
    return _text(wording_key, values, amount_text)
