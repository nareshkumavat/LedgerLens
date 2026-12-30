"""Application configuration for the local-first LedgerLens backend.

All configurable values live here. The display name (LedgerLens is a temporary
working title) and the required disclaimer are defined in one place only.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DISCLAIMER = (
    "LedgerLens identifies potential inconsistencies in business documents. "
    "All findings require human verification. The system does not determine "
    "fraud, approve payments, or guarantee the correctness of extracted "
    "information."
)
PRIVACY_CLAIM = "Your documents never leave your computer."

DEFAULT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MiB
DEFAULT_MAX_PDF_PAGES = 20
DEFAULT_MAX_IMAGE_PIXELS = 40_000_000  # 40 MP cap against decompression bombs
DEFAULT_MAX_PDF_PAGE_POINTS = 2500.0  # ~88 cm max side length; prevents huge pixmaps
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "::1")
DEFAULT_ALLOWED_ORIGINS = (
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://[::1]:8000",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://[::1]:5173",
)
ALLOWED_EXTENSIONS = (".pdf", ".png", ".jpg", ".jpeg")


@dataclass(frozen=True)
class Settings:
    """Runtime settings. Tests create their own copy with temporary paths."""

    app_name: str = "LedgerLens"
    version: str = "0.3.0"
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")
    frontend_dist: Path = field(default_factory=lambda: PROJECT_ROOT / "frontend" / "dist")
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    max_pdf_pages: int = DEFAULT_MAX_PDF_PAGES
    max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS
    max_pdf_page_points: float = DEFAULT_MAX_PDF_PAGE_POINTS
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS
    allowed_origins: tuple[str, ...] = DEFAULT_ALLOWED_ORIGINS
    require_origin_for_mutations: bool = True
    # Opt-in exclusively for in-process Starlette TestClient suites.
    allow_test_client: bool = False
    extractor_version: str = "native-pdf-v1"
    ruleset_version: str = "v1"
    # Description similarity threshold (0-100) and ambiguity margin in points.
    # Threshold 80 is justified in docs/DECISIONS.md section 5 using training data.
    fuzzy_threshold: float = 80.0
    fuzzy_margin: float = 5.0
    actor: str = "Local user"
    disclaimer: str = DISCLAIMER
    privacy_claim: str = PRIVACY_CLAIM

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def pages_dir(self) -> Path:
        return self.data_dir / "pages"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.db_path.as_posix()}"

    def ensure_directories(self) -> None:
        """Create the private data folders. They are never served directly."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.pages_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls) -> "Settings":
        """Build settings from optional environment variables."""
        data_dir = os.environ.get("LEDGERLENS_DATA_DIR")
        max_bytes = os.environ.get("LEDGERLENS_MAX_UPLOAD_BYTES")
        max_pages = os.environ.get("LEDGERLENS_MAX_PDF_PAGES")
        max_pixels = os.environ.get("LEDGERLENS_MAX_IMAGE_PIXELS")
        max_page_points = os.environ.get("LEDGERLENS_MAX_PDF_PAGE_POINTS")
        allowed_origins = os.environ.get("LEDGERLENS_ALLOWED_ORIGINS")
        fuzzy_threshold = os.environ.get("LEDGERLENS_FUZZY_THRESHOLD")
        fuzzy_margin = os.environ.get("LEDGERLENS_FUZZY_MARGIN")
        kwargs: dict = {}
        if data_dir:
            kwargs["data_dir"] = Path(data_dir)
        if max_bytes:
            kwargs["max_upload_bytes"] = int(max_bytes)
        if max_pages:
            kwargs["max_pdf_pages"] = int(max_pages)
        if max_pixels:
            kwargs["max_image_pixels"] = int(max_pixels)
        if max_page_points:
            kwargs["max_pdf_page_points"] = float(max_page_points)
        if allowed_origins:
            parsed = tuple(item.strip() for item in allowed_origins.split(",") if item.strip())
            if parsed:
                kwargs["allowed_origins"] = parsed
        if fuzzy_threshold:
            kwargs["fuzzy_threshold"] = float(fuzzy_threshold)
        if fuzzy_margin:
            kwargs["fuzzy_margin"] = float(fuzzy_margin)
        return cls(**kwargs)
