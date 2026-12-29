"""Shared FastAPI dependencies."""
from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session


def get_db(request: Request) -> Iterator[Session]:
    """Yield a database session for one request."""
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()
