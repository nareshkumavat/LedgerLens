"""Evaluate reconciliation against all 30 synthetic ground-truth transactions.

The test runs the real API on the 88 sample PDFs. It compares status, findings,
compared values, amounts, line matches and evidence with samples/ground_truth.
It prints a precision/recall summary over the whole set and per dataset split.
"""
from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal

from conftest import load_gt, upload_and_process

ROLES = ("po", "grn", "invoice")


def _signature(rule_id: str, line_refs: dict | None) -> tuple:
    refs = line_refs or {}
    return (
        rule_id,
        refs.get("product_key"),
        refs.get("po_row"),
        refs.get("grn_row"),
        refs.get("invoice_row"),
    )


def _run_transaction(client, n: int):
    gt = load_gt(n)
    ids: dict[str, int] = {}
    for role in ROLES:
        if gt["expected_documents"][role].get("present"):
            ids[role] = upload_and_process(client, n, role)
    payload = {f"{role}_document_id": ids[role] for role in ROLES if role in ids}
    payload["reference"] = gt["transaction_id"]
    created = client.post("/api/transactions", json=payload)
    assert created.status_code == 201, created.text
    tid = created.json()["id"]
    reconciled = client.post(f"/api/transactions/{tid}/reconcile")
    assert reconciled.status_code == 200, reconciled.text
    return gt, ids, reconciled.json()


def test_all_ground_truth_transactions(client):
    overall = {
        "transactions": 0,
        "expected": 0,
        "actual": 0,
        "tp": 0,
        "fp": 0,
        "fn": 0,
        "amount_expected": Decimal("0"),
        "amount_actual": Decimal("0"),
    }
    splits = {
        name: {
            "transactions": 0,
            "expected": 0,
            "actual": 0,
            "tp": 0,
            "fp": 0,
            "fn": 0,
        }
        for name in ("train", "test")
    }
    manual_review: list[str] = []

    for n in range(1, 31):
        gt, ids, result = _run_transaction(client, n)
        tid = gt["transaction_id"]
        split = gt["dataset_split"]

        # Status.
        assert result["status"] == gt["expected_reconciliation_status"], (
            tid,
            result["status"],
            gt["expected_reconciliation_status"],
        )
        assert result["transaction"]["status"] == result["status"], tid
        assert result["disclaimer"], tid
        if result["status"] == "Needs review":
            manual_review.append(tid)

        # Findings: each expected finding must exist with its compared values.
        expected_findings = gt["expected_findings"]
        actual_findings = result["findings"]
        used_actual: set[int] = set()
        for expected in expected_findings:
            found_index = None
            for index, item in enumerate(actual_findings):
                if index in used_actual:
                    continue
                if item["rule_id"] != expected["rule_id"]:
                    continue
                if all(
                    (item["line_refs"] or {}).get(key) == value
                    for key, value in expected["line_refs"].items()
                ):
                    found_index = index
                    break
            assert found_index is not None, (
                tid,
                expected["rule_id"],
                expected["line_refs"],
                [(f["rule_id"], f["line_refs"]) for f in actual_findings],
            )
            used_actual.add(found_index)
            item = actual_findings[found_index]
            assert item["category"] == expected["category"], tid
            assert item["potentially_affected_amount"] == expected["potentially_affected_amount"], (
                tid,
                expected["rule_id"],
                item["potentially_affected_amount"],
                expected["potentially_affected_amount"],
            )
            for key, value in expected["line_refs"].items():
                assert (item["line_refs"] or {}).get(key) == value, (
                    tid,
                    key,
                    value,
                    item["line_refs"],
                )
            for key, value in expected["compared_values"].items():
                assert (item["compared_values"] or {}).get(key) == value, (
                    tid,
                    key,
                    value,
                    item["compared_values"],
                )
            assert item["review_status"] == expected["expected_review_status"], tid
            assert item["explanation"], tid
            assert "wrong" not in item["explanation"].lower(), tid
            assert isinstance(item["evidence"], list) and item["evidence"], tid
            for evidence in item["evidence"]:
                role = evidence.get("role")
                assert role in ROLES + ("invoice_history",), (tid, evidence)
                if role == "invoice_history":
                    # Duplicate findings point at the earlier stored invoice.
                    assert isinstance(evidence.get("document_id"), int), (tid, evidence)
                else:
                    assert evidence.get("document_id") in ids.values(), (tid, evidence)

        # Findings precision/recall by rule and line reference.
        expected_sigs = [
            _signature(f["rule_id"], f["line_refs"]) for f in expected_findings
        ]
        actual_sigs = [
            _signature(f["rule_id"], f["line_refs"]) for f in actual_findings
        ]
        tp = sum((Counter(expected_sigs) & Counter(actual_sigs)).values())
        fp = len(actual_sigs) - tp
        fn = len(expected_sigs) - tp
        overall["expected"] += len(expected_sigs)
        overall["actual"] += len(actual_sigs)
        overall["tp"] += tp
        overall["fp"] += fp
        overall["fn"] += fn
        splits[split]["expected"] += len(expected_sigs)
        splits[split]["actual"] += len(actual_sigs)
        splits[split]["tp"] += tp
        splits[split]["fp"] += fp
        splits[split]["fn"] += fn

        # Potentially affected amount total.
        expected_amount = sum(
            (
                Decimal(f["potentially_affected_amount"])
                for f in expected_findings
                if f["potentially_affected_amount"] is not None
            ),
            Decimal("0"),
        )
        actual_amount = Decimal(result["summary"]["total_potentially_affected_amount"])
        assert actual_amount == expected_amount, (tid, actual_amount, expected_amount)
        overall["amount_expected"] += expected_amount
        overall["amount_actual"] += actual_amount

        # Line-item matches.
        expected_matches = gt["expected_line_matches"]
        actual_matches = result["item_matches"]
        assert len(actual_matches) == len(expected_matches), (
            tid,
            len(actual_matches),
            len(expected_matches),
        )
        used_matches: set[int] = set()
        for expected in expected_matches:
            found_index = None
            for index, item in enumerate(actual_matches):
                if index in used_matches:
                    continue
                if (
                    item["po_row"] == expected["po_row"]
                    and item["grn_row"] == expected["grn_row"]
                    and item["invoice_row"] == expected["invoice_row"]
                ):
                    found_index = index
                    break
            assert found_index is not None, (tid, expected, actual_matches)
            used_matches.add(found_index)
            item = actual_matches[found_index]
            assert item["method"] == expected["expected_method"], (
                tid,
                expected,
                item["method"],
            )
            assert item["status"] == expected["expected_status"], (
                tid,
                expected,
                item["status"],
            )
            if item["method"] == "sku":
                assert item["score"] == "100.00", (tid, item["score"])
            if item["method"] == "fuzzy":
                assert item["score"] is not None and float(item["score"]) >= 80.0, (
                    tid,
                    item["score"],
                )

        overall["transactions"] += 1
        splits[split]["transactions"] += 1

    def ratio(numerator: int, denominator: int) -> float:
        return round(numerator / denominator, 4) if denominator else 1.0

    summary = {
        "transactions": overall["transactions"],
        "expected_findings": overall["expected"],
        "actual_findings": overall["actual"],
        "tp": overall["tp"],
        "fp": overall["fp"],
        "fn": overall["fn"],
        "precision": ratio(overall["tp"], overall["tp"] + overall["fp"]),
        "recall": ratio(overall["tp"], overall["tp"] + overall["fn"]),
        "amount_expected": f"{overall['amount_expected']:.2f}",
        "amount_actual": f"{overall['amount_actual']:.2f}",
        "manual_review_cases": manual_review,
        "splits": {
            name: {
                "transactions": data["transactions"],
                "expected_findings": data["expected"],
                "actual_findings": data["actual"],
                "tp": data["tp"],
                "fp": data["fp"],
                "fn": data["fn"],
                "precision": ratio(data["tp"], data["tp"] + data["fp"]),
                "recall": ratio(data["tp"], data["tp"] + data["fn"]),
            }
            for name, data in splits.items()
        },
    }
    print("GROUND_TRUTH_SUMMARY " + json.dumps(summary, sort_keys=True))

    assert overall["fp"] == 0 and overall["fn"] == 0
    assert overall["tp"] == overall["expected"] == overall["actual"]
    assert summary["precision"] == 1.0 and summary["recall"] == 1.0
    for name, data in splits.items():
        assert data["fp"] == 0 and data["fn"] == 0, name
    assert summary["amount_actual"] == summary["amount_expected"]
    assert set(manual_review) == {"TXN-0026", "TXN-0029", "TXN-0030"}
