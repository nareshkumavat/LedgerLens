"""Response schema for document audit history."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class DocumentHistoryEventOut(BaseModel):
    id: int
    entity: str
    entity_id: str
    action: str
    before_value: dict | list | None
    after_value: dict | list | None
    reason: str | None
    actor: str
    timestamp: datetime

    model_config = {"from_attributes": True}


class DocumentHistoryOut(BaseModel):
    document_id: int
    events: list[DocumentHistoryEventOut]
