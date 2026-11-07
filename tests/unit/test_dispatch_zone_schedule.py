"""application/control — 존 시간표 발사 유즈케이스(5분 틱 한 번)의 경계 테스트.

여기서 못박는 것은 열이다 — **"안 쏘는 것"** 셋(1~3), **"쏘는 것"** 다섯(4~8),
**"쏘면서 알리는 것"** 하나(9), 그리고 **"쉬는 날은 끄기도 안 쏘는 것"** 하나(10).

1. **`AUTO` 가 아닌 존은 건너뛴다.** 자동을 끄는 창구가 `zone_operation_modes` 하나라는
   결정이 실재하는지. 리모컨과 서버가 싸우지 않게 하는 유일한 관문이다.
2. **접힌 존·제어 대상이 아닌 매장은 시간표를 묻지도 않는다.**
3. **쏠 대상이 아닌 에어컨은 건너뛰되 조용히 넘어가지 않는다**(관측 로그).

4. **직전 창에 전환점이 없어도 지금의 지배 설정값을 다시 쏜다**(2026-09-16 은수 결정).
   이 판의 본체다 — 이 그물이 무너지면 틱을 놓치거나 서버가 죽은 사이에 어긋난 에어컨이
   다음 전환점까지 그대로 어긋난 채 돈다.
5. **지금이 꺼짐 구간이면 끄기를 재단언한다.**
6. **자정을 갓 넘긴 틱은 그 요일의 `00:00` 값을 쏜다** — 요일 경계를 데이터로 옮긴
   판의 본체다(2026-09-16). `00:00` 이 끄기면 끄기가, 켜기로 바뀌어 있으면 켜기가 나간다.
   그 행이 없는 존은 끄기로 떨어진다 — **시간표가 비어도 아무것도 안 쏘지 않는다.**
7. **지금 좌표를 KST 요일·시각으로 잡는다.** UTC 15:00~23:59 는 KST 로 **다음 날**이라, 접지
   않으면 요일이 하루 밀린 채 시간표를 읽는다 — 2026-08-24 에 피드백 경로에서 실제로 났던
   결함이고(`675507e`) 그때 배운 것은 *"픽스처가 UTC 요일을 그대로 쓰면 그 결함을 원리적으로
   못 잡는다"* 였다. 그래서 이 파일의 기준 시각은 **UTC 와 KST 의 요일이 갈리는 자리**에 둔다.
8. **끄기는 전원 끄기 하나로 나간다** — 온도를 안 싣는다.
9. **고를 전환점이 하나도 없는 틱은 관측 로그로 나간다.** 그 존과 *"자정이 끄기"* 인 존은 쏘는 값이
   같아(둘 다 끄기) 명령만 보아서는 안 갈린다 — 안전하게 실패하는 것과 실패한 줄 모르는
   것은 다르다. 발사 자체는 끄기로 그대로 진행한다.
10. **매장이 쉬는 날은 그 매장의 존을 읽지도 않고 아무것도 안 쏜다** — 끄기도 아니다.
   수동 모드와 같은 건너뛰기라, 사람이 켜 둔 에어컨을 서버가 5분마다 끄지 않는다.
   쉬는 날의 판정 날짜는 KST 로 접은 틱의 날짜다. 영업시간이 없으면 판정하지 않는다.

여기서 **안 재는 것**: 지배 전환점 판정 자체(그건 `test_zone_schedule_service.py` 가 진다) ·
경계 정렬 sleep(`test_zone_schedule_tick.py`) · 실제 DB·브로커.
"""

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.common.clock import to_kst
from app.core.application.control import dispatch_zone_schedule_usecase as dispatch_module
from app.core.application.control.dispatch_zone_schedule_usecase import (
    DispatchZoneScheduleUsecase,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.store import Store
from app.core.domain.models.store.values.business_hours import WEEKDAY_KEYS, BusinessHours
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.values.rule import RuleCondition, ZoneScheduleRule
from app.core.domain.models.zone.zone import Zone
from app.core.domain.services.store_business_hours_service import StoreBusinessHoursService
from app.core.domain.services.zone.zone_schedule_rule_judgement_service import (
    ZoneScheduleRuleJudgementService,
)
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_temperature_service import ZoneTemperatureService
from app.core.ports.contracts.control import ManualControlTargetView
from app.core.ports.contracts.control_job import ScheduledControlJob
from app.core.ports.contracts.store import StoreAirconSnapshotView
from app.core.ports.contracts.zone import ZoneWithAirconsView
from app.core.ports.repositories.store_repository import Bucket
from app.core.ports.repositories.store_scope import UNSET
from tests.conftest import make_command_number_service, make_aircon


# **UTC 와 KST 의 요일이 갈리는 시각.** UTC 로는 2026-08-24(월) 22:05 이고 KST 로는
# 2026-08-25(화) 07:05 다 — 접지 않으면 화요일 07:00 전환점을 월요일 좌표로 찾는다.
NOW = datetime(2026, 8, 24, 22, 5, 3, tzinfo=timezone.utc)
# `NOW` 가 속한 5분 경계. 계산 시작 신호가 들고 오는 시각이 이 모양이다.
BOUNDARY = datetime(2026, 8, 24, 22, 5, 0, tzinfo=timezone.utc)
PERIOD = timedelta(minutes=5)
# **자정을 갓 넘긴 틱.** UTC 로는 2026-08-24(월) 15:03 이고 KST 로는 2026-08-25(화) 00:03 다 —
# 요일 경계 바로 뒤라 그 요일의 `00:00` 전환점이 지금을 지배한다.
JUST_AFTER_MIDNIGHT = datetime(2026, 8, 24, 15, 3, 0, tzinfo=timezone.utc)
MIDNIGHT = time(0, 0)
MONDAY = 1
TUESDAY = 2
# 화요일 07:00 — `NOW`(KST 화 07:05)가 지배하는 전환점 좌표. `TestRule` 이 쓴다.
RULE_TIME = time(7, 0)

STORE_ID = uuid4()
ZONE_ID = uuid4()
HUB_MAC = "AA:BB:CC:DD:EE:00"
IR_NODE_MAC = "AA:BB:CC:DD:EE:11"


# ---------------------------------------------------------------------------
# 대역 — 이 파일에서만 쓴다. 두 번째 소비자가 생기면 그때 conftest 로 올린다.
# ---------------------------------------------------------------------------


class FakeStoreRepository:
    """매장 목록 슬롯 하나만 든다 — 틱이 부르는 것이 그것뿐이다.

    버킷은 DB 해시 대신 매장 id 의 정수값으로 가른다. `buckets` 는 물어본 버킷을 차례대로 든다.
    """

    def __init__(self, stores: list[Store]):
        self.stores = stores
        self.raises = False
        self.buckets: list = []

    def find_all(self, *, status=UNSET, bucket=UNSET):
        self.buckets.append(bucket)
        if self.raises:
            raise RuntimeError("매장 목록을 못 읽었다")
        if bucket is UNSET:
            return list(self.stores)
        return [store for store in self.stores if store.id.int % bucket.buckets == bucket.k]


class FakeZoneQueries:
    """`asked` 는 물어본 매장을 차례대로, `calls` 는 포트를 부른 횟수를 든다."""

    def __init__(self, views_by_store: dict[UUID, list[ZoneWithAirconsView]]):
        self.views_by_store = views_by_store
        self.asked: list[UUID] = []
        self.calls = 0

    def find_zones_with_aircons_for_stores(
        self, store_ids: list[UUID]
    ) -> dict[UUID, list[ZoneWithAirconsView]]:
        self.calls += 1
        self.asked.extend(store_ids)
        return {store_id: list(self.views_by_store.get(store_id, [])) for store_id in store_ids}

    def find_zones_with_aircons(self, store_id: UUID) -> list[ZoneWithAirconsView]:
        return list(self.views_by_store.get(store_id, []))


class FakeZoneScheduleRepository:
    """매장 경계는 흉내내지 않는다 — 존 id 가 이 파일 안에서 겹치지 않는다."""

    def __init__(self, schedules: list[ZoneSchedule]):
        self.schedules = list(schedules)
        self.calls = 0

    def find_on_weekday_for_stores(self, *, store_ids: list[UUID], iso_weekday: int) -> list[ZoneSchedule]:
        self.calls += 1
        return [s for s in self.schedules if s.iso_weekday == iso_weekday]

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        return [s for s in self.schedules if s.zone_id == zone_id]


class FakeZoneOperationModeRepository:
    """읽기만 든다. 틱이 쓰기를 안 하므로 `schedule` 은 흉내내지 않는다."""

    def __init__(self, rows: dict[UUID, ZoneOperationMode] | None = None):
        self.rows = rows or {}
        self.asked: list[tuple[UUID, datetime]] = []
        self.calls = 0

    def find_effective_for_zones(
        self, *, zone_ids: list[UUID], now: datetime
    ) -> dict[UUID, ZoneOperationMode]:
        self.calls += 1
        self.asked.extend((zone_id, now) for zone_id in zone_ids)
        return {zone_id: self.rows[zone_id] for zone_id in zone_ids if zone_id in self.rows}

    def find_effective(self, *, zone_id: UUID, now: datetime) -> ZoneOperationMode | None:
        return self.rows.get(zone_id)


class FakeDeviceCommandQueries:
    def __init__(self, targets: dict[str, ManualControlTargetView] | None = None):
        self.targets = targets or {}
        self.asked: list[str] = []
        self.calls = 0

    def get_manual_control_targets(
        self, store_ids: list[str], aircon_ids: list[str]
    ) -> dict[str, ManualControlTargetView]:
        self.calls += 1
        self.asked.extend(aircon_ids)
        return {aircon_id: self.targets[aircon_id] for aircon_id in aircon_ids if aircon_id in self.targets}

    def get_manual_control_target(self, store_id: str, aircon_id: str) -> ManualControlTargetView | None:
        return self.targets.get(aircon_id)


class FakeDeviceCommandRepository:
    """원장 대역 — 미리 심은 행(`existing`)과 넣은 행(`created`)을 그대로 든다.

    `fails_for` 의 에어컨 행은 넣기가 터진다 — 묶음 넣기에 섞이면 묶음째 터진다.
    """

    def __init__(self, existing: list[DeviceCommand] | None = None):
        self.existing = list(existing or [])
        self.created: list[DeviceCommand] = []
        self.many_calls = 0
        self.fails_for: set[UUID] = set()
        self.find_fails = False

    def create(self, command: DeviceCommand) -> DeviceCommand:
        if command.aircon_id in self.fails_for:
            raise RuntimeError("행을 못 넣었다")
        self.created.append(command)
        return command

    def create_many(self, commands: list[DeviceCommand]) -> list[DeviceCommand]:
        self.many_calls += 1
        if any(command.aircon_id in self.fails_for for command in commands):
            raise RuntimeError("묶음 넣기가 터졌다")
        self.created.extend(commands)
        return list(commands)

    def find_scheduled_since(self, *, aircon_ids: list[UUID], tick_at: datetime) -> list[DeviceCommand]:
        if self.find_fails:
            raise RuntimeError("자동 명령을 못 읽었다")
        wanted = set(aircon_ids)
        return [
            command
            for command in self.existing + self.created
            if command.aircon_id in wanted and command.tick_at is not None and command.tick_at >= tick_at
        ]

    def row(self, command_id: UUID) -> DeviceCommand:
        return next(c for c in self.existing + self.created if c.id == command_id)


class FakeStoreQueries:
    """`StoreQueries` 대역 — 발사기가 부르는 슬롯(`list_store_aircon_snapshots_for_stores`) 하나만 든다.

    존 목록(`ListZonesUsecase`)과 **같은 포트**를 나눠 쓴다는 것이 2번 검수 수선의 요점이다
    — 한때 이 자리에 전용 `ZoneReadingQueries` 대역이 있었는데, 그 포트 자체가 기존
    `StoreQueries.list_store_aircon_snapshots` 와 SQL 이 글자까지 같아 걷혔다(2026-09-21).
    심지 않은 매장은 빈 목록이다.
    """

    def __init__(self, readings_by_store: dict[UUID, list[StoreAirconSnapshotView]] | None = None):
        self.readings_by_store = readings_by_store or {}
        # 실물 포트 계약(`StoreQueries.list_store_aircon_snapshots_for_stores`)은 `str` 을 받는다 —
        # 발사기가 `str(store.id)` 로 부른다. 대역은 그 문자열을 그대로 기록하되 되읽는
        # 테스트가 UUID 로 비교하던 관례를 지키려고 `UUID` 로 되돌려 든다.
        self.asked: list[UUID] = []
        self.calls = 0

    def list_store_aircon_snapshots_for_stores(
        self, store_ids: list[str]
    ) -> dict[str, list[StoreAirconSnapshotView]]:
        self.calls += 1
        self.asked.extend(UUID(store_id) for store_id in store_ids)
        return {store_id: list(self.readings_by_store.get(UUID(store_id), [])) for store_id in store_ids}

    def list_store_aircon_snapshots(self, store_id: str) -> list[StoreAirconSnapshotView]:
        return list(self.readings_by_store.get(UUID(store_id), []))


class FakeJobQueue:
    """자동 큐 대역 — 넣은 작업을 차례대로 든다. `fails` 면 넣기가 터진다."""

    def __init__(self, *, fails: bool = False):
        self.fails = fails
        self.jobs: list[ScheduledControlJob] = []

    async def enqueue(self, job: ScheduledControlJob) -> None:
        if self.fails:
            raise RuntimeError("큐가 안 받는다")
        self.jobs.append(job)


def _wire(command: DeviceCommand) -> dict:
    """행의 본문에서 번호 키를 뺀 것 — 허브로 나갈 명령 본문이다."""
    return {key: value for key, value in command.payload.items() if key != "mqtt_cmd_id"}


# ---------------------------------------------------------------------------
# 좌표는 이 파일 어디서나 같아서 여기 한 번만 적는다.
# ---------------------------------------------------------------------------


def _store(
    status: StoreStatus = StoreStatus.ACTIVE,
    store_id: UUID | None = None,
    business_hours: BusinessHours | None = None,
) -> Store:
    return Store(
        id=store_id or STORE_ID,
        name="본죽 안양성원점",
        address="경기도 안양시",
        region="안양",
        store_type="한식",
        status=status,
        floor_area_m2=Decimal("82.5"),
        business_hours=business_hours,
        created_at=NOW,
        updated_at=NOW,
    )


def _business_hours(
    *, closed_days: tuple[str, ...] = (), overrides: list[dict] | None = None
) -> BusinessHours:
    """매일 09:00~21:00 을 바탕으로 `closed_days` 의 요일만 쉬는 영업시간."""
    weekly = {
        day: None if day in closed_days else {"open": "09:00", "close": "21:00"} for day in WEEKDAY_KEYS
    }
    return BusinessHours.model_validate({"weekly": weekly, "overrides": overrides or []})


def _zone(status: ZoneStatus = ZoneStatus.ACTIVE, zone_id: UUID | None = None) -> Zone:
    return Zone(
        id=zone_id or ZONE_ID,
        store_id=STORE_ID,
        name="홀",
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )


def _switch(at, setpoint_c, *, iso_weekday=TUESDAY, zone_id: UUID | None = None) -> ZoneSchedule:
    return ZoneSchedule.of_value(
        zone_id=zone_id or ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c
    )


def _rule_switch(
    at, rule: ZoneScheduleRule, *, iso_weekday=TUESDAY, zone_id: UUID | None = None
) -> ZoneSchedule:
    return ZoneSchedule.of_value(zone_id=zone_id or ZONE_ID, iso_weekday=iso_weekday, at=at, rule=rule)


# 상한 25 이상 → 23도 · 하한 22 이하 → 26도. 정본 문서 §2 #1 의 예시와 같은 값이다.
RULE_HIGH_LOW = ZoneScheduleRule(
    rules=[
        RuleCondition(
            id="high-temp",
            comparison=RuleComparison.AT_LEAST,
            threshold_c=25,
            action=RuleAction.SETPOINT,
            setpoint_c=23,
        ),
        RuleCondition(
            id="low-temp",
            comparison=RuleComparison.AT_MOST,
            threshold_c=22,
            action=RuleAction.SETPOINT,
            setpoint_c=26,
        ),
    ]
)
RULE_LOW_OFF = ZoneScheduleRule(
    rules=[
        RuleCondition(id="low-off", comparison=RuleComparison.AT_MOST, threshold_c=22, action=RuleAction.OFF)
    ]
)


def _reading(zone_id, temperature_c, *, seen_at=NOW) -> StoreAirconSnapshotView:
    """에어컨 한 대의 최신 리딩 — 규칙 판정의 재료다. 실물과 같은 투영 모양이다."""
    return StoreAirconSnapshotView(
        aircon_id=str(uuid4()),
        aircon_name="에어컨",
        zone_id=str(zone_id) if zone_id is not None else None,
        latest_temperature_c=temperature_c,
        latest_sensor_seen_at=seen_at,
    )


def _target(aircon_id: UUID, **overrides) -> ManualControlTargetView:
    fields = {
        "aircon_id": str(aircon_id),
        "aircon_status": "ACTIVE",
        "ir_node_id": str(uuid4()),
        "ir_node_status": "ONLINE",
        "ir_node_mac": IR_NODE_MAC,
        "hub_id": str(uuid4()),
        "hub_status": "ONLINE",
        "hub_mac": HUB_MAC,
    }
    fields.update(overrides)
    return ManualControlTargetView(**fields)


def _mode_row(mode: OperationMode, zone_id: UUID | None = None) -> ZoneOperationMode:
    return ZoneOperationMode(
        id=uuid4(),
        zone_id=zone_id or ZONE_ID,
        mode=mode,
        effective_at=NOW - timedelta(hours=1),
        created_at=NOW - timedelta(hours=1),
    )


class _Bench:
    """한 틱을 세우는 데 필요한 대역 일습. 테스트가 필요한 칸만 바꿔 쓴다."""

    def __init__(
        self,
        *,
        stores=None,
        zones=None,
        aircons=None,
        schedules=None,
        mode_rows=None,
        targets=None,
        queue_fails=False,
        existing=None,
        readings=None,
        business_hours_service: StoreBusinessHoursService | None = None,
        now: datetime = NOW,
    ):
        store_list = stores if stores is not None else [_store()]
        zone_list = zones if zones is not None else [_zone()]
        aircon_list = aircons if aircons is not None else [make_aircon(STORE_ID, zone_id=ZONE_ID)]
        views = {
            store.id: [ZoneWithAirconsView(zone=zone, aircons=list(aircon_list)) for zone in zone_list]
            for store in store_list
        }
        self.store_repository = FakeStoreRepository(store_list)
        self.zone_queries = FakeZoneQueries(views)
        self.schedule_repository = FakeZoneScheduleRepository(schedules or [])
        self.mode_repository = FakeZoneOperationModeRepository(mode_rows)
        self.command_queries = FakeDeviceCommandQueries(
            targets if targets is not None else {str(a.id): _target(a.id) for a in aircon_list}
        )
        self.command_repository = FakeDeviceCommandRepository(existing)
        self.job_queue = FakeJobQueue(fails=queue_fails)
        # 규칙 판정의 재료 — 심지 않으면 빈 목록이라(FakeStoreQueries 기본값) 기존
        # 시나리오(SETPOINT·OFF)는 이 자리를 아예 안 건드린다. 존 목록과 같은 포트
        # (`StoreQueries`)를 쓴다(2번 검수 수선) — 위치 인자 순서가 바뀌었으니 여기를
        # 고칠 때 `container.py` 의 배선도 함께 본다.
        self.reading_queries = FakeStoreQueries(readings)
        self.usecase = DispatchZoneScheduleUsecase(
            self.store_repository,
            self.zone_queries,
            self.mode_repository,
            ZoneModeService(),
            ZoneScheduleService(self.schedule_repository),
            self.command_queries,
            self.command_repository,
            self.reading_queries,
            ZoneTemperatureService(),
            ZoneScheduleRuleJudgementService(),
            business_hours_service or StoreBusinessHoursService(),
            clock=lambda: now,
            command_number_service=make_command_number_service(),
            job_queue=self.job_queue,
            period=PERIOD,
        )

    @property
    def sent(self) -> list[DeviceCommand]:
        """자동 큐에 실린 명령 — 작업 순서 · 작업 안 순서 그대로."""
        return [
            self.command_repository.row(command_id)
            for job in self.job_queue.jobs
            for command_id in job.command_ids
        ]

    @property
    def payloads(self) -> list[dict]:
        return [_wire(command) for command in self.sent]


class TestTickMoment:
    @pytest.mark.asyncio
    async def test_지금_좌표를_KST_요일과_시각으로_잡는다(self):
        # NOW 는 UTC 월 22:05 = KST 화 07:05. 화요일 07:00 전환점이 지금을 지배해야 한다 —
        # UTC 요일을 그대로 쓰면 화요일을 못 뒤져 23도 대신 끄기가 나간다.
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)])
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": True, "temp": 23, "mode": 1}

    @pytest.mark.asyncio
    async def test_다른_요일의_전환점은_지금_값이_아니다(self):
        # 같은 07:00 이라도 월요일에 적힌 것은 화요일의 지금을 지배하지 않는다. 화요일에
        # 앞선 전환점이 없으므로 그 요일은 꺼진 채 시작한 것이고, 끄기가 재단언된다.
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23, iso_weekday=MONDAY)])
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": False}

    @pytest.mark.asyncio
    async def test_execute_는_지금이_속한_경계를_버킷_하나로_돈다(self):
        # 22:05:03 은 22:05 경계에 속한다. 틱 시각은 그 경계를 KST 로 접은 07:05 다.
        bench = _Bench()
        result = await bench.usecase.execute()
        assert result.tick_at == to_kst(BOUNDARY)
        assert bench.store_repository.buckets == [Bucket(k=0, buckets=1)]


class TestBucket:
    """버킷 작업 하나는 신호가 들고 온 경계 시각으로, 자기 몫의 매장만 계산한다."""

    @pytest.mark.asyncio
    async def test_버킷_작업은_그_몫의_매장만_돈다(self):
        even, odd = _store(store_id=UUID(int=10)), _store(store_id=UUID(int=11))
        bench = _Bench(stores=[even, odd], now=BOUNDARY)

        result = await bench.usecase.execute_bucket(k=1, buckets=2, tick_at=BOUNDARY)

        assert bench.store_repository.buckets == [Bucket(k=1, buckets=2)]
        assert bench.zone_queries.asked == [odd.id]
        assert result.zones_dispatched == 1

    @pytest.mark.asyncio
    async def test_시간표는_처리_시각이_아니라_신호의_경계_시각으로_판정한다(self):
        # 신호는 KST 07:05 경계를 들고 왔고 계산은 2분 늦게 돈다. 07:06 전환점은 그 경계에서 아직 오지 않았다.
        bench = _Bench(
            schedules=[_switch(time(7, 0), 23), _switch(time(7, 6), 26)],
            now=BOUNDARY + timedelta(minutes=2),
        )

        await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        assert bench.payloads[0] == {"power": True, "temp": 23, "mode": 1}

    @pytest.mark.asyncio
    async def test_한_주기보다_오래된_버킷은_계산하지_않고_버린다(self, caplog):
        bench = _Bench(now=BOUNDARY + PERIOD + timedelta(seconds=1))

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        assert bench.store_repository.buckets == []
        assert bench.payloads == []
        assert result.zones_examined == 0
        assert result.tick_at == to_kst(BOUNDARY)
        assert "schedule_bucket_stale" in [event for event, _ in _events(caplog)]

    @pytest.mark.asyncio
    async def test_딱_한_주기_된_버킷은_계산한다(self):
        bench = _Bench(now=BOUNDARY + PERIOD)

        result = await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        assert result.zones_dispatched == 1


class TestReassert:
    @pytest.mark.asyncio
    async def test_전환점이_직전_창에_없어도_지금_값을_다시_쏜다(self):
        # 전환점은 06:30 에 하나뿐이고 지금은 07:05 다 — 옛 발사기는 이 틱에 아무것도 안
        # 쐈고, 재단언은 그 존이 지금 23도로 돌아야 한다는 사실을 다시 말한다.
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 6, 30).time(), 23)])
        result = await bench.usecase.execute()
        assert result.zones_examined == 1
        assert result.zones_dispatched == 1
        assert result.commands_recorded == 1
        assert bench.payloads[0] == {"power": True, "temp": 23, "mode": 1}

    @pytest.mark.asyncio
    async def test_꺼짐_구간이면_끄기를_재단언한다(self):
        # 06:00 에 끄기로 넘어간 존이다. 시간표가 있는 한 "지금은 꺼짐" 도 쏠 값이다 —
        # 빈 시간표와 갈리는 자리가 여기다.
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 6, 0).time(), None)])
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": False}

    @pytest.mark.asyncio
    async def test_시간표가_비어도_끄기를_쏜다(self):
        """**뜻이 뒤집힌 표다**(2026-09-16). 전에는 빈 시간표가 *"자동으로 따를 규칙이 없다"*
        라 아무것도 안 쐈다. 요일 경계가 데이터로 서면서 빈 시간표는 **마이그레이션이 못 미친
        존**이 됐고, 5분 틱이 매 틱 다시 쏘므로 답이 없는 쪽보다 꺼지는 쪽이 안전하다.
        """
        bench = _Bench(schedules=[])
        result = await bench.usecase.execute()
        assert result.zones_examined == 1
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": False}

    @pytest.mark.asyncio
    async def test_시간표가_비어도_모드는_묻는다(self):
        # 쏠 값이 있는 존이므로 `AUTO` 인지 물어야 한다 — 안 물으면 수동으로 돌린 존까지
        # 5분마다 꺼진다.
        bench = _Bench(schedules=[])
        await bench.usecase.execute()
        assert bench.mode_repository.asked == [(ZONE_ID, NOW)]


class TestDayStart:
    """자정을 갓 넘긴 틱 — **이 판의 본체다.**

    시간표에는 날짜가 없고 요일만 있다. 재단언으로 바꾸기 전에는 전환점이 없는 틱이 아무것도
    안 쐈으므로 이 자리가 안 보였는데, 매 틱 다시 쏘게 되자 *"그 요일에 앞선 전환점이 없다"*
    가 자정 직후마다 끄기로 나갔다. 요일 경계를 데이터로 세운 것(`ZoneSchedule` 모듈
    docstring)이 그 답이고, 여기서 재는 것은 **그 `00:00` 값이 실제로 나가는가**다.
    """

    @pytest.mark.asyncio
    async def test_자정_직후_틱은_그_요일의_자정_값을_쏜다(self):
        # 화요일 00:00 이 끄기다 — 그대로 끄기가 나간다.
        bench = _Bench(
            schedules=[_switch(MIDNIGHT, None), _switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
            now=JUST_AFTER_MIDNIGHT,
        )
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": False}

    @pytest.mark.asyncio
    async def test_자정_칸을_켜기로_바꿔_두면_켜기가_나간다(self):
        """**24시간 영업 매장이 이것으로 담긴다.** 값을 못 바꾸면 이 갈래가 없다."""
        bench = _Bench(schedules=[_switch(MIDNIGHT, 24)], now=JUST_AFTER_MIDNIGHT)
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": True, "temp": 24, "mode": 1}

    @pytest.mark.asyncio
    async def test_자정_행이_빠진_존을_관측_로그로_낸다(self, caplog):
        # 쏘는 값이 안전해도 깨진 존인 것은 맞다 — 24시간 영업 매장의 자정 행이 사라지면
        # 이 판이 고친 증상이 그대로 돌아오는데, 로그가 안 갈리면 알 방법이 없다.
        bench = _Bench(schedules=[], now=JUST_AFTER_MIDNIGHT)

        with caplog.at_level("INFO"):
            await bench.usecase.execute()

        missing = [
            record._obs
            for record in caplog.records
            if getattr(record, "_obs", {}).get("event") == "zone_schedule_dispatch_run_missing"
        ]
        assert len(missing) == 1
        assert missing[0]["payload"]["zone_id"] == str(ZONE_ID)
        # 동작은 그대로다 — 끄기로 진행한다.
        assert bench.payloads[0] == {"power": False}

    @pytest.mark.asyncio
    async def test_자정이_끄기로_서_있는_존은_그_로그가_안_나간다(self, caplog):
        # 거짓 양성이 없는지 — 여기서 나가면 온전한 존 전부가 매 틱 깨진 것으로 보인다.
        bench = _Bench(schedules=[_switch(MIDNIGHT, None)], now=JUST_AFTER_MIDNIGHT)

        with caplog.at_level("INFO"):
            await bench.usecase.execute()

        events = [getattr(record, "_obs", {}).get("event") for record in caplog.records]
        assert "zone_schedule_dispatch_run_missing" not in events

    @pytest.mark.asyncio
    async def test_전날_마지막_켜기는_자정을_안_넘어온다(self):
        # 월요일 20:00 켜기가 마지막이어도 화요일은 그 요일의 00:00 이 연다.
        bench = _Bench(
            schedules=[
                _switch(datetime(2026, 1, 1, 20, 0).time(), 23, iso_weekday=MONDAY),
                _switch(MIDNIGHT, None, iso_weekday=TUESDAY),
            ],
            now=JUST_AFTER_MIDNIGHT,
        )
        await bench.usecase.execute()
        assert bench.payloads[0] == {"power": False}


class TestOperationMode:
    @pytest.mark.asyncio
    async def test_수동인_존은_건너뛴다(self):
        bench = _Bench(
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
            mode_rows={ZONE_ID: _mode_row(OperationMode.MANUAL)},
        )
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 0
        assert result.zones_skipped_manual == 1
        assert result.commands_recorded == 0
        assert bench.payloads == []

    @pytest.mark.asyncio
    async def test_지시가_하나도_없는_존은_자동이다(self):
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)], mode_rows={})
        result = await bench.usecase.execute()
        assert result.commands_recorded == 1

    @pytest.mark.asyncio
    async def test_모드를_묻는_시각이_틱의_시각이다(self):
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)])
        await bench.usecase.execute()
        assert bench.mode_repository.asked == [(ZONE_ID, NOW)]

    @pytest.mark.asyncio
    async def test_MANUAL_존이_섞인_매장에서_다른_존은_정상_발사된다(self):
        """S5 검수 3-다 — 모드 게이트 순서를 재는 세 자리(발사기·지연 조회·존 목록) 중
        발사기 쪽에 한 겹을 더한다. 존 하나가 `MANUAL` 이어도 **같은 매장의 다른 존**은
        건너뛰지 않고 정상 발사돼야 한다 — 한 존의 게이트 판정이 옆 존으로 새면 그 매장
        전체가 수동으로 묶인다. 모드 조회 호출 횟수(존마다 정확히 한 번)도 함께 잰다 —
        건너뛴 존을 다시 묻거나 아예 안 물으면 그 사실이 숫자로 안 드러난다.
        """
        zone_auto = _zone(zone_id=ZONE_ID)
        zone_manual_id = uuid4()
        zone_manual = _zone(zone_id=zone_manual_id)
        aircon_auto = make_aircon(STORE_ID, zone_id=ZONE_ID)
        aircon_manual = make_aircon(STORE_ID, zone_id=zone_manual_id)

        zone_queries = FakeZoneQueries(
            {
                STORE_ID: [
                    ZoneWithAirconsView(zone=zone_auto, aircons=[aircon_auto]),
                    ZoneWithAirconsView(zone=zone_manual, aircons=[aircon_manual]),
                ]
            }
        )
        schedule_repository = FakeZoneScheduleRepository(
            [
                _switch(datetime(2026, 1, 1, 7, 0).time(), 23, zone_id=ZONE_ID),
                _switch(datetime(2026, 1, 1, 7, 0).time(), 24, zone_id=zone_manual_id),
            ]
        )
        mode_repository = FakeZoneOperationModeRepository(
            {zone_manual_id: _mode_row(OperationMode.MANUAL, zone_id=zone_manual_id)}
        )
        command_queries = FakeDeviceCommandQueries(
            {str(aircon_auto.id): _target(aircon_auto.id), str(aircon_manual.id): _target(aircon_manual.id)}
        )
        command_repository = FakeDeviceCommandRepository()
        job_queue = FakeJobQueue()

        usecase = DispatchZoneScheduleUsecase(
            FakeStoreRepository([_store()]),
            zone_queries,
            mode_repository,
            ZoneModeService(),
            ZoneScheduleService(schedule_repository),
            command_queries,
            command_repository,
            FakeStoreQueries(),
            ZoneTemperatureService(),
            ZoneScheduleRuleJudgementService(),
            StoreBusinessHoursService(),
            clock=lambda: NOW,
            command_number_service=make_command_number_service(),
            job_queue=job_queue,
            period=PERIOD,
        )

        result = await usecase.execute()

        assert result.zones_examined == 2
        # AUTO 존만 발사되고 MANUAL 존은 건너뛴다 — 한쪽 게이트 판정이 다른 존으로 안 샌다.
        assert result.zones_dispatched == 1
        assert result.zones_skipped_manual == 1
        (job,) = job_queue.jobs
        (command_id,) = job.command_ids
        assert _wire(command_repository.created[0]) == {"power": True, "temp": 23, "mode": 1}, (
            "발사된 것이 AUTO 존(23도)이 아니라 MANUAL 존(24도)의 값이면 게이트가 존을 바꿔 짚은 것이다"
        )
        # 모드 조회는 존마다 **정확히 한 번**이다 — 건너뛴 존을 다시 묻거나 아예 안 물으면
        # 이 길이가 갈린다.
        assert mode_repository.asked == [(ZONE_ID, NOW), (zone_manual_id, NOW)]
        # 존 조회는 매장당 한 번이다 — 존 축 반복이 이 슬롯까지 새지 않는다.
        assert zone_queries.asked == [STORE_ID]


class TestScope:
    @pytest.mark.asyncio
    async def test_제어_대상이_아닌_매장은_존을_읽지도_않는다(self):
        bench = _Bench(
            stores=[_store(StoreStatus.ARCHIVED)],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
        )
        result = await bench.usecase.execute()
        assert bench.zone_queries.asked == []
        assert result.zones_examined == 0

    @pytest.mark.asyncio
    async def test_준비중인_매장도_아직_제어_대상이_아니다(self):
        bench = _Bench(
            stores=[_store(StoreStatus.ONBOARDING)],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
        )
        result = await bench.usecase.execute()
        assert result.zones_examined == 0

    @pytest.mark.asyncio
    async def test_접힌_존은_건너뛴다(self):
        bench = _Bench(
            zones=[_zone(ZoneStatus.INACTIVE)],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
        )
        result = await bench.usecase.execute()
        assert result.zones_examined == 0
        assert bench.payloads == []

    @pytest.mark.asyncio
    async def test_배정된_에어컨이_없는_존은_쏠_곳이_없다(self):
        bench = _Bench(aircons=[], schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)])
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 1
        assert result.commands_recorded == 0


class TestDispatch:
    @pytest.mark.asyncio
    async def test_지금_구간의_설정온도를_그대로_쏜다(self):
        aircon = make_aircon(STORE_ID, zone_id=ZONE_ID)
        target = _target(aircon.id)
        bench = _Bench(
            aircons=[aircon],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
            targets={str(aircon.id): target},
        )
        await bench.usecase.execute()
        (command,) = bench.sent
        # 보내는 쪽(제어 워커)은 행의 노드 · 허브로 길을 잡는다. 발사 대상이 정한 그 둘이 행에 남아야 한다.
        assert command.node_id == UUID(target.ir_node_id)
        assert command.hub_id == UUID(target.hub_id)
        assert _wire(command) == {"power": True, "temp": 23, "mode": 1}

    @pytest.mark.asyncio
    async def test_켜기는_언제나_냉방이다(self):
        """모드를 안 실으면 펌웨어가 지금 모드를 유지해, 송풍으로 켜 둔 존이 온도만 바뀐 채
        계속 송풍이 된다. 시간표의 *"이 시각에 24도"* 는 냉방으로 24도라는 뜻이다."""
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 24)])
        await bench.usecase.execute()
        assert bench.payloads[0]["mode"] == 1  # COOL

    @pytest.mark.asyncio
    async def test_끄기는_운전_모드를_안_싣는다(self):
        """끌 때 모드를 실으면 꺼진 에어컨의 모드를 바꾸는 뜻 없는 명령이 된다."""
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), None)])
        await bench.usecase.execute()
        assert "mode" not in bench.payloads[0]

    @pytest.mark.asyncio
    async def test_끄기는_전원_끄기_하나로_나간다(self):
        # 시간표가 `None` 으로 적은 것은 끄기다 — 그때 온도를 실으면 켜라는 말이 된다.
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), None)])
        await bench.usecase.execute()
        assert bench.payloads[0] == {"power": False}

    @pytest.mark.asyncio
    async def test_존의_에어컨_전부에_같은_값을_쏜다(self):
        aircons = [make_aircon(STORE_ID, zone_id=ZONE_ID) for _ in range(2)]
        bench = _Bench(aircons=aircons, schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)])
        result = await bench.usecase.execute()
        assert result.commands_recorded == 2
        assert len(bench.payloads) == 2

    @pytest.mark.asyncio
    async def test_원장에_자동_출처로_남는다(self):
        # 감사의 정본은 로그가 아니라 이 표다. 누른 사람이 없으므로 `member_id` 가 빈다.
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)])
        await bench.usecase.execute()
        recorded = bench.command_repository.created[0]
        assert recorded.source is CommandSource.AUTO
        assert recorded.member_id is None
        # `mark_sent` 가 같은 payload 에 `mqtt_cmd_id` 를 얹으므로 두 칸만 견준다.
        assert recorded.payload["power"] is True
        assert recorded.payload["temp"] == 23

    @pytest.mark.asyncio
    async def test_보내지_않고_대기로_기록한다(self):
        # 버킷 계산은 브로커를 모른다. 보내는 일은 자동 큐 뒤의 제어 워커가 한다.
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)])
        await bench.usecase.execute()
        recorded = bench.command_repository.created[0]
        assert recorded.status is CommandStatus.PENDING
        assert recorded.sent_at is None

    @pytest.mark.asyncio
    async def test_쏠_대상이_아니면_아무것도_안_보낸다(self):
        # 허브가 오프라인이면 IR 이 나갈 길이 없다 — 원장에도 안 남긴다(보낸 적이 없다).
        aircon = make_aircon(STORE_ID, zone_id=ZONE_ID)
        bench = _Bench(
            aircons=[aircon],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
            targets={str(aircon.id): _target(aircon.id, hub_status="OFFLINE")},
        )
        result = await bench.usecase.execute()
        assert result.aircons_unreachable == 1
        assert bench.payloads == []
        assert bench.command_repository.created == []

    @pytest.mark.asyncio
    async def test_쏠_대상이_아닌_사유를_로그로_남긴다(self, caplog):
        aircon = make_aircon(STORE_ID, zone_id=ZONE_ID)
        bench = _Bench(
            aircons=[aircon],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
            targets={str(aircon.id): _target(aircon.id, ir_node_mac=None, ir_node_status=None)},
        )
        with caplog.at_level("INFO"):
            await bench.usecase.execute()
        events = [record._obs["event"] for record in caplog.records if hasattr(record, "_obs")]
        assert "zone_schedule_dispatch_unreachable" in events


class TestIsolation:
    @pytest.mark.asyncio
    async def test_한_존이_터져도_다음_매장이_돈다(self):
        other_store_id = uuid4()
        other_zone_id = uuid4()
        other_aircon = make_aircon(other_store_id, zone_id=other_zone_id)
        bench = _Bench(
            stores=[_store(), _store(store_id=other_store_id)],
            schedules=[
                _switch(datetime(2026, 1, 1, 7, 0).time(), 23),
                _switch(datetime(2026, 1, 1, 7, 0).time(), 26, zone_id=other_zone_id),
            ],
        )
        # 첫 매장의 존만 터지게 만든다.
        bench.zone_queries.views_by_store[other_store_id] = [
            ZoneWithAirconsView(
                zone=Zone(
                    id=other_zone_id,
                    store_id=other_store_id,
                    name="주방",
                    created_at=NOW,
                    updated_at=NOW,
                ),
                aircons=[other_aircon],
            )
        ]
        bench.command_queries.targets[str(other_aircon.id)] = _target(other_aircon.id)
        # 읽기는 매장 묶음으로 한 번이라 존 하나만 터뜨릴 수 없다 — 그 존의 원장 기록에서 터뜨린다.
        exploding_aircon_id = bench.zone_queries.views_by_store[STORE_ID][0].aircons[0].id
        bench.command_repository.fails_for = {exploding_aircon_id}
        result = await bench.usecase.execute()
        assert result.commands_recorded == 1
        assert bench.payloads[0] == {"power": True, "temp": 26, "mode": 1}

    @pytest.mark.asyncio
    async def test_매장_목록이_터지면_빈_결과로_접는다(self):
        bench = _Bench(schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)])
        bench.store_repository.raises = True
        result = await bench.usecase.execute()
        assert result.zones_examined == 0
        assert bench.payloads == []


class TestRule:
    """규칙 구간(`kind=RULE`) — S4 의 본체. 발사기와 존 목록이 같은 판정 함수를 쓴다는
    전제를 여기서 실측한다(`ZoneScheduleRuleJudgementService`·`ZoneTemperatureService`).

    좌표는 화요일 07:00 로 고정한다(`RULE_TIME`) — `NOW` 는 KST 화요일 07:05 라 그 전환점이
    지금을 지배한다(TestTickMoment 의 좌표와 같다).
    """

    @pytest.mark.asyncio
    async def test_상한_이상이면_그_조건의_설정온도를_쏜다(self):
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 25.0)]},
        )
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": True, "temp": 23, "mode": 1}

    @pytest.mark.asyncio
    async def test_상한보다_높아도_그_조건이_걸린다(self):
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 29.0)]},
        )
        result = await bench.usecase.execute()
        assert bench.payloads[0] == {"power": True, "temp": 23, "mode": 1}
        assert result.zones_dispatched == 1

    @pytest.mark.asyncio
    async def test_하한_이하이면_그_조건의_설정온도를_쏜다(self):
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 22.0)]},
        )
        result = await bench.usecase.execute()
        assert bench.payloads[0] == {"power": True, "temp": 26, "mode": 1}
        assert result.zones_dispatched == 1

    @pytest.mark.asyncio
    async def test_OFF_액션_조건이_걸리면_끄기를_쏜다(self):
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_LOW_OFF)],
            readings={STORE_ID: [_reading(ZONE_ID, 20.0)]},
        )
        result = await bench.usecase.execute()
        assert bench.payloads[0] == {"power": False}
        assert result.zones_dispatched == 1

    @pytest.mark.asyncio
    async def test_사이면_꺼짐을_쏜다(self):
        # 25 미만·22 초과 — 어느 조건에도 안 걸린다. 규칙은 "이럴 때만 켠다"라 꺼짐을 쏜다.
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 23.5)]},
        )
        result = await bench.usecase.execute()
        assert bench.payloads[0] == {"power": False}
        assert result.zones_dispatched == 1
        assert result.zones_examined == 1
        assert result.rule_no_reading == 0

    @pytest.mark.asyncio
    async def test_사이면_어느_존인지_관측_로그로_남긴다(self, caplog):
        """`IDLE` 이 어느 존에서 났는지 관측 로그로 남긴다 — 밤새 한 번도 안 걸린 규칙 존을
        짚을 수 있어야 한다. 형제 갈래와 같은 관례로 `zone_id` 를 싣는지를 잰다."""
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 23.5)]},
        )
        with caplog.at_level("INFO"):
            await bench.usecase.execute()
        idle = [
            record._obs
            for record in caplog.records
            if getattr(record, "_obs", {}).get("event") == "zone_rule_idle"
        ]
        assert len(idle) == 1
        assert idle[0]["payload"]["zone_id"] == str(ZONE_ID)
        assert idle[0]["payload"]["store_id"] == str(STORE_ID)
        assert idle[0]["payload"]["temperature_c"] == 23.5

    @pytest.mark.asyncio
    async def test_센서가_없으면_NO_READING이고_안_쏜다(self):
        bench = _Bench(schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)], readings={})
        result = await bench.usecase.execute()
        assert result.rule_no_reading == 1
        assert result.zones_dispatched == 0
        assert bench.payloads == []

    @pytest.mark.asyncio
    async def test_NO_READING도_어느_존인지_관측_로그로_남긴다(self, caplog):
        """`rule_no_reading` 은 틱 단위 카운트라 어느 존인지가 없다(2번 검수) — 이 로그가
        그 빈자리를 존 축으로 채운다."""
        bench = _Bench(schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)], readings={})
        with caplog.at_level("INFO"):
            await bench.usecase.execute()
        no_reading = [
            record._obs
            for record in caplog.records
            if getattr(record, "_obs", {}).get("event") == "zone_rule_no_reading"
        ]
        assert len(no_reading) == 1
        assert no_reading[0]["payload"]["zone_id"] == str(ZONE_ID)
        assert no_reading[0]["payload"]["store_id"] == str(STORE_ID)

    @pytest.mark.asyncio
    async def test_센서가_오래됐으면_NO_READING이다(self):
        stale = NOW - timedelta(minutes=15)
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 25.0, seen_at=stale)]},
        )
        result = await bench.usecase.execute()
        assert result.rule_no_reading == 1
        assert bench.payloads == []

    @pytest.mark.asyncio
    async def test_수동_모드면_규칙_판정_전에_건너뛴다(self):
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 25.0)]},
            mode_rows={ZONE_ID: _mode_row(OperationMode.MANUAL)},
        )
        result = await bench.usecase.execute()
        assert result.zones_skipped_manual == 1
        assert result.zones_dispatched == 0
        assert result.rule_no_reading == 0
        assert bench.payloads == []
        # 규칙을 볼 필요조차 없었다 — 리딩을 묻지 않는다.
        assert bench.reading_queries.asked == []

    @pytest.mark.asyncio
    async def test_자정_직후_틱도_규칙을_판정한다(self):
        bench = _Bench(
            schedules=[_rule_switch(MIDNIGHT, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 25.0)]},
            now=JUST_AFTER_MIDNIGHT,
        )
        result = await bench.usecase.execute()
        assert bench.payloads[0] == {"power": True, "temp": 23, "mode": 1}
        assert result.zones_dispatched == 1

    @pytest.mark.asyncio
    async def test_발동_시_구조화_로그를_남긴다(self, caplog):
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 25.0)]},
        )
        with caplog.at_level("INFO"):
            await bench.usecase.execute()
        fired = [
            record._obs
            for record in caplog.records
            if getattr(record, "_obs", {}).get("event") == "zone_rule_fired"
        ]
        assert len(fired) == 1
        payload = fired[0]["payload"]
        assert payload["temperature_c"] == 25.0
        assert payload["rule_id"] == "high-temp"
        assert payload["setpoint_c"] == 23

    @pytest.mark.asyncio
    async def test_매_틱_같은_값을_다시_쏜다(self):
        bench = _Bench(
            schedules=[_rule_switch(RULE_TIME, RULE_HIGH_LOW)],
            readings={STORE_ID: [_reading(ZONE_ID, 25.0)]},
        )
        await bench.usecase.execute()
        bench.usecase.clock = lambda: NOW + PERIOD
        await bench.usecase.execute()
        assert len(bench.payloads) == 2
        assert bench.payloads[0] == bench.payloads[1]

    @pytest.mark.asyncio
    async def test_리딩은_매장당_한_번만_묻는다(self):
        """존이 여럿이어도 매장 단위 일괄 — 존마다 물으면 N+1 이다."""
        other_zone_id = uuid4()
        aircons = [make_aircon(STORE_ID, zone_id=ZONE_ID), make_aircon(STORE_ID, zone_id=other_zone_id)]
        bench = _Bench(
            zones=[_zone(), _zone(zone_id=other_zone_id)],
            aircons=aircons,
            schedules=[
                _rule_switch(RULE_TIME, RULE_HIGH_LOW),
                _rule_switch(RULE_TIME, RULE_HIGH_LOW, zone_id=other_zone_id),
            ],
            readings={STORE_ID: [_reading(ZONE_ID, 25.0), _reading(other_zone_id, 22.0)]},
        )
        bench.command_queries.targets[str(aircons[1].id)] = _target(aircons[1].id)
        await bench.usecase.execute()
        assert bench.reading_queries.asked == [STORE_ID]


class TestStoreClosed:
    """매장이 쉬는 날 — 수동 모드와 같은 건너뛰기다. **끄기도 안 쏜다.**

    `NOW` 는 UTC 월요일 22:05 = KST **화요일**(2026-08-25) 07:05 다. 화요일만 쉬는 매장이
    건너뛰어지면 판정 날짜가 KST 로 접은 날짜라는 뜻이다 — UTC 날짜(월요일)로 판정하면
    영업일로 읽혀 명령이 나간다.
    """

    @pytest.mark.asyncio
    async def test_휴무일이면_그_매장_존에_아무_명령도_안_나간다(self, caplog):
        # 시간표는 06:00 에 꺼짐이다 — 평소라면 끄기가 재단언되는 자리라, 끄기조차 안
        # 나가는지가 여기서 갈린다.
        bench = _Bench(
            stores=[_store(business_hours=_business_hours(closed_days=("tue",)))],
            schedules=[_switch(datetime(2026, 1, 1, 6, 0).time(), None)],
        )

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute()

        assert bench.payloads == []
        assert bench.command_repository.created == []
        # 존 목록조차 안 읽는다 — 그래서 존은 하나도 안 센다.
        assert bench.zone_queries.asked == []
        assert bench.mode_repository.asked == []
        assert result.stores_skipped_closed == 1
        assert result.zones_examined == 0
        assert result.zones_dispatched == 0
        assert result.zones_skipped_manual == 0
        closed = [
            record._obs
            for record in caplog.records
            if getattr(record, "_obs", {}).get("event") == "zone_schedule_dispatch_store_closed"
        ]
        assert len(closed) == 1
        assert closed[0]["payload"] == {"store_id": str(STORE_ID), "on_date": "2026-08-25"}

    @pytest.mark.asyncio
    async def test_영업일은_지금과_똑같이_쏜다(self):
        # 월요일만 쉬는 매장 — KST 화요일인 지금은 영업일이다.
        bench = _Bench(
            stores=[_store(business_hours=_business_hours(closed_days=("mon",)))],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
        )

        result = await bench.usecase.execute()

        assert result.stores_skipped_closed == 0
        assert result.zones_examined == 1
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": True, "temp": 23, "mode": 1}

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "business_hours",
        [None, _business_hours(closed_days=WEEKDAY_KEYS)],
        ids=["값이_없다", "일곱_요일이_전부_비었다"],
    )
    async def test_영업시간이_없으면_판정하지_않고_평소대로_돈다(self, business_hours):
        # 설정하지 않은 매장을 매일 쉬는 매장으로 읽으면 그 매장의 제어가 통째로 선다.
        bench = _Bench(
            stores=[_store(business_hours=business_hours)],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
        )

        result = await bench.usecase.execute()

        assert result.stores_skipped_closed == 0
        assert result.zones_dispatched == 1
        assert bench.payloads[0] == {"power": True, "temp": 23, "mode": 1}

    @pytest.mark.asyncio
    async def test_날짜_예외로_쉬는_날도_건너뛴다(self):
        # 요일로는 매일 영업하지만 오늘(KST 2026-08-25)만 날짜 예외로 쉰다.
        bench = _Bench(
            stores=[
                _store(
                    business_hours=_business_hours(
                        overrides=[{"date": "2026-08-25", "closed": True, "reason": "임시 휴무"}]
                    )
                )
            ],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 23)],
        )

        result = await bench.usecase.execute()

        assert result.stores_skipped_closed == 1
        assert bench.zone_queries.asked == []
        assert bench.payloads == []

    @pytest.mark.asyncio
    async def test_쉬는_매장만_건너뛰고_다른_매장은_돈다(self):
        # 판정은 매장당 한 번이다 — 한 매장의 휴무가 옆 매장으로 새면 안 된다.
        open_store_id = uuid4()
        open_zone_id = uuid4()
        open_aircon = make_aircon(open_store_id, zone_id=open_zone_id)
        bench = _Bench(
            stores=[
                _store(business_hours=_business_hours(closed_days=("tue",))),
                _store(store_id=open_store_id),
            ],
            schedules=[_switch(datetime(2026, 1, 1, 7, 0).time(), 26, zone_id=open_zone_id)],
        )
        bench.zone_queries.views_by_store[open_store_id] = [
            ZoneWithAirconsView(
                zone=Zone(
                    id=open_zone_id, store_id=open_store_id, name="주방", created_at=NOW, updated_at=NOW
                ),
                aircons=[open_aircon],
            )
        ]
        bench.command_queries.targets[str(open_aircon.id)] = _target(open_aircon.id)

        result = await bench.usecase.execute()

        assert result.stores_skipped_closed == 1
        assert bench.zone_queries.asked == [open_store_id]
        assert result.commands_recorded == 1
        assert bench.payloads[0] == {"power": True, "temp": 26, "mode": 1}


def _many_stores_bench(count: int) -> _Bench:
    """매장 `count` 곳 — 곳마다 규칙 구간 존 하나 · 에어컨 하나 · 리딩 하나.

    읽기 다섯 갈래(존 · 시간표 · 모드 · 리딩 · 발사 대상)를 전부 지나는 모양이다.
    """
    stores = [_store(store_id=uuid4()) for _ in range(count)]
    bench = _Bench(stores=stores, zones=[], aircons=[], schedules=[], targets={})
    for store in stores:
        zone_id = uuid4()
        aircon = make_aircon(store.id, zone_id=zone_id)
        zone = Zone(id=zone_id, store_id=store.id, name="홀", created_at=NOW, updated_at=NOW)
        bench.zone_queries.views_by_store[store.id] = [ZoneWithAirconsView(zone=zone, aircons=[aircon])]
        bench.schedule_repository.schedules.append(_rule_switch(RULE_TIME, RULE_HIGH_LOW, zone_id=zone_id))
        bench.reading_queries.readings_by_store[store.id] = [_reading(zone_id, 25.0)]
        bench.command_queries.targets[str(aircon.id)] = _target(aircon.id)
    return bench


def _poison(bench: _Bench, read: str, *, store_id: UUID, zone_id: UUID, aircon_id: str) -> None:
    """한 매장의 행 하나가 나쁘다 — 그 행을 싣는 묶음 읽기와 그 키의 단건 읽기만 터진다."""
    # 단건 읽기의 키워드 인자 이름이 `zone_id` 라 나쁜 존은 다른 이름으로 든다.
    bad_zone = zone_id

    def _bad():
        raise ValueError("행을 도메인으로 못 세웠다")

    if read == "zones":
        batch, single = (
            bench.zone_queries.find_zones_with_aircons_for_stores,
            bench.zone_queries.find_zones_with_aircons,
        )
        bench.zone_queries.find_zones_with_aircons_for_stores = lambda store_ids: (
            _bad() if store_id in store_ids else batch(store_ids)
        )
        bench.zone_queries.find_zones_with_aircons = lambda key: _bad() if key == store_id else single(key)
    elif read == "schedules":
        batch, single = (
            bench.schedule_repository.find_on_weekday_for_stores,
            bench.schedule_repository.find_all,
        )
        bench.schedule_repository.find_on_weekday_for_stores = lambda *, store_ids, iso_weekday: (
            _bad() if store_id in store_ids else batch(store_ids=store_ids, iso_weekday=iso_weekday)
        )
        bench.schedule_repository.find_all = lambda *, store_id, zone_id: (
            _bad() if zone_id == bad_zone else single(store_id=store_id, zone_id=zone_id)
        )
    elif read == "modes":
        batch, single = bench.mode_repository.find_effective_for_zones, bench.mode_repository.find_effective
        bench.mode_repository.find_effective_for_zones = lambda *, zone_ids, now: (
            _bad() if zone_id in zone_ids else batch(zone_ids=zone_ids, now=now)
        )
        bench.mode_repository.find_effective = lambda *, zone_id, now: (
            _bad() if zone_id == bad_zone else single(zone_id=zone_id, now=now)
        )
    elif read == "readings":
        batch, single = (
            bench.reading_queries.list_store_aircon_snapshots_for_stores,
            bench.reading_queries.list_store_aircon_snapshots,
        )
        bench.reading_queries.list_store_aircon_snapshots_for_stores = lambda store_ids: (
            _bad() if str(store_id) in store_ids else batch(store_ids)
        )
        bench.reading_queries.list_store_aircon_snapshots = lambda key: (
            _bad() if key == str(store_id) else single(key)
        )
    elif read == "targets":
        batch, single = (
            bench.command_queries.get_manual_control_targets,
            bench.command_queries.get_manual_control_target,
        )
        bench.command_queries.get_manual_control_targets = lambda store_ids, aircon_ids: (
            _bad() if aircon_id in aircon_ids else batch(store_ids, aircon_ids)
        )
        bench.command_queries.get_manual_control_target = lambda key_store, key_aircon: (
            _bad() if key_aircon == aircon_id else single(key_store, key_aircon)
        )


def _read_calls(bench: _Bench) -> dict[str, int]:
    """읽기 포트마다 부른 횟수."""
    return {
        "zones": bench.zone_queries.calls,
        "schedules": bench.schedule_repository.calls,
        "modes": bench.mode_repository.calls,
        "readings": bench.reading_queries.calls,
        "targets": bench.command_queries.calls,
    }


def _events(caplog) -> list[tuple[str, dict]]:
    return [
        (record._obs["event"], record._obs["payload"]) for record in caplog.records if hasattr(record, "_obs")
    ]


class TestBatchReads:
    """틱은 매장을 200곳씩 묶어 읽는다 — 매장이 늘어도 읽기 왕복이 따라 늘지 않는다.

    판정은 읽은 값으로 메모리에서 한다. 판정 순서 · 관측 이벤트 · 결과 카운트는 묶기 전과 같다.
    묶음 읽기가 터지면 그 묶음만 매장(또는 존 · 에어컨)마다 따로 다시 읽는다 — 실패는 따로
    읽다 터진 자리에만 남고, 나머지는 평소대로 돈다.
    """

    @pytest.mark.asyncio
    async def test_매장이_늘어도_읽기_포트_호출_수가_그대로다(self):
        one = _many_stores_bench(1)
        many = _many_stores_bench(30)

        await one.usecase.execute()
        result = await many.usecase.execute()

        assert result.commands_recorded == 30
        assert _read_calls(many) == _read_calls(one)

    @pytest.mark.asyncio
    async def test_매장_200곳이_한_묶음이다(self):
        bench = _many_stores_bench(201)

        result = await bench.usecase.execute()

        assert result.zones_examined == 201
        assert result.commands_recorded == 201
        assert _read_calls(bench) == {"zones": 2, "schedules": 2, "modes": 2, "readings": 2, "targets": 2}

    @pytest.mark.asyncio
    async def test_존_읽기가_다_터지면_매장마다_list_zones_실패를_남긴다(self, caplog):
        bench = _many_stores_bench(3)

        def _explode(*args, **kwargs):
            raise RuntimeError("존을 못 읽었다")

        bench.zone_queries.find_zones_with_aircons_for_stores = _explode
        bench.zone_queries.find_zones_with_aircons = _explode

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute()

        failures = [p for e, p in _events(caplog) if e == "zone_schedule_dispatch_failed"]
        assert [(p["phase"], p["store_id"]) for p in failures] == [
            ("list_zones", str(store.id)) for store in bench.store_repository.stores
        ]
        assert result.zones_examined == 0
        assert bench.payloads == []

    @pytest.mark.asyncio
    async def test_발사_대상_읽기가_다_터지면_존마다_zone_cycle_실패를_남긴다(self, caplog):
        bench = _many_stores_bench(3)

        def _explode(*args, **kwargs):
            raise RuntimeError("대상을 못 읽었다")

        bench.command_queries.get_manual_control_targets = _explode
        bench.command_queries.get_manual_control_target = _explode

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute()

        failures = [p for e, p in _events(caplog) if e == "zone_schedule_dispatch_failed"]
        assert [(p["phase"], p["store_id"]) for p in failures] == [
            ("zone_cycle", str(store.id)) for store in bench.store_repository.stores
        ]
        # 대상을 읽기 전까지의 판정은 그대로 남는다 — 규칙이 걸린 뒤 발사에서 끊긴다.
        assert [e for e, _ in _events(caplog)].count("zone_rule_fired") == 3
        assert result.zones_examined == 3
        assert result.zones_dispatched == 3
        assert result.commands_recorded == 0
        assert bench.command_repository.created == []

    @pytest.mark.asyncio
    async def test_리딩_읽기가_다_터지면_규칙_존마다_zone_cycle_실패를_남긴다(self, caplog):
        bench = _many_stores_bench(2)

        def _explode(*args, **kwargs):
            raise RuntimeError("리딩을 못 읽었다")

        bench.reading_queries.list_store_aircon_snapshots_for_stores = _explode
        bench.reading_queries.list_store_aircon_snapshots = _explode

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute()

        failures = [p for e, p in _events(caplog) if e == "zone_schedule_dispatch_failed"]
        assert [p["phase"] for p in failures] == ["zone_cycle", "zone_cycle"]
        assert result.zones_examined == 2
        assert result.zones_dispatched == 0
        assert bench.payloads == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("read", ["zones", "schedules", "modes", "readings", "targets"])
    async def test_한_매장의_나쁜_행은_그_매장만_막는다(self, caplog, read):
        """묶음 읽기는 한 행만 나빠도 통째로 터진다 — 그 묶음을 따로 다시 읽어 그 자리만 실패로 남긴다."""
        bench = _many_stores_bench(3)
        good_a, bad, good_c = bench.store_repository.stores
        bad_view = bench.zone_queries.views_by_store[bad.id][0]
        bad_zone_id = bad_view.zone.id
        bad_aircon_id = str(bad_view.aircons[0].id)
        _poison(bench, read, store_id=bad.id, zone_id=bad_zone_id, aircon_id=bad_aircon_id)

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute()

        events = _events(caplog)
        failures = [
            (p["phase"], p["store_id"], p.get("zone_id"))
            for e, p in events
            if e == "zone_schedule_dispatch_failed"
        ]
        expected_phase = "list_zones" if read == "zones" else "zone_cycle"
        expected_zone = None if read == "zones" else str(bad_zone_id)
        assert failures == [(expected_phase, str(bad.id), expected_zone)]
        assert [p["store_id"] for e, p in events if e == "zone_schedule_dispatch"] == [
            str(good_a.id),
            str(good_c.id),
        ]
        assert result.commands_recorded == 2

    @pytest.mark.asyncio
    async def test_묶음_읽기가_멀쩡하면_따로_읽지_않는다(self):
        bench = _many_stores_bench(3)

        def _forbidden(*args, **kwargs):
            raise AssertionError("묶음이 멀쩡한데 따로 읽었다")

        bench.zone_queries.find_zones_with_aircons = _forbidden
        bench.schedule_repository.find_all = _forbidden
        bench.mode_repository.find_effective = _forbidden
        bench.reading_queries.list_store_aircon_snapshots = _forbidden
        bench.command_queries.get_manual_control_target = _forbidden

        result = await bench.usecase.execute()

        assert result.commands_recorded == 3

    @pytest.mark.asyncio
    async def test_이벤트_차례가_매장_존_차례_그대로다(self, caplog):
        """쉬는 매장 · 수동 존 · 규칙 존 · 시간표 존이 섞여도 이벤트가 매장 → 존 차례로 나간다."""
        closed_store = _store(store_id=uuid4(), business_hours=_business_hours(closed_days=("tue",)))
        open_store = _store(store_id=uuid4())
        manual_zone, rule_zone, plain_zone = (
            Zone(id=uuid4(), store_id=open_store.id, name=name, created_at=NOW, updated_at=NOW)
            for name in ("수동", "규칙", "평소")
        )
        rule_aircon = make_aircon(open_store.id, zone_id=rule_zone.id)
        plain_aircon = make_aircon(open_store.id, zone_id=plain_zone.id)
        bench = _Bench(
            stores=[closed_store, open_store],
            zones=[],
            aircons=[],
            schedules=[
                _switch(RULE_TIME, 23, zone_id=manual_zone.id),
                _rule_switch(RULE_TIME, RULE_HIGH_LOW, zone_id=rule_zone.id),
            ],
            mode_rows={manual_zone.id: _mode_row(OperationMode.MANUAL, zone_id=manual_zone.id)},
            readings={open_store.id: [_reading(rule_zone.id, 25.0)]},
            targets={
                str(rule_aircon.id): _target(rule_aircon.id),
                str(plain_aircon.id): _target(plain_aircon.id),
            },
        )
        bench.zone_queries.views_by_store[open_store.id] = [
            ZoneWithAirconsView(zone=manual_zone, aircons=[]),
            ZoneWithAirconsView(zone=rule_zone, aircons=[rule_aircon]),
            ZoneWithAirconsView(zone=plain_zone, aircons=[plain_aircon]),
        ]

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute()

        assert [(e, p.get("store_id"), p.get("zone_id")) for e, p in _events(caplog)] == [
            ("zone_schedule_dispatch_store_closed", str(closed_store.id), None),
            ("zone_schedule_dispatch_skipped", str(open_store.id), str(manual_zone.id)),
            ("zone_rule_fired", str(open_store.id), str(rule_zone.id)),
            ("zone_schedule_dispatch_run_missing", str(open_store.id), str(plain_zone.id)),
            # 기록은 판정이 끝난 뒤 묶음으로 한 번이라 판정 이벤트 뒤에 같은 차례로 나간다.
            ("zone_schedule_dispatch", str(open_store.id), str(rule_zone.id)),
            ("zone_schedule_dispatch", str(open_store.id), str(plain_zone.id)),
        ]
        assert result.stores_skipped_closed == 1
        assert result.zones_examined == 3
        assert result.zones_skipped_manual == 1
        assert result.zones_dispatched == 2
        assert result.commands_recorded == 2


class TestStoreIsolation:
    """매장 하나의 오류는 그 매장에서 그친다. 같은 버킷의 나머지 매장은 계속 돈다."""

    @pytest.mark.asyncio
    async def test_영업시간_판정이_터진_매장만_빠지고_나머지는_돈다(self, caplog):
        broken_hours = _business_hours()
        bad = _store(store_id=uuid4(), business_hours=broken_hours)
        good = _store(store_id=uuid4())

        class _Exploding(StoreBusinessHoursService):
            def is_closed_on(self, business_hours, on_date):
                if business_hours is broken_hours:
                    raise ValueError("영업시간을 못 읽었다")
                return super().is_closed_on(business_hours, on_date)

        bench = _Bench(stores=[bad, good], business_hours_service=_Exploding())

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute()

        failures = [p for e, p in _events(caplog) if e == "zone_schedule_dispatch_failed"]
        assert [(p["phase"], p["store_id"]) for p in failures] == [("business_hours", str(bad.id))]
        assert bench.zone_queries.asked == [good.id]
        assert result.zones_dispatched == 1


def _auto_row(aircon_id: UUID, *, tick_at: datetime) -> DeviceCommand:
    """자동 틱이 이미 기록해 둔 명령 한 행. 대기 상태로 태어난다."""
    return DeviceCommand.issue(
        command_type=CommandType.IR_SEND,
        payload={"power": False},
        source=CommandSource.AUTO,
        now=tick_at,
        aircon_id=aircon_id,
        node_id=uuid4(),
        hub_id=uuid4(),
        cmd_id=9,
        tick_at=tick_at,
    )


class TestRecordAndQueue:
    """버킷 하나의 명령은 묶어 기록하고, 그 id 를 자동 큐에 한 통으로 싣는다. 보내는 것은 제어 워커다."""

    @pytest.mark.asyncio
    async def test_버킷_하나의_명령은_자동_큐에_한_통으로_실린다(self):
        aircons = [make_aircon(STORE_ID, zone_id=ZONE_ID) for _ in range(2)]
        bench = _Bench(aircons=aircons, now=BOUNDARY)

        await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        (job,) = bench.job_queue.jobs
        assert (job.tick_at, job.k, job.part) == (BOUNDARY, 0, 0)
        assert job.command_ids == [command.id for command in bench.command_repository.created]

    @pytest.mark.asyncio
    async def test_명령에_신호의_경계_시각을_적는다(self):
        bench = _Bench(now=BOUNDARY + timedelta(seconds=40))

        await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        assert bench.command_repository.created[0].tick_at == BOUNDARY

    @pytest.mark.asyncio
    async def test_명령은_묶음으로_한_번에_넣는다(self):
        aircons = [make_aircon(STORE_ID, zone_id=ZONE_ID) for _ in range(3)]
        bench = _Bench(aircons=aircons)

        await bench.usecase.execute()

        assert bench.command_repository.many_calls == 1
        assert len(bench.command_repository.created) == 3

    @pytest.mark.asyncio
    async def test_번호는_명령마다_하나씩_받는다(self):
        aircons = [make_aircon(STORE_ID, zone_id=ZONE_ID) for _ in range(2)]
        bench = _Bench(aircons=aircons)

        await bench.usecase.execute()

        assert [command.cmd_id for command in bench.command_repository.created] == [1, 2]

    @pytest.mark.asyncio
    async def test_같은_틱이_두_번_와도_명령은_하나다(self):
        # 펼치다 끊겨 같은 버킷이 두 번 오는 경우다. 첫 번째가 기록만 하고 큐에 넣기 전에 죽었을 수 있어,
        # 아직 대기인 행은 두 번째 묶음에 다시 싣는다.
        bench = _Bench(now=BOUNDARY)

        await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)
        again = await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        (command,) = bench.command_repository.created
        assert [job.command_ids for job in bench.job_queue.jobs] == [[command.id], [command.id]]
        assert (again.commands_recorded, again.commands_requeued) == (0, 1)

    @pytest.mark.asyncio
    async def test_다시_싣는_명령은_번호를_새로_받지_않는다(self):
        waiting, fresh = make_aircon(STORE_ID, zone_id=ZONE_ID), make_aircon(STORE_ID, zone_id=ZONE_ID)
        bench = _Bench(
            aircons=[waiting, fresh], existing=[_auto_row(waiting.id, tick_at=BOUNDARY)], now=BOUNDARY
        )

        await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        (created,) = bench.command_repository.created
        assert (created.aircon_id, created.cmd_id) == (fresh.id, 1)

    @pytest.mark.asyncio
    async def test_같은_틱의_명령이_이미_나갔으면_다시_싣지_않는다(self):
        aircon = make_aircon(STORE_ID, zone_id=ZONE_ID)
        sent = _auto_row(aircon.id, tick_at=BOUNDARY)
        sent.mark_sent(now=BOUNDARY)
        bench = _Bench(aircons=[aircon], existing=[sent], now=BOUNDARY)

        result = await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        assert bench.command_repository.created == []
        assert bench.job_queue.jobs == []
        assert result.commands_skipped_existing == 1

    @pytest.mark.asyncio
    async def test_더_새_틱의_명령이_있으면_넣지_않는다(self):
        # 늦게 온 옛 버킷이다. 더 새 틱이 이미 그 에어컨의 값을 정했다.
        aircon = make_aircon(STORE_ID, zone_id=ZONE_ID)
        newer = _auto_row(aircon.id, tick_at=BOUNDARY + PERIOD)
        bench = _Bench(aircons=[aircon], existing=[newer], now=BOUNDARY + PERIOD)

        result = await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        assert bench.command_repository.created == []
        assert bench.job_queue.jobs == []
        assert result.commands_skipped_existing == 1

    @pytest.mark.asyncio
    async def test_옛_틱의_명령은_새_명령을_막지_않는다(self):
        aircon = make_aircon(STORE_ID, zone_id=ZONE_ID)
        older = _auto_row(aircon.id, tick_at=BOUNDARY - PERIOD)
        bench = _Bench(aircons=[aircon], existing=[older], now=BOUNDARY)

        result = await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        assert len(bench.command_repository.created) == 1
        assert result.commands_recorded == 1

    @pytest.mark.asyncio
    async def test_실을_명령이_없으면_큐에_넣지_않는다(self):
        aircon = make_aircon(STORE_ID, zone_id=ZONE_ID)
        bench = _Bench(aircons=[aircon], targets={str(aircon.id): _target(aircon.id, hub_status="OFFLINE")})

        await bench.usecase.execute()

        assert bench.job_queue.jobs == []

    @pytest.mark.asyncio
    async def test_한_통의_한도를_넘는_버킷만_조각으로_나눈다(self, monkeypatch):
        monkeypatch.setattr(dispatch_module, "SCHEDULED_COMMANDS_PER_MESSAGE", 2)
        aircons = [make_aircon(STORE_ID, zone_id=ZONE_ID) for _ in range(3)]
        bench = _Bench(aircons=aircons, now=BOUNDARY)

        await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        created = [command.id for command in bench.command_repository.created]
        assert [(job.part, job.command_ids) for job in bench.job_queue.jobs] == [
            (0, created[:2]),
            (1, created[2:]),
        ]
        assert {(job.tick_at, job.k) for job in bench.job_queue.jobs} == {(BOUNDARY, 0)}

    @pytest.mark.asyncio
    async def test_자동_큐에_못_넣으면_예외를_올린다(self):
        # 버킷 메시지가 큐에 남아 다시 온다. 그때 대기인 행을 다시 싣는다.
        bench = _Bench(queue_fails=True, now=BOUNDARY)

        with pytest.raises(RuntimeError):
            await bench.usecase.execute_bucket(k=0, buckets=1, tick_at=BOUNDARY)

        assert len(bench.command_repository.created) == 1

    @pytest.mark.asyncio
    async def test_묶음_넣기가_터지면_한_행씩_다시_넣고_터진_행만_빠진다(self, caplog):
        bad, good = make_aircon(STORE_ID, zone_id=ZONE_ID), make_aircon(STORE_ID, zone_id=ZONE_ID)
        bench = _Bench(aircons=[bad, good])
        bench.command_repository.fails_for = {bad.id}

        with caplog.at_level("INFO"):
            result = await bench.usecase.execute()

        assert [command.aircon_id for command in bench.sent] == [good.id]
        assert (result.commands_recorded, result.commands_record_failed) == (1, 1)
        failures = [p for e, p in _events(caplog) if e == "zone_schedule_dispatch_failed"]
        assert [(p["phase"], p["aircon_id"]) for p in failures] == [("record", str(bad.id))]

    @pytest.mark.asyncio
    async def test_기록된_자동_명령을_못_읽으면_그_묶음은_넣지_않는다(self, caplog):
        # 못 읽은 채 넣으면 같은 틱 두 번을 거를 수 없다. 다음 틱이 다시 정한다.
        bench = _Bench()
        bench.command_repository.find_fails = True

        with caplog.at_level("INFO"):
            await bench.usecase.execute()

        assert bench.command_repository.created == []
        assert bench.job_queue.jobs == []
        failures = [p for e, p in _events(caplog) if e == "zone_schedule_dispatch_failed"]
        assert [p["phase"] for p in failures] == ["scheduled_commands"]
