"""Deterministic line-item matching engine.

Priority order: exact SKU, then normalised exact description, then RapidFuzz
description similarity. Uncertain or conflicting pairs are returned with status
``needs_review`` and are never matched automatically.

The module is pure Python: it does not read the database or files, and it does
not use embeddings or the Hungarian algorithm. Scores are real similarity
values from RapidFuzz (0-100, two decimals), not invented confidence values.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

DEFAULT_FUZZY_THRESHOLD = 80.0
DEFAULT_FUZZY_MARGIN = 5.0
EXACT_SCORE = "100.00"


def normalize_sku(text: str | None) -> str | None:
    if text is None:
        return None
    value = " ".join(str(text).upper().split())
    return value or None


def normalize_unit(text: str | None) -> str | None:
    if text is None:
        return None
    value = " ".join(str(text).upper().split())
    return value or None


def normalize_description(text: str | None) -> str | None:
    """Lowercase, remove punctuation and split letter/digit joins (12mm -> 12 mm)."""
    if text is None:
        return None
    value = str(text).lower().replace("%", " ")
    value = re.sub(r"[^a-z0-9.]+", " ", value)
    value = re.sub(r"(?<=[a-z])(?=\d)", " ", value)
    value = re.sub(r"(?<=\d)(?=[a-z])", " ", value)
    value = " ".join(value.split())
    return value or None


@dataclass(frozen=True)
class MatchLine:
    line_id: int
    row_index: int
    sku: str | None = None
    description: str | None = None
    unit: str | None = None

    @property
    def sku_norm(self) -> str | None:
        return normalize_sku(self.sku)

    @property
    def unit_norm(self) -> str | None:
        return normalize_unit(self.unit)

    @property
    def description_norm(self) -> str | None:
        return normalize_description(self.description)


@dataclass
class LinePair:
    left_id: int
    right_id: int
    method: str | None
    score: str | None
    status: str  # "auto" or "needs_review"
    unit_compatible: bool = True
    identity_ambiguous: bool = False


@dataclass
class PairMatchResult:
    pairs: list[LinePair] = field(default_factory=list)
    unmatched_left: list[int] = field(default_factory=list)
    unmatched_right: list[int] = field(default_factory=list)


def _units_conflict(left: MatchLine, right: MatchLine) -> bool:
    return (
        left.unit_norm is not None
        and right.unit_norm is not None
        and left.unit_norm != right.unit_norm
    )


def _sku_conflict(left: MatchLine, right: MatchLine) -> bool:
    """A conflicting non-empty SKU can never be overridden by a description match."""
    return (
        left.sku_norm is not None
        and right.sku_norm is not None
        and left.sku_norm != right.sku_norm
    )


def _score_text(score: float) -> str:
    return f"{score:.2f}"


def match_line_sets(
    left_lines: list[MatchLine],
    right_lines: list[MatchLine],
    *,
    fuzzy_threshold: float = DEFAULT_FUZZY_THRESHOLD,
    fuzzy_margin: float = DEFAULT_FUZZY_MARGIN,
) -> PairMatchResult:
    """Match two ordered line sets one-to-one.

    Each line is used at most once. Duplicate keys or close fuzzy candidates
    become ``needs_review`` pairs. Conflicting non-empty SKUs are never matched
    by description; when their descriptions are still similar they are returned
    as a ``needs_review`` candidate for a human decision.
    """
    left = sorted(left_lines, key=lambda line: (line.row_index, line.line_id))
    right = sorted(right_lines, key=lambda line: (line.row_index, line.line_id))
    used_left: set[int] = set()
    used_right: set[int] = set()
    pairs: list[LinePair] = []

    def add_pair(
        left_line: MatchLine,
        right_line: MatchLine,
        method: str | None,
        score: str | None,
        status: str,
        *,
        identity_ambiguous: bool = False,
    ) -> None:
        used_left.add(left_line.line_id)
        used_right.add(right_line.line_id)
        pairs.append(
            LinePair(
                left_id=left_line.line_id,
                right_id=right_line.line_id,
                method=method,
                score=score,
                status=status,
                unit_compatible=not _units_conflict(left_line, right_line),
                identity_ambiguous=identity_ambiguous,
            )
        )

    # --- Priority 1: exact SKU ------------------------------------------------
    left_by_sku: dict[str, list[MatchLine]] = {}
    right_by_sku: dict[str, list[MatchLine]] = {}
    for line in left:
        if line.sku_norm:
            left_by_sku.setdefault(line.sku_norm, []).append(line)
    for line in right:
        if line.sku_norm:
            right_by_sku.setdefault(line.sku_norm, []).append(line)
    for key in sorted(left_by_sku.keys() & right_by_sku.keys()):
        left_group = left_by_sku[key]
        right_group = right_by_sku[key]
        ambiguous = len(left_group) > 1 or len(right_group) > 1
        # Exact SKU identifies the product. Unit compatibility is checked by the
        # reconciliation rules, so an exact SKU pair stays an automatic product
        # match even when the units differ (the rule engine then blocks amounts).
        for left_line, right_line in zip(left_group, right_group):
            add_pair(
                left_line,
                right_line,
                "sku",
                EXACT_SCORE,
                "needs_review" if ambiguous else "auto",
                identity_ambiguous=ambiguous,
            )

    # --- Priority 2: normalised exact description -----------------------------
    left_remaining = [line for line in left if line.line_id not in used_left]
    right_remaining = [line for line in right if line.line_id not in used_right]
    left_by_desc: dict[str, list[MatchLine]] = {}
    right_by_desc: dict[str, list[MatchLine]] = {}
    for line in left_remaining:
        if line.description_norm:
            left_by_desc.setdefault(line.description_norm, []).append(line)
    for line in right_remaining:
        if line.description_norm:
            right_by_desc.setdefault(line.description_norm, []).append(line)
    for key in sorted(left_by_desc.keys() & right_by_desc.keys()):
        left_group = left_by_desc[key]
        right_group = right_by_desc[key]
        for left_line in list(left_group):
            if left_line.line_id in used_left:
                continue
            for right_line in right_group:
                if right_line.line_id in used_right:
                    continue
                if _sku_conflict(left_line, right_line):
                    continue  # different non-empty SKUs block a description match
                ambiguous = len(left_group) > 1 or len(right_group) > 1
                units_conflict = _units_conflict(left_line, right_line)
                status = "auto" if (not ambiguous and not units_conflict) else "needs_review"
                add_pair(
                    left_line,
                    right_line,
                    "desc_exact",
                    EXACT_SCORE,
                    status,
                    identity_ambiguous=ambiguous,
                )
                break

    # --- Priority 3: RapidFuzz description similarity -------------------------
    left_remaining = [line for line in left if line.line_id not in used_left]
    right_remaining = [line for line in right if line.line_id not in used_right]
    candidates: list[tuple[float, MatchLine, MatchLine]] = []
    for left_line in left_remaining:
        if not left_line.description_norm:
            continue
        for right_line in right_remaining:
            if not right_line.description_norm:
                continue
            if _sku_conflict(left_line, right_line):
                continue
            score = float(
                fuzz.token_ratio(left_line.description_norm, right_line.description_norm)
            )
            if score >= fuzzy_threshold:
                candidates.append((score, left_line, right_line))
    candidates.sort(key=lambda item: (-item[0], item[1].row_index, item[2].row_index))
    for score, left_line, right_line in candidates:
        if left_line.line_id in used_left or right_line.line_id in used_right:
            continue
        # Ambiguity: another free candidate for either line is close in score.
        ambiguous = False
        for other_score, other_left, other_right in candidates:
            if other_left.line_id in used_left or other_right.line_id in used_right:
                continue
            if other_left.line_id == left_line.line_id and other_right.line_id != right_line.line_id:
                if other_score >= score - fuzzy_margin:
                    ambiguous = True
                    break
            if other_right.line_id == right_line.line_id and other_left.line_id != left_line.line_id:
                if other_score >= score - fuzzy_margin:
                    ambiguous = True
                    break
        if _units_conflict(left_line, right_line):
            status = "needs_review"
        else:
            status = "needs_review" if ambiguous else "auto"
        add_pair(
            left_line,
            right_line,
            "fuzzy",
            _score_text(score),
            status,
            identity_ambiguous=ambiguous,
        )

    # --- Conflicting SKUs with similar descriptions: review candidate only ----
    for right_line in right:
        if right_line.line_id in used_right:
            continue
        best: tuple[float, MatchLine] | None = None
        for left_line in left:
            if left_line.line_id in used_left:
                continue
            if not _sku_conflict(left_line, right_line):
                continue
            if not left_line.description_norm or not right_line.description_norm:
                continue
            score = float(
                fuzz.token_ratio(left_line.description_norm, right_line.description_norm)
            )
            if score < fuzzy_threshold:
                continue
            if best is None or score > best[0]:
                best = (score, left_line)
        if best is not None:
            # method None: no automatic matching method was accepted.
            add_pair(
                best[1],
                right_line,
                None,
                _score_text(best[0]),
                "needs_review",
                identity_ambiguous=True,
            )

    result = PairMatchResult(pairs=pairs)
    result.unmatched_left = [line.line_id for line in left if line.line_id not in used_left]
    result.unmatched_right = [line.line_id for line in right if line.line_id not in used_right]
    return result
