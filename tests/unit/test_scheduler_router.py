"""`ScheduleJobRouter` — 작업 종류를 보고 usecase 를 고르기만 한다.

계산 시작 신호는 펼치기로, 버킷 작업은 버킷 계산으로 간다. 버킷 하나가 한 일은 관측 로그 한 줄로 남긴다.
"""

import logging
from datetime import UTC, datetime

import pytest

from app.core.application.control.dispatch_zone_schedule_usecase import ZoneScheduleDispatchResult
from app.core.ports.contracts.schedule_job import ScheduleBucketJob, ScheduleTriggerJob
from app.entrypoints.scheduler.router import ScheduleJobNotHandled, ScheduleJobRouter

TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)


class _FanOutBucketsUsecase:
    def __init__(self) -> None:
        self.triggers: list[ScheduleTriggerJob] = []

    async def execute(self, job: ScheduleTriggerJob) -> None:
        self.triggers.append(job)


class _DispatchZoneScheduleUsecase:
    def __init__(self) -> None:
        self.buckets: list[tuple[int, int, datetime]] = []

    async def execute_bucket(self, *, k: int, buckets: int, tick_at: datetime) -> ZoneScheduleDispatchResult:
        self.buckets.append((k, buckets, tick_at))
        return ZoneScheduleDispatchResult(
            tick_at=tick_at,
            zones_examined=2,
            zones_dispatched=1,
            zones_skipped_manual=1,
            stores_skipped_closed=0,
            rule_no_reading=0,
            commands_recorded=3,
            commands_requeued=1,
            commands_skipped_existing=0,
            commands_record_failed=0,
            aircons_unreachable=0,
        )


def _router(**overrides) -> ScheduleJobRouter:
    return ScheduleJobRouter(
        fan_out_buckets_usecase=overrides.get("fan_out", _FanOutBucketsUsecase()),
        dispatch_zone_schedule_usecase=overrides.get("dispatch", _DispatchZoneScheduleUsecase()),
    )


@pytest.mark.asyncio
async def test_a_trigger_goes_to_fan_out_buckets() -> None:
    fan_out_buckets_usecase = _FanOutBucketsUsecase()
    trigger = ScheduleTriggerJob(tick_at=TICK, buckets=2)

    await _router(fan_out=fan_out_buckets_usecase).handle(trigger)

    assert fan_out_buckets_usecase.triggers == [trigger]


@pytest.mark.asyncio
async def test_a_bucket_job_goes_to_the_bucket_calculation() -> None:
    dispatch = _DispatchZoneScheduleUsecase()

    await _router(dispatch=dispatch).handle(ScheduleBucketJob(tick_at=TICK, buckets=2, k=1))

    assert dispatch.buckets == [(1, 2, TICK)]


@pytest.mark.asyncio
async def test_a_bucket_leaves_what_it_did_in_one_log_line(caplog) -> None:
    with caplog.at_level(logging.INFO):
        await _router().handle(ScheduleBucketJob(tick_at=TICK, buckets=2, k=1))

    (payload,) = [
        r._obs["payload"]
        for r in caplog.records
        if getattr(r, "_obs", {}).get("event") == "zone_schedule_tick_complete"
    ]
    assert (payload["k"], payload["buckets"], payload["tick_at"]) == (1, 2, TICK.isoformat())
    assert (payload["commands_recorded"], payload["commands_requeued"]) == (3, 1)


@pytest.mark.asyncio
async def test_another_kind_is_refused() -> None:
    # 모든 종류에 받는 곳이 있다. 모르는 하위 종류가 생기면 지우지 않고 남긴다.
    with pytest.raises(ScheduleJobNotHandled):
        await _router().handle(object())
