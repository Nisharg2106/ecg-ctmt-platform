"""Regression tests for Stage D recovery deduplication (preventing duplicate queuing)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.workers import pdf_pipeline_worker as pw


class _FakeRes:
    def __init__(self, items):
        self._items = items

    def scalars(self):
        return self

    def all(self):
        return self._items


class _FakeDb:
    def __init__(self, tasks):
        self._tasks = tasks
        self.commits = 0

    async def execute(self, stmt):  # noqa: ARG002
        return _FakeRes(self._tasks)

    async def commit(self):
        self.commits += 1


async def test_recover_pending_stage_d_skips_already_enqueued_and_recovers_missing(monkeypatch):
    t1 = SimpleNamespace(
        id=uuid.uuid4(),
        upload_id=uuid.uuid4(),
        status="pending",
        created_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        updated_at=datetime.now(timezone.utc) - timedelta(minutes=10),
    )
    t2 = SimpleNamespace(
        id=uuid.uuid4(),
        upload_id=uuid.uuid4(),
        status="pending",
        created_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        updated_at=datetime.now(timezone.utc) - timedelta(minutes=10),
    )

    enqueued_markers: set[str] = {str(t1.id)}  # t1 is already waiting in Redis; t2 was lost
    delayed: list[str] = []

    async def fake_is_enqueued(tid: str) -> bool:
        return tid in enqueued_markers

    async def fake_mark_enqueued(tid: str, ttl_seconds: int = 300) -> None:  # noqa: ARG001
        enqueued_markers.add(tid)

    monkeypatch.setattr(pw, "_is_stage_d_enqueued_async", fake_is_enqueued)
    monkeypatch.setattr(pw, "_mark_stage_d_enqueued_async", fake_mark_enqueued)
    monkeypatch.setattr(pw.extract_stage_d_task, "delay", lambda tid: delayed.append(tid))

    db = _FakeDb([t1, t2])
    first = await pw.recover_pending_stage_d_tasks(db, older_than_seconds=300, enqueue_only=True)
    assert first == [t2.id]
    assert delayed == [str(t2.id)]

    # Second sweep must NOT duplicate t1 or t2
    second = await pw.recover_pending_stage_d_tasks(db, older_than_seconds=300, enqueue_only=True)
    assert second == []
    assert delayed == [str(t2.id)]
