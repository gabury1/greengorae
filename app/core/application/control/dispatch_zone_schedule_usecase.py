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

# 켜기가 언제나 타는 운전 모드. `Command._IR_MODE_MAP` 의 키이고, 그 표가 펌웨어
# uint 계약(protocol.h)으로 옮긴다. 시간표에 모드 칸이 생기는 날 이 상수가 그 값에 자리를
# 내준다.
_COOL = "COOL"

logger = logging.getLogger(__name__)

# DB `error_message` 는 화면까지 나가는 값이다 — raw 예외 대신 고정 사유만 남긴다
# (`ManualControlUsecase.PUBLISH_FAILED_REASON` 과 같은 자리·같은 이유).
PUBLISH_FAILED_REASON = "허브로 명령을 전송하지 못했습니다"


class ZoneScheduleDispatchResult(BaseModel):
    """틱 한 번이 무엇을 했는지 — 어댑터가 그대로 로그에 싣고, 테스트가 그대로 잰다."""

    # 이 틱이 시간표를 읽은 좌표. 매장 벽시계(KST) 로 접은 시각 그대로이고, 경계로 내리지
    # 않는다 — 창이 없으므로 내릴 이유도 없다.
    tick_at: datetime
    # 시간표를 물어본 존의 수. 제어 대상 매장의 제어 대상 존만 센다.
    zones_examined: int
    # 그중 지금 값을 **다시 쏜** 존의 수 — 자동으로 도는 존이다.
    # **명령이 실제로 나갔다는 뜻은 아니다**: 배정 에어컨이 없거나 전부 쏠 대상이 아니면
    # 이 수가 1이어도 `commands_published` 는 0이다.
    zones_dispatched: int
    # 시간표는 있었으나 자동 운영이 아니라 건너뛴 존의 수.
    zones_skipped_manual: int
    # 오늘(매장 벽시계 날짜) 쉬는 날이라 건너뛴 **매장**의 수. 존 수가 아니다 — 쉬는 매장은
    # 존 목록을 읽지 않으므로 존을 셀 재료가 없다. 그 매장의 존은 `zones_examined` 에도
    # 안 든다. 기본값을 안 두는 이유는 아래 `rule_no_reading` 과 같다.
    stores_skipped_closed: int
    # 규칙 구간(`kind=RULE`)인데 실온을 몰라(`RuleJudgementState.NO_READING`) 판정을 못
    # 하고 건너뛴 존의 수. `zones_dispatched` 에는 안 든다 — 아무것도 못 쐈다(S4).
    #
    # ⚠️ **기본값을 안 둔다.** 형제 일곱(`zones_examined`·`zones_dispatched`·
    # `zones_skipped_manual`·`stores_skipped_closed`·`commands_published`·`commands_failed`·
    # `aircons_unreachable`)이 전부 필수이므로 이 칸만 "안 채워도 통과"가 되면, 이 칸을
    # 빠뜨린 채 만든 결과가 조용히 0으로 지어져 그 빠뜨림이 pydantic 검증을 안 거친다
    # (2026-09-21 검수 실측 — early-return 자리 하나가 실제로 이 칸을 빠뜨렸는데 기본값이
    # 가려 줬다).
    rule_no_reading: int
    # 허브로 내보낸 명령 수. **허브에 보냈다는 뜻이지 에어컨이 그렇게 됐다는 뜻이 아니다.**
    commands_published: int
    # 발행이 실패해 원장에 FAILED 로 확정한 명령 수.
    commands_failed: int
    # 쏠 대상이 아니라 아무것도 안 보낸 에어컨 수(허브 오프라인·IR 노드 미배정 등).
    aircons_unreachable: int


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
        # 규칙 구간(S4)의 재료 셋. 존 목록(`ListZonesUsecase`)과 **같은 포트·같은 인스턴스**를
        # 쓴다 — 두 벌이면 화면과 실제가 갈린다(각 서비스 docstring, 그리고 이 파일 모듈
        # docstring의 2026-09-21 NOTE).
        self.store_queries = store_queries
        self.zone_temperature_service = zone_temperature_service
        self.zone_schedule_rule_judgement_service = zone_schedule_rule_judgement_service
        self.store_business_hours_service = store_business_hours_service
        self.clock = clock

    async def execute(self) -> ZoneScheduleDispatchResult:
        """틱 한 번 — 지금 시각의 지배 설정값을 존마다 다시 내보낸다.

        1. 시계를 한 번 읽어 매장 벽시계(KST) 좌표로 접는다.
        2. 매장 목록을 읽고 제어 대상이 아닌 매장을 뺀다(`Store.is_controllable`).
        2.5 매장마다 오늘(1의 KST 날짜) 쉬는지 한 번 판정한다
           (`StoreBusinessHoursService.is_closed_on`). 쉬면 존 목록도 안 읽고 건너뛰며
           `stores_skipped_closed` 를 센다. **끄기도 안 쏜다** — 수동 모드와 같은
           건너뛰기라, 사람이 켜 둔 에어컨을 서버가 5분마다 끄지 않는다. 영업시간이 없는
           매장은 쉬는 날로 보지 않는다.
        3. 매장마다 존과 배정 에어컨을 한 번에 읽고, 접힌 존을 뺀다(`Zone.is_controllable`).
        4. 존마다 지금을 지배하는 **전환점**을 묻는다. **답은 언제나 나온다** — 이레의
           `00:00` 전환점이 서 있어서다(`ZoneSchedule` 모듈 docstring). 그 전환점의 값이
           `None` 이면 지금이 꺼짐 구간이고, 그때는 끄기를 재단언한다. 전환점 자체가
           안 나오면 그 존은 불변식이 깨진 것이라 관측 로그를 한 줄 낸다(아래 NOTE).
        5. 그 존의 운영 모드를 묻는다. `AUTO` 가 아니면 건너뛴다.
        5.5. **전환점이 `kind=RULE` 이면**(S4) 그 매장의 존별 대표 실온을 (매장당 한
           번만) 읽어 조건을 판정한다(`ZoneScheduleRuleJudgementService.judge`). `NO_READING` 이면
           아무것도 안 쏘고 `rule_no_reading` 을 센다, `IDLE` 이면 직전 결정을 유지하고
           아무것도 안 쏜다, `FIRED` 면 걸린 조건의 값을 쏘고 구조화 로그
           (`zone_rule_fired`)를 남긴다. 그렇지 않으면 전환점의 값을 그대로 쓴다.
        6. 그 존의 에어컨마다 지금의 설정 온도를 내보낸다(`_fire`).

        한 존이 터져도 나머지 존·매장은 계속 돈다 — 틱은 데몬이라 한 매장의 사정으로
        멈추면 그날 나머지 매장의 시간표가 전부 사라진다.

        Returns:
            이 틱이 무엇을 했는지. 아무것도 안 쏜 틱도 정상이고, 그때 `zones_dispatched` 가 0이다.
        """

        # 1 시계를 한 번만 읽는다 — 매장마다 다시 읽으면 한 틱이 두 좌표를 본다.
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

        # 2 매장 목록. 여기서 터지면 이 틱은 통째로 없던 일이다.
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

            # 2.5 오늘 쉬는 매장인가 — 매장당 한 번, 매장 벽시계 날짜로 판정한다.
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

            # 3 존 + 배정 에어컨을 매장당 한 번에 읽는다.
            try:
                zone_views = self.zone_queries.find_zones_with_aircons(store.id)
            except Exception:
                self._observe_failure("list_zones", now, store_id=str(store.id))
                continue

            # 존별 대표 실온(S4) — **지연 조회**다. 이 매장에 규칙 구간을 쓰는 존이 하나도
            # 없으면 한 번도 안 묻는다. 첫 규칙 존을 만나는 순간 매장 단위로 한 번만
            # 읽어 이후 같은 매장의 규칙 존들이 이 dict 를 나눠 쓴다 — 존마다 물으면 그
            # 수가 규칙 존 수만큼 늘어난다(`StoreQueries.list_store_aircon_snapshots` 계약).
            temperatures: dict[UUID, float] | None = None

            for zone_view in zone_views:
                zone = zone_view.zone
                if not zone.is_controllable():
                    continue
                zones_examined += 1

                try:
                    # 4 지금을 지배하는 전환점. 값이 아니라 좌표까지 받는 것은 **그 요일이
                    #   전환점으로 열렸는지**를 같은 읽기로 함께 알기 위해서다 — 존당 조회는
                    #   그대로 한 번이다.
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
                    # `None` 이면 꺼짐 구간이고 그것도 쏠 값이다. 값 자체는 5의 모드 게이트
                    # **뒤**에 정한다 — 규칙 판정은 값싼 계산이 아니라서 AUTO 가 아닌 존까지
                    # 실온을 읽을 이유가 없다(정본 문서 §4 의사코드와 같은 순서).

                    # 5 자동으로 도는 존인가. 지시가 하나도 없는 존의 답은 AUTO 다.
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

                    # 5.5 규칙 구간(S4)이면 지금 실온으로 조건을 판정한다 — 존 목록(#3)과
                    # 같은 함수를 쓴다. 그렇지 않으면 지금까지처럼 전환점의 값을 그대로 쓴다.
                    if run is not None and run.kind is ScheduleKind.RULE:
                        if temperatures is None:
                            snapshots = self.store_queries.list_store_aircon_snapshots(str(store.id))
                            temperatures = self.zone_temperature_service.temperatures_by_zone(snapshots, now)
                        temperature_c = temperatures.get(zone.id)
                        judgement = self.zone_schedule_rule_judgement_service.judge(run.rule, temperature_c)
                        if judgement.state is RuleJudgementState.NO_READING:
                            rule_no_reading += 1
                            # 어느 존인지를 남긴다 — 틱 단위 카운트(`rule_no_reading`)만으로는
                            # 어느 존의 센서가 죽었는지 못 짚는다. 문서 §8 이 경고한 자리가
                            # 정확히 여기다: 센서 펌웨어가 측정 실패 시 가짜 값을 실측과 구분
                            # 없이 보내면 규칙이 밤새 한 번도 안 걸리는데, 존 축이 없는 로그는
                            # 숫자만 남기고 범인을 못 짚는다.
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

                    # 6 그 존의 에어컨 전부에 같은 값을 내보낸다.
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

        # 끄기(`setpoint_c is None`)는 전원 끄기 하나로 나간다 — 그때 온도도 모드도 안 싣는다.
        #
        # 켜기는 언제나 냉방이다. 시간표가 든 값은 온도 하나지만 *"이 시각에 24도"* 가 뜻하는
        # 것은 냉방으로 24도이고, 송풍으로 24도는 성립하지 않는 말이다. 모드를 안 실으면
        # 펌웨어가 지금 모드를 유지하므로(`doc["mode"]|default`), 사장님이 리모컨으로 송풍을
        # 켜 둔 채 나간 존은 온도만 바뀐 채 계속 송풍이 된다. 풍량은 그런 뜻이 없어 안 싣는다.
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
        """관측 payload 를 한 모양으로 싣는다 — 흐름 한가운데서 여러 줄을 먹던 것을 한 줄로."""
        logger.info(message, extra={"_obs": {"event": event, "log_group": "control", "payload": payload}})
