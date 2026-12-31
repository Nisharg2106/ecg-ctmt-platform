"""Celery tasks each run on a fresh event loop (asyncio.run). A pooled asyncpg connection from a previous task's (closed)
loop must never be reused by the next one. Regression for 'Event loop is closed' / 'attached to a different loop' seen
when running the real worker (tasks failed and retried until the upload settled as no_reviewable_content)."""
import asyncio
import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.workers import _support

URL = os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://ecg_app:ecg_app_dev_password@localhost:5435/ecg_ctmt_test")


@pytest.fixture()
def pooled_engine(monkeypatch):
    eng = create_async_engine(URL, pool_size=2, max_overflow=0)
    monkeypatch.setattr(_support, "engine", eng)
    yield eng


async def _one(eng):
    async with eng.connect() as c:
        return (await c.execute(text("select 1"))).scalar()


def test_consecutive_tasks_do_not_reuse_connections_from_a_closed_loop(pooled_engine):
    assert [_support.run_async(_one(pooled_engine)) for _ in range(4)] == [1, 1, 1, 1]


def test_without_cleanup_the_second_loop_fails_which_is_why_the_helper_exists(pooled_engine):
    asyncio.run(_one(pooled_engine))                       # what the workers did before: no dispose
    with pytest.raises(Exception):                         # noqa: PT011 - driver-specific loop errors
        asyncio.run(_one(pooled_engine))
