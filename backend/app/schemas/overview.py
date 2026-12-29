"""Response schema for the overview summary."""
from __future__ import annotations

from pydantic import BaseModel

from app.schemas.transaction import TransactionOut


class OverviewOut(BaseModel):
    app_name: str
    total_transactions: int
    awaiting_review: int
    discrepancies: int
    matched: int
    incomplete: int
    total_documents: int
    recent_transactions: list[TransactionOut]
