"""Unit tests for the deterministic line-item matching engine."""
from __future__ import annotations

from app.services.matching import MatchLine, match_line_sets


def _line(line_id: int, row: int, sku=None, description=None, unit=None) -> MatchLine:
    return MatchLine(line_id=line_id, row_index=row, sku=sku, description=description, unit=unit)


def test_exact_sku_matches_with_different_row_order():
    left = [
        _line(1, 0, "BR-6205ZZ", "Ball Bearing 6205 ZZ", "NOS"),
        _line(2, 1, "GV-1INCH", "Gate Valve 1 inch", "NOS"),
    ]
    right = [
        _line(20, 0, "GV-1INCH", "Gate Valve 1 inch", "NOS"),
        _line(21, 1, "BR-6205ZZ", "Ball Bearing 6205 ZZ", "NOS"),
    ]
    result = match_line_sets(left, right)
    pairs = {(pair.left_id, pair.right_id): pair for pair in result.pairs}
    assert pairs[(1, 21)].method == "sku"
    assert pairs[(1, 21)].status == "auto"
    assert pairs[(1, 21)].score == "100.00"
    assert pairs[(2, 20)].method == "sku"
    assert result.unmatched_left == [] and result.unmatched_right == []


def test_normalized_description_match_and_description_variation():
    left = [_line(1, 0, None, "Copper Wire 2.5 sq mm", "MTR")]
    right = [_line(2, 0, None, "copper   wire 2.5 sq mm", "MTR")]
    exact = match_line_sets(left, right)
    assert len(exact.pairs) == 1
    assert exact.pairs[0].method == "desc_exact"
    assert exact.pairs[0].status == "auto"

    variation_left = [_line(1, 0, "GR-CART", "Lubricant Grease Cartridge", "BOX")]
    variation_right = [_line(2, 0, None, "Grease Cartridge 500 g", "BOX")]
    fuzzy = match_line_sets(variation_left, variation_right)
    assert len(fuzzy.pairs) == 1
    pair = fuzzy.pairs[0]
    assert pair.method == "fuzzy"
    assert pair.status == "auto"
    assert float(pair.score) >= 80.0

    variation_left2 = [_line(1, 0, "SR-12MM", "Stainless Steel Rod 12 mm", "KG")]
    variation_right2 = [_line(2, 0, None, "SS Rod 12mm", "KG")]
    fuzzy2 = match_line_sets(variation_left2, variation_right2)
    assert len(fuzzy2.pairs) == 1
    assert fuzzy2.pairs[0].method == "fuzzy"
    assert fuzzy2.pairs[0].status == "auto"


def test_fuzzy_threshold_and_description_similarity_limits():
    # High-scoring but non-equivalent training descriptions must stay below threshold.
    left = [_line(1, 0, None, "Copper Busbar 10 mm", "KG")]
    right = [_line(2, 0, None, "Copper Wire 2.5 sq mm", "MTR")]
    result = match_line_sets(left, right)
    assert result.pairs == []
    assert result.unmatched_left == [1] and result.unmatched_right == [2]

    # Threshold is configurable.
    loose = match_line_sets(left, right, fuzzy_threshold=60.0)
    assert len(loose.pairs) == 1
    assert loose.pairs[0].method == "fuzzy"
    assert loose.pairs[0].status == "needs_review"  # units conflict too


def test_conflicting_skus_are_never_overridden_by_description():
    left = [_line(1, 0, "AAA-001", "Copper Wire 2.5 sq mm", "MTR")]
    right = [_line(2, 0, "BBB-002", "Copper Wire 2.5 sq mm", "MTR")]
    result = match_line_sets(left, right)
    assert len(result.pairs) == 1
    pair = result.pairs[0]
    assert pair.status == "needs_review"
    assert pair.method is None  # no automatic matching method accepted
    assert result.unmatched_left == [] and result.unmatched_right == []

    # A conflicting SKU with a different description stays unmatched.
    right_diff = [_line(3, 0, "BBB-003", "Safety Goggles Set", "SET")]
    diff = match_line_sets(left, right_diff)
    assert diff.pairs == []
    assert diff.unmatched_left == [1] and diff.unmatched_right == [3]


def test_incompatible_units_block_automatic_description_matches():
    # Exact SKU identifies the product, but units are flagged incompatible.
    same_sku = match_line_sets(
        [_line(1, 0, "CW-25SQ", "Copper Wire 2.5 sq mm", "MTR")],
        [_line(2, 0, "CW-25SQ", "Copper Wire 2.5 sq mm", "BOX")],
    )
    assert len(same_sku.pairs) == 1
    assert same_sku.pairs[0].method == "sku"
    assert same_sku.pairs[0].status == "auto"
    assert same_sku.pairs[0].unit_compatible is False

    # Description-only matching with different units needs human review.
    desc_only = match_line_sets(
        [_line(1, 0, None, "Copper Wire 2.5 sq mm", "MTR")],
        [_line(2, 0, None, "Copper Wire 2.5 sq mm", "BOX")],
    )
    assert len(desc_only.pairs) == 1
    assert desc_only.pairs[0].method == "desc_exact"
    assert desc_only.pairs[0].status == "needs_review"
    assert desc_only.pairs[0].unit_compatible is False


def test_duplicate_descriptions_are_ambiguous_and_one_to_one():
    left = [
        _line(1, 0, None, "SS Washer M10", "NOS"),
        _line(2, 1, None, "SS Washer M10", "NOS"),
    ]
    right = [
        _line(10, 0, None, "SS Washer M10", "NOS"),
        _line(11, 1, None, "SS Washer M10", "NOS"),
    ]
    result = match_line_sets(left, right)
    assert len(result.pairs) == 2
    left_ids = [pair.left_id for pair in result.pairs]
    right_ids = [pair.right_id for pair in result.pairs]
    assert sorted(left_ids) == [1, 2]
    assert sorted(right_ids) == [10, 11]
    assert all(pair.status == "needs_review" for pair in result.pairs)
    assert all(pair.method == "desc_exact" for pair in result.pairs)

    # A single PO line facing two identical invoice lines cannot match both.
    one_left = [_line(1, 0, None, "SS Washer M10", "NOS")]
    two_right = [
        _line(10, 0, None, "SS Washer M10", "NOS"),
        _line(11, 1, None, "SS Washer M10", "NOS"),
    ]
    single = match_line_sets(one_left, two_right)
    assert len(single.pairs) == 1
    assert single.pairs[0].status == "needs_review"
    assert single.unmatched_right == [11]


def test_duplicate_skus_are_one_to_one_and_require_review():
    left = [_line(1, 0, "DUP-1", "Item One", "NOS"), _line(2, 1, "DUP-1", "Item One", "NOS")]
    right = [_line(10, 0, "DUP-1", "Item One", "NOS"), _line(11, 1, "DUP-1", "Item One", "NOS")]
    result = match_line_sets(left, right)
    assert len(result.pairs) == 2
    assert sorted(pair.left_id for pair in result.pairs) == [1, 2]
    assert sorted(pair.right_id for pair in result.pairs) == [10, 11]
    assert all(pair.status == "needs_review" for pair in result.pairs)


def test_fuzzy_ambiguous_candidates_require_review():
    # Two close descriptions compete for the same invoice description.
    left = [
        _line(1, 0, None, "Ball Bearing 6205 ZZ", "NOS"),
        _line(2, 1, None, "Ball Bearing 6205 ZZ C3", "NOS"),
    ]
    right = [_line(10, 0, None, "Ball Bearing 6205", "NOS")]
    result = match_line_sets(left, right)
    assert len(result.pairs) == 1
    assert result.pairs[0].method == "fuzzy"
    assert result.pairs[0].status == "needs_review"
    assert len(result.unmatched_left) == 1


def test_missing_and_extra_lines_remain_visible():
    left = [
        _line(1, 0, "AS-03MM", "Aluminium Sheet 3 mm", "KG"),
        _line(2, 1, "WS-M10", "SS Washer M10", "NOS"),
    ]
    right = [_line(10, 0, "AS-03MM", "Aluminium Sheet 3 mm", "KG")]
    result = match_line_sets(left, right)
    assert len(result.pairs) == 1
    assert result.pairs[0].left_id == 1 and result.pairs[0].right_id == 10
    assert result.unmatched_left == [2]
    assert result.unmatched_right == []

    extra = match_line_sets(
        [_line(1, 0, "AS-03MM", "Aluminium Sheet 3 mm", "KG")],
        [
            _line(10, 0, "AS-03MM", "Aluminium Sheet 3 mm", "KG"),
            _line(11, 1, "SR-12MM", "Stainless Steel Rod 12 mm", "KG"),
        ],
    )
    assert len(extra.pairs) == 1
    assert extra.unmatched_right == [11]


def test_identity_ambiguous_flag_separates_unit_mismatch_from_ambiguity():
    # Exact SKU with incompatible units: clear identity, flagged for unit check.
    sku_pair = match_line_sets(
        [_line(1, 0, "CW-25SQ", "Copper Wire 2.5 sq mm", "MTR")],
        [_line(2, 0, "CW-25SQ", "Copper Wire 2.5 sq mm", "BOX")],
    ).pairs[0]
    assert sku_pair.method == "sku"
    assert sku_pair.status == "auto"
    assert sku_pair.unit_compatible is False
    assert sku_pair.identity_ambiguous is False

    # Unique exact description with incompatible units: identity clear, unit mismatch only.
    desc_pair = match_line_sets(
        [_line(1, 0, None, "Copper Wire 2.5 sq mm", "MTR")],
        [_line(2, 0, None, "Copper Wire 2.5 sq mm", "BOX")],
    ).pairs[0]
    assert desc_pair.method == "desc_exact"
    assert desc_pair.status == "needs_review"
    assert desc_pair.unit_compatible is False
    assert desc_pair.identity_ambiguous is False

    # Clear fuzzy match with incompatible units: identity clear, unit mismatch only.
    fuzzy_pair = match_line_sets(
        [_line(1, 0, None, "Stainless Steel Rod 12 mm", "KG")],
        [_line(2, 0, None, "SS Rod 12mm", "BOX")],
    ).pairs[0]
    assert fuzzy_pair.method == "fuzzy"
    assert fuzzy_pair.status == "needs_review"
    assert fuzzy_pair.unit_compatible is False
    assert fuzzy_pair.identity_ambiguous is False

    # Duplicate descriptions with incompatible units: genuinely ambiguous.
    dup_pair = match_line_sets(
        [
            _line(1, 0, None, "SS Washer M10", "NOS"),
            _line(2, 1, None, "SS Washer M10", "NOS"),
        ],
        [_line(10, 0, None, "SS Washer M10", "BOX")],
    ).pairs[0]
    assert dup_pair.method == "desc_exact"
    assert dup_pair.status == "needs_review"
    assert dup_pair.unit_compatible is False
    assert dup_pair.identity_ambiguous is True

    # Close fuzzy candidates with incompatible units: genuinely ambiguous.
    close_pair = match_line_sets(
        [
            _line(1, 0, None, "Ball Bearing 6205 ZZ", "NOS"),
            _line(2, 1, None, "Ball Bearing 6205 ZZ C3", "NOS"),
        ],
        [_line(10, 0, None, "Ball Bearing 6205", "BOX")],
    ).pairs[0]
    assert close_pair.method == "fuzzy"
    assert close_pair.status == "needs_review"
    assert close_pair.identity_ambiguous is True

    # Conflicting SKUs with identical description: always identity-ambiguous.
    conflict_pair = match_line_sets(
        [_line(1, 0, "AAA-001", "Copper Wire 2.5 sq mm", "MTR")],
        [_line(2, 0, "BBB-002", "Copper Wire 2.5 sq mm", "MTR")],
    ).pairs[0]
    assert conflict_pair.method is None
    assert conflict_pair.status == "needs_review"
    assert conflict_pair.identity_ambiguous is True

