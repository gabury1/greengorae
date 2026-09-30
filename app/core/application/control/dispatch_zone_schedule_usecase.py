"""application · Usecase — 존 시간표가 지금 시각에 내린 설정값을 그 존의 에어컨에 IR 로 내보낸다."""

import logging
from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel

from app.common.clock import to_kst, utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.rule_judgement_state import RuleJudgementState
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.store_business_hours_service import StoreBusinessHoursService
from app.core.domain.services.zone.zone_schedule_rule_judgement_service import (
    ZoneScheduleRuleJudgementService,
)
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_temperature_service import ZoneTemperatureService
from app.core.ports.contracts.command import Command
from app.core.ports.queries.device_command_queries import DeviceCommandQueries
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.queries.zone_queries import ZoneQueries
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.repositories.zone_operation_mode_repository import ZoneOperationModeRepository

# 켜기는 언제나 냉방이다. 시간표에 모드 칸이 생기면 그 값으로 바뀐다.
_COOL = "COOL"

logger = logging.getLogger(__name__)

# 화면까지 나가는 값이라 raw 예외 대신 고정 사유만 남긴다.
PUBLISH_FAILED_REASON = "허브로 명령을 전송하지 못했습니다"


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
    commands_published: int  # 허브로 보낸 명령. 에어컨이 그렇게 됐다는 뜻은 아니다
    commands_failed: int  # 발행에 실패해 FAILED 로 확정한 명령
    aircons_unreachable: int  # 쏠 대상이 아니라 건너뛴 에어컨(허브 오프라인·IR 노드 없음 등)


class DispatchZoneScheduleUsecase:
    """시간표가 지금 시각에 내린 설정값을 존마다 찾아 배정 에어컨에 IR 로 내보낸다."""

    def __init__(
        self,
        store_repository: StoreRepository,
        zone_queries: ZoneQueries,
        zone_operation_mode_repository: ZoneOperationModeRepository,
        zone_mode_service: ZoneModeService,
        zone_schedule_service: ZoneScheduleService,
        device_command_queries: DeviceCommandQueries,
        device_command_repository: DeviceCommandRepository,
        command_service: CommandService,
        store_queries: StoreQueries,
        zone_temperature_service: ZoneTemperatureService,
        zone_schedule_rule_judgement_service: ZoneScheduleRuleJudgementService,
        store_business_hours_service: StoreBusinessHoursService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store_repository = store_repository
        self.zone_queries = zone_queries
        self.zone_operation_mode_repository = zone_operation_mode_repository
        self.zone_mode_service = zone_mode_service
        self.zone_schedule_service = zone_schedule_service
        self.device_command_queries = device_command_queries
        self.device_command_repository = device_command_repository
        self.command_service = command_service
        # 규칙 판정 재료. 존 목록(`ListZonesUsecase`)과 같은 인스턴스를 써야 화면과 실제가 안 갈린다.
        self.store_queries = store_queries
        self.zone_temperature_service = zone_temperature_service
        self.zone_schedule_rule_judgement_service = zone_schedule_rule_judgement_service
        self.store_business_hours_service = store_business_hours_service
        self.clock = clock

    async def execute(self) -> ZoneScheduleDispatchResult:
        """틱 한 번 — 지금 시각의 설정값을 존마다 다시 내보낸다.

        1. 시계를 한 번 읽어 매장 벽시계(KST)로 접는다.
        2. 제어 대상 매장만 남긴다.
        3. 오늘 쉬는 매장은 건너뛴다. 끄기도 안 쏜다 — 수동 모드와 같다. 영업시간이 없는
           매장은 쉬는 날로 보지 않는다.
        4. 매장의 존과 배정 에어컨을 한 번에 읽고, 제어 대상 존만 남긴다.
        5. 존마다 지금을 지배하는 전환점을 찾는다. 요일마다 `00:00` 전환점이 있어 늘
           나온다 — 안 나오면 관측 로그를 남긴다.
        6. 자동 모드가 아니면 건너뛴다. 자동 모드여도 지금이 자동제어를 멈춘 구간(`MANUAL`)
           이면 건너뛴다 — 끄기도 안 쏜다.
        7. 설정값을 정한다. 규칙 구간이면 지금 실온으로 판정한다 — 실온을 모르면 건너뛰고,
           어느 조건에도 안 걸리면 꺼짐, 걸리면 그 조건의 값이다. 아니면 전환점의 값이고
           `None` 이면 꺼짐이다.
        8. 그 존의 에어컨마다 내보낸다.

        한 존이 터져도 나머지는 계속 돈다 — 틱이 멈추면 그날 나머지 매장의 시간표가 사라진다.

        Returns:
            이 틱이 한 일. 아무것도 안 쏜 틱도 정상이다.
        """

        # 1 시계는 한 번만 읽는다 — 매장마다 읽으면 한 틱이 두 시각을 본다.
        now = self.clock()
        tick_at = to_kst(now)

        zones_examined = 0
        zones_dispatched = 0
        zones_skipped_manual = 0
        stores_skipped_closed = 0
        rule_no_reading = 0
        published = 0
        failed = 0
        unreachable = 0

        # 2 제어 대상 매장. 목록 조회가 터지면 이 틱은 없던 일이다.
        try:
            stores = self.store_repository.find_all()
        except Exception:
            self._observe_failure("list_stores", now)
            return ZoneScheduleDispatchResult(
                tick_at=tick_at,
                zones_examined=0,
                zones_dispatched=0,
                zones_skipped_manual=0,
                stores_skipped_closed=0,
                rule_no_reading=0,
                commands_published=0,
                commands_failed=0,
                aircons_unreachable=0,
            )

        for store in stores:
            if not store.is_controllable():
                continue

            # 3 오늘 쉬는 매장인가.
            on_date = tick_at.date()
            if self.store_business_hours_service.is_closed_on(store.business_hours, on_date):
                stores_skipped_closed += 1
                self._observe(
                    "zone_schedule_dispatch_store_closed",
                    "매장이 쉬는 날이라 그 매장의 존을 건너뛴다 — 아무것도 안 쏜다",
                    store_id=str(store.id),
                    on_date=on_date.isoformat(),
                )
                continue

            # 4 존과 배정 에어컨을 매장당 한 번에 읽는다.
            try:
                zone_views = self.zone_queries.find_zones_with_aircons(store.id)
            except Exception:
                self._observe_failure("list_zones", now, store_id=str(store.id))
                continue

            # 존별 실온은 규칙 존을 처음 만날 때 매장당 한 번만 읽는다.
            temperatures: dict[UUID, float] | None = None

            for zone_view in zone_views:
                zone = zone_view.zone
                if not zone.is_controllable():
                    continue
                zones_examined += 1

                try:
                    # 5 지금을 지배하는 전환점.
                    run = self.zone_schedule_service.run_of(
                        store_id=store.id,
                        zone_id=zone.id,
                        iso_weekday=tick_at.isoweekday(),
                        at=tick_at.time(),
                    )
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
                    effective = self.zone_operation_mode_repository.find_effective(zone_id=zone.id, now=now)
                    mode = self.zone_mode_service.resolve_mode(
                        [effective] if effective is not None else [], now
                    )
                    if mode is not OperationMode.AUTO:
                        zones_skipped_manual += 1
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
                            snapshots = self.store_queries.list_store_aircon_snapshots(str(store.id))
                            temperatures = self.zone_temperature_service.temperatures_by_zone(snapshots, now)
                        temperature_c = temperatures.get(zone.id)
                        judgement = self.zone_schedule_rule_judgement_service.judge(run.rule, temperature_c)
                        if judgement.state is RuleJudgementState.NO_READING:
                            rule_no_reading += 1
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

                    zones_dispatched += 1

                    # 8 그 존의 에어컨 전부에 같은 값을 내보낸다.
                    for aircon in zone_view.aircons:
                        outcome = await self._fire(
                            store_id=store.id,
                            zone_id=zone.id,
                            aircon_id=aircon.id,
                            setpoint_c=setpoint_c,
                            now=now,
                        )
                        if outcome is None:
                            unreachable += 1
                        elif outcome:
                            published += 1
                        else:
                            failed += 1
                except Exception:
                    self._observe_failure("zone_cycle", now, store_id=str(store.id), zone_id=str(zone.id))

        return ZoneScheduleDispatchResult(
            tick_at=tick_at,
            zones_examined=zones_examined,
            zones_dispatched=zones_dispatched,
            zones_skipped_manual=zones_skipped_manual,
            stores_skipped_closed=stores_skipped_closed,
            rule_no_reading=rule_no_reading,
            commands_published=published,
            commands_failed=failed,
            aircons_unreachable=unreachable,
        )

    async def _fire(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        aircon_id: UUID,
        setpoint_c: int | None,
        now: datetime,
    ) -> Optional[bool]:
        """에어컨 한 대에 지금의 설정값을 내보낸다.

        발행 실패를 예외로 올리지 않는다 — 한 대가 못 나갔다고 같은 존의 다른 에어컨까지
        멈추면 존 절반만 바뀐 채 남는다.

        Returns:
            `True` 발행됨 · `False` 발행 실패(원장에 FAILED) · `None` 쏠 대상이 아니라
            아무것도 안 보냄.
        """
        target = self.device_command_queries.get_manual_control_target(str(store_id), str(aircon_id))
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

        issued_command = self.device_command_repository.create(
            DeviceCommand.issue(
                command_type=CommandType.IR_SEND,
                payload=wire_command.payload,
                source=CommandSource.AUTO,
                now=now,
                aircon_id=UUID(target.aircon_id),
                node_id=UUID(target.ir_node_id),
                hub_id=UUID(target.hub_id),
            )
        )

        self._observe(
            "zone_schedule_dispatch",
            "존 시간표가 정한 지금 설정값을 내보낸다",
            store_id=str(store_id),
            zone_id=str(zone_id),
            aircon_id=str(aircon_id),
            command_id=str(issued_command.id),
            setpoint_c=setpoint_c,
        )

        published = True
        try:
            await self.command_service.send_command(target.hub_mac, [wire_command])
        except Exception:
            published = False
            logger.exception(
                "zone schedule dispatch publish failed: store=%s zone=%s aircon=%s command=%s",
                store_id,
                zone_id,
                aircon_id,
                str(issued_command.id),
            )

        # 그 사이 ACK 가 먼저 도착해 이미 종착했으면 덮어쓰지 않는다.
        try:
            if published:
                self.device_command_repository.update(
                    issued_command.id,
                    lambda command: command.mark_sent(now=now, mqtt_cmd_id=wire_command.cmd_id),
                )
            else:
                self.device_command_repository.update(
                    issued_command.id,
                    lambda command: command.fail(PUBLISH_FAILED_REASON, now=now),
                )
        except AppException as refused:
            if refused.error_code is not DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN:
                raise
            logger.warning(
                "zone schedule command was already settled before it could be recorded: command=%s",
                str(issued_command.id),
            )
            published = True
        return published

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
