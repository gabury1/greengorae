"""컨테이너 배선 — 앱 안 틱 · 펼치기 · 버킷 계산이 틱 주기를 그대로 「한 주기」로 받는가, 그리고 앱 안
작업 큐가 스케줄 작업을 스케줄러 라우터로, 와치독 작업을 와치독 라우터로 보내는가.

주기가 틱 간격보다 짧으면 제 경계의 신호를 오래된 것으로 보고 버린다. 그러면 시간표가 하나도 안
나간다. DB 없이 돈다: `PostgresSchemaReadiness.verify_ready` 를 no-op 으로 막는다(다른 컨테이너
테스트와 같은 방식).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.common.config import Settings
from app.common.container import build_app_container
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness
from app.core.ports.contracts.schedule_job import ScheduleTriggerJob
from app.core.ports.contracts.watchdog_job import WatchdogJob


@pytest.fixture()
def container(monkeypatch):
    monkeypatch.setattr(PostgresSchemaReadiness, "verify_ready", lambda self: None)
    settings = Settings(
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        invite_code_hash_secret="test-invite-secret",
        jwt_secret_key="test-jwt-secret",
        zone_schedule_tick_seconds=120,
        tick_buckets=4,
        watchdog_interval_seconds=30,
        requeue_after_seconds=45,
        command_ttl_seconds=300,
    )
    return build_app_container(settings)


def test_the_tick_the_fan_out_and_the_bucket_take_the_tick_interval_as_their_period(container):
    router = container.schedule_job_router
    assert router.dispatch_zone_schedule_usecase.period == timedelta(seconds=120)
    assert router.fan_out_buckets_usecase.max_age == timedelta(seconds=120)
    assert (container.zone_schedule_tick.interval_seconds, container.zone_schedule_tick.buckets) == (120, 4)


@pytest.mark.asyncio
async def test_the_in_app_queue_hands_a_schedule_job_to_the_scheduler_router(container):
    handled: list = []

    async def record(job) -> None:
        handled.append(job)

    container.schedule_job_router.handle = record
    trigger = ScheduleTriggerJob(tick_at=datetime(2026, 11, 7, 3, 5, tzinfo=UTC), buckets=4)

    await container.zone_schedule_tick.job_queue.enqueue(trigger)

    assert handled == [trigger]


def test_the_watchdog_takes_its_interval_and_skips_jobs_older_than_two_intervals(container):
    requeue = container.watchdog_job_router.requeue_unsent_commands_usecase
    assert container.watchdog_tick.interval_seconds == 30
    assert (requeue.requeue_after, requeue.command_ttl, requeue.max_age) == (
        timedelta(seconds=45),
        timedelta(seconds=300),
        timedelta(seconds=60),
    )


@pytest.mark.asyncio
async def test_the_in_app_queue_hands_a_watchdog_job_to_the_watchdog_router(container):
    handled: list = []

    async def record(job) -> None:
        handled.append(job)

    container.watchdog_job_router.handle = record
    job = WatchdogJob(at=datetime(2026, 11, 7, 3, 4, tzinfo=UTC))

    await container.watchdog_tick.job_queue.enqueue(job)

    assert handled == [job]
