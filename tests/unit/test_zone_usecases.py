"""존 창구 일곱의 단위 테스트 — Fake 저장소로 돈다.

여기서 재는 것은 **유즈케이스가 소유한 것들**이다: 절차의 순서(감사가 저장 뒤인가), 부재를
어휘로 옮기는 자리(포트의 `None` → `ZONE_NOT_FOUND`), 이름 충돌 선판정, 남의 매장 에어컨
거절이 **저장 전에** 나가는가, 그리고 주입된 시계를 실제로 쓰는가.

**여기서 안 재는 것**: 발행 SQL·락 순서(`tests/unit/test_zone_repository_contract.py` ·
`tests/integration/test_postgres_zone_repository_db.py`)와 응답 바이트(`tests/wire/`).

NOTE `FakeZoneQueries` 를 이 파일에 두고 `tests/conftest.py` 로 안 올린 것은 오늘 쓰는
    테스트가 여기뿐이기 때문이다. 두 번째 소비자가 생기면 그때 올린다. `FakeZoneRepository`
    도 오늘 소비자는 이 파일 하나다 — conftest 에 있는 것은 형제 대역
    (`FakeDeviceRepository` 의 `aircons` dict)과 같은 객체를 공유해야 배정이 한 세상에서
    움직이기 때문이고, 그 공유는 conftest 밖에서 못 세운다.
"""

from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from typing import Optional
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router

from app.common.error import AppException, StoreErrorCode, ZoneErrorCode
from app.core.application.zone.zone.assign_aircon_to_zone_usecase import AssignAirconToZoneUsecase
from app.core.application.zone.zone.create_zone_usecase import CreateZoneUsecase
from app.core.application.zone.zone.delete_zone_usecase import DeleteZoneUsecase
from app.core.application.zone.zone.detach_aircon_from_zone_usecase import DetachAirconFromZoneUsecase
from app.core.application.zone.zone.get_zone_detail_usecase import GetZoneDetailUsecase
from app.core.application.zone.zone.list_zones_usecase import (
    ListZonesUsecase,
    MobileZoneListResult,
)
from app.core.application.zone.zone.update_zone_usecase import UpdateZoneUsecase
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.enums.rule_judgement_state import RuleJudgementState
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.values.rule import RuleCondition, ZoneScheduleRule
from app.core.domain.services.zone.zone_schedule_rule_judgement_service import (
    ZoneScheduleRuleJudgementService,
)
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_service import ZoneService
from app.core.domain.services.zone.zone_temperature_service import ZoneTemperatureService
from app.core.ports.contracts.store import StoreAirconSnapshotView
from app.core.ports.contracts.zone import (
    ZoneScheduleRunView,
    ZoneWithAirconsView,
    ZoneWithModeView,
)
from app.core.ports.queries.zone_mode_queries import ZoneModeQueries
from app.core.ports.queries.zone_queries import ZoneQueries
from app.core.ports.queries.zone_schedule_queries import ZoneScheduleQueries
from tests.conftest import (
    FakeDeviceRepository,
    FakeStoreQueries,
    FakeUnitOfWork,
    FakeZoneRepository,
    FakeZoneScheduleRepository,
    make_aircon,
)

# `member_id` 는 회원 UUID 의 문자열 표기다 — 감사의 행위자가 그것을 UUID 로 되돌려 받으므로
# 아무 문자열이나 쓰면 실물이 안 세우는 세상을 재게 된다.
ADMIN = DashboardSession(
    member_id="019700aa-0000-7000-8000-0000000000a1", email="a@example.com", is_platform_admin=True
)
# 판정은 포트를 안 드는 도메인 서비스다 — 창구도 대역도 같은 인스턴스를 쓴다.
ZONE_MODE_SERVICE = ZoneModeService()
ZONE_TEMPERATURE_SERVICE = ZoneTemperatureService()
RULE_JUDGEMENT_SERVICE = ZoneScheduleRuleJudgementService()

NOW = datetime(2026, 8, 14, 9, 0, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 8, 14, 10, 0, 0, tzinfo=timezone.utc)


class FakeZoneQueries(ZoneQueries):
    """조회 포트 대역 — 정본 대역의 상태를 읽어 조인 투영을 만든다.

    실물도 같은 두 테이블(`zones` · `aircons.zone_id`)을 보므로, 배정을 두 벌로 들지 않고
    에어컨의 `zone_id` 를 그대로 읽는다. 두 벌이면 배정이 한쪽만 움직여 테스트가 실물과
    다른 세상을 본다 — 그 dict 는 `FakeDeviceRepository` 와 공유하는 같은 객체다.
    """

    def __init__(self, repository: FakeZoneRepository, aircons: dict[UUID, Aircon]):
        self.repository = repository
        self.aircons = aircons

    def find_zones_with_aircons(self, store_id: UUID) -> list[ZoneWithAirconsView]:
        return [self._view(zone) for zone in self.repository.find_all(store_id=store_id)]

    def find_zone_with_aircons(self, store_id: UUID, zone_id: UUID) -> Optional[ZoneWithAirconsView]:
        zone = self.repository.find(store_id=store_id, zone_id=zone_id)
        return self._view(zone) if zone is not None else None

    def _view(self, zone) -> ZoneWithAirconsView:
        assigned = sorted(
            (aircon for aircon in self.aircons.values() if aircon.zone_id == zone.id),
            key=lambda aircon: str(aircon.id),
        )
        return ZoneWithAirconsView(zone=zone, aircons=assigned)


class FakeZoneModeQueries(ZoneModeQueries):
    """모드 조회 포트 대역 — 지시 목록을 도메인 판정에 물어 투영을 세운다.

    실물도 같은 술어를 SQL 로 옮긴 것이라(`PostgresZoneModeQueries`), 여기서 판정을 손으로
    다시 짜면 대역만 아는 세상이 생긴다. 그래서 모드는 `ZoneModeService.resolve_mode` 에게 묻고 *"다음
    전환"* 만 여기서 고른다.

    **존이 주어다** — 지시가 하나도 없는 존도 목록에 뜨고 그때 모드는 `AUTO` 다.
    """

    def __init__(self, repository: FakeZoneRepository):
        self.repository = repository
        self.directives: dict[UUID, list[ZoneOperationMode]] = {}

    def find_modes_by_store(self, *, store_id: UUID, now: datetime) -> list[ZoneWithModeView]:
        return [self._view(zone, now) for zone in self.repository.find_all(store_id=store_id)]

    def _view(self, zone, now: datetime) -> ZoneWithModeView:
        rows = [row for row in self.directives.get(zone.id, []) if row.cancelled_at is None]
        started = [row for row in rows if row.effective_at <= now]
        latest = max(started, key=lambda row: row.effective_at, default=None)
        return ZoneWithModeView(
            zone_id=zone.id,
            zone_name=zone.name,
            mode=ZONE_MODE_SERVICE.resolve_mode(rows, now),
            effective_at=latest.effective_at if latest is not None else None,
            until=min((row.effective_at for row in rows if row.effective_at > now), default=None),
        )


class FakeZoneScheduleQueries(ZoneScheduleQueries):
    """시간표 조회 포트 대역 — 심은 전환점을 **도메인 판정에 물어** 투영을 세운다.

    실물도 같은 술어를 문장으로 옮긴 것이라(`PostgresZoneScheduleQueries`), 여기서 판정을
    손으로 다시 짜면 대역만 아는 세상이 생긴다. 그래서 *"지금 구간"* 과 *"다음 전환"* 을
    `ZoneScheduleService` 에게 묻는다 — 그 서비스가 읽는 정본 포트 자리에 이 대역이 직접
    서고(`find_all`), 존 하나씩 읽는 그 모양이 목록에서 N+1 이 되는 것이 이 조회가 선 이유다.

    **답이 없는 존은 줄이 안 선다** — 실물 계약이 그렇다(`ZoneScheduleQueries` docstring).
    """

    def __init__(self, repository: FakeZoneRepository):
        self.repository = repository
        self.schedules: dict[UUID, list[ZoneSchedule]] = {}
        self.service = ZoneScheduleService(self)
        # 목록이 이 포트를 몇 번 묻는가. 존 수만큼 늘면 N+1 이라 화면이 그리는 존 수만큼
        # 문장이 나간다 — 그것을 재는 자리가 아래 테스트 하나다.
        self.calls = 0

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        """정본 포트의 읽기 슬롯 — 판정이 이 자리를 지난다(대역이 두 역을 겸한다)."""
        return list(self.schedules.get(zone_id, []))

    def find_runs_by_store(self, *, store_id: UUID, iso_weekday: int, at: time) -> list[ZoneScheduleRunView]:
        self.calls += 1
        views = []
        for zone in self.repository.find_all(store_id=store_id):
            run = self.service.run_of(store_id=store_id, zone_id=zone.id, iso_weekday=iso_weekday, at=at)
            upcoming = self.service.next_switch(
                store_id=store_id, zone_id=zone.id, iso_weekday=iso_weekday, at=at
            )
            if run is None and upcoming is None:
                continue
            views.append(
                ZoneScheduleRunView(
                    zone_id=zone.id,
                    # 답이 없는 존(`run is None`)도 `OFF` 다 — 실물 구현
                    # (`PostgresZoneScheduleQueries.find_runs_by_store`)과 같은 기본값이다.
                    kind=run.kind if run is not None else ScheduleKind.OFF,
                    setpoint_c=run.setpoint_c if run is not None else None,
                    next_switch_at=upcoming.at if upcoming is not None else None,
                    next_schedule_kind=upcoming.kind if upcoming is not None else None,
                    next_setpoint_c=upcoming.setpoint_c if upcoming is not None else None,
                    rule=run.rule if run is not None else None,
                )
            )
        return views


class RewindingUnitOfWork:
    """경계 대역 — 최상위가 예외로 나가면 **존 대역과 시간표 대역을 함께 되감는다.**

    `tests/conftest.py` 의 `FakeUnitOfWork` 를 안 쓰는 이유는 그쪽이 되감기를 일부러
    흉내내지 않아서다(그 클래스 docstring). 여기서 재려는 문장이 *"자정 행이 못 서면 존도
    안 남는다"* 라, 되감기가 없으면 존 저장을 `with` 밖으로 도로 빼도 표가 초록으로 남는다.
    형제 창구의 같은 자리가 같은 모양의 대역을 쓴다
    (`tests/unit/test_zone_schedule_usecases.py` 의 `RecordingUnitOfWork`).

    중첩은 흉내내지 않는다 — 존 생성 창구의 쓰기는 저장소 포트를 바로 부르므로 안쪽에서
    경계를 다시 여는 자리가 없다.

    되감기 대역으로 재는 것이 실 트랜잭션의 롤백은 아니다 — 그것은
    `tests/integration/test_transaction_boundary_db.py` 가 실 DB 로 잰다.
    """

    def __init__(self, zone_repository: FakeZoneRepository, schedule_repository: FakeZoneScheduleRepository):
        self.zone_repository = zone_repository
        self.schedule_repository = schedule_repository
        self.entered = 0
        self.committed = 0
        self.rolled_back = 0
        self._zones: dict[UUID, object] = {}
        self._schedules: dict[UUID, list] = {}

    def __enter__(self) -> "RewindingUnitOfWork":
        self._zones = dict(self.zone_repository.zones)
        self._schedules = {
            zone_id: list(rows) for zone_id, rows in self.schedule_repository.schedules.items()
        }
        self.entered += 1
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if exc_type is None:
            self.committed += 1
            return
        self.rolled_back += 1
        self.zone_repository.zones = self._zones
        self.schedule_repository.schedules = self._schedules
        # 예외를 삼키지 않는다 — None 반환(실물과 같다).


@pytest.fixture
def store_id() -> UUID:
    return uuid4()


@pytest.fixture
def world(
    fake_repo: FakeDeviceRepository,
    fake_zone_repo: FakeZoneRepository,
    fake_store_queries: FakeStoreQueries,
    store_id,
):
    """매장 하나와 그 매장 에어컨 둘, 남의 매장 에어컨 하나가 심긴 세상.

    배정은 에어컨이 든다(`aircons.zone_id`) — 두 대역이 그 dict 를 공유하므로 배정을
    어느 쪽으로 바꿔도 다른 쪽이 같은 것을 본다.
    """
    fake_store_queries.stores.add(store_id)
    aircons: dict[UUID, Aircon] = fake_repo.aircons
    for name in ("I1", "I2"):
        aircon = make_aircon(store_id, name=name)
        aircons[aircon.id] = aircon
    foreign = make_aircon(uuid4(), name="남의 매장 에어컨")
    aircons[foreign.id] = foreign

    queries = FakeZoneQueries(fake_zone_repo, aircons)
    service = ZoneService(fake_zone_repo, fake_store_queries)
    # 존을 열면 이레의 `00:00` 전환점이 함께 선다 — 그 쓰기가 갈 자리와 둘을 묶는 경계다.
    schedules = FakeZoneScheduleRepository(fake_zone_repo)
    unit_of_work = FakeUnitOfWork()
    own = [aircon_id for aircon_id, aircon in aircons.items() if aircon.store_id == store_id]
    # 창구마다 받는 것이 다르다 — 판정이 있는 둘(생성·수정)만 서비스를 받고, 나머지는 포트를
    # 직접 받는다(`ZoneService` 모듈 docstring). 해제는 `aircons` 정본 포트 하나만 받고,
    # 배정은 존 실재 판정이 앞에 있어 존 포트까지 함께 받는다.
    return {
        "service": service,
        "queries": queries,
        "mode_queries": FakeZoneModeQueries(fake_zone_repo),
        # 매장 축 조회 — 목록 창구가 존 대표 온도의 재료를 여기서 읽는다.
        "store_queries": fake_store_queries,
        # 시간표 축 조회 — *"지금 몇 도로 돌고 언제 바뀌나"* 가 여기서 온다.
        "schedule_queries": FakeZoneScheduleQueries(fake_zone_repo),
        "repo": fake_zone_repo,
        "schedule_repo": schedules,
        "unit_of_work": unit_of_work,
        "aircon_repo": fake_repo,
        "aircons": aircons,
        "own_aircon_ids": sorted(own, key=str),
        "foreign_aircon_id": foreign.id,
    }


def audit_records(caplog, event: str) -> list:
    return [record for record in caplog.records if getattr(record, "_obs", {}).get("event") == event]


def _list(world, store_id, *, now=NOW):
    """목록 창구 — 조회 포트 **넷**(존 · 모드 · 매장 · 시간표)과 판정 하나를 받는다.

    시각은 배지 판정 · 대표 온도의 stale 판정 · 시간표 좌표가 함께 쓴다 — 한 값이라야
    목록 안에서 안 어긋난다. 시간표만 그 값을 매장 벽시계로 접어 쓴다.
    """
    return ListZonesUsecase(
        world["queries"],
        world["mode_queries"],
        world["store_queries"],
        world["schedule_queries"],
        ZONE_MODE_SERVICE,
        ZONE_TEMPERATURE_SERVICE,
        RULE_JUDGEMENT_SERVICE,
        clock=lambda: now,
    ).execute(store_id)


def _reading(zone_id, temperature_c, *, seen_at=NOW):
    """에어컨 한 대의 최신 리딩 — 대표 온도의 재료다. 실물과 같은 투영 모양이다."""
    return StoreAirconSnapshotView(
        aircon_id=str(uuid4()),
        aircon_name="에어컨",
        zone_id=str(zone_id) if zone_id is not None else None,
        latest_temperature_c=temperature_c,
        latest_sensor_seen_at=seen_at,
    )


def _directive(zone_id, mode, effective_at, *, now=NOW):
    """모드 지시 한 건 — 대역에 심을 재료다. 창구가 세우는 것과 같은 모양이다."""
    return ZoneOperationMode(
        id=uuid4(),
        zone_id=zone_id,
        mode=mode,
        effective_at=effective_at,
        created_at=now,
    )


def _open_zone(world, store_id, name="라운지", *, now=NOW):
    return _create_usecase(world, now=now).execute(admin=ADMIN, store_id=store_id, name=name)


def _create_usecase(world, *, now=NOW):
    return CreateZoneUsecase(
        world["service"], world["schedule_repo"], world["unit_of_work"], clock=lambda: now
    )


def _assign(world, store_id, zone_id, aircon_id):
    return AssignAirconToZoneUsecase(world["repo"], world["aircon_repo"]).execute(
        admin=ADMIN, store_id=store_id, zone_id=zone_id, aircon_id=aircon_id
    )


def _detach(world, store_id, zone_id, aircon_id):
    return DetachAirconFromZoneUsecase(world["aircon_repo"]).execute(
        admin=ADMIN, store_id=store_id, zone_id=zone_id, aircon_id=aircon_id
    )


def _zone_of(world, aircon_id):
    """지금 저장된 소속 존 — 배정이 실제로 남았는지를 재는 자리다."""
    return world["aircons"][aircon_id].zone_id


# ---------------------------------------------------------------------------
# 감사 헬퍼
# ---------------------------------------------------------------------------


def test_감사_헬퍼가_받은_행위자를_member_id_로_남긴다(caplog):
    actor = uuid4()
    store_id, zone_id = uuid4(), uuid4()

    with caplog.at_level("INFO"):
        emit_zone_audit(
            event="zone_created",
            message="존 생성",
            actor_member_id=actor,
            store_id=store_id,
            zone_id=zone_id,
            name="라운지",
        )

    records = audit_records(caplog, "zone_created")
    assert len(records) == 1
    assert records[0]._obs["payload"] == {
        "member_id": str(actor),
        "store_id": str(store_id),
        "zone_id": str(zone_id),
        "name": "라운지",
    }


# ---------------------------------------------------------------------------
# 생성
# ---------------------------------------------------------------------------


def test_생성이_주입된_시계로_존을_연다(world, store_id):
    result = _open_zone(world, store_id)

    assert result.name == "라운지"
    assert result.status is ZoneStatus.ACTIVE
    # 시계를 주입받았으므로 벽시계가 아니라 이 값이어야 한다.
    assert result.created_at == NOW
    assert result.updated_at == NOW


def test_존을_열면_이레의_자정_전환점이_함께_선다(world, store_id):
    """**이 판의 불변식이다** — 존마다 7요일 `00:00` 에 전환점이 하나씩 있다.

    없으면 5분 틱이 *"그 요일에 앞선 전환점이 없다"* 를 끄기로 읽어, 전날 켜기가 마지막인
    존에 자정 직후부터 5분마다 끄기가 나간다(`ZoneSchedule` 모듈 docstring).
    """
    zone = _open_zone(world, store_id)

    seeded = world["schedule_repo"].find_all(store_id=store_id, zone_id=zone.id)
    assert [(s.iso_weekday, s.at) for s in seeded] == [(day, time(0, 0)) for day in range(1, 8)]


def test_자정_전환점은_끄기로_선다(world, store_id):
    """옛 판정과 같은 값이라, 채우는 것 자체로는 어느 존의 동작도 안 바뀐다."""
    zone = _open_zone(world, store_id)

    seeded = world["schedule_repo"].find_all(store_id=store_id, zone_id=zone.id)
    assert [s.setpoint_c for s in seeded] == [None] * 7


def test_존과_자정_전환점이_한_경계에서_열린다(world, store_id):
    """경계가 **한 번만** 열리는지 — 존과 일곱 행이 각자 열면 반만 저장된 존이 남는다.

    *"깨지면 되감긴다"* 까지는 이 표가 안 잰다(`FakeUnitOfWork` 는 되감기를 흉내내지
    않는다). 그쪽은 아래 `test_자정_행_쓰기가_실패하면_존도_안_남는다` 가 잰다.
    """
    _open_zone(world, store_id)

    assert world["unit_of_work"].entered == 1


def test_자정_행_쓰기가_실패하면_존도_안_남는다(world, store_id):
    """**되감기를 재는 표다.** 일곱 행 중 넷째에서 터뜨리고, 존이 남았는지를 본다.

    존만 서고 전환점이 안 서면 그 존은 불변식이 깨진 채 남는데 채워 넣을 창구가 없다
    (편집 창구는 있는 칸을 고치지 없는 칸을 세우지 않는다). 그래서 이 둘은 한 덩어리여야
    하고, *"한 경계 안에서 부른다"* 만으로는 그것이 안 선다 — 존 저장이 `with` 밖에
    있어도 경계는 한 번 열린다.
    """
    schedules = world["schedule_repo"]
    unit_of_work = RewindingUnitOfWork(world["repo"], schedules)
    written = 0
    create_row = schedules.create

    def fail_on_fourth(**kwargs):
        nonlocal written
        written += 1
        if written == 4:
            raise RuntimeError("넷째 자정 행을 못 썼다")
        return create_row(**kwargs)

    schedules.create = fail_on_fourth

    with pytest.raises(RuntimeError):
        CreateZoneUsecase(world["service"], schedules, unit_of_work, clock=lambda: NOW).execute(
            admin=ADMIN, store_id=store_id, name="라운지"
        )

    assert unit_of_work.rolled_back == 1
    assert world["repo"].zones == {}
    assert schedules.schedules == {}


def test_이름이_겹치면_경계를_열지도_않는다(world, store_id):
    """선판정이 먼저다 — 409 로 끝날 요청이 트랜잭션을 여는 자리가 없어야 한다."""
    _open_zone(world, store_id)

    with pytest.raises(AppException) as raised:
        _open_zone(world, store_id)

    assert raised.value.error_code is ZoneErrorCode.ZONE_NAME_TAKEN
    assert world["unit_of_work"].entered == 1


def test_생성이_행위자와_이름을_감사로_남긴다(world, store_id, caplog):
    with caplog.at_level("INFO"):
        result = _open_zone(world, store_id)

    records = audit_records(caplog, "zone_created")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id
    assert payload["store_id"] == str(store_id)
    assert payload["zone_id"] == str(result.id)
    assert payload["name"] == "라운지"


def test_같은_이름_존이_이미_있으면_409(world, store_id):
    _open_zone(world, store_id)

    with pytest.raises(AppException) as raised:
        _open_zone(world, store_id)
    assert raised.value.error_code is ZoneErrorCode.ZONE_NAME_TAKEN


def test_대소문자만_다른_이름도_충돌로_본다(world, store_id):
    """저장 제약이 `lower(name)` 이라 선판정도 같은 술어를 써야 한다."""
    _open_zone(world, store_id, "Lounge")

    with pytest.raises(AppException) as raised:
        _open_zone(world, store_id, "lounge")
    assert raised.value.error_code is ZoneErrorCode.ZONE_NAME_TAKEN


def test_접힌_존_이름은_재사용할_수_있다(world, store_id):
    """부분 UNIQUE 가 `ACTIVE` 만 보므로 선판정도 접힌 존을 안 센다."""
    zone = _open_zone(world, store_id)
    UpdateZoneUsecase(world["service"], world["repo"], world["queries"], clock=lambda: LATER).execute(
        admin=ADMIN, store_id=store_id, zone_id=zone.id, status=ZoneStatus.INACTIVE
    )

    revived = _open_zone(world, store_id)
    assert revived.id != zone.id


def test_없는_매장이면_매장_어휘로_거절한다(world):
    """존 어휘를 빌려 쓰지 않는다 — 매장 부재는 매장 도메인의 실패다."""
    with pytest.raises(AppException) as raised:
        _open_zone(world, uuid4())
    assert raised.value.error_code is StoreErrorCode.STORE_NOT_FOUND


def test_이름_충돌이면_감사가_안_남는다(world, store_id, caplog):
    """감사는 저장 성공 뒤다 — 거절된 요청이 "만들어졌다"로 남으면 감사가 거짓말이 된다."""
    _open_zone(world, store_id)
    caplog.clear()

    with caplog.at_level("INFO"), pytest.raises(AppException):
        _open_zone(world, store_id)
    assert audit_records(caplog, "zone_created") == []


# ---------------------------------------------------------------------------
# 목록 · 상세
# ---------------------------------------------------------------------------


def test_목록이_배정_에어컨까지_함께_낸다(world, store_id):
    zone = _open_zone(world, store_id)
    for aircon_id in world["own_aircon_ids"]:
        _assign(world, store_id, zone.id, aircon_id)

    listed = _list(world, store_id)

    assert len(listed.items) == 1
    assert [aircon.id for aircon in listed.items[0].aircons] == world["own_aircon_ids"]


def test_존이_없는_매장은_빈_목록이다(world, store_id):
    assert _list(world, store_id).items == []


# 모드 배지 — 목록 한 줄이 *"지금 무슨 모드로, 언제까지"* 를 함께 든다.
#
# 상태를 늘 보여주는 것이 잊음 알림을 대신하기로 한 자리라(가을 두 달이면 60번 연속
# "잊으셨나요" 다), 배지가 비면 그 결정이 화면에서 실현되지 않는다.


def test_지시가_없는_존은_자동으로_뜬다(world, store_id):
    """행 0개가 정상 상태다 — 존이 태어나면 그 모습이고 그때 답은 `AUTO` 다."""
    _open_zone(world, store_id)

    badge = _list(world, store_id).items[0].operation_mode

    assert badge.mode is OperationMode.AUTO
    assert badge.effective_at is None
    assert badge.until is None


def test_목록이_수동_모드와_복귀_시각을_함께_낸다(world, store_id):
    """*"20:00 까지 수동"* — 화면 한 줄이 이 두 값으로 그려진다."""
    zone = _open_zone(world, store_id)
    world["mode_queries"].directives[zone.id] = [
        _directive(zone.id, OperationMode.MANUAL, NOW),
        _directive(zone.id, OperationMode.AUTO, LATER),
    ]

    badge = _list(world, store_id).items[0].operation_mode

    assert badge.mode is OperationMode.MANUAL
    assert badge.effective_at == NOW
    assert badge.until == LATER


def test_모드_조회가_모르는_존도_목록에서_안_빠진다(world, store_id):
    """두 조회 사이에 존이 생기면 배지가 비는데, 그때 존을 지워 버리면 화면이 한 줄을 잃는다."""
    _open_zone(world, store_id)
    world["mode_queries"].find_modes_by_store = lambda **_: []

    listed = _list(world, store_id)

    assert len(listed.items) == 1
    assert listed.items[0].operation_mode.mode is OperationMode.AUTO


# 존 대표 온도 — 목록 한 줄이 *"지금 이 구역 몇 도"* 를 함께 든다.
#
# 평균을 내는 것은 한 구역에 에어컨이 여럿이라서고, 오래된 값을 빼는 것은 죽은 센서가
# 화면에 어제 온도를 계속 띄우기 때문이다. 임계는 도메인의 것을 그대로 쓴다(10분).


def test_대표_온도가_배정_에어컨들의_평균이다(world, store_id):
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 24.0), _reading(zone.id, 25.0)]

    listed = _list(world, store_id)

    assert listed.items[0].temperature_c == 24.5


def test_대표_온도가_오래된_리딩을_빼고_센다(world, store_id):
    """죽은 센서의 값이 섞이면 평균이 어제 쪽으로 끌려간다 — 그래서 셈에서 빠진다."""
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [
        _reading(zone.id, 24.0, seen_at=NOW - SensorReading.STALE_AFTER + timedelta(minutes=1)),
        _reading(zone.id, 30.0, seen_at=NOW - SensorReading.STALE_AFTER),
    ]

    listed = _list(world, store_id)

    assert listed.items[0].temperature_c == 24.0


def test_리딩이_전부_오래됐으면_대표_온도가_없다(world, store_id):
    """0.0 으로 위장하지 않는다 — 화면이 `--` 를 그리려면 값이 아니라 부재가 와야 한다."""
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 24.0, seen_at=NOW - timedelta(hours=3))]

    listed = _list(world, store_id)

    assert listed.items[0].temperature_c is None


def test_리딩이_하나도_없는_존은_대표_온도가_없다(world, store_id):
    _open_zone(world, store_id)

    listed = _list(world, store_id)

    assert listed.items[0].temperature_c is None


def test_미배정_에어컨의_리딩은_어느_존에도_안_섞인다(world, store_id):
    """배정 전에도 에어컨은 존재한다 — 그 리딩에는 갈 구역이 없다."""
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 24.0), _reading(None, 30.0)]

    listed = _list(world, store_id)

    assert listed.items[0].temperature_c == 24.0


def test_대표_온도가_소수_첫째자리에서_반올림된다(world, store_id):
    """셋의 평균은 24.333... 이다 — 화면에 그 꼬리를 그대로 내보내지 않는다."""
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [
        _reading(zone.id, 24.0),
        _reading(zone.id, 24.0),
        _reading(zone.id, 25.0),
    ]

    listed = _list(world, store_id)

    assert listed.items[0].temperature_c == 24.3


def test_점주_앱_한_줄이_대표_온도를_싣고_대시보드_한_줄은_안_싣는다(world, store_id):
    """새 값은 모바일 갈래에만 나간다 — 대시보드 응답 모양은 이 작업으로 안 바뀐다."""
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 24.0)]

    listed = _list(world, store_id)
    folded = MobileZoneListResult.of(listed)

    assert folded.items[0].temperature_c == 24.0
    assert "temperature_c" not in listed.items[0].model_dump()


# 지금 설정값과 다음 전환 — 목록 한 줄이 *"지금 26℃로 돌고 있어요 / 오후 10시에 꺼져요"*
# 두 줄을 든다.
#
# **비는 뜻이 둘이라 칸도 둘이다.** 설정값이 비면 지금은 냉방을 안 하는 구간이고, 다음
# 전환이 비면 그 요일 끝까지 안 바뀐다 — 한 칸으로 합치면 화면이 두 문장을 못 가른다.
# 좌표는 매장 벽시계(KST)다: `NOW`(UTC 09:00)는 금요일 18:00 이고 그때 요일은 5 다.

KST_WEEKDAY_OF_NOW = 5  # `NOW` 를 KST 로 접은 요일 — 금요일이다
# UTC 로는 아직 금요일이지만 KST 로는 토요일 00:30 인 시각. 요일을 어느 시계로 읽는지가
# 이 한 값에서 갈린다.
MIDNIGHT_CROSSING = datetime(2026, 8, 14, 15, 30, 0, tzinfo=timezone.utc)


def _switch(zone_id, iso_weekday, at, setpoint_c):
    """전환점 하나 — 대역에 심을 재료다. 끄기는 `setpoint_c=None` 이다."""
    return ZoneSchedule.of_value(zone_id=zone_id, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _rule_switch(zone_id, iso_weekday, at, rule: ZoneScheduleRule):
    """규칙 전환점 하나(S4)."""
    return ZoneSchedule.of_value(zone_id=zone_id, iso_weekday=iso_weekday, at=at, rule=rule)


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


def test_지금_도는_구간의_설정값과_다음_전환_시각을_함께_낸다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(22, 0), None),
    ]

    item = _list(world, store_id).items[0]

    assert (item.setpoint_c, item.next_switch_at) == (26, time(22, 0))


def test_꺼진_구간이면_설정값만_비고_다음_전환은_남는다(world, store_id):
    """*"지금은 꺼져 있고 밤 10시에 켜져요"* — 두 칸이 서로 독립이라야 나오는 문장이다."""
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(12, 0), None),
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(22, 0), 26),
    ]

    item = _list(world, store_id).items[0]

    assert item.setpoint_c is None
    assert item.next_switch_at == time(22, 0)


def test_그_요일_마지막_전환점_뒤면_다음_전환만_없다(world, store_id):
    """자정을 넘겨 찾지 않는다 — 다음 날은 그 날의 시간표가 연다."""
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        # 다음 날 이른 전환점이 있어도 오늘의 "다음" 으로 끌어오지 않는다.
        _switch(zone.id, KST_WEEKDAY_OF_NOW + 1, time(6, 0), 24),
    ]

    item = _list(world, store_id).items[0]

    assert item.setpoint_c == 26
    assert item.next_switch_at is None


def test_시간표가_빈_존은_둘_다_없다(world, store_id):
    """존을 먼저 열고 시간표를 나중에 짜는 것이 실제 순서다 — 빈 시간표가 정상 상태다."""
    _open_zone(world, store_id)

    item = _list(world, store_id).items[0]

    assert (item.setpoint_c, item.next_switch_at) == (None, None)


def test_요일과_시각을_매장_벽시계로_읽는다(world, store_id):
    """UTC 로 물으면 자정 언저리에 하루가 어긋나 어제 시간표가 화면에 뜬다.

    `MIDNIGHT_CROSSING` 은 UTC 로 금요일 15:30 이고 KST 로 토요일 00:30 이다. 금요일 값을
    집으면 23:00 이 아직 안 왔으니 *"지금 꺼짐 · 다음 23:00"* 이 나온다.
    """
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(23, 0), 20),
        _switch(zone.id, KST_WEEKDAY_OF_NOW + 1, time(0, 0), 26),
        _switch(zone.id, KST_WEEKDAY_OF_NOW + 1, time(9, 0), None),
    ]

    item = _list(world, store_id, now=MIDNIGHT_CROSSING).items[0]

    assert item.setpoint_c == 26
    assert item.next_switch_at == time(9, 0)


def test_존이_셋이어도_시간표를_한_번만_묻는다(world, store_id):
    """존마다 물으면 그 문장 수가 화면이 그리는 존 수 그대로 늘어난다."""
    for name in ("라운지", "홀", "테라스"):
        _open_zone(world, store_id, name)

    listed = _list(world, store_id)

    assert len(listed.items) == 3
    assert world["schedule_queries"].calls == 1


def test_점주_앱_한_줄이_설정값과_다음_전환을_싣고_대시보드_한_줄은_안_싣는다(world, store_id):
    """새 값 둘도 모바일 갈래에만 나간다 — 대시보드 응답 모양은 이 작업으로 안 바뀐다."""
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(22, 0), None),
    ]

    listed = _list(world, store_id)
    folded = MobileZoneListResult.of(listed)

    assert (folded.items[0].setpoint_c, folded.items[0].next_switch_at) == (26, time(22, 0))
    dumped = listed.items[0].model_dump()
    assert "setpoint_c" not in dumped
    assert "next_switch_at" not in dumped


# ---------------------------------------------------------------------------
# 다음 구간의 종류·설정 온도 — *"오후 3시에 24℃로 바뀌어요"*
# ---------------------------------------------------------------------------


def _next_of(item) -> tuple:
    return (item.next_switch_at, item.next_schedule_kind, item.next_setpoint_c)


def test_다음_구간이_설정온도면_종류와_온도를_낸다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(22, 0), 24),
    ]

    item = _list(world, store_id).items[0]

    assert _next_of(item) == (time(22, 0), ScheduleKind.SETPOINT, 24)


def test_다음_구간이_끄기면_종류만_OFF고_온도는_없다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(22, 0), None),
    ]

    item = _list(world, store_id).items[0]

    assert _next_of(item) == (time(22, 0), ScheduleKind.OFF, None)


def test_다음_구간이_규칙이면_종류만_RULE이고_온도는_없다(world, store_id):
    """규칙 구간은 실온을 봐야 온도가 정해지므로 미리 말할 수 없다."""
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        _rule_switch(zone.id, KST_WEEKDAY_OF_NOW, time(22, 0), RULE_HIGH_LOW),
    ]

    item = _list(world, store_id).items[0]

    assert _next_of(item) == (time(22, 0), ScheduleKind.RULE, None)


def test_다음_전환이_없으면_종류와_온도도_없다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        _switch(zone.id, KST_WEEKDAY_OF_NOW + 1, time(6, 0), 24),
    ]

    item = _list(world, store_id).items[0]

    assert _next_of(item) == (None, None, None)


def test_시간표가_빈_존은_다음_구간도_없다(world, store_id):
    _open_zone(world, store_id)

    item = _list(world, store_id).items[0]

    assert _next_of(item) == (None, None, None)


def test_다음_구간은_점주_앱_한_줄에만_실리고_대시보드_한_줄에는_없다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(22, 0), 24),
    ]

    listed = _list(world, store_id)
    folded = MobileZoneListResult.of(listed)

    assert _next_of(folded.items[0]) == (time(22, 0), ScheduleKind.SETPOINT, 24)
    dumped = listed.items[0].model_dump()
    assert "next_schedule_kind" not in dumped
    assert "next_setpoint_c" not in dumped


# ---------------------------------------------------------------------------
# schedule_kind — S2: 존 목록이 "지금 도는 구간의 종류" 를 낸다
# ---------------------------------------------------------------------------


def test_지금_도는_구간이_설정온도면_schedule_kind가_SETPOINT다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
    ]

    item = _list(world, store_id).items[0]

    assert item.schedule_kind is ScheduleKind.SETPOINT


def test_지금_도는_구간이_꺼짐이면_schedule_kind가_OFF다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(12, 0), None),
    ]

    item = _list(world, store_id).items[0]

    # NOW(UTC 09:00)는 KST 18:00 이라 위 12:00 끄기 전환점이 지금 구간이다.
    assert item.schedule_kind is ScheduleKind.OFF


def test_시간표가_빈_존의_schedule_kind는_OFF다(world, store_id):
    """시간표가 아직 없는 존도 "지금은 꺼짐" 과 같은 뜻이다 — 답이 없는 존은 줄이 안 선다."""
    _open_zone(world, store_id)

    item = _list(world, store_id).items[0]

    assert item.schedule_kind is ScheduleKind.OFF


def test_점주_앱_한_줄이_schedule_kind를_싣고_대시보드_한_줄은_안_싣는다(world, store_id):
    """새 칸도 모바일 갈래에만 나간다 — 대시보드 응답 모양은 이 작업으로 안 바뀐다."""
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
    ]

    listed = _list(world, store_id)
    folded = MobileZoneListResult.of(listed)

    assert folded.items[0].schedule_kind is ScheduleKind.SETPOINT
    dumped = listed.items[0].model_dump()
    assert "schedule_kind" not in dumped


# ---------------------------------------------------------------------------
# rule · rule_status — S4 C5: 규칙 구간의 지금 판정을 존 목록이 함께 낸다
# ---------------------------------------------------------------------------


def test_규칙이_아니면_rule과_rule_status가_모두_없다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), 26),
    ]

    item = _list(world, store_id).items[0]

    assert item.rule is None
    assert item.rule_status is None


def test_상한이_걸리면_rule_status가_FIRED다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _rule_switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), RULE_HIGH_LOW),
    ]
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 25.0)]

    item = _list(world, store_id).items[0]

    assert item.rule == RULE_HIGH_LOW
    assert item.rule_status.state is RuleJudgementState.FIRED
    assert item.rule_status.rule_id == "high-temp"
    assert item.rule_status.setpoint_c == 23


def test_사이면_rule_status가_IDLE이다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _rule_switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), RULE_HIGH_LOW),
    ]
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 23.5)]

    item = _list(world, store_id).items[0]

    assert item.rule_status.state is RuleJudgementState.IDLE
    assert item.rule_status.rule_id is None
    assert item.rule_status.setpoint_c is None


def test_센서가_없으면_rule_status가_NO_READING이다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _rule_switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), RULE_HIGH_LOW),
    ]

    item = _list(world, store_id).items[0]

    assert item.rule_status.state is RuleJudgementState.NO_READING


def test_MANUAL_존은_규칙이_걸려도_rule_status가_없다(world, store_id):
    """2026-09-21 검수 — 발사기는 `AUTO` 인 존만 규칙을 판정한다
    (`DispatchZoneScheduleUsecase.execute_bucket` 5번 게이트). `MANUAL` 로 돌려 둔 존까지
    `rule_status` 를 채우면 화면이 "지금 규칙으로 23℃ 냉방 중이에요" 라고 말하는데
    발사기는 그 존을 건너뛰어 아무것도 안 쏜 상태다 — 화면과 실제가 갈린다.
    `rule`(규칙 정의 자체)은 그대로 실린다, 지금 판정만 비운다.
    """
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _rule_switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), RULE_HIGH_LOW),
    ]
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 25.0)]
    world["mode_queries"].directives[zone.id] = [_directive(zone.id, OperationMode.MANUAL, NOW)]

    item = _list(world, store_id).items[0]

    assert item.operation_mode.mode is OperationMode.MANUAL
    assert item.rule == RULE_HIGH_LOW
    assert item.rule_status is None


def test_INACTIVE_존은_규칙이_걸려도_rule_status가_없다(world, store_id):
    """게이트 검수 2번 — 발사기는 매장 `ACTIVE` → 존 `ACTIVE` → 모드 `AUTO` 셋을 다 지나야
    규칙을 판정한다(`DispatchZoneScheduleUsecase.execute_bucket` 1·2·5번 게이트,
    `Zone.is_controllable`). 존 목록은 모드(`AUTO`) 게이트만 봤으므로, `INACTIVE`(접힌)
    존이 규칙 구간이면 화면은 "지금 규칙으로 23℃ 냉방 중" 이라 말하는데 발사기는 그 존을
    건너뛴다 — `MANUAL` 과 같은 화면·실제 어긋남이 존 축에서도 난다.

    매장 축(`Store.is_controllable`) 게이트는 이 유즈케이스가 `Store` 를 안 읽어 한 줄로
    안 끝나므로 이번 수선에서는 존 축만 고친다(코드 NOTE 참조).
    """
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _rule_switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), RULE_HIGH_LOW),
    ]
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 25.0)]
    UpdateZoneUsecase(world["service"], world["repo"], world["queries"], clock=lambda: NOW).execute(
        admin=ADMIN, store_id=store_id, zone_id=zone.id, status=ZoneStatus.INACTIVE
    )

    item = _list(world, store_id).items[0]

    assert item.zone.status is ZoneStatus.INACTIVE
    assert item.rule == RULE_HIGH_LOW
    assert item.rule_status is None


def test_점주_앱_한_줄이_rule과_rule_status를_싣고_대시보드_한_줄은_안_싣는다(world, store_id):
    zone = _open_zone(world, store_id)
    world["schedule_queries"].schedules[zone.id] = [
        _rule_switch(zone.id, KST_WEEKDAY_OF_NOW, time(7, 0), RULE_HIGH_LOW),
    ]
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 25.0)]

    listed = _list(world, store_id)
    folded = MobileZoneListResult.of(listed)

    assert folded.items[0].rule == RULE_HIGH_LOW
    assert folded.items[0].rule_status.state is RuleJudgementState.FIRED
    dumped = listed.items[0].model_dump()
    assert "rule" not in dumped
    assert "rule_status" not in dumped


# 구역에 안 걸린 에어컨 대수 — 목록 봉투가 *"구역에 없는 에어컨 2대"* 한 줄을 든다.
#
# 존 줄이 아니라 봉투에 실리는 것은 그 에어컨들에 그릴 줄이 없어서고, 재료가 대표 온도와
# **같은 조회**라 문장이 하나도 안 는다. 늘 0인 값이 아니다 — 에어컨은 미배정으로 태어나고
# 배정 해제와 존 삭제로도 생긴다.


def test_구역에_안_걸린_에어컨을_센다(world, store_id):
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [
        _reading(zone.id, 24.0),
        _reading(None, 30.0),
        # 리딩이 없는 에어컨도 배정은 안 됐다 — 셈은 온도가 아니라 구역으로 가른다.
        _reading(None, None),
    ]

    listed = _list(world, store_id)

    assert listed.unassigned_aircon_count == 2


def test_전부_배정됐으면_미배정이_0이다(world, store_id):
    """0 도 정상 상태다 — 앱은 그때 그 줄을 감춘다."""
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 24.0)]

    listed = _list(world, store_id)

    assert listed.unassigned_aircon_count == 0


def test_미배정_대수와_대표_온도가_에어컨을_한_번만_묻는다(world, store_id):
    """둘이 같은 재료를 쓴다 — 각자 읽으면 한 화면을 그리는 데 문장이 둘이 된다."""
    zone = _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [_reading(zone.id, 24.0), _reading(None, 30.0)]

    listed = _list(world, store_id)

    assert (listed.items[0].temperature_c, listed.unassigned_aircon_count) == (24.0, 1)
    assert world["store_queries"].snapshot_calls == 1


def test_점주_앱_목록이_미배정_대수를_싣고_대시보드_목록은_안_싣는다(world, store_id):
    """새 값은 모바일 갈래에만 나간다 — 대시보드 응답 모양은 이 작업으로 안 바뀐다."""
    _open_zone(world, store_id)
    world["store_queries"].aircon_snapshots = [_reading(None, 30.0), _reading(None, 28.0)]

    listed = _list(world, store_id)
    folded = MobileZoneListResult.of(listed)

    assert folded.unassigned_aircon_count == 2
    assert "unassigned_aircon_count" not in listed.model_dump()


def test_상세가_배정_0대인_존도_낸다(world, store_id):
    zone = _open_zone(world, store_id)

    detail = GetZoneDetailUsecase(world["queries"]).execute(store_id, zone.id)

    assert detail.zone.id == zone.id
    assert detail.aircons == []


def test_없는_존_상세는_404다(world, store_id):
    with pytest.raises(AppException) as raised:
        GetZoneDetailUsecase(world["queries"]).execute(store_id, uuid4())
    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


def test_남의_매장_존은_없는_것과_같다(world, store_id):
    """경계를 넘어 보이면 그것만으로 남의 매장 존 id 의 실재가 새어 나간다."""
    zone = _open_zone(world, store_id)

    with pytest.raises(AppException) as raised:
        GetZoneDetailUsecase(world["queries"]).execute(uuid4(), zone.id)
    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


# ---------------------------------------------------------------------------
# 수정
# ---------------------------------------------------------------------------


def _update(world, store_id, zone_id, **sent):
    return UpdateZoneUsecase(world["service"], world["repo"], world["queries"], clock=lambda: LATER).execute(
        admin=ADMIN, store_id=store_id, zone_id=zone_id, **sent
    )


def test_이름_수정이_수정시각을_움직인다(world, store_id):
    zone = _open_zone(world, store_id)

    result = _update(world, store_id, zone.id, name="컴퓨터존")

    assert result.name == "컴퓨터존"
    assert result.updated_at == LATER


def test_안_보낸_키는_건드리지_않는다(world, store_id):
    """`NOT_SENT` 표식이 남아 있으면 그 필드는 전이 자체가 안 일어난다."""
    zone = _open_zone(world, store_id)

    result = _update(world, store_id, zone.id, status=ZoneStatus.INACTIVE)

    assert result.name == "라운지"
    assert result.status is ZoneStatus.INACTIVE


def test_수정이_바꾼_키를_감사로_남긴다(world, store_id, caplog):
    zone = _open_zone(world, store_id)
    caplog.clear()

    with caplog.at_level("INFO"):
        _update(world, store_id, zone.id, name="컴퓨터존", status=ZoneStatus.INACTIVE)

    records = audit_records(caplog, "zone_updated")
    assert len(records) == 1
    assert records[0]._obs["payload"]["changed"] == ["name", "status"]


def test_이름을_안_바꾼_PATCH_는_자기_자신과_충돌하지_않는다(world, store_id):
    """부분 PATCH 가 안 바뀐 이름을 함께 싣는 것이 정상 사용이다."""
    zone = _open_zone(world, store_id)

    result = _update(world, store_id, zone.id, name="라운지")

    assert result.name == "라운지"


def test_다른_존이_쓰는_이름으로는_못_바꾼다(world, store_id):
    _open_zone(world, store_id, "라운지")
    other = _open_zone(world, store_id, "컴퓨터존")

    with pytest.raises(AppException) as raised:
        _update(world, store_id, other.id, name="라운지")
    assert raised.value.error_code is ZoneErrorCode.ZONE_NAME_TAKEN


def test_되살리기가_상태를_ACTIVE_로_돌린다(world, store_id):
    zone = _open_zone(world, store_id)
    _update(world, store_id, zone.id, status=ZoneStatus.INACTIVE)

    result = _update(world, store_id, zone.id, status=ZoneStatus.ACTIVE)

    assert result.status is ZoneStatus.ACTIVE


def test_접힌_사이_그_이름이_남에게_갔으면_되살리기가_409다(world, store_id):
    """부분 UNIQUE 가 `ACTIVE` 만 보므로 되살리는 순간 충돌이 되살아난다 —
    선판정을 안 하면 저장 제약이 무번역 500 으로 거절한다."""
    zone = _open_zone(world, store_id)
    _update(world, store_id, zone.id, status=ZoneStatus.INACTIVE)
    _open_zone(world, store_id, "라운지")

    with pytest.raises(AppException) as raised:
        _update(world, store_id, zone.id, status=ZoneStatus.ACTIVE)
    assert raised.value.error_code is ZoneErrorCode.ZONE_NAME_TAKEN


def test_문자열로_온_상태도_어휘로_접는다(world, store_id):
    """라우터가 `model_dump()` 로 넘기면 맨 문자열일 수 있다 — 그때도 되살리기여야 한다."""
    zone = _open_zone(world, store_id)
    _update(world, store_id, zone.id, status=ZoneStatus.INACTIVE)

    result = _update(world, store_id, zone.id, status="ACTIVE")

    assert result.status is ZoneStatus.ACTIVE


def test_없는_존_수정은_404다(world, store_id):
    with pytest.raises(AppException) as raised:
        _update(world, store_id, uuid4(), name="컴퓨터존")
    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


# ---------------------------------------------------------------------------
# 삭제
# ---------------------------------------------------------------------------


def test_삭제가_배정까지_풀고_감사를_남긴다(world, store_id, caplog):
    zone = _open_zone(world, store_id)
    for aircon_id in world["own_aircon_ids"]:
        _assign(world, store_id, zone.id, aircon_id)
    caplog.clear()

    with caplog.at_level("INFO"):
        DeleteZoneUsecase(world["repo"]).execute(admin=ADMIN, store_id=store_id, zone_id=zone.id)

    assert _list(world, store_id).items == []
    assert [_zone_of(world, a) for a in world["own_aircon_ids"]] == [None, None]
    assert len(audit_records(caplog, "zone_deleted")) == 1


def test_없는_존_삭제는_404고_감사가_안_남는다(world, store_id, caplog):
    with caplog.at_level("INFO"), pytest.raises(AppException) as raised:
        DeleteZoneUsecase(world["repo"]).execute(admin=ADMIN, store_id=store_id, zone_id=uuid4())

    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND
    assert audit_records(caplog, "zone_deleted") == []


# ---------------------------------------------------------------------------
# 배정 · 해제 (한 대씩)
# ---------------------------------------------------------------------------


def test_배정이_에어컨_한_대를_존에_붙인다(world, store_id):
    zone = _open_zone(world, store_id)
    first, _ = world["own_aircon_ids"]

    _assign(world, store_id, zone.id, first)

    assert _zone_of(world, first) == zone.id


def test_같은_배정을_두_번_보내도_같은_결과다(world, store_id):
    """PUT 은 멱등이다 — 이미 그 존이면 엔티티 전이가 조용한 no-op 이다."""
    zone = _open_zone(world, store_id)
    first, _ = world["own_aircon_ids"]

    _assign(world, store_id, zone.id, first)
    _assign(world, store_id, zone.id, first)

    assert _zone_of(world, first) == zone.id


def test_다른_존에_있던_에어컨은_옮겨진다(world, store_id):
    """1:N 이라 두 존에 동시에 속할 수 없다 — 붙이는 한 문장이 곧 이동이다."""
    lounge = _open_zone(world, store_id, "라운지")
    computer = _open_zone(world, store_id, "컴퓨터존")
    first, _ = world["own_aircon_ids"]
    _assign(world, store_id, lounge.id, first)

    _assign(world, store_id, computer.id, first)

    assert _zone_of(world, first) == computer.id
    assert GetZoneDetailUsecase(world["queries"]).execute(store_id, lounge.id).aircons == []


def test_배정이_에어컨_수정시각을_안_움직인다(world, store_id):
    """배정이 바뀐 것은 그 에어컨의 프로필이 바뀐 것이 아니다(`Aircon.enter_zone`)."""
    zone = _open_zone(world, store_id)
    first, _ = world["own_aircon_ids"]
    before = world["aircons"][first].updated_at

    _assign(world, store_id, zone.id, first)

    assert world["aircons"][first].updated_at == before


def test_배정이_붙인_에어컨을_감사로_남긴다(world, store_id, caplog):
    zone = _open_zone(world, store_id)
    first, _ = world["own_aircon_ids"]
    caplog.clear()

    with caplog.at_level("INFO"):
        _assign(world, store_id, zone.id, first)

    records = audit_records(caplog, "zone_aircon_assigned")
    assert len(records) == 1
    assert records[0]._obs["payload"]["aircon_id"] == str(first)


def test_남의_매장_에어컨은_400이고_저장이_안_된다(world, store_id, caplog):
    """**이 판의 요점이다** — 거절이 저장 뒤가 아니라 저장 **전**에 나간다.

    잠그는 SELECT 의 매장 술어가 0행이라 UPDATE 가 아예 발행되지 않는다
    (`AirconRepository.update` 의 (1)). 그래서 4xx 를 받은 요청은 DB 를 안 바꿨다.
    """
    zone = _open_zone(world, store_id)
    foreign = world["foreign_aircon_id"]
    caplog.clear()

    with caplog.at_level("INFO"), pytest.raises(AppException) as raised:
        _assign(world, store_id, zone.id, foreign)

    assert raised.value.error_code is ZoneErrorCode.ZONE_AIRCON_NOT_IN_STORE
    # 거절 사유에 어느 에어컨인지가 실려야 사람이 다음 행동을 정할 수 있다.
    assert str(foreign) in raised.value.message
    assert _zone_of(world, foreign) is None, "400 인데 배정이 저장됐다"
    assert audit_records(caplog, "zone_aircon_assigned") == []


def test_없는_에어컨도_같은_400이다(world, store_id):
    """가르면 남의 매장 에어컨 id 를 넣어 보는 것만으로 실재 여부가 샌다."""
    zone = _open_zone(world, store_id)

    with pytest.raises(AppException) as raised:
        _assign(world, store_id, zone.id, uuid4())
    assert raised.value.error_code is ZoneErrorCode.ZONE_AIRCON_NOT_IN_STORE


def test_없는_존에_배정하면_404고_저장이_안_된다(world, store_id):
    first, _ = world["own_aircon_ids"]

    with pytest.raises(AppException) as raised:
        _assign(world, store_id, uuid4(), first)

    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND
    assert _zone_of(world, first) is None, "존 판정이 저장 뒤에 있다"


def test_해제가_한_대만_뗀다(world, store_id):
    zone = _open_zone(world, store_id)
    first, second = world["own_aircon_ids"]
    _assign(world, store_id, zone.id, first)
    _assign(world, store_id, zone.id, second)

    _detach(world, store_id, zone.id, first)

    assert _zone_of(world, first) is None
    assert _zone_of(world, second) == zone.id


def test_해제가_뗀_에어컨을_다른_이름으로_감사한다(world, store_id, caplog):
    """`event` 로 걸러 해제가 배정으로 집계되면 안 된다."""
    zone = _open_zone(world, store_id)
    first, _ = world["own_aircon_ids"]
    _assign(world, store_id, zone.id, first)
    caplog.clear()

    with caplog.at_level("INFO"):
        _detach(world, store_id, zone.id, first)

    records = audit_records(caplog, "zone_aircon_detached")
    assert len(records) == 1
    assert records[0]._obs["payload"]["aircon_id"] == str(first)
    assert audit_records(caplog, "zone_aircon_assigned") == []


def test_그_존에_없는_에어컨_해제는_404다(world, store_id):
    """조용히 성공으로 삼키면 오타를 아무도 못 본다."""
    zone = _open_zone(world, store_id)

    with pytest.raises(AppException) as raised:
        _detach(world, store_id, zone.id, world["own_aircon_ids"][0])
    assert raised.value.error_code is ZoneErrorCode.ZONE_AIRCON_NOT_ASSIGNED


def test_다른_존에_붙은_에어컨은_이_존에서_못_뗀다(world, store_id, caplog):
    """판정이 **잠근 값**을 본다 — 붙어 있는 존이 다르면 거절이고 배정은 그대로다."""
    lounge = _open_zone(world, store_id, "라운지")
    computer = _open_zone(world, store_id, "컴퓨터존")
    first, _ = world["own_aircon_ids"]
    _assign(world, store_id, lounge.id, first)
    caplog.clear()

    with caplog.at_level("INFO"), pytest.raises(AppException) as raised:
        _detach(world, store_id, computer.id, first)

    assert raised.value.error_code is ZoneErrorCode.ZONE_AIRCON_NOT_ASSIGNED
    assert _zone_of(world, first) == lounge.id, "거절인데 배정이 풀렸다"
    assert audit_records(caplog, "zone_aircon_detached") == []


def test_없는_존에서_해제해도_같은_404다(world, store_id):
    """존 실재를 따로 묻지 않는다 — 없는 존을 가리키는 에어컨은 없다."""
    first, _ = world["own_aircon_ids"]

    with pytest.raises(AppException) as raised:
        _detach(world, store_id, uuid4(), first)
    assert raised.value.error_code is ZoneErrorCode.ZONE_AIRCON_NOT_ASSIGNED


def test_남의_매장_에어컨_해제도_같은_404다(world, store_id):
    """부재를 장비 어휘로 흘리면 응답 `code` 에 남의 도메인 이름이 실려 나간다."""
    zone = _open_zone(world, store_id)

    with pytest.raises(AppException) as raised:
        _detach(world, store_id, zone.id, world["foreign_aircon_id"])
    assert raised.value.error_code is ZoneErrorCode.ZONE_AIRCON_NOT_ASSIGNED


# ---------------------------------------------------------------------------
# 라우터 관통 — wire 가 못 보는 자리
#
# `tests/wire/` 는 유즈케이스를 stub 으로 갈아끼우고 그 stub 이 아무 인자나 받으므로,
# 라우터가 세션을 안 넘기거나 DTO 키를 잘못 풀어도 그쪽은 초록으로 남는다.
# ---------------------------------------------------------------------------


def _wired_client(world):
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(
        create_zone_usecase=_create_usecase(world),
        update_zone_usecase=UpdateZoneUsecase(
            world["service"], world["repo"], world["queries"], clock=lambda: LATER
        ),
        delete_zone_usecase=DeleteZoneUsecase(world["repo"]),
        assign_aircon_to_zone_usecase=AssignAirconToZoneUsecase(world["repo"], world["aircon_repo"]),
        detach_aircon_from_zone_usecase=DetachAirconFromZoneUsecase(world["aircon_repo"]),
    )
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    return TestClient(app, raise_server_exceptions=False)


def test_라우터가_세션과_본문을_유즈케이스까지_넘긴다(world, store_id, caplog):
    client = _wired_client(world)
    base = f"/api/v1/dashboard/stores/{store_id}/zones"

    with caplog.at_level("INFO"):
        created = client.post(base, json={"name": "라운지"})
        assert created.status_code == 200, created.text[:200]
        zone_id = created.json()["data"]["id"]

        patched = client.patch(f"{base}/{zone_id}", json={"status": "INACTIVE"})
        assert patched.status_code == 200, patched.text[:200]
        # PATCH 본문이 유즈케이스까지 제 뜻으로 도착했나 — 문자열 상태가 접기로 읽혀야 한다.
        assert patched.json()["data"]["status"] == "INACTIVE"

        # 경로 인자만으로 배정한다 — 본문이 없다(요청 DTO 자체가 없다).
        first = world["own_aircon_ids"][0]
        assigned = client.put(f"{base}/{zone_id}/aircons/{first}")
        assert assigned.status_code == 200, assigned.text[:200]
        assert _zone_of(world, first) == UUID(zone_id)

        detached = client.delete(f"{base}/{zone_id}/aircons/{first}")
        assert detached.status_code == 200, detached.text[:200]
        assert _zone_of(world, first) is None

        deleted = client.delete(f"{base}/{zone_id}")
        assert deleted.status_code == 200, deleted.text[:200]

    for event in (
        "zone_created",
        "zone_updated",
        "zone_aircon_assigned",
        "zone_aircon_detached",
        "zone_deleted",
    ):
        records = audit_records(caplog, event)
        assert records, f"라우트를 지났는데 {event} 감사가 안 남았다"
        assert records[0]._obs["payload"]["member_id"] == ADMIN.member_id


def test_라우터가_유즈케이스의_거절을_상태코드로_옮긴다(world, store_id):
    """번역이 유즈케이스에 있어도 봉투는 핸들러가 만든다 — 그 경로가 실제로 이어지는가."""
    client = _wired_client(world)
    base = f"/api/v1/dashboard/stores/{store_id}/zones"
    zone_id = client.post(base, json={"name": "라운지"}).json()["data"]["id"]

    assert client.post(base, json={"name": "라운지"}).status_code == 409
    assert client.delete(f"{base}/{uuid4()}").status_code == 404
    assert client.put(f"{base}/{zone_id}/aircons/{world['foreign_aircon_id']}").status_code == 400
    # 해제 쪽 거절도 같은 경로로 봉투가 된다 — 붙어 있지 않은 에어컨은 404 다.
    assert client.delete(f"{base}/{zone_id}/aircons/{world['own_aircon_ids'][0]}").status_code == 404


def test_빈_PATCH_는_채널이_앞에서_막는다(world, store_id):
    """값 규칙은 유즈케이스가 아니라 DTO 가 진다 — 그 경계가 실제로 서 있는가."""
    client = _wired_client(world)
    base = f"/api/v1/dashboard/stores/{store_id}/zones"
    zone_id = client.post(base, json={"name": "라운지"}).json()["data"]["id"]

    assert client.patch(f"{base}/{zone_id}", json={}).status_code == 422
    assert client.post(base, json={"name": "   "}).status_code == 422
    assert client.post(base, json={"name": "라운지", "status": "ACTIVE"}).status_code == 422
