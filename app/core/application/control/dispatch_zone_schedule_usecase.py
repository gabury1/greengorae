"""application · Usecase — 5분 제어 계산: 존 시간표가 지금 정한 설정값으로 에어컨마다 명령을 만들어 DB 에 기록하고 제어 큐에 넣는다."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import batched
from typing import Callable
from uuid import UUID

from pydantic import BaseModel

from app.common.clock import to_kst, utc_now
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.store.store import Store
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.rule_judgement_state import RuleJudgementState
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.store_business_hours_service import StoreBusinessHoursService
from app.core.domain.services.zone.zone_schedule_rule_judgement_service import (
    ZoneScheduleRuleJudgementService,
)
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_temperature_service import ZoneTemperatureService
from app.core.ports.contracts.command import Command
from app.core.ports.contracts.control import ManualControlTargetView
from app.core.ports.contracts.control_job import ScheduledControlJob
from app.core.ports.contracts.zone import ZoneWithAirconsView
from app.core.domain.services.device.command_number_service import CommandNumberService
from app.core.ports.external.job_queue import JobQueue
from app.core.ports.queries.device_command_queries import DeviceCommandQueries
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.queries.zone_queries import ZoneQueries
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository
from app.core.ports.repositories.store_repository import Bucket, StoreRepository
from app.core.ports.repositories.zone_operation_mode_repository import ZoneOperationModeRepository

# 켜기는 언제나 냉방이다. 시간표에 모드 칸이 생기면 그 값으로 바뀐다.
_COOL = "COOL"

logger = logging.getLogger(__name__)

# 버킷의 매장을 몇 곳씩 묶어 처리하는가. 묶음 하나의 존 · 시간표 · 모드 · 실온 · 에어컨 상태를
# 종류마다 쿼리 한 번으로 읽어 메모리에 올리고, 명령을 정한 뒤 버린다. 나누지 않으면 매장이 많을 때
# `IN (...)` 하나에 id 가 수만 개 들어간다.
STORE_BATCH_SIZE = 200

# 제어 큐 메시지 하나에 넣는 명령 id 의 상한. id 하나가 JSON 으로 약 40바이트라 5,000개면 약 200KB 로,
# SQS 메시지 한도(256KB) 아래에 든다. 버킷 하나의 명령이 이보다 많을 때만 메시지를 나눈다.
SCHEDULED_COMMANDS_PER_MESSAGE = 5000


class ZoneScheduleDispatchResult(BaseModel):
    """버킷 하나를 처리한 결과 집계. 람다가 이 값을 그대로 로그에 남기고, 테스트도 이 값으로 확인한다.

    집계 칸에는 기본값을 두지 않는다. 칸 하나를 빠뜨리고 만들면 조용히 0 이 되는 대신
    생성할 때 오류가 나게 하려는 것이다.
    """

    tick_at: datetime  # 시간표를 판단한 기준 시각(틱 시각을 KST 로 바꾼 값)
    zones_examined: int  # 시간표를 물어본 존 — 제어 대상 매장의 제어 대상 존만
    zones_dispatched: int  # 설정값을 정한 존. 배정된 에어컨이 없으면 명령은 0개일 수 있다
    zones_skipped_manual: int  # 자동 운전이 아니라 건너뛴 존
    stores_skipped_closed: int  # 휴무일이라 건너뛴 매장. 존을 읽지 않으므로 매장 수로 센다
    rule_no_reading: int  # 규칙 항목인데 실온을 몰라 건너뛴 존
    commands_recorded: int  # 새로 기록해 제어 큐에 넣은 명령. 허브로 보내는 것은 제어 워커다
    commands_requeued: int  # 이번 틱 명령이 이미 있지만 아직 대기(PENDING)라 제어 큐에 다시 넣은 명령
    commands_skipped_existing: int  # 이번 틱 명령이 이미 나갔거나 더 나중 틱 명령이 있어 건너뛴 에어컨
    commands_record_failed: int  # DB 기록에 실패한 명령
    aircons_unreachable: int  # 명령을 보낼 수 없어 건너뛴 에어컨(허브 오프라인 · IR 노드 없음 등)

    @classmethod
    def empty(cls, tick_at: datetime) -> "ZoneScheduleDispatchResult":
        """모든 칸이 0 인 집계. `execute` 가 버킷을 처리하며 이 값의 칸을 하나씩 늘린다."""
        return cls(
            tick_at=tick_at,
            zones_examined=0,
            zones_dispatched=0,
            zones_skipped_manual=0,
            stores_skipped_closed=0,
            rule_no_reading=0,
            commands_recorded=0,
            commands_requeued=0,
            commands_skipped_existing=0,
            commands_record_failed=0,
            aircons_unreachable=0,
        )


class _ReadFailed(RuntimeError):
    """이 키는 조회에 실패했다. `_Read.get` 으로 그 값을 꺼내면 이 예외가 난다."""


class _Read[K, V]:
    """일괄 조회 한 번의 결과. 키(매장 · 존 · 에어컨 id)마다 값이 있거나, 그 키의 조회 오류가 있다.

    일괄 조회는 행 하나만 문제가 있어도 쿼리 전체가 실패한다. 그러면 키를 하나씩 다시 조회해서
    실패한 키에만 오류를 남긴다. 그 오류는 `get` 으로 값을 꺼낼 때 다시 나고, 꺼낸 쪽의
    `try/except` 가 그 매장이나 존 하나만 건너뛴다. 나머지 매장은 그대로 처리된다.
    """

    def __init__(self, values: dict[K, V], errors: dict[K, Exception]):
        self.values = values
        self.errors = errors

    @classmethod
    def of(
        cls, batch: Callable[[], dict[K, V]], keys: list[K], single: Callable[[K], V | None]
    ) -> "_Read[K, V]":
        """`keys` 를 `batch` 로 한 번에 조회한다. `keys` 가 비어 있으면 조회하지 않는다.

        `batch` 가 실패하면 `single` 로 키를 하나씩 다시 조회한다. `single` 이 `None` 을 돌려주면
        그 키는 값이 없는 것으로 본다(일괄 조회 결과에 그 키가 없을 때와 같다).
        """
        if not keys:
            return cls({}, {})
        try:
            return cls(batch(), {})
        except Exception:
            # 하나씩 다시 조회해 모두 성공하면 존 단위 오류 로그가 남지 않으므로, 일괄 조회가 실패한 사실은 여기서 남긴다.
            logger.warning("일괄 조회가 실패해 키를 하나씩 다시 조회한다: keys=%d", len(keys), exc_info=True)
        values: dict[K, V] = {}
        errors: dict[K, Exception] = {}
        for key in dict.fromkeys(keys):
            try:
                value = single(key)
            except Exception as error:
                errors[key] = error
                continue
            if value is not None:
                values[key] = value
        return cls(values, errors)

    def failed(self, key: K) -> bool:
        return key in self.errors

    def get(self, key: K, default: V | None = None) -> V | None:
        error = self.errors.get(key)
        if error is not None:
            raise _ReadFailed("이 키는 조회에 실패했다") from error
        return self.values.get(key, default)


@dataclass(frozen=True)
class _FiringZone:
    """이번 틱에 명령을 만들 존 하나. 자동 운전 중이고, 지금 시간표 항목이 자동제어 중지(`MANUAL`)가 아니다."""

    store_id: UUID
    view: ZoneWithAirconsView
    run: ZoneSchedule | None  # 지금 적용 중인 시간표 항목. 없으면 끄기다


@dataclass(frozen=True)
class _Planned:
    """명령 내용까지 정해져 DB 기록만 남은 에어컨 한 대."""

    store_id: UUID
    zone_id: UUID
    aircon_id: UUID
    target: ManualControlTargetView
    setpoint_c: int | None
    payload: dict


class DispatchZoneScheduleUsecase:
    """5분 제어의 계산 단계. 존마다 시간표가 지금 정한 설정값을 찾아, 그 존의 에어컨마다 명령을
    만들어 DB 에 기록하고 제어 큐에 넣는다.

    허브에 명령을 보내지는 않는다. 보내는 것은 제어 큐를 받는 제어 워커다.
    """

    def __init__(
        self,
        *,
        store_repository: StoreRepository,
        zone_queries: ZoneQueries,
        zone_operation_mode_repository: ZoneOperationModeRepository,
        zone_mode_service: ZoneModeService,
        zone_schedule_service: ZoneScheduleService,
        device_command_queries: DeviceCommandQueries,
        device_command_repository: DeviceCommandRepository,
        store_queries: StoreQueries,
        zone_temperature_service: ZoneTemperatureService,
        zone_schedule_rule_judgement_service: ZoneScheduleRuleJudgementService,
        store_business_hours_service: StoreBusinessHoursService,
        command_number_service: CommandNumberService,
        job_queue: JobQueue,
        period: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store_repository = store_repository
        self.zone_queries = zone_queries
        self.zone_operation_mode_repository = zone_operation_mode_repository
        self.zone_mode_service = zone_mode_service
        self.zone_schedule_service = zone_schedule_service
        self.device_command_queries = device_command_queries
        self.device_command_repository = device_command_repository
        # 규칙 항목의 실온 계산에 쓴다. 존 목록 화면(`ListZonesUsecase`)과 같은 인스턴스를 써야
        # 화면에 보이는 실온과 제어에 쓰는 실온이 같다.
        self.store_queries = store_queries
        self.zone_temperature_service = zone_temperature_service
        self.zone_schedule_rule_judgement_service = zone_schedule_rule_judgement_service
        self.store_business_hours_service = store_business_hours_service
        # 명령을 기록하기 전에 허브별 명령 번호를 받는다. 제어 워커는 기록된 번호를 그대로 보낸다.
        self.command_number_service = command_number_service
        # 기록한 명령의 id 를 넣는 제어 큐.
        self.job_queue = job_queue
        self.period = period
        self.clock = clock

    async def execute(self, *, k: int, buckets: int, tick_at: datetime) -> ZoneScheduleDispatchResult:
        """버킷 하나를 처리한다. 이 버킷에 속한 매장들의 명령을 만들어 DB 에 기록하고, 명령 id 를 제어 큐에 넣는다.

        틱 하나는 매장 전체를 `buckets` 개로 나눠 처리하고, 이 메서드는 그중 `k` 번째를 맡는다.

        1. 늦게 도착한 버킷은 버린다. 틱 시각에서 `period`(한 주기) 넘게 지났으면 다음 틱이 이미 시작됐다.
        2. 이 버킷의 제어 대상 매장을 `StoreRepository` 에서 읽는다. 읽지 못하면 아무것도 하지 않는다.
        3. 매장을 `STORE_BATCH_SIZE` 곳씩 묶고, 묶음마다 오늘 휴무인 매장을 뺀다.
        4. 존 · 시간표 항목 · 운전 모드를 읽어 명령을 만들 존을 고른다. 자동 운전이 아니거나
           지금 항목이 자동제어 중지(`MANUAL`)인 존은 끄기 명령도 보내지 않는다.
        5. 실온 · 명령 경로를 읽어 에어컨마다 명령 내용을 정한다. 규칙 항목은 규칙 판정 서비스가
           설정값을 정한다. 명령을 보낼 수 없는 에어컨(허브 오프라인 등)은 뺀다.
        6. 묶음의 명령을 `DeviceCommandRepository` 에 기록한다. 이번 틱 명령이 이미 있으면 새로 만들지 않는다.
        7. 모든 묶음을 기록한 뒤에 명령 id 를 제어 큐에 넣는다.

        매장 하나나 존 하나에서 오류가 나도 나머지는 계속 처리한다. 버킷 처리가 멈추면 그 버킷의
        다른 매장들이 이번 틱 명령을 받지 못한다.

        Args:
            k: 이 버킷의 번호. `0 ≤ k < buckets`.
            buckets: 매장 전체를 나눈 버킷 수.
            tick_at: 틱 신호에 담겨 온 틱 시각(UTC). 명령과 제어 큐 메시지에 이 값을 그대로 남긴다.

        Returns:
            이 버킷의 처리 결과 집계. 명령이 하나도 없는 버킷도 정상이다. 결과의 `tick_at` 은 틱 시각을 KST 로 바꾼 값이다.

        Raises:
            제어 큐에 넣지 못하면 그 예외. 명령은 이미 DB 에 기록돼 있어서, 버킷이 다시 오면 대기 중인 명령을 다시 넣는다.
        """

        # 현재 시각은 한 번만 읽는다. 매장마다 읽으면 한 버킷 안에서 서로 다른 시각을 쓰게 된다.
        # 시간표는 틱 시각을 KST 로 바꿔(`tick_kst`) 판단한다. 같은 틱 신호가 두 번 와도 같은 시간표 항목을
        # 고르기 위해서다. 운전 모드 · 실온 · 명령 생성 시각은 실제 처리 시각(`now`)을 쓴다.
        now = self.clock()
        tick_kst = to_kst(tick_at)
        result = ZoneScheduleDispatchResult.empty(tick_kst)

        # 1 다음 틱이 이미 시작됐으면 이 버킷의 명령은 쓸모가 없다.
        age = now - tick_at
        if age > self.period:
            logger.warning(
                "schedule bucket stale: tick_at=%s k=%s age=%s",
                tick_at.isoformat(),
                k,
                age,
                extra={
                    "_obs": {
                        "event": "schedule_bucket_stale",
                        "log_group": "control",
                        "payload": {
                            "tick_at": tick_at.isoformat(),
                            "k": k,
                            "buckets": buckets,
                            "age_seconds": age.total_seconds(),
                        },
                    }
                },
            )
            return result

        # 2 목록 조회가 실패하면 이 버킷은 아무것도 하지 않는다.
        try:
            stores = self.store_repository.find_all(bucket=Bucket(k=k, buckets=buckets))
        except Exception:
            self._observe_failure("list_stores", now)
            return result

        command_ids: list[UUID] = []
        for batch in batched(stores, STORE_BATCH_SIZE):
            # 3 휴무인 매장은 존도 읽지 않는다.
            open_stores = self._open_stores(batch, tick_kst, now, result)

            # 4 명령을 만들 존을 여기서 한 번만 고른다. 5 는 고른 존의 실온 · 명령 경로만 읽는다.
            firing = self._firing_zones(open_stores, tick_kst, now, result)

            # 5 아직 DB 에 쓰지 않는다. 기록할 목록만 만든다.
            planned = self._plan_commands(firing, now, result)

            # 6 묶음마다 기록한다. 기록한 명령 id 는 7 까지 모아 둔다.
            command_ids.extend(self._record(planned, tick_at, now, result))

        # 7 메시지에는 id 만 들어 있어서 제어 워커가 DB 에서 명령을 읽는다.
        for part, ids in enumerate(batched(command_ids, SCHEDULED_COMMANDS_PER_MESSAGE)):
            await self.job_queue.enqueue(
                ScheduledControlJob(tick_at=tick_at, k=k, part=part, command_ids=list(ids))
            )

        return result

    def _open_stores(
        self, stores: tuple[Store, ...], tick_kst: datetime, now: datetime, result: ZoneScheduleDispatchResult
    ) -> list[Store]:
        """제어 대상 매장 중 오늘 영업하는 매장만 남긴다. 영업시간이 비어 있는 매장은 휴무로 보지 않는다.

        휴무 판단에서 오류가 난 매장은 그 매장만 빠진다.
        """
        on_date = tick_kst.date()
        open_stores: list[Store] = []
        for store in stores:
            if not store.is_controllable():
                continue
            try:
                closed = self.store_business_hours_service.is_closed_on(store.business_hours, on_date)
            except Exception:
                self._observe_failure("business_hours", now, store_id=str(store.id))
                continue
            if closed:
                result.stores_skipped_closed += 1
                self._observe(
                    "zone_schedule_dispatch_store_closed",
                    "매장이 쉬는 날이라 그 매장의 존을 건너뛴다 — 아무것도 안 쏜다",
                    store_id=str(store.id),
                    on_date=on_date.isoformat(),
                )
                continue
            open_stores.append(store)
        return open_stores

    def _firing_zones(
        self, stores: list[Store], tick_kst: datetime, now: datetime, result: ZoneScheduleDispatchResult
    ) -> list[_FiringZone]:
        """매장들의 제어 대상 존 가운데 이번 틱에 명령을 만들 존을 고른다.

        존 · 시간표 항목 · 운전 모드를 종류마다 쿼리 한 번씩으로 읽는다. 시간표 항목을 읽지 못한 존은
        운전 모드도 읽지 않는다. 조회에 실패한 매장이나 존은 그것만 빠진다.
        """
        store_ids = [store.id for store in stores]
        zones = _Read.of(
            lambda: self.zone_queries.find_zones_with_aircons_for_stores(store_ids),
            store_ids,
            self.zone_queries.find_zones_with_aircons,
        )
        # 제어 대상 존. 존 조회에 실패한 매장은 여기서 빠지므로 아래 조회에서도 제외된다.
        store_of_zone = {
            view.zone.id: store_id
            for store_id in store_ids
            for view in zones.values.get(store_id, [])
            if view.zone.is_controllable()
        }
        zone_store_ids = list(dict.fromkeys(store_of_zone.values()))
        runs = _Read.of(
            lambda: self.zone_schedule_service.runs_of(
                store_ids=zone_store_ids, iso_weekday=tick_kst.isoweekday(), at=tick_kst.time()
            ),
            list(store_of_zone),
            lambda zone_id: self.zone_schedule_service.run_of(
                store_id=store_of_zone[zone_id],
                zone_id=zone_id,
                iso_weekday=tick_kst.isoweekday(),
                at=tick_kst.time(),
            ),
        )
        zone_ids = [zone_id for zone_id in store_of_zone if not runs.failed(zone_id)]
        modes = _Read.of(
            lambda: self.zone_operation_mode_repository.find_effective_for_zones(zone_ids=zone_ids, now=now),
            zone_ids,
            lambda zone_id: self.zone_operation_mode_repository.find_effective(zone_id=zone_id, now=now),
        )

        firing: list[_FiringZone] = []
        for store_id in store_ids:
            # `get` 이 던진 예외 안에서 로그를 남겨야 낱개 조회의 원인 예외가 함께 남는다.
            try:
                zone_views = zones.get(store_id, [])
            except Exception:
                self._observe_failure("list_zones", now, store_id=str(store_id))
                continue
            for view in zone_views:
                zone = view.zone
                if not zone.is_controllable():
                    continue
                result.zones_examined += 1
                try:
                    # 요일마다 00:00 항목이 있어서 보통은 늘 있다.
                    run = runs.get(zone.id)
                    if run is None:
                        self._observe(
                            "zone_schedule_dispatch_run_missing",
                            "지금을 지배하는 전환점이 없다 — 그 요일에 고를 것이 하나도 없다",
                            store_id=str(store_id),
                            zone_id=str(zone.id),
                            iso_weekday=tick_kst.isoweekday(),
                        )
                    # 모드 지시가 없으면 자동이다.
                    effective = modes.get(zone.id)
                    mode = self.zone_mode_service.resolve_mode(
                        [effective] if effective is not None else [], now
                    )
                    if mode is not OperationMode.AUTO:
                        result.zones_skipped_manual += 1
                        self._observe(
                            "zone_schedule_dispatch_skipped",
                            "자동 운영이 아니라 건너뛴다",
                            store_id=str(store_id),
                            zone_id=str(zone.id),
                            mode=mode.value,
                        )
                        continue
                    # 자동제어 중지 항목은 값이 비어 있어서(`setpoint_c` · `rule` 둘 다 없다) 여기서 막지 않으면
                    # 끄기로 읽고 5분마다 끄기 명령을 보낸다.
                    if run is not None and run.kind is ScheduleKind.MANUAL:
                        self._observe(
                            "zone_schedule_dispatch_manual_run",
                            "자동제어를 멈춘 구간이라 건너뛴다 — 아무것도 안 쏜다",
                            store_id=str(store_id),
                            zone_id=str(zone.id),
                        )
                        continue
                except Exception:
                    self._observe_failure("zone_cycle", now, store_id=str(store_id), zone_id=str(zone.id))
                    continue
                firing.append(_FiringZone(store_id=store_id, view=view, run=run))
        return firing

    def _plan_commands(
        self, firing: list[_FiringZone], now: datetime, result: ZoneScheduleDispatchResult
    ) -> list[_Planned]:
        """고른 존의 에어컨마다 보낼 명령 내용을 정한다. DB 에 기록하지는 않고, 기록할 목록을 돌려준다.

        실온 계산용 상태는 규칙 항목인 존이 있는 매장만, 명령 경로(허브 · IR 노드)는 고른 존의
        에어컨만 읽는다. 둘 다 포트가 문자열 id 를 받으므로, 읽은 결과의 키를 `UUID` 로 바꿔 둔다.

        - 설정값: 규칙 항목이면 존 실온으로 규칙을 판단한다. 실온을 모르면 건너뛰고, 어느 조건에도
          맞지 않으면 끄기다. 일반 항목이면 그 항목의 온도이고, 온도가 비어 있으면 끄기다.
        - 존의 에어컨마다 같은 설정값으로 명령을 정한다. 명령을 보낼 수 없는 에어컨은 로그만 남기고 뺀다.
        - 존 하나에서 오류가 나면 그 존의 남은 에어컨을 건너뛴다. 이미 정한 에어컨의 명령은 남는다.
        """
        rule_store_ids = list(
            dict.fromkeys(
                zone.store_id
                for zone in firing
                if zone.run is not None and zone.run.kind is ScheduleKind.RULE
            )
        )
        snapshots = _Read.of(
            lambda: {
                UUID(store_id): rows
                for store_id, rows in self.store_queries.list_store_aircon_snapshots_for_stores(
                    [str(store_id) for store_id in rule_store_ids]
                ).items()
            },
            rule_store_ids,
            lambda store_id: self.store_queries.list_store_aircon_snapshots(str(store_id)),
        )
        store_of_aircon = {aircon.id: zone.store_id for zone in firing for aircon in zone.view.aircons}
        aircon_ids = list(store_of_aircon)
        targets = _Read.of(
            lambda: {
                UUID(aircon_id): target
                for aircon_id, target in self.device_command_queries.get_manual_control_targets(
                    [str(store_id) for store_id in dict.fromkeys(store_of_aircon.values())],
                    [str(aircon_id) for aircon_id in aircon_ids],
                ).items()
            },
            aircon_ids,
            lambda aircon_id: self.device_command_queries.get_manual_control_target(
                str(store_of_aircon[aircon_id]), str(aircon_id)
            ),
        )

        planned: list[_Planned] = []
        # 매장의 존별 실온. 그 매장에서 규칙 항목인 존을 처음 만날 때 한 번 계산한다.
        temperatures_of_store: dict[UUID, dict[UUID, float]] = {}
        for firing_zone in firing:
            store_id = firing_zone.store_id
            zone = firing_zone.view.zone
            run = firing_zone.run
            try:
                if run is not None and run.kind is ScheduleKind.RULE:
                    if store_id not in temperatures_of_store:
                        temperatures_of_store[store_id] = self.zone_temperature_service.temperatures_by_zone(
                            snapshots.get(store_id, []), now
                        )
                    temperature_c = temperatures_of_store[store_id].get(zone.id)
                    judgement = self.zone_schedule_rule_judgement_service.judge(run.rule, temperature_c)
                    if judgement.state is RuleJudgementState.NO_READING:
                        result.rule_no_reading += 1
                        # 집계 숫자로는 어느 존의 센서가 비었는지 알 수 없어서 존마다 로그를 남긴다.
                        self._observe(
                            "zone_rule_no_reading",
                            "실온을 몰라 규칙을 판정할 수 없다 — 아무것도 안 쏜다",
                            store_id=str(store_id),
                            zone_id=str(zone.id),
                        )
                        continue
                    if judgement.state is RuleJudgementState.IDLE:
                        # 어느 조건에도 맞지 않으면 끈다. 규칙은 「이럴 때만 켠다」는 뜻이다.
                        setpoint_c = None
                        self._observe(
                            "zone_rule_idle",
                            "어느 조건에도 안 걸려 꺼짐을 쏜다",
                            store_id=str(store_id),
                            zone_id=str(zone.id),
                            temperature_c=temperature_c,
                        )
                    else:
                        setpoint_c = judgement.setpoint_c
                        self._observe(
                            "zone_rule_fired",
                            "규칙 조건이 걸려 값을 다시 쏜다",
                            store_id=str(store_id),
                            zone_id=str(zone.id),
                            temperature_c=temperature_c,
                            rule_id=judgement.rule_id,
                            setpoint_c=setpoint_c,
                        )
                else:
                    setpoint_c = run.setpoint_c if run is not None else None

                result.zones_dispatched += 1
                for aircon in firing_zone.view.aircons:
                    target = targets.get(aircon.id)
                    why = DeviceCommand.why_unreachable(
                        aircon_found=target is not None,
                        aircon_status=target.aircon_status if target else None,
                        ir_node_status=target.ir_node_status if target else None,
                        hub_status=target.hub_status if target else None,
                    )
                    if why is not None:
                        result.aircons_unreachable += 1
                        # 로그를 꼭 남긴다. 시간표대로 동작하지 않은 에어컨은 사장님이 곧 문의할 수 있다.
                        self._observe(
                            "zone_schedule_dispatch_unreachable",
                            "시간표를 내보낼 대상이 아니다",
                            store_id=str(store_id),
                            zone_id=str(zone.id),
                            aircon_id=str(aircon.id),
                            reason=why.value,
                        )
                        continue
                    # 끌 때는 전원만 끈다. 켤 때는 냉방 모드를 함께 보낸다. 모드를 빼면 펌웨어가 기존 모드를
                    # 유지해서, 리모컨으로 송풍을 켜 둔 에어컨은 온도만 바뀌고 계속 송풍으로 돈다.
                    is_on = setpoint_c is not None
                    wire_command = Command.build_ir_command(
                        target.ir_node_mac,
                        power=is_on,
                        temp=setpoint_c,
                        mode=_COOL if is_on else None,
                    )
                    planned.append(
                        _Planned(
                            store_id=store_id,
                            zone_id=zone.id,
                            aircon_id=aircon.id,
                            target=target,
                            setpoint_c=setpoint_c,
                            payload=wire_command.payload,
                        )
                    )
            except Exception:
                self._observe_failure("zone_cycle", now, store_id=str(store_id), zone_id=str(zone.id))
        return planned

    def _record(
        self, planned: list[_Planned], tick_at: datetime, now: datetime, result: ZoneScheduleDispatchResult
    ) -> list[UUID]:
        """매장 묶음 하나의 명령을 DB 에 기록하고, 제어 큐에 넣을 명령 id 를 돌려준다.

        같은 버킷이 두 번 처리돼도 명령이 두 번 생기지 않게, 먼저 에어컨마다 이번 틱 이후의 자동 명령을 조회한다.

        - 이번 틱 명령이 있고 아직 대기(PENDING)면 새로 만들지 않고 그 id 를 다시 넣는다. 앞선 처리가
          기록만 하고 큐에 넣기 전에 끊겼을 수 있다.
        - 이번 틱 명령이 이미 나갔거나 더 나중 틱 명령이 있으면 건너뛴다.
        - 나머지 에어컨만 허브별 명령 번호를 받아 새 명령을 만든다.

        기존 명령 조회가 실패하면 이 묶음은 기록하지 않는다. 조회 없이 기록하면 중복을 막을 수 없다.
        한꺼번에 기록하다 실패하면 한 건씩 다시 기록해서, 실패를 그 명령 하나로 줄인다.
        """
        if not planned:
            return []
        try:
            existing = self.device_command_repository.find_scheduled_since(
                aircon_ids=[plan.aircon_id for plan in planned], tick_at=tick_at
            )
        except Exception:
            self._observe_failure("scheduled_commands", now)
            return []
        existing_by_aircon: dict[UUID, list[DeviceCommand]] = {}
        for command in existing:
            existing_by_aircon.setdefault(command.aircon_id, []).append(command)

        command_ids: list[UUID] = []
        fresh: list[tuple[_Planned, DeviceCommand]] = []
        for plan in planned:
            recorded = existing_by_aircon.get(plan.aircon_id, [])
            if recorded:
                # 더 나중 틱이 이미 이 에어컨의 명령을 만들었으면, 이번 틱의 대기 명령도 다시 넣지 않는다.
                newer = any(command.tick_at > tick_at for command in recorded)
                waiting = [] if newer else [command for command in recorded if command.is_pending()]
                if waiting:
                    command_ids.extend(command.id for command in waiting)
                    result.commands_requeued += len(waiting)
                else:
                    result.commands_skipped_existing += 1
                continue
            fresh.append(
                (
                    plan,
                    DeviceCommand.issue(
                        command_type=CommandType.IR_SEND,
                        payload=plan.payload,
                        source=CommandSource.AUTO,
                        now=now,
                        aircon_id=UUID(plan.target.aircon_id),
                        node_id=UUID(plan.target.ir_node_id),
                        hub_id=UUID(plan.target.hub_id),
                        store_id=plan.store_id,
                        cmd_id=self.command_number_service.next(hub_mac=plan.target.hub_mac),
                        hub_mac=plan.target.hub_mac,
                        tick_at=tick_at,
                    ),
                )
            )
        try:
            created = {
                command.id: command
                for command in self.device_command_repository.create_many([command for _, command in fresh])
            }
        except Exception:
            logger.warning(
                "명령을 한꺼번에 기록하다 실패해 한 건씩 다시 기록한다: commands=%d",
                len(fresh),
                exc_info=True,
            )
            created = {}
            for plan, command in fresh:
                try:
                    created[command.id] = self.device_command_repository.create(command)
                except Exception:
                    result.commands_record_failed += 1
                    self._observe_failure(
                        "record",
                        now,
                        store_id=str(plan.store_id),
                        zone_id=str(plan.zone_id),
                        aircon_id=str(plan.aircon_id),
                    )

        for plan, command in fresh:
            if command.id not in created:
                continue
            command_ids.append(command.id)
            result.commands_recorded += 1
            self._observe(
                "zone_schedule_dispatch",
                "존 시간표가 정한 지금 설정값을 기록한다",
                store_id=str(plan.store_id),
                zone_id=str(plan.zone_id),
                aircon_id=str(plan.aircon_id),
                command_id=str(command.id),
                setpoint_c=plan.setpoint_c,
            )
        return command_ids

    def _observe_failure(self, phase: str, now: datetime, **payload) -> None:
        """처리 중 한 단계가 실패했다는 로그를 남긴다. 버킷 처리는 계속한다. `phase` 는 실패한 단계 이름이다."""
        logger.exception(
            "존 시간표 틱의 한 갈래가 실패했다",
            extra={
                "_obs": {
                    "event": "zone_schedule_dispatch_failed",
                    "log_group": "control",
                    "payload": {"tick_at": now.isoformat(), "phase": phase, **payload},
                }
            },
        )

    @staticmethod
    def _observe(event: str, message: str, **payload) -> None:
        """제어 로그(`log_group=control`)를 같은 형식으로 남긴다."""
        logger.info(message, extra={"_obs": {"event": event, "log_group": "control", "payload": payload}})
