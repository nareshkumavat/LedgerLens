"""Application error type used for clear API error responses."""
from __future__ import annotations


class AppError(Exception):
    """An expected error with a safe message. Never carries a stack trace."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
