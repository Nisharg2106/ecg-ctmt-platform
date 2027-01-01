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
    broker_queue: set[str] = {str(t1.id)}
    delayed: list[str] = []

    async def fake_is_enqueued(tid: str) -> bool:
        return tid in enqueued_markers

    async def fake_mark_enqueued(tid: str, ttl_seconds: int = 240) -> None:  # noqa: ARG001
        enqueued_markers.add(tid)

    async def fake_queued_in_broker() -> set[str]:
        return set(broker_queue)

    async def fake_in_flight() -> set[str]:
        return set()

    monkeypatch.setattr(pw, "_is_stage_d_enqueued_async", fake_is_enqueued)
    monkeypatch.setattr(pw, "_mark_stage_d_enqueued_async", fake_mark_enqueued)
    monkeypatch.setattr(pw, "_queued_stage_d_task_ids_in_broker_async", fake_queued_in_broker)
    monkeypatch.setattr(pw, "_in_flight_stage_d_task_ids_on_workers_async", fake_in_flight)
    monkeypatch.setattr(pw.extract_stage_d_task, "delay", lambda tid: (delayed.append(tid), broker_queue.add(tid)))

    db = _FakeDb([t1, t2])
    first = await pw.recover_pending_stage_d_tasks(db, older_than_seconds=300, enqueue_only=True)
    assert first == [t2.id]
    assert delayed == [str(t2.id)]

    # Second sweep must NOT duplicate t1 or t2 while both are in the broker queue
    second = await pw.recover_pending_stage_d_tasks(db, older_than_seconds=300, enqueue_only=True)
    assert second == []
    assert delayed == [str(t2.id)]


async def test_recover_pending_stage_d_recovers_stuck_task_even_with_redis_marker(monkeypatch):
    t_stuck = SimpleNamespace(
        id=uuid.uuid4(),
        upload_id=uuid.uuid4(),
        status="pending",
        created_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        updated_at=datetime.now(timezone.utc) - timedelta(minutes=10),
    )

    enqueued_markers: set[str] = {str(t_stuck.id)}  # Marker still exists in Redis DB 0
    delayed: list[str] = []

    async def fake_is_enqueued(tid: str) -> bool:
        return tid in enqueued_markers

    async def fake_mark_enqueued(tid: str, ttl_seconds: int = 240) -> None:  # noqa: ARG001
        enqueued_markers.add(tid)

    async def fake_queued_in_broker() -> set[str]:
        return set()  # Worker lost task / not in Redis broker queue

    async def fake_in_flight() -> set[str]:
        return set()

    monkeypatch.setattr(pw, "_is_stage_d_enqueued_async", fake_is_enqueued)
    monkeypatch.setattr(pw, "_mark_stage_d_enqueued_async", fake_mark_enqueued)
    monkeypatch.setattr(pw, "_queued_stage_d_task_ids_in_broker_async", fake_queued_in_broker)
    monkeypatch.setattr(pw, "_in_flight_stage_d_task_ids_on_workers_async", fake_in_flight)
    monkeypatch.setattr(pw.extract_stage_d_task, "delay", lambda tid: delayed.append(tid))

    db = _FakeDb([t_stuck])
    recovered = await pw.recover_pending_stage_d_tasks(db, older_than_seconds=300, enqueue_only=True)
    assert recovered == [t_stuck.id]
    assert delayed == [str(t_stuck.id)]


async def test_recover_pending_stage_d_skips_reserved_and_long_queued_tasks(monkeypatch):
    old_ts = datetime.now(timezone.utc) - timedelta(minutes=10)
    t_reserved = SimpleNamespace(id=uuid.uuid4(), upload_id=uuid.uuid4(), status="pending", created_at=old_ts, updated_at=old_ts)
    t_long_queued = SimpleNamespace(id=uuid.uuid4(), upload_id=uuid.uuid4(), status="pending", created_at=old_ts, updated_at=old_ts)
    t_lost = SimpleNamespace(id=uuid.uuid4(), upload_id=uuid.uuid4(), status="pending", created_at=old_ts, updated_at=old_ts)

    delayed: list[str] = []

    async def fake_is_enqueued(tid: str) -> bool:  # noqa: ARG001
        return False  # Simulate 240s marker TTL expired during a long burst

    async def fake_mark_enqueued(tid: str, ttl_seconds: int = 240) -> None:  # noqa: ARG001
        pass

    async def fake_queued_in_broker() -> set[str]:
        return {str(t_long_queued.id)}

    async def fake_in_flight() -> set[str]:
        return {str(t_reserved.id)}

    monkeypatch.setattr(pw, "_is_stage_d_enqueued_async", fake_is_enqueued)
    monkeypatch.setattr(pw, "_mark_stage_d_enqueued_async", fake_mark_enqueued)
    monkeypatch.setattr(pw, "_queued_stage_d_task_ids_in_broker_async", fake_queued_in_broker)
    monkeypatch.setattr(pw, "_in_flight_stage_d_task_ids_on_workers_async", fake_in_flight)
    monkeypatch.setattr(pw.extract_stage_d_task, "delay", lambda tid: delayed.append(tid))

    db = _FakeDb([t_reserved, t_long_queued, t_lost])
    recovered = await pw.recover_pending_stage_d_tasks(db, older_than_seconds=300, enqueue_only=True)
    assert recovered == [t_lost.id]
    assert delayed == [str(t_lost.id)]
