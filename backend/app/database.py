"""SQLite connection, session factory and schema creation."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Declarative base for all LedgerLens tables."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLite engine with foreign-key enforcement switched on."""
    connect_args = {}
    if database_url.startswith("sqlite"):
        # FastAPI may run a background task on a different thread.
        connect_args["check_same_thread"] = False
    engine = create_engine(database_url, connect_args=connect_args)

    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
            finally:
                cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# Columns added after Phase 2A. A local SQLite file may already exist, and there
# is no migration tool, so missing columns are added in place at start-up.
_ADDED_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "transactions": [("reference", "VARCHAR(64)")],
    "findings": [("severity", "VARCHAR(16)")],
    "reconciliation_runs": [
        ("result_status", "VARCHAR(32)"),
        ("summary", "JSON"),
    ],
}


def _ensure_added_columns(engine: Engine) -> None:
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table, columns in _ADDED_COLUMNS.items():
            if not inspector.has_table(table):
                continue
            existing = {column["name"] for column in inspector.get_columns(table)}
            for name, sql_type in columns:
                if name not in existing:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}"))


def init_db(engine: Engine) -> None:
    """Create all tables. Safe to call on every start."""
    # Importing the models package registers every table on Base.metadata.
    from app import models as _models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_added_columns(engine)
