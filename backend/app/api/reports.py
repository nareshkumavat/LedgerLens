"""PDF report download route."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import Settings
from app.services.report import generate_report_pdf

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("/{run_id}")
def download_report(
    run_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    settings: Settings = request.app.state.settings
    pdf, filename = generate_report_pdf(db, settings, run_id)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
