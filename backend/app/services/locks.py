"""Process-local lock registries and documented global lock ordering.

Global lock hierarchy (ALWAYS acquire in this exact order to prevent deadlocks):
    1. transaction_lock(transaction_id)
    2. document_lock(document_id)
    3. acquire_run_locks(sorted_run_ids)   # ascending integer run IDs

All guard locks are initialized eagerly at module import time so concurrent
first-time callers always share the same guard and obtain the exact same lock
object for a given ID.

Lifetime note: lock dictionaries retain entries for the process lifetime. For
the single-user local desktop deployment model, entity counts are small and
retaining tiny Lock objects avoids unsafe refcounted eviction races.
"""
from __future__ import annotations

import threading
from contextlib import ExitStack, contextmanager

_TXN_LOCKS_GUARD = threading.Lock()
_TXN_LOCKS: dict[int, threading.Lock] = {}

_DOC_LOCKS_GUARD = threading.Lock()
_DOC_LOCKS: dict[int, threading.Lock] = {}

_RUN_LOCKS_GUARD = threading.Lock()
_RUN_LOCKS: dict[int, threading.Lock] = {}


def transaction_lock(transaction_id: int) -> threading.Lock:
    key = int(transaction_id)
    with _TXN_LOCKS_GUARD:
        lock = _TXN_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _TXN_LOCKS[key] = lock
        return lock


def document_lock(document_id: int) -> threading.Lock:
    key = int(document_id)
    with _DOC_LOCKS_GUARD:
        lock = _DOC_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _DOC_LOCKS[key] = lock
        return lock


def run_lock(run_id: int) -> threading.Lock:
    key = int(run_id)
    with _RUN_LOCKS_GUARD:
        lock = _RUN_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _RUN_LOCKS[key] = lock
        return lock


@contextmanager
def acquire_run_locks(run_ids: list[int] | set[int] | tuple[int, ...]):
    """Acquire locks for one or more runs in ascending ID order."""
    with ExitStack() as stack:
        for rid in sorted({int(r) for r in run_ids}):
            stack.enter_context(run_lock(rid))
        yield
