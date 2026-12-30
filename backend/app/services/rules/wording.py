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
    grn_line_present = data.get("grn_line_present")
    if data.get("accepted_qty") is not None:
        data["grn_accepted_sentence"] = f"The GRN records {data['accepted_qty']} accepted units."
        data["missing_inv_grn_sentence"] = (
            f"The PO ordered {data.get('ordered_qty')} units and the GRN recorded "
            f"{data['accepted_qty']} accepted units."
        )
    elif grn_line_present is False:
        data["grn_accepted_sentence"] = "No corresponding GRN line was found for this item."
        data["missing_inv_grn_sentence"] = (
            f"The PO ordered {data.get('ordered_qty')} units. "
            "No corresponding GRN line was found for this item."
        )
    else:
        data["grn_accepted_sentence"] = "The GRN does not contain an accepted quantity for this item."
        data["missing_inv_grn_sentence"] = (
            f"The PO ordered {data.get('ordered_qty')} units. "
            "The GRN does not contain an accepted quantity for this item."
        )

    po_unit = data.get("po_unit")
    grn_unit = data.get("grn_unit")
    inv_unit = data.get("invoice_unit")
    inv_unit_text = str(inv_unit) if inv_unit is not None else "missing"
    po_unit_text = str(po_unit) if po_unit is not None else "missing"
    if grn_unit is not None:
        data["incompatible_units_sentence"] = (
            f"The invoice unit ({inv_unit_text}) is not compatible with the PO unit "
            f"({po_unit_text}) and GRN unit ({grn_unit})."
        )
    elif grn_line_present is False:
        data["incompatible_units_sentence"] = (
            f"The invoice unit ({inv_unit_text}) is not compatible with the PO unit "
            f"({po_unit_text}). No corresponding GRN line was found for this item."
        )
    else:
        data["incompatible_units_sentence"] = (
            f"The invoice unit ({inv_unit_text}) is not compatible with the PO unit "
            f"({po_unit_text}). The GRN unit is missing."
        )

    roles = data.get("document_roles")
    if isinstance(roles, (list, tuple)) and len(roles) > 1:
        role_list = [str(r) for r in roles]
        if len(role_list) == 2:
            roles_text = f"{role_list[0]} and {role_list[1]}"
        else:
            roles_text = ", ".join(role_list[:-1]) + f" and {role_list[-1]}"
        data["missing_role_phrase"] = f"the {roles_text} lines"
    else:
        data["missing_role_phrase"] = f"the {data.get('document_role')} line"

    templates = {
        "quantity_exceeds_received": (
            "The invoice quantity ({invoiced_qty}) is higher than the accepted quantity "
            "recorded in the GRN ({accepted_qty}) by {difference} units. The PO ordered "
            "{ordered_qty} units. Verify whether the excess quantity was received "
            "separately or is still pending. Potentially affected amount: {amount_text}."
        ),
        "quantity_exceeds_ordered": (
            "The invoice quantity ({invoiced_qty}) is higher than the PO ordered quantity "
            "({ordered_qty}) by {difference} units. {grn_accepted_sentence} "
            "Verify the extra quantity with the supplier. Potentially affected "
            "amount: {amount_text}."
        ),
        "unit_price_mismatch": (
            "The invoice unit price (INR {invoice_unit_price}) differs from the agreed "
            "PO unit price (INR {po_unit_price}) by INR {difference_per_unit} per unit "
            "for {invoiced_qty} units. Verify whether an approved price variation exists. "
            "Potentially affected amount: {amount_text}."
        ),
        "missing_invoice_line": (
            "The invoice has no line for this item. {missing_inv_grn_sentence} "
            "Verify whether the item is billed separately. No potentially affected amount is calculated."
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
            "{incompatible_units_sentence} Quantity and price comparisons for "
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
        "invalid_numeric_field": (
            "The {document_role} {document_type} contains an invalid numeric value for "
            "{field_name} ({invalid_value}). Arithmetic checks using this value were skipped "
            "and require human review."
        ),
        "document_not_extracted": (
            "The {document_role} document has not been extracted successfully. Process "
            "the document before relying on reconciliation results."
        ),
        "missing_line_value": (
            "A line value needed for comparison is missing on {missing_role_phrase} "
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
