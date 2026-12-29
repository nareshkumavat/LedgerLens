"""Overview summary route. All counts come from stored database rows."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import Settings
from app.models import Document, Transaction
from app.schemas.overview import OverviewOut
from app.services.transactions import transaction_to_out

router = APIRouter(prefix="/api/overview", tags=["overview"])


@router.get("", response_model=OverviewOut)
def get_overview(request: Request, db: Session = Depends(get_db)) -> OverviewOut:
    settings: Settings = request.app.state.settings

    def count_status(status: str) -> int:
        return int(
            db.scalar(
                select(func.count()).select_from(Transaction).where(Transaction.status == status)
            )
            or 0
        )

    total_transactions = int(db.scalar(select(func.count()).select_from(Transaction)) or 0)
    total_documents = int(db.scalar(select(func.count()).select_from(Document)) or 0)
    recent = db.scalars(
        select(Transaction).order_by(Transaction.id.desc()).limit(5)
    ).all()
    return OverviewOut(
        app_name=settings.app_name,
        total_transactions=total_transactions,
        awaiting_review=count_status("Needs review"),
        discrepancies=count_status("Discrepancy"),
        matched=count_status("Matched"),
        incomplete=count_status("Incomplete"),
        total_documents=total_documents,
        recent_transactions=[transaction_to_out(db, transaction) for transaction in recent],
    )
