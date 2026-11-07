"""application · Usecase — 존 시간표가 그 틱에 내린 설정값을 에어컨마다 명령으로 기록해 자동 큐에 싣는다."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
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

# 틱이 매장을 몇 곳씩 묶어 읽는가. 묶음 하나의 존 · 시간표 · 리딩 · 발사 대상을 메모리에 올려
# 판정하고 버린다 — 전 매장을 한 번에 읽으면 `IN` 하나에 수만 개가 실린다.
STORE_BATCH_SIZE = 200

# 자동 큐 한 통에 싣는 명령 id 의 상한. id 하나가 JSON 으로 약 40바이트라 5,000개면 약 200KB 로,
# SQS 한 통 한도(256KB) 아래에 든다. 버킷 하나의 명령이 이보다 많을 때만 조각으로 나눈다.
SCHEDULED_COMMANDS_PER_MESSAGE = 5000


class ZoneScheduleDispatchResult(BaseModel):
    """틱 한 번이 무엇을 했는지 — 어댑터가 그대로 로그에 싣고, 테스트가 그대로 잰다.

    세는 칸에는 기본값을 두지 않는다. 한 칸을 빠뜨린 채 만들면 조용히 0이 되지 않고
    생성에서 터져야 한다.
    """

    tick_at: datetime  # 시간표를 읽은 시각(매장 벽시계 KST)
    zones_examined: int  # 시간표를 물어본 존 — 제어 대상 매장의 제어 대상 존만
    zones_dispatched: int  # 값을 다시 쏜 존. 배정 에어컨이 없으면 명령은 0일 수 있다
    zones_skipped_manual: int  # 수동 모드라 건너뛴 존
    stores_skipped_closed: int  # 쉬는 날이라 건너뛴 매장. 존 목록을 안 읽어 존으로는 못 센다
    rule_no_reading: int  # 규칙 구간인데 실온을 몰라 건너뛴 존
    commands_recorded: int  # 새로 기록해 자동 큐에 실은 명령. 보내는 것은 제어 워커다
    commands_requeued: int  # 같은 틱에 이미 기록됐지만 아직 대기라 자동 큐에 다시 실은 명령
    commands_skipped_existing: int  # 같은 틱 명령이 이미 나갔거나 더 새 틱 명령이 있어 넣지 않은 에어컨
    commands_record_failed: int  # 기록하다 터져 빠진 명령
    aircons_unreachable: int  # 쏠 대상이 아니라 건너뛴 에어컨(허브 오프라인·IR 노드 없음 등)


class _ReadFailed(RuntimeError):
    """그 키를 읽다 터졌다 — 그 값을 쓰려는 자리마다 이 예외로 다시 터진다."""


class _Read:
    """묶음 읽기 하나의 결과 — 키마다 값, 또는 그 키를 읽다 난 실패.

    묶음 읽기는 행 하나만 나빠도 통째로 터진다. 그때는 그 묶음만 키마다 따로 다시 읽어
    실패를 그 키에만 매단다 — 따로 읽던 때처럼 실패가 그 값을 쓰는 매장 · 존 하나에서 그친다.
    실패는 값을 꺼내는 자리에서 다시 나서, 관측 이벤트(`phase` · 매장 · 존)와 건너뛰는 범위가
    따로 읽던 때와 같다.
    """

    def __init__(self, values: dict, errors: dict):
        self.values = values
        self.errors = errors

    def failed(self, key) -> bool:
        return key in self.errors

    @classmethod
    def of(cls, batch: Callable[[], dict], keys: list, single: Callable[[object], object]) -> "_Read":
        """`keys` 를 묶음으로 읽는다. 비면 읽지 않는다 — 쓸 데가 없는 왕복이다.

        묶음이 터지면 `single` 로 키마다 다시 읽는다. `single` 이 `None` 을 내면 그 키는
        없다 — 묶음 읽기가 그 키를 안 싣는 것과 같다.
        """
        if not keys:
            return cls({}, {})
        try:
            return cls(batch(), {})
        except Exception:
            # 키마다 다시 읽어 다 성공하면 존 단위 실패가 안 남는다 — 묶음이 터진 것은 여기서 남긴다.
            logger.warning("묶음 읽기가 터져 키마다 따로 다시 읽는다: keys=%d", len(keys), exc_info=True)
        values: dict = {}
        errors: dict = {}
        for key in dict.fromkeys(keys):
            try:
                value = single(key)
            except Exception as error:
                errors[key] = error
                continue
            if value is not None:
                values[key] = value
        return cls(values, errors)

    def get(self, key, default=None):
        error = self.errors.get(key)
        if error is not None:
            raise _ReadFailed("그 키를 읽다 터졌다") from error
        return self.values.get(key, default)


@dataclass(frozen=True)
class _BatchReads:
    """매장 한 묶음의 판정 재료."""

    zones: _Read  # 매장 → 존 + 배정 에어컨
    runs: _Read  # 존 → 지금 구간을 여는 전환점
    modes: _Read  # 존 → 효력 있는 모드 지시
    snapshots: _Read  # 매장(str) → 에어컨 스냅숏
    targets: _Read  # 에어컨(str) → 발사 대상


class _Tally:
    """틱 한 번이 센 것. 묶음마다 이어서 센다."""

    def __init__(self) -> None:
        self.zones_examined = 0
        self.zones_dispatched = 0
        self.zones_skipped_manual = 0
        self.stores_skipped_closed = 0
        self.rule_no_reading = 0
        self.commands_recorded = 0
        self.commands_requeued = 0
        self.commands_skipped_existing = 0
        self.commands_record_failed = 0
        self.aircons_unreachable = 0

    def result(self, tick_at: datetime) -> ZoneScheduleDispatchResult:
        return ZoneScheduleDispatchResult(
            tick_at=tick_at,
            zones_examined=self.zones_examined,
            zones_dispatched=self.zones_dispatched,
            zones_skipped_manual=self.zones_skipped_manual,
            stores_skipped_closed=self.stores_skipped_closed,
            rule_no_reading=self.rule_no_reading,
            commands_recorded=self.commands_recorded,
            commands_requeued=self.commands_requeued,
            commands_skipped_existing=self.commands_skipped_existing,
            commands_record_failed=self.commands_record_failed,
            aircons_unreachable=self.aircons_unreachable,
        )


@dataclass(frozen=True)
class _Planned:
    """판정이 끝나 기록만 남은 에어컨 한 대."""

    store_id: UUID
    zone_id: UUID
    aircon_id: UUID
    target: ManualControlTargetView
    setpoint_c: int | None
    payload: dict


class DispatchZoneScheduleUsecase:
    """시간표가 그 틱에 내린 설정값을 존마다 찾아, 배정 에어컨마다 명령을 기록하고 자동 큐에 싣는다.

    브로커를 모른다. 기록한 명령을 허브로 보내는 것은 자동 큐 뒤의 제어 워커다.
    """

    def __init__(
        self,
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
        clock: Callable[[], datetime] = utc_now,
        *,
        command_number_service: CommandNumberService,
        job_queue: JobQueue,
        period: timedelta,
    ):
        self.store_repository = store_repository
        self.zone_queries = zone_queries
        self.zone_operation_mode_repository = zone_operation_mode_repository
        self.zone_mode_service = zone_mode_service
        self.zone_schedule_service = zone_schedule_service
        self.device_command_queries = device_command_queries
        self.device_command_repository = device_command_repository
        # 행을 넣기 전에 허브별 번호를 받는다. 제어 워커는 행의 번호 그대로 보낸다.
        self.command_number_service = command_number_service
        # 기록한 명령의 id 를 묶어 넣는 자동 큐.
        self.job_queue = job_queue
        # 규칙 판정 재료. 존 목록(`ListZonesUsecase`)과 같은 인스턴스를 써야 화면과 실제가 안 갈린다.
        self.store_queries = store_queries
        self.zone_temperature_service = zone_temperature_service
        self.zone_schedule_rule_judgement_service = zone_schedule_rule_judgement_service
        self.store_business_hours_service = store_business_hours_service
        self.clock = clock
        self.period = period

    async def execute(self) -> ZoneScheduleDispatchResult:
        """앱 안 틱 — 지금이 속한 경계를 버킷 하나(`k=0`, `buckets=1`)로 계산한다."""
        return await self.execute_bucket(k=0, buckets=1, tick_at=_boundary_of(self.clock(), self.period))

    async def execute_bucket(self, *, k: int, buckets: int, tick_at: datetime) -> ZoneScheduleDispatchResult:
        """버킷 하나 — 그 몫의 매장마다 경계 시각의 설정값을 존마다 다시 정해 기록하고 자동 큐에 싣는다.

        1. 시계를 한 번 읽는다. `period`(한 주기)보다 오래된 버킷은 계산하지 않고 버린다 —
           그 사이 다음 신호가 이미 왔다. 시간표는 경계 시각(`tick_at`)을 매장 벽시계(KST)로
           접어 판정한다 — 같은 신호가 두 번 와도 같은 전환점이 나온다. 모드 · 실온 · 명령
           시각은 처리 시각이다.
        2. 제어 대상 매장 중 이 버킷 몫만 남긴다.
        3. 오늘 쉬는 매장은 건너뛴다. 끄기도 안 쏜다 — 수동 모드와 같다. 영업시간이 없는
           매장은 쉬는 날로 보지 않는다.
        4. 매장의 존과 배정 에어컨을 읽고, 제어 대상 존만 남긴다.
        5. 존마다 지금을 지배하는 전환점을 찾는다. 요일마다 `00:00` 전환점이 있어 늘
           나온다 — 안 나오면 관측 로그를 남긴다.
        6. 자동 모드가 아니면 건너뛴다. 자동 모드여도 지금이 자동제어를 멈춘 구간(`MANUAL`)
           이면 건너뛴다 — 끄기도 안 쏜다.
        7. 설정값을 정한다. 규칙 구간이면 지금 실온으로 판정한다 — 실온을 모르면 건너뛰고,
           어느 조건에도 안 걸리면 꺼짐, 걸리면 그 조건의 값이다. 아니면 전환점의 값이고
           `None` 이면 꺼짐이다.
        8. 그 존의 에어컨마다 명령을 정한다. 같은 틱이나 더 새 틱의 자동 명령이 이미 있는 에어컨은
           새로 넣지 않는다 — 같은 버킷이 두 번 와도 명령은 하나다. 같은 틱 명령이 아직 대기면
           그 id 를 다시 싣는다 — 첫 번째가 기록만 하고 큐에 넣기 전에 끊겼을 수 있다.
        9. 묶음마다 새 명령을 한 번에 넣고, 버킷 하나의 명령 id 를 자동 큐에 한 통으로 싣는다.
           `SCHEDULED_COMMANDS_PER_MESSAGE` 를 넘을 때만 조각으로 나눈다.

        읽기는 매장을 `STORE_BATCH_SIZE` 곳씩 묶어 묶음마다 한 번씩 하고(`_BatchReads`),
        판정은 위 차례대로 메모리에서 한다 — 매장이 늘어도 읽기 왕복이 따라 늘지 않는다.

        한 매장 · 한 존이 터져도 나머지는 계속 돈다 — 틱이 멈추면 그날 나머지 매장의 시간표가
        사라진다. 묶음 읽기가 터지면 그 묶음만 매장(또는 존 · 에어컨)마다 따로 다시 읽는다 — 행
        하나가 나빠도 실패는 그 행을 쓰는 매장(또는 존) 하나에서 그친다(`_Read`).

        Args:
            k: 이 버킷의 몫. `0 ≤ k < buckets`.
            buckets: 매장 목록을 나눈 몫의 수.
            tick_at: 계산 시작 신호가 들고 온 경계 시각.

        Returns:
            이 버킷이 한 일. 아무것도 안 쏜 버킷도 정상이다. `tick_at` 은 경계 시각을 KST 로 접은 값이다.

        Raises:
            자동 큐에 못 넣으면 그 예외. 기록은 남아 있어, 버킷이 다시 오면 대기인 명령을 다시 싣는다.
        """

        # 1 시계는 한 번만 읽는다 — 매장마다 읽으면 한 틱이 두 시각을 본다.
        now = self.clock()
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
            return _Tally().result(to_kst(tick_at))

        # 아래에서 `tick_at` 은 경계 시각을 KST 로 접은 값이고, `boundary` 는 신호가 들고 온 그대로다.
        boundary = tick_at
        tick_at = to_kst(tick_at)
        tally = _Tally()
        command_ids: list[UUID] = []

        # 2 이 버킷 몫의 제어 대상 매장. 목록 조회가 터지면 이 버킷은 없던 일이다.
        bucket = Bucket(k=k, buckets=buckets)
        try:
            stores = self.store_repository.find_all(bucket=bucket)
        except Exception:
            self._observe_failure("list_stores", now)
            return tally.result(tick_at)

        for start in range(0, len(stores), STORE_BATCH_SIZE):
            planned = self._dispatch_batch(stores[start : start + STORE_BATCH_SIZE], now, tick_at, tally)
            command_ids.extend(self._record(planned, boundary, now, tally))

        # 9 기록을 다 커밋한 뒤에 넣는다.
        for part, start in enumerate(range(0, len(command_ids), SCHEDULED_COMMANDS_PER_MESSAGE)):
            await self.job_queue.enqueue(
                ScheduledControlJob(
                    tick_at=boundary,
                    k=k,
                    part=part,
                    command_ids=command_ids[start : start + SCHEDULED_COMMANDS_PER_MESSAGE],
                )
            )

        return tally.result(tick_at)

    def _dispatch_batch(
        self, stores: list[Store], now: datetime, tick_at: datetime, tally: _Tally
    ) -> list[_Planned]:
        """매장 한 묶음 — 읽기를 먼저 다 하고, 판정은 매장 → 존 차례대로 한다. 기록할 에어컨을 돌려준다."""
        # 3 오늘 쉬는 매장인가. 판정은 매장당 한 번이고, 관측은 아래 차례에서 남긴다. 판정이
        # 터진 매장은 그 매장만 빠진다.
        on_date = tick_at.date()
        controllable = [store for store in stores if store.is_controllable()]
        closed: set[UUID] = set()
        broken: set[UUID] = set()
        for store in controllable:
            try:
                if self.store_business_hours_service.is_closed_on(store.business_hours, on_date):
                    closed.add(store.id)
            except Exception:
                broken.add(store.id)
                self._observe_failure("business_hours", now, store_id=str(store.id))
        reads = self._read_batch(
            [store for store in controllable if store.id not in closed and store.id not in broken],
            now,
            tick_at,
        )
        planned: list[_Planned] = []

        for store in controllable:
            if store.id in closed:
                tally.stores_skipped_closed += 1
                self._observe(
                    "zone_schedule_dispatch_store_closed",
                    "매장이 쉬는 날이라 그 매장의 존을 건너뛴다 — 아무것도 안 쏜다",
                    store_id=str(store.id),
                    on_date=on_date.isoformat(),
                )
                continue

            # 4 존과 배정 에어컨.
            try:
                zone_views = reads.zones.get(store.id, [])
            except Exception:
                self._observe_failure("list_zones", now, store_id=str(store.id))
                continue

            # 존별 실온은 규칙 존을 처음 만날 때 매장당 한 번만 접는다.
            temperatures: dict[UUID, float] | None = None

            for zone_view in zone_views:
                zone = zone_view.zone
                if not zone.is_controllable():
                    continue
                tally.zones_examined += 1

                try:
                    # 5 지금을 지배하는 전환점.
                    run = reads.runs.get(zone.id)
                    if run is None:
                        self._observe(
                            "zone_schedule_dispatch_run_missing",
                            "지금을 지배하는 전환점이 없다 — 그 요일에 고를 것이 하나도 없다",
                            store_id=str(store.id),
                            zone_id=str(zone.id),
                            iso_weekday=tick_at.isoweekday(),
                        )
                    # 6 자동으로 도는 존인가. 지시가 없으면 AUTO 다. 설정값은 이 뒤에 정한다 —
                    #   수동 존까지 실온을 읽을 이유가 없다.
                    mode = self._mode_of(reads.modes.get(zone.id), now)
                    if mode is not OperationMode.AUTO:
                        tally.zones_skipped_manual += 1
                        self._observe(
                            "zone_schedule_dispatch_skipped",
                            "자동 운영이 아니라 건너뛴다",
                            store_id=str(store.id),
                            zone_id=str(zone.id),
                            mode=mode.value,
                        )
                        continue
                    # 자동제어를 멈춘 구간이면 아무것도 안 쏜다. 이 전환점은 값이 비어 있어
                    # (`setpoint_c`·`rule` 둘 다 없다) 여기서 안 막으면 아래가 꺼짐으로 읽고
                    # 5분마다 끄기를 쏜다.
                    if run is not None and run.kind is ScheduleKind.MANUAL:
                        self._observe(
                            "zone_schedule_dispatch_manual_run",
                            "자동제어를 멈춘 구간이라 건너뛴다 — 아무것도 안 쏜다",
                            store_id=str(store.id),
                            zone_id=str(zone.id),
                        )
                        continue

                    # 7 설정값. 규칙 구간이면 지금 실온으로 판정한다.
                    if run is not None and run.kind is ScheduleKind.RULE:
                        if temperatures is None:
                            snapshots = reads.snapshots.get(str(store.id), [])
                            temperatures = self.zone_temperature_service.temperatures_by_zone(snapshots, now)
                        temperature_c = temperatures.get(zone.id)
                        judgement = self.zone_schedule_rule_judgement_service.judge(run.rule, temperature_c)
                        if judgement.state is RuleJudgementState.NO_READING:
                            tally.rule_no_reading += 1
                            # 카운트만으로는 어느 존의 센서가 비었는지 못 짚어 존 단위로 남긴다.
                            self._observe(
                                "zone_rule_no_reading",
                                "실온을 몰라 규칙을 판정할 수 없다 — 아무것도 안 쏜다",
                                store_id=str(store.id),
                                zone_id=str(zone.id),
                            )
                            continue
                        if judgement.state is RuleJudgementState.IDLE:
                            # 어느 조건에도 안 걸리면 꺼짐을 쏜다 — 규칙은 "이럴 때만 켠다"는 뜻이다.
                            setpoint_c = None
                            self._observe(
                                "zone_rule_idle",
                                "어느 조건에도 안 걸려 꺼짐을 쏜다",
                                store_id=str(store.id),
                                zone_id=str(zone.id),
                                temperature_c=temperature_c,
                            )
                        else:
                            setpoint_c = judgement.setpoint_c
                            self._observe(
                                "zone_rule_fired",
                                "규칙 조건이 걸려 값을 다시 쏜다",
                                store_id=str(store.id),
                                zone_id=str(zone.id),
                                temperature_c=temperature_c,
                                rule_id=judgement.rule_id,
                                setpoint_c=setpoint_c,
                            )
                    else:
                        setpoint_c = run.setpoint_c if run is not None else None

                    tally.zones_dispatched += 1

                    # 8 그 존의 에어컨 전부에 같은 값을 정한다.
                    for aircon in zone_view.aircons:
                        plan = self._plan(
                            store_id=store.id,
                            zone_id=zone.id,
                            aircon_id=aircon.id,
                            target=reads.targets.get(str(aircon.id)),
                            setpoint_c=setpoint_c,
                        )
                        if plan is None:
                            tally.aircons_unreachable += 1
                        else:
                            planned.append(plan)
                except Exception:
                    self._observe_failure("zone_cycle", now, store_id=str(store.id), zone_id=str(zone.id))
        return planned

    def _read_batch(self, stores: list[Store], now: datetime, tick_at: datetime) -> _BatchReads:
        """묶음의 판정 재료를 읽기 포트마다 한 번씩 읽는다. 쓸 데가 없는 읽기는 안 한다.

        뒤 읽기의 대상은 앞 읽기가 정한다 — 모드는 제어 대상 존만, 리딩은 자동으로 도는
        규칙 구간 존이 있는 매장만, 발사 대상은 쏠 수 있는 존(자동 · `MANUAL` 구간 아님)의
        에어컨만 읽는다.
        """
        store_ids = [store.id for store in stores]
        zones = _Read.of(
            lambda: self.zone_queries.find_zones_with_aircons_for_stores(store_ids),
            store_ids,
            self.zone_queries.find_zones_with_aircons,
        )

        # 제어 대상 존. 존 읽기가 터진 매장은 비어 있다 — 아래 읽기도 그 매장은 건너뛴다.
        zone_views = [
            (store_id, view)
            for store_id in store_ids
            for view in zones.values.get(store_id, [])
            if view.zone.is_controllable()
        ]
        store_of_zone = {view.zone.id: store_id for store_id, view in zone_views}
        zone_store_ids = list(dict.fromkeys(store_of_zone.values()))
        runs = _Read.of(
            lambda: self.zone_schedule_service.runs_of(
                store_ids=zone_store_ids, iso_weekday=tick_at.isoweekday(), at=tick_at.time()
            ),
            list(store_of_zone),
            lambda zone_id: self.zone_schedule_service.run_of(
                store_id=store_of_zone[zone_id],
                zone_id=zone_id,
                iso_weekday=tick_at.isoweekday(),
                at=tick_at.time(),
            ),
        )
        # 전환점을 못 읽은 존은 그 자리에서 끊긴다 — 모드도 안 읽는다.
        zone_ids = [zone_id for zone_id in store_of_zone if not runs.failed(zone_id)]
        modes = _Read.of(
            lambda: self.zone_operation_mode_repository.find_effective_for_zones(zone_ids=zone_ids, now=now),
            zone_ids,
            lambda zone_id: self.zone_operation_mode_repository.find_effective(zone_id=zone_id, now=now),
        )

        # 자동으로 돌고 `MANUAL` 구간이 아닌 존 — 쏠 값을 정할 존이다.
        firing: list[tuple[UUID, ZoneWithAirconsView, ZoneSchedule | None]] = []
        for store_id, view in zone_views:
            if runs.failed(view.zone.id) or modes.failed(view.zone.id):
                continue
            run = runs.values.get(view.zone.id)
            if self._mode_of(modes.values.get(view.zone.id), now) is not OperationMode.AUTO:
                continue
            if run is not None and run.kind is ScheduleKind.MANUAL:
                continue
            firing.append((store_id, view, run))
        rule_store_ids = list(
            dict.fromkeys(
                str(store_id)
                for store_id, _, run in firing
                if run is not None and run.kind is ScheduleKind.RULE
            )
        )
        snapshots = _Read.of(
            lambda: self.store_queries.list_store_aircon_snapshots_for_stores(rule_store_ids),
            rule_store_ids,
            self.store_queries.list_store_aircon_snapshots,
        )
        store_of_aircon = {
            str(aircon.id): str(store_id) for store_id, view, _ in firing for aircon in view.aircons
        }
        target_store_ids = list(dict.fromkeys(store_of_aircon.values()))
        aircon_ids = list(store_of_aircon)
        targets = _Read.of(
            lambda: self.device_command_queries.get_manual_control_targets(target_store_ids, aircon_ids),
            aircon_ids,
            lambda aircon_id: self.device_command_queries.get_manual_control_target(
                store_of_aircon[aircon_id], aircon_id
            ),
        )
        return _BatchReads(zones=zones, runs=runs, modes=modes, snapshots=snapshots, targets=targets)

    def _mode_of(self, effective: ZoneOperationMode | None, now: datetime) -> OperationMode:
        """그 존에 효력이 있는 지시에서 지금 모드를 읽는다. 지시가 없으면 AUTO 다."""
        return self.zone_mode_service.resolve_mode([effective] if effective is not None else [], now)

    def _plan(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        aircon_id: UUID,
        target: ManualControlTargetView | None,
        setpoint_c: int | None,
    ) -> _Planned | None:
        """에어컨 한 대에 지금의 설정값을 정한다. 쏠 대상이 아니면 관측 로그만 남기고 `None`."""
        why = DeviceCommand.why_unreachable(
            aircon_found=target is not None,
            aircon_status=target.aircon_status if target else None,
            ir_node_status=target.ir_node_status if target else None,
            hub_status=target.hub_status if target else None,
        )
        if why is not None:
            # 조용히 넘기지 않는다 — 시간표대로 안 나간 에어컨은 사장님이 곧 물어볼 자리다.
            self._observe(
                "zone_schedule_dispatch_unreachable",
                "시간표를 내보낼 대상이 아니다",
                store_id=str(store_id),
                zone_id=str(zone_id),
                aircon_id=str(aircon_id),
                reason=why.value,
            )
            return None

        # 끄기는 전원만 끈다. 켜기는 냉방 모드를 함께 싣는다 — 안 실으면 펌웨어가 지금 모드를
        # 유지해, 리모컨으로 송풍을 켜 둔 존은 온도만 바뀐 채 계속 송풍이 된다.
        is_on = setpoint_c is not None
        wire_command = Command.build_ir_command(
            target.ir_node_mac,
            power=is_on,
            temp=setpoint_c,
            mode=_COOL if is_on else None,
        )
        return _Planned(
            store_id=store_id,
            zone_id=zone_id,
            aircon_id=aircon_id,
            target=target,
            setpoint_c=setpoint_c,
            payload=wire_command.payload,
        )

    def _record(
        self, planned: list[_Planned], boundary: datetime, now: datetime, tally: _Tally
    ) -> list[UUID]:
        """한 묶음의 명령을 기록하고, 자동 큐에 실을 id 를 정한 차례대로 돌려준다.

        같은 틱이나 더 새 틱의 자동 명령이 이미 있는 에어컨은 넣지 않는다. 같은 틱 명령이
        아직 대기면 그 id 를 싣는다. 새 명령만 번호를 받는다.

        묶음 넣기가 터지면 한 행씩 다시 넣는다 — 실패는 그 행 하나에서 그친다. 이미 있는
        명령을 못 읽으면 이 묶음은 넣지 않는다 — 못 읽은 채 넣으면 같은 틱 두 번을 못 거른다.
        """
        if not planned:
            return []
        try:
            existing = self.device_command_repository.find_scheduled_since(
                aircon_ids=[plan.aircon_id for plan in planned], tick_at=boundary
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
                # 더 새 틱이 이미 이 에어컨의 값을 정했으면 같은 틱의 대기 명령도 싣지 않는다.
                newer = any(command.tick_at > boundary for command in recorded)
                waiting = [] if newer else [command for command in recorded if command.is_pending()]
                if waiting:
                    command_ids.extend(command.id for command in waiting)
                    tally.commands_requeued += len(waiting)
                else:
                    tally.commands_skipped_existing += 1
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
                        tick_at=boundary,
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
                "명령 묶음 넣기가 터져 한 행씩 다시 넣는다: commands=%d", len(fresh), exc_info=True
            )
            created = {}
            for plan, command in fresh:
                try:
                    created[command.id] = self.device_command_repository.create(command)
                except Exception:
                    tally.commands_record_failed += 1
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
            tally.commands_recorded += 1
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
        """한 갈래가 터졌다 — 틱은 계속 돈다. `phase` 가 어디서 끊겼는지를 말한다."""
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
        """관측 로그를 한 모양으로 남긴다."""
        logger.info(message, extra={"_obs": {"event": event, "log_group": "control", "payload": payload}})


def _boundary_of(now: datetime, period: timedelta) -> datetime:
    """`now` 가 속한 경계 — 에포크부터 `period` 단위로 내린 UTC 시각."""
    seconds = period.total_seconds()
    return datetime.fromtimestamp(now.timestamp() // seconds * seconds, tz=UTC)
