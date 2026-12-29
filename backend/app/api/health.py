"""Health endpoint. Reports app name, version, database status and disclaimer."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import ALLOWED_EXTENSIONS
from app.errors import AppError

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health(request: Request, db: Session = Depends(get_db)) -> dict:
    settings = request.app.state.settings
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise AppError(503, "database_unavailable", "The local database is not available.") from exc
    return {
        "status": "ok",
        "app_name": settings.app_name,
        "version": settings.version,
        "database": "ok",
        "disclaimer": settings.disclaimer,
        "privacy_claim": settings.privacy_claim,
        "max_upload_bytes": settings.max_upload_bytes,
        "allowed_extensions": list(ALLOWED_EXTENSIONS),
    }
