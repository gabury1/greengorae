"""application · Usecase — 존 시간표가 지금 시각에 내린 설정값을 그 존의 에어컨에 IR 로 내보낸다.

5분 틱 한 번이 이 시나리오 하나다. **매 틱이 그 시각의 지배 설정값을 다시 쏜다** — 규칙
구간이 아니면 무엇을 쏠지는 시간표가 이미 정했고, 여기서는 순서만 짠다.

NOTE **규칙 구간(`kind=RULE`)은 다르다**(S4, 2026-09-21). 그 구간에서는 실온을 읽고
조건을 판정해야 쏠 값이 나온다 — 재료는 `StoreQueries.list_store_aircon_snapshots`(매장
에어컨별 최신 리딩. 존 목록(`ListZonesUsecase`)이 쓰는 것과 **같은 조회**다 — 2026-09-21
검수 전에는 이 포트만 위해 `ZoneReadingQueries`·`PostgresZoneReadingQueries` 를 따로 세워
뒀는데, SQL 이 `aircons.zone_id IS NOT NULL` 조건 하나만 빼고 글자까지 같았고 그 조건은
소비자(`ZoneTemperatureService`)가 이미 `zone_id is None` 을 걸러 내며 지고 있어 중복이었다
— 걷어 냈다), 계산은 `ZoneTemperatureService`(대표 실온)·`ZoneScheduleRuleJudgementService`(조건
판정)이고, 셋 다 존 목록과 같은 것을 쓴다. 이 usecase 가 직접 SQL 을 짜거나 평균을 내지
않는다 — 그 계산은 도메인 서비스가 지고, 여기서는 그 결과를 받아 순서만 짠다.

- 훑는 순서: 매장 → 존 → 지금의 전환점 → 운영 모드 → (규칙이면) 실온 판정 → 설정값 →
  배정 에어컨 → 발행.
- 규칙을 맡기는 자리: 제어 대상 매장은 `Store.is_controllable`, 제어 대상 존은
  `Zone.is_controllable`, 지금을 지배하는 전환점은 `ZoneScheduleService.run_of`,
  지금 모드는 `ZoneModeService.resolve_mode`, 규칙 구간의 실온은
  `ZoneTemperatureService.temperatures_by_zone`, 규칙 판정은
  `ZoneScheduleRuleJudgementService.judge`, 보낼 수 있는 대상인지는 `DeviceCommand.why_unreachable`,
  명령의 유효성은 `Command.build_ir_command` 가 진다.
- 트랜잭션을 열지 않는다 — 쓰기가 명령 원장 둘(생성·확정)뿐이고 그 사이에 외부 발행이
  있어 한 덩어리로 못 묶는다(`ManualControlUsecase` 와 같은 자리·같은 근거).

NOTE **재단언한다**(2026-09-16 은수 지시). 전환점이 일어난 틱에만 쏘던 것을 바꿔, 매 틱이
그 시각의 지배 설정값을 다시 쏜다. 얻는 것은 제자리 복귀다 — 틱을 놓치거나 서버가 한
주기보다 오래 죽어도 다음 틱이 값을 되찾아, 어긋난 에어컨이 5분 안에 시간표대로 돌아온다.
**옛 결정(*"서버가 값을 다시 단언하지 않는다"*)은 이날 뒤집혔다.** 그 옛 결정의 배경인
2026-07-11 안양성원점 자동제어 사고는 팀 메모리
`memory/product/greengorae/ops/anyang-autocontrol-incident-2026-07-11.md` 가 정본이고, 경위도
원인도 여기 옮겨 적지 않는다 — 옮겨 적은 판이 세 번 연속 원본과 갈렸고, 갈렸을 때 어느 쪽이
맞는지 판정할 자리가 주석에는 없다.

NOTE **재단언으로 치르는 것 둘.** 하나, **사장님이 리모컨으로 바꾼 것을 5분 안에 서버가
덮어쓴다** — 서버는 에어컨의 실제 상태를 모른다(IR 이 단방향이고 `aircons` 에 전원·설정
칸이 없다). 앱에서 존을 수동으로 돌린 경우는 발사에서 통째로 빠져(`zone_operation_modes`)
그쪽은 안전하다. 둘, **쏘는 만큼 명령 원장이 쌓인다** — 아래 게이트 셋이 다 선 존의 에어컨
한 대마다 틱 하나가 `device_commands` 한 행을 세운다. **하루 288틱 × 그 에어컨 수가
상한**이고 실제 적재량은 그보다 적다: 쏠 대상이 아닌 에어컨은 행을 안 세우고
(`_fire` 가 `why_unreachable` 에서 돌아선다) `AUTO` 가 아닌 존은 통째로 건너뛴다. 오늘의
적재량은 0이다 — 아래 ⚠️ 의 실측대로 매장 셋이 전부 1에서 막혀 있다.

  쌓인 행을 **나이 기준으로 걷는 코드가 앱에 없다.** 2026-09-16 에 센 것 셋이다:
  `DeviceCommandRepository` 포트의 슬롯 넷(`find_latest`·`find_all`·`create`·`update`)에
  삭제가 없고, `migrations/versions` 전량에 `device_commands` 행을 지우는 문장이 없고,
  `app/` 전량에 그런 배치·스케줄러가 없다. 만료(`expire`)는 상태를 `EXPIRED` 로 옮길 뿐
  행을 안 지운다. **운영 스크립트는 예외다** — `scripts/seed-live.sh --reset` 이 그 매장의
  행을 지운다(심어 둔 시험 데이터를 걷는 용도라 나이를 안 본다).

NOTE **이 발사기가 실제로 쏘려면 셋이 동시에 성립해야 한다.** 하나라도 빠지면 틱은 돌지만
조용히 아무것도 안 나간다 — 안 쏘는 것이 고장인지 설계인지 헷갈리는 자리라 여기 적어 둔다.
**시간표는 더 이상 게이트가 아니다**: 존마다 이레의 `00:00` 전환점이 서 있어(`ZoneSchedule`
모듈 docstring) 언제 물어도 답이 나오고, 데이터가 못 미친 존은 끄기로 떨어진다.

| # | 조건 | 판정하는 자리 | 여는 자리 |
|---|---|---|---|
| 1 | 매장이 `ACTIVE` | `StoreStatus.is_controllable` | 설치 작업지시 완료 — `CompleteWorkOrderUsecase` 가 `Store.open_first_time()` 을 부르고 그것이 `Store.activate()` 를 부른다 |
| 2 | 존이 `ACTIVE` | `Zone.is_controllable` | 존 생성·수정 창구 |
| 3 | 그 존이 `AUTO` | `ZoneModeService.resolve_mode` | `POST /mobile/zones/{id}/operation-mode` (지시가 없으면 기본이 `AUTO` 라 3은 대개 열려 있다) |

⚠️ **2026-09-16 프로덕션 실측: 매장 셋(`SOMA 12F`·`test`·`본죽&비빔밥 안양성원점`)이 전부
`ONBOARDING` 이라 1에서 막혀 있다**(같은 날 실측으로 그 DB 의 alembic 리비전은
`20260813_0001` 이고 `zones`·`zone_schedules` 표가 아직 없다). 이 발사기는 업무 상태가 곧
게이트라 **별도 킬스위치를 두지 않는다** — 그 대신 **설치 작업지시를 완료하는 순간 매장이
`ACTIVE` 로 올라가고 자동제어가 함께 시작된다.** 그 둘이 한 스위치인 것이 맞는지는 아직
아무도 정하지 않았다.

NOTE **고를 전환점이 하나도 없는 틱은 조용히 지나가지 않는다.** 그 존과 *"자정이 끄기"* 인 존은
쏘는 값이 같아(둘 다 끄기) 명령만 보아서는 안 갈린다 — 안전하게 실패하는 것과 실패한 줄
모르는 것은 다르고, 24시간 영업 매장의 자정 행이 사라지면 이 판이 고친 증상이 그대로
돌아온다. 그래서 **지금을 지배하는 전환점이 없는 틱**에 관측 로그를 한 줄
낸다(`zone_schedule_dispatch_run_missing`). 발사는 지금처럼 끄기로 진행한다.

  이 판정은 **거짓 양성이 없다**: `00:00` 전환점이 서 있으면 그 좌표가 언제나 지금보다
  앞서므로 판정이 빈손일 수 없다. 대신 **덜 센다** — 그날 첫 전환점을 이미 지난 틱은 그것이
  지금을 지배하므로, 자정 행이 빠져 있어도 이 로그가 안 나간다. 그 존도 자정과 첫 전환점
  사이의 틱에서는 걸린다.

  그래서 **이름이 `run_missing` 이지 `day_start_missing` 이 아니다.** 이 로그가 세는 것은
  *"고를 것이 하나도 없는 틱"* 이고 *"자정 행이 빠진 존"* 이 아니다 — 둘을 같게 읽으면 이
  로그로 누락 존을 셀 때 실제보다 적게 센다(2026-09-16 무대 검증에서 실제로 갈렸다: 수요일
  자정 행만 지웠을 때는 그날 앞선 전환점이 남아 안 떴고, 수요일을 전부 비우자 떴다).

NOTE **틱의 좌표는 매장 벽시계(KST)다.** `now` 는 UTC 라 `to_kst` 로 접어야 요일·시각이
시간표와 같은 축에 선다. 접지 않으면 UTC 15:00 이후가 다음 요일로 넘어가지 않아
*"화 07:30(영업중)"* 이 *"월 20:00 이후(꺼짐)"* 로 읽힌다 — 2026-08-24 에 피드백 경로에서
실제로 났던 결함이다(`675507e`).
"""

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
    # 규칙 구간(`kind=RULE`)인데 실온을 몰라(`RuleJudgementState.NO_READING`) 판정을 못
    # 하고 건너뛴 존의 수. `zones_dispatched` 에는 안 든다 — 아무것도 못 쐈다(S4).
    #
    # ⚠️ **기본값을 안 둔다.** 형제 여섯(`zones_examined`·`zones_dispatched`·
    # `zones_skipped_manual`·`commands_published`·`commands_failed`·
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
        self.clock = clock

    async def execute(self) -> ZoneScheduleDispatchResult:
        """틱 한 번 — 지금 시각의 지배 설정값을 존마다 다시 내보낸다.

        1. 시계를 한 번 읽어 매장 벽시계(KST) 좌표로 접는다.
        2. 매장 목록을 읽고 제어 대상이 아닌 매장을 뺀다(`Store.is_controllable`).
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
                rule_no_reading=0,
                commands_published=0,
                commands_failed=0,
                aircons_unreachable=0,
            )

        for store in stores:
            if not store.is_controllable():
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
                            # 직전 결정을 유지한다 — 아무것도 안 쏜다(정본 문서 동작 원칙 2).
                            # 형제 갈래(`zone_schedule_dispatch_skipped`·`..._run_missing`·
                            # `zone_rule_fired`)와 같이 존 축을 남긴다.
                            self._observe(
                                "zone_rule_idle",
                                "어느 조건에도 안 걸려 직전 결정을 유지한다 — 아무것도 안 쏜다",
                                store_id=str(store.id),
                                zone_id=str(zone.id),
                                temperature_c=temperature_c,
                            )
                            continue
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
