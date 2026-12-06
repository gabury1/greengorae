"""스케줄러 조립 — 큐 셋 · 저장소 · 서비스 · usecase · 작업 라우터 · consumer 를 잇는다.

`build_router` 는 작업 라우터까지, `build` 는 그 라우터에 consumer 루프를 붙인다. 람다
(`lambda_handler.py`)는 꺼내기를 SQS 이벤트 소스 매핑이 하므로 라우터만 받는다.

앱의 조립기(container)를 거치지 않는다. 스케줄러는 버킷 계산에 드는 저장소 · 서비스와 큐 셋만
쓰므로 앱의 객체 그래프를 통째로 올릴 까닭이 없다. 발행기는 없다 — 보내는 것은 제어 워커다.
저장소 · 서비스의 생성 인자는 앱 조립과 같다.
"""

from datetime import timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.common.tracing import instrument_engine
from app.core.adapters.outbound.cache.in_memory_cache import InMemoryCache
from app.core.adapters.outbound.cache.valkey_cache import ValkeyCache
from app.core.adapters.outbound.persistence.queries.postgres_device_command_queries import (
    PostgresDeviceCommandQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.queries.postgres_zone_queries import PostgresZoneQueries
from app.core.adapters.outbound.device_command_store import build_device_command_repository
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_operation_mode_repository import (
    PostgresZoneOperationModeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.application.control.dispatch_zone_schedule_usecase import DispatchZoneScheduleUsecase
from app.core.application.control.fan_out_buckets_usecase import FanOutBucketsUsecase
from app.core.domain.services.device.command_number_service import CommandNumberService
from app.core.domain.services.store_business_hours_service import StoreBusinessHoursService
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.domain.services.zone.zone_schedule_rule_judgement_service import (
    ZoneScheduleRuleJudgementService,
)
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_temperature_service import ZoneTemperatureService
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.scheduler.consumer import ScheduleJobConsumer
from app.entrypoints.scheduler.forecast import wrap_auto_queue
from app.entrypoints.scheduler.router import ScheduleJobRouter


def build(
    settings: Settings,
    *,
    schedule_trigger: MessageQueue,
    schedule_bucket: MessageQueue,
    auto_command: MessageQueue,
) -> ScheduleJobConsumer:
    """스케줄러 한 벌을 조립한다. DB 에는 아직 붙지 않는다(엔진은 첫 쿼리 때 연결한다).

    Args:
        settings: 프로세스 설정.
        schedule_trigger: 계산 시작 신호 큐. 운영은 `SqsMessageQueue`, 테스트는 `FakeMessageQueue`.
        schedule_bucket: 버킷 작업 큐.
        auto_command: 자동 명령 큐. 버킷 하나가 기록한 명령 id 를 묶어 넣는다.
    """
    router = build_router(settings, schedule_bucket=schedule_bucket, auto_command=auto_command)
    return ScheduleJobConsumer(
        schedule_trigger=schedule_trigger,
        schedule_bucket=schedule_bucket,
        handle=router.handle,
        receive_max=settings.scheduler_receive_max,
        wait_seconds=settings.scheduler_wait_seconds,
    )


def build_router(
    settings: Settings,
    *,
    schedule_bucket: MessageQueue,
    auto_command: MessageQueue,
) -> ScheduleJobRouter:
    """작업 라우터까지 조립한다. DB 에는 아직 붙지 않는다(엔진은 첫 쿼리 때 연결한다).

    Args:
        settings: 프로세스 설정.
        schedule_bucket: 버킷 작업 큐. 계산 시작 신호를 펼친 작업을 넣는다.
        auto_command: 자동 명령 큐. 버킷 하나가 기록한 명령 id 를 묶어 넣는다.
    """
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    instrument_engine(engine)  # 꺼져 있으면 아무것도 안 한다
    session_factory = sessionmaker(engine)
    # 한 주기가 지난 신호 · 버킷은 다음 신호가 이미 와 있다.
    period = timedelta(seconds=settings.zone_schedule_tick_seconds)

    device_command_repo = build_device_command_repository(settings, session_factory)
    device_command_log_repo = PostgresDeviceCommandRepository(
        session_factory,
        command_ttl_seconds=settings.command_ttl_seconds,
    )
    # 앱과 같은 캐시를 써야 허브별 번호가 겹치지 않는다. 주소가 없으면(로컬) 프로세스 안 캐시다.
    cache = ValkeyCache.from_url(settings.cache_url) if settings.cache_url else InMemoryCache()
    dispatch_zone_schedule_usecase = DispatchZoneScheduleUsecase(
        store_repository=PostgresStoreRepository(session_factory),
        zone_queries=PostgresZoneQueries(session_factory),
        zone_operation_mode_repository=PostgresZoneOperationModeRepository(session_factory),
        zone_mode_service=ZoneModeService(),
        zone_schedule_service=ZoneScheduleService(PostgresZoneScheduleRepository(session_factory)),
        device_command_queries=PostgresDeviceCommandQueries(session_factory),
        device_command_repository=device_command_repo,
        store_queries=PostgresStoreQueries(
            session_factory,
            device_offline_threshold_seconds=settings.device_offline_threshold_seconds,
            hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
        ),
        zone_temperature_service=ZoneTemperatureService(),
        zone_schedule_rule_judgement_service=ZoneScheduleRuleJudgementService(),
        store_business_hours_service=StoreBusinessHoursService(),
        command_number_service=CommandNumberService(
            cache=cache, device_command_log_repository=device_command_log_repo
        ),
        job_queue=wrap_auto_queue(SqsJobQueue(auto_command=auto_command), device_command_repo),
        period=period,
    )
    fan_out_buckets_usecase = FanOutBucketsUsecase(
        SqsJobQueue(schedule_bucket=schedule_bucket), max_age=period
    )
    return ScheduleJobRouter(
        fan_out_buckets_usecase=fan_out_buckets_usecase,
        dispatch_zone_schedule_usecase=dispatch_zone_schedule_usecase,
    )
