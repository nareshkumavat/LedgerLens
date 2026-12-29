"""Deterministic reconciliation rules (ruleset v1).

Pure Python only: no database access, no file access, no LLM, Decimal arithmetic.
"""
from app.services.rules.engine import run_rules
from app.services.rules.models import (
    DocData,
    DuplicateInfo,
    EvidenceItem,
    FieldValue,
    MatchedGroup,
    ReconcileResult,
    RuleFinding,
    RuleLine,
)
from app.services.rules.wording import render_explanation

__all__ = [
    "DocData",
    "DuplicateInfo",
    "EvidenceItem",
    "FieldValue",
    "MatchedGroup",
    "ReconcileResult",
    "RuleFinding",
    "RuleLine",
    "render_explanation",
    "run_rules",
]
