"""SQLite connection, session factory and schema creation."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import case, create_engine, event, func, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Declarative base for all LedgerLens tables."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


SQLITE_BUSY_TIMEOUT_MS = 15000


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLite engine with foreign-key enforcement and busy timeout."""
    connect_args = {}
    if database_url.startswith("sqlite"):
        # FastAPI may run a background task on a different thread.
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = SQLITE_BUSY_TIMEOUT_MS / 1000.0
    engine = create_engine(database_url, connect_args=connect_args)

    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _configure_sqlite(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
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

ACTIVE_JOB_INDEX_NAME = "uq_jobs_active_target_type"
DUPLICATE_ACTIVE_JOB_ERROR = (
    "Marked failed during startup because another active job already existed "
    "for the same target and job type."
)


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


def _deduplicate_active_jobs(engine: Engine) -> int:
    """Resolve historical duplicate active jobs without deleting any row.

    For each (target_type, target_id, job_type) with multiple rows in
    ('queued', 'running'), keep one canonical row (preferring 'running' over
    'queued', then lowest id) and mark redundant active rows as 'failed'.
    """
    from app.models.job import Job

    now = utcnow()
    with Session(engine) as session:
        dup_keys = session.execute(
            select(Job.target_type, Job.target_id, Job.job_type)
            .where(Job.state.in_(("queued", "running")))
            .group_by(Job.target_type, Job.target_id, Job.job_type)
            .having(func.count() > 1)
        ).all()
        if not dup_keys:
            return 0
        updated = 0
        for target_type, target_id, job_type in dup_keys:
            rows = session.scalars(
                select(Job)
                .where(
                    Job.target_type == target_type,
                    Job.target_id == target_id,
                    Job.job_type == job_type,
                    Job.state.in_(("queued", "running")),
                )
                .order_by(case((Job.state == "running", 0), else_=1), Job.id.asc())
            ).all()
            for redundant in rows[1:]:
                redundant.state = "failed"
                redundant.last_error = DUPLICATE_ACTIVE_JOB_ERROR
                redundant.finished_at = now
                updated += 1
        session.commit()
        return updated


def ensure_active_job_unique_index(engine: Engine) -> int:
    """Idempotently ensure the SQLite partial unique index for active jobs.

    Handles existing duplicate active rows deterministically before creating
    the index, and fails clearly if the constraint cannot be created.
    """
    if not inspect(engine).has_table("jobs"):
        return 0
    deduplicated = _deduplicate_active_jobs(engine)
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            connection.execute(
                text(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {ACTIVE_JOB_INDEX_NAME} "
                    "ON jobs (target_type, target_id, job_type) "
                    "WHERE state IN ('queued', 'running')"
                )
            )
    return deduplicated


def _enable_wal_mode(engine: Engine) -> None:
    """Switch file-backed SQLite databases to WAL mode so readers never block behind writers."""
    if engine.dialect.name != "sqlite":
        return
    db_name = engine.url.database or ""
    if not db_name or db_name == ":memory:" or "mode=memory" in str(engine.url):
        return
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        connection.commit()


def init_db(engine: Engine) -> None:
    """Create all tables and required indexes. Safe to call on every start."""
    # Importing the models package registers every table on Base.metadata.
    from app import models as _models  # noqa: F401

    _enable_wal_mode(engine)
    if inspect(engine).has_table("jobs"):
        _deduplicate_active_jobs(engine)
    Base.metadata.create_all(bind=engine)
    _ensure_added_columns(engine)
    ensure_active_job_unique_index(engine)
