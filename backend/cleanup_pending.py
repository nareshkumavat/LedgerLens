"""Local maintenance command to retry incomplete document deletion cleanups.

Usage (from project root):
    .venv-backend/Scripts/python.exe backend/cleanup_pending.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings  # noqa: E402
from app.database import create_db_engine, create_session_factory, init_db  # noqa: E402
from app.services.cleanup import retry_pending_cleanups  # noqa: E402
from app.services.storage import Storage  # noqa: E402


def main() -> int:
    settings = Settings.from_env()
    settings.ensure_directories()
    engine = create_db_engine(settings.database_url)
    try:
        init_db(engine)
        session_factory = create_session_factory(engine)
        storage = Storage(settings)
        with session_factory() as session:
            summary = retry_pending_cleanups(session, settings, storage)
        print(json.dumps(summary))
        return 0 if summary["still_pending"] == 0 and summary["invalid_records"] == 0 else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
