"""Durable retry helper for incomplete document deletion cleanups.

Reads unresolved `document_cleanup_incomplete` audit records, strictly validates
all opaque identifiers (never accepting arbitrary filesystem paths), retries
only the failed artifacts, and appends audit events recording partial progress
or completion. Safe to run repeatedly.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AuditLog
from app.services.audit import record_audit
from app.services.locks import run_lock
from app.services.report import remove_cached_report_for_run
from app.services.storage import Storage, validate_storage_key

_REPORT_PREFIX = "cached_report_run_"


def _parse_report_run_id(artifact: str) -> int | None:
    if not artifact.startswith(_REPORT_PREFIX):
        return None
    raw = artifact[len(_REPORT_PREFIX) :]
    if not raw.isascii() or not raw.isdigit():
        return None
    value = int(raw)
    if value < 1 or str(value) != raw:
        return None
    return value


def _latest_remaining(session: Session, source_event: AuditLog) -> tuple[bool, list[str]]:
    """Return (is_completed, remaining_artifacts) for one incomplete-cleanup audit event."""
    followups = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.entity == "document",
            AuditLog.entity_id == source_event.entity_id,
            AuditLog.action.in_(("document_cleanup_retry", "document_cleanup_completed")),
            AuditLog.id > source_event.id,
        )
        .order_by(AuditLog.id)
    ).all()
    after_src = source_event.after_value if isinstance(source_event.after_value, dict) else {}
    remaining = [
        str(item) for item in (after_src.get("failed_artifacts") or []) if isinstance(item, str)
    ]
    for event in followups:
        before = event.before_value if isinstance(event.before_value, dict) else {}
        if before.get("source_event_id") != source_event.id:
            continue
        if event.action == "document_cleanup_completed":
            return True, []
        after = event.after_value if isinstance(event.after_value, dict) else {}
        rem = after.get("remaining_artifacts")
        if isinstance(rem, list):
            remaining = [str(item) for item in rem if isinstance(item, str)]
    return False, remaining


def retry_pending_cleanups(
    session: Session,
    settings: Settings,
    storage: Storage,
) -> dict:
    """Retry every unresolved `document_cleanup_incomplete` audit record safely."""
    events = session.scalars(
        select(AuditLog)
        .where(AuditLog.action == "document_cleanup_incomplete")
        .order_by(AuditLog.id)
    ).all()

    checked = 0
    completed = 0
    still_pending = 0
    invalid_records = 0

    for event in events:
        is_done, remaining_list = _latest_remaining(session, event)
        if is_done:
            continue
        checked += 1
        meta = event.after_value if isinstance(event.after_value, dict) else {}
        raw_key = meta.get("storage_key")
        has_allowed_key = "affected_run_ids" in meta
        allowed_run_ids_raw = meta.get("affected_run_ids") if has_allowed_key else None
        allowed_run_ids: set[int] = set()
        allowed_run_ids_valid = False
        invalid_meta = False

        needs_key = any(item in ("original_file", "derived_pages") for item in remaining_list)
        needs_report_auth = any(
            item not in ("original_file", "derived_pages") for item in remaining_list
        )

        # Deduplicate artifacts while flagging duplicates as invalid metadata.
        seen_artifacts: set[str] = set()
        unique_remaining: list[str] = []
        for artifact in remaining_list:
            if artifact in seen_artifacts:
                invalid_meta = True
                continue
            seen_artifacts.add(artifact)
            unique_remaining.append(artifact)

        # Strictly validate affected_run_ids whenever present or needed for reports.
        if has_allowed_key and isinstance(allowed_run_ids_raw, list):
            all_valid_ints = True
            for rid in allowed_run_ids_raw:
                if isinstance(rid, bool) or not isinstance(rid, int) or rid < 1:
                    all_valid_ints = False
                else:
                    allowed_run_ids.add(rid)
            if all_valid_ints:
                allowed_run_ids_valid = True
            else:
                invalid_meta = True
                allowed_run_ids.clear()
        elif has_allowed_key or needs_report_auth:
            invalid_meta = True

        # Validate opaque storage_key before touching disk for file/page artifacts.
        valid_key: str | None = None
        if needs_key:
            try:
                valid_key = validate_storage_key(raw_key)
            except (TypeError, ValueError):
                invalid_meta = True

        still_failed: list[str] = []
        rejected: list[str] = []
        cleared: list[str] = []

        for artifact in unique_remaining:
            if artifact == "original_file":
                if valid_key is None:
                    rejected.append(artifact)
                    still_failed.append(artifact)
                    continue
                try:
                    storage.delete(valid_key)
                    cleared.append(artifact)
                except OSError:
                    still_failed.append(artifact)
            elif artifact == "derived_pages":
                if valid_key is None:
                    rejected.append(artifact)
                    still_failed.append(artifact)
                    continue
                try:
                    storage.delete_derived_pages(valid_key)
                    cleared.append(artifact)
                except OSError:
                    still_failed.append(artifact)
            else:
                run_id = _parse_report_run_id(artifact)
                # Fail closed: report artifacts require an explicit valid allow-list.
                if run_id is None or not allowed_run_ids_valid or run_id not in allowed_run_ids:
                    rejected.append(artifact)
                    still_failed.append(artifact)
                    continue
                try:
                    with run_lock(run_id):
                        remove_cached_report_for_run(settings, run_id)
                    cleared.append(artifact)
                except OSError:
                    still_failed.append(artifact)

        if invalid_meta or rejected:
            invalid_records += 1

        if not still_failed and not invalid_meta:
            record_audit(
                session,
                "document",
                event.entity_id,
                "document_cleanup_completed",
                before={"source_event_id": event.id},
                after={"cleared_artifacts": cleared, "remaining_artifacts": []},
                actor=settings.actor,
            )
            session.commit()
            completed += 1
        else:
            record_audit(
                session,
                "document",
                event.entity_id,
                "document_cleanup_retry",
                before={"source_event_id": event.id},
                after={
                    "cleared_artifacts": cleared,
                    "remaining_artifacts": still_failed,
                    "rejected_artifacts": rejected,
                    "invalid_metadata": invalid_meta,
                },
                actor=settings.actor,
            )
            session.commit()
            still_pending += 1

    return {
        "checked": checked,
        "completed": completed,
        "still_pending": still_pending,
        "invalid_records": invalid_records,
    }
