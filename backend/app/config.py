"""Application configuration for the local-first LedgerLens backend.

All configurable values live here. The display name (LedgerLens is a temporary
working title) and the required disclaimer are defined in one place only.
"""
from __future__ import annotations

import os
import math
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
DEFAULT_OCR_ENABLED = True
DEFAULT_OCR_DPI = 150
DEFAULT_OCR_TIMEOUT_SECONDS = 120
DEFAULT_OCR_LOW_CONFIDENCE_THRESHOLD = 0.85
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


def _parse_bool(name: str, raw: str) -> bool:
    text = raw.strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Invalid boolean configuration for {name}.")


def _parse_bounded_int(name: str, raw: str, *, minimum: int, maximum: int) -> int:
    text = raw.strip()
    try:
        value = int(text)
    except ValueError as exc:
        raise ValueError(f"Invalid integer configuration for {name}.") from exc
    if value < minimum or value > maximum:
        raise ValueError(f"Configuration {name} must be between {minimum} and {maximum}.")
    return value


def _parse_bounded_float(
    name: str,
    raw: str,
    *,
    minimum: float,
    maximum: float,
    strictly_positive: bool = False,
) -> float:
    text = raw.strip()
    try:
        value = float(text)
    except ValueError as exc:
        raise ValueError(f"Invalid numeric configuration for {name}.") from exc
    if not math.isfinite(value):
        raise ValueError(f"Configuration {name} must be a finite number.")
    if strictly_positive and value <= 0:
        raise ValueError(f"Configuration {name} must be greater than zero.")
    if value < minimum or value > maximum:
        raise ValueError(f"Configuration {name} must be between {minimum} and {maximum}.")
    return value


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
    # Offline OCR (isolated local subprocess using .venv-ocr / RapidOCR).
    ocr_enabled: bool = DEFAULT_OCR_ENABLED
    ocr_python: Path | None = None
    ocr_dpi: int = DEFAULT_OCR_DPI
    ocr_timeout_seconds: int = DEFAULT_OCR_TIMEOUT_SECONDS
    ocr_low_confidence_threshold: float = DEFAULT_OCR_LOW_CONFIDENCE_THRESHOLD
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
        """Build settings from optional environment variables with strict validation."""
        data_dir = os.environ.get("LEDGERLENS_DATA_DIR")
        max_bytes = os.environ.get("LEDGERLENS_MAX_UPLOAD_BYTES")
        max_pages = os.environ.get("LEDGERLENS_MAX_PDF_PAGES")
        max_pixels = os.environ.get("LEDGERLENS_MAX_IMAGE_PIXELS")
        max_page_points = os.environ.get("LEDGERLENS_MAX_PDF_PAGE_POINTS")
        allowed_origins = os.environ.get("LEDGERLENS_ALLOWED_ORIGINS")
        fuzzy_threshold = os.environ.get("LEDGERLENS_FUZZY_THRESHOLD")
        fuzzy_margin = os.environ.get("LEDGERLENS_FUZZY_MARGIN")
        ocr_enabled = os.environ.get("LEDGERLENS_OCR_ENABLED")
        ocr_python = os.environ.get("LEDGERLENS_OCR_PYTHON")
        ocr_dpi = os.environ.get("LEDGERLENS_OCR_DPI")
        ocr_timeout = os.environ.get("LEDGERLENS_OCR_TIMEOUT_SECONDS")
        ocr_low_conf = os.environ.get("LEDGERLENS_OCR_LOW_CONFIDENCE_THRESHOLD")
        kwargs: dict = {}
        if data_dir:
            kwargs["data_dir"] = Path(data_dir)
        if max_bytes is not None:
            kwargs["max_upload_bytes"] = _parse_bounded_int(
                "LEDGERLENS_MAX_UPLOAD_BYTES", max_bytes, minimum=1, maximum=100 * 1024 * 1024
            )
        if max_pages is not None:
            kwargs["max_pdf_pages"] = _parse_bounded_int(
                "LEDGERLENS_MAX_PDF_PAGES", max_pages, minimum=1, maximum=500
            )
        if max_pixels is not None:
            kwargs["max_image_pixels"] = _parse_bounded_int(
                "LEDGERLENS_MAX_IMAGE_PIXELS", max_pixels, minimum=1, maximum=200_000_000
            )
        if max_page_points is not None:
            kwargs["max_pdf_page_points"] = _parse_bounded_float(
                "LEDGERLENS_MAX_PDF_PAGE_POINTS",
                max_page_points,
                minimum=0.0,
                maximum=20_000.0,
                strictly_positive=True,
            )
        if allowed_origins:
            parsed = tuple(item.strip() for item in allowed_origins.split(",") if item.strip())
            if parsed:
                kwargs["allowed_origins"] = parsed
        if fuzzy_threshold is not None:
            kwargs["fuzzy_threshold"] = _parse_bounded_float(
                "LEDGERLENS_FUZZY_THRESHOLD", fuzzy_threshold, minimum=0.0, maximum=100.0
            )
        if fuzzy_margin is not None:
            kwargs["fuzzy_margin"] = _parse_bounded_float(
                "LEDGERLENS_FUZZY_MARGIN", fuzzy_margin, minimum=0.0, maximum=100.0
            )
        if ocr_enabled is not None:
            kwargs["ocr_enabled"] = _parse_bool("LEDGERLENS_OCR_ENABLED", ocr_enabled)
        if ocr_python is not None and ocr_python.strip():
            kwargs["ocr_python"] = Path(ocr_python.strip())
        if ocr_dpi is not None:
            kwargs["ocr_dpi"] = _parse_bounded_int(
                "LEDGERLENS_OCR_DPI", ocr_dpi, minimum=72, maximum=300
            )
        if ocr_timeout is not None:
            kwargs["ocr_timeout_seconds"] = _parse_bounded_int(
                "LEDGERLENS_OCR_TIMEOUT_SECONDS", ocr_timeout, minimum=5, maximum=600
            )
        if ocr_low_conf is not None:
            kwargs["ocr_low_confidence_threshold"] = _parse_bounded_float(
                "LEDGERLENS_OCR_LOW_CONFIDENCE_THRESHOLD",
                ocr_low_conf,
                minimum=0.0,
                maximum=1.0,
            )
        return cls(**kwargs)
