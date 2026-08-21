"""존 시간표 창구 둘의 단위 테스트 — Fake 저장소로 돈다.

여기서 재는 것은 **유즈케이스가 소유한 것들**이다: 빈 시간표와 존 부재를 가르는가(C3),
값 규칙 위반과 좌표 중복을 어느 어휘로 옮기는가, 그 거절이 **저장 전에** 나가는가,
감사가 저장 뒤인가, 주입된 시계를 실제로 쓰는가, **바뀐 좌표만 이력으로 남는가**, 그리고
**교체와 이력이 한 경계 안에 있는가**.

**여기서 안 재는 것**: 발행 SQL·락 순서(`tests/unit/test_zone_schedule_repository_contract.py` ·
`tests/integration/test_postgres_zone_schedule_repository_db.py`)와 응답 바이트(`tests/wire/`),
그리고 대조 규칙 자체(`test_zone_schedule_change_service.py`) — 여기서 재는 것은 창구가 그
판정을 **부르고 그 결과를 묶음으로 앉히는가**다.

NOTE `FakeZoneScheduleRepository` 를 이 파일에 두고 `tests/conftest.py` 로 안 올린 것은
    오늘 쓰는 테스트가 여기뿐이기 때문이다(형제 파일의 `FakeZoneQueries` 와 같은 근거).
    두 번째 소비자가 생기면 그때 올린다.
"""

from datetime import datetime, time, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error import AppException, ZoneErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.zone.create_zone_usecase import CreateZoneUsecase
from app.core.application.zone.get_zone_schedule_usecase import GetZoneScheduleUsecase
from app.core.application.zone.save_zone_schedule_usecase import (
    SaveZoneScheduleUsecase,
    ZoneScheduleEntry,
)
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone.zone_service import ZoneService
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
from tests.conftest import (
    FakeStoreQueries,
    FakeZoneRepository,
    FakeZoneScheduleChangeRepository,
)

# `member_id` 는 회원 UUID 의 문자열 표기다 — 이력의 `actor_member_id` 가 그것을 UUID 로
# 되돌려 담으므로 아무 문자열이나 쓰면 실물이 안 세우는 세상을 재게 된다.
MEMBER_ID = UUID("019700aa-0000-7000-8000-0000000000b1")
ADMIN = DashboardSession(member_id=str(MEMBER_ID), email="a@example.com", is_platform_admin=True)
NOW = datetime(2026, 8, 21, 9, 0, 0, tzinfo=timezone.utc)

MON, SAT = 1, 6
OPEN, CLOSE = time(7, 0), time(20, 0)


class FakeZoneScheduleRepository(ZoneScheduleRepository):
    """시간표 포트의 대역 — 경계 판정을 **존 대역에 물어서** 실물과 같은 세상을 본다.

    실물은 `zone_schedules` 에 `store_id` 가 없어(D3) 매장 경계를 `zones` 조인으로 건다.
    여기서 그 조인을 대신하는 것이 `zones` 대역 조회다 — 두 벌로 들면 남의 매장 존에
    저장하는 경로가 대역에서만 초록이 된다.

    `replace_all` 이 **부재와 빈 저장에 똑같이 빈 목록**을 내는 것도 실물과 같다. 그 둘을
    가르는 것은 창구이고, 그것이 이 대역이 재는 계약이다(포트 docstring 의 C3).
    """

    def __init__(self, zones: FakeZoneRepository):
        self.zones = zones
        self.schedules: dict[UUID, list[ZoneSchedule]] = {}

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        if self.zones.find(store_id=store_id, zone_id=zone_id) is None:
            return []
        return self._sorted(self.schedules.get(zone_id, []))

    def replace_all(
        self, *, store_id: UUID, zone_id: UUID, schedules: list[ZoneSchedule]
    ) -> list[ZoneSchedule]:
        if self.zones.find(store_id=store_id, zone_id=zone_id) is None:
            return []
        # 좌표의 존 축은 인자가 정한다 — 엔티티가 든 값을 읽으면 잠근 존 밖으로 행이 앉는다.
        stored = [schedule.model_copy(update={"zone_id": zone_id}) for schedule in schedules]
        self.schedules[zone_id] = stored
        return self._sorted(stored)

    @staticmethod
    def _sorted(schedules: list[ZoneSchedule]) -> list[ZoneSchedule]:
        return sorted(schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))


class RecordingUnitOfWork:
    """경계 대역 — 중첩을 거절하고, 예외로 나가면 시간표 대역을 **되감는다**.

    `tests/conftest.py` 의 `FakeUnitOfWork` 를 안 쓴다. 그쪽은 되감기를 일부러 흉내내지
    않는데(그 클래스 docstring), 이 판이 재려는 문장이 바로 *"이력이 못 앉으면 시간표도
    안 남는다"* 라 되감기가 없으면 `record` 를 블록 밖으로 도로 빼도 초록으로 남는다.

    되감기를 흉내낸 대역으로 재는 것이 실 트랜잭션의 롤백은 아니다 — 그것은
    `tests/integration/test_transaction_boundary_db.py` 가 실 DB 로 잰다. 여기서 재는 것은
    **교체와 이력이 같은 블록 안인가**이고, 그 판정에 되감기 대역이 필요할 뿐이다.
    """

    def __init__(self, schedule_repository: "FakeZoneScheduleRepository"):
        self.schedule_repository = schedule_repository
        self.depth = 0
        self.entered = 0
        self.committed = 0
        self.rolled_back = 0
        self._snapshot: dict[UUID, list[ZoneSchedule]] = {}

    def __enter__(self) -> "RecordingUnitOfWork":
        if self.depth:
            raise RuntimeError("중첩은 허용하지 않는다")
        self.depth += 1
        self.entered += 1
        self._snapshot = {zone_id: list(rows) for zone_id, rows in self.schedule_repository.schedules.items()}
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.depth -= 1
        if exc_type is None:
            self.committed += 1
        else:
            self.rolled_back += 1
            self.schedule_repository.schedules = self._snapshot
        # 예외를 삼키지 않는다 — None 반환(실물과 같다).


class ExplodingChangeRepository(FakeZoneScheduleChangeRepository):
    """`record` 가 터지는 세상 — 이력 INSERT 실패를 대역 높이에서 세운다."""

    class Boom(RuntimeError):
        pass

    def record(self, *, changes: list) -> list:
        raise self.Boom("이력 INSERT 가 터졌다")


@pytest.fixture
def store_id() -> UUID:
    return uuid4()


@pytest.fixture
def world(fake_zone_repo: FakeZoneRepository, fake_store_queries: FakeStoreQueries, store_id):
    """매장 하나와 그 매장 존 하나가 심긴 세상."""
    fake_store_queries.stores.add(store_id)
    schedules = FakeZoneScheduleRepository(fake_zone_repo)
    changes = FakeZoneScheduleChangeRepository()
    unit_of_work = RecordingUnitOfWork(schedules)
    zone = CreateZoneUsecase(ZoneService(fake_zone_repo, fake_store_queries), clock=lambda: NOW).execute(
        admin=ADMIN, store_id=store_id, name="라운지"
    )
    return {
        "zone_repo": fake_zone_repo,
        "schedule_repo": schedules,
        "change_repo": changes,
        "unit_of_work": unit_of_work,
        "zone_id": zone.id,
        "get": GetZoneScheduleUsecase(fake_zone_repo, schedules),
        "save": SaveZoneScheduleUsecase(fake_zone_repo, schedules, changes, unit_of_work, clock=lambda: NOW),
    }


def audit_records(caplog, event: str) -> list:
    return [record for record in caplog.records if getattr(record, "_obs", {}).get("event") == event]


def _entry(iso_weekday: int, at: time, setpoint_c: int | None) -> ZoneScheduleEntry:
    return ZoneScheduleEntry(iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _save(world, store_id, entries, *, zone_id=None):
    return world["save"].execute(
        admin=ADMIN,
        store_id=store_id,
        zone_id=world["zone_id"] if zone_id is None else zone_id,
        entries=entries,
    )


def _stored(world) -> list[ZoneSchedule]:
    return world["schedule_repo"].schedules.get(world["zone_id"], [])


# ---------------------------------------------------------------------------
# 조회 — 빈 시간표와 존 부재를 가른다(C3)
# ---------------------------------------------------------------------------


def test_설정_안_한_존은_빈_목록이다(world, store_id):
    """**이 판의 요점이다** — 0행은 404 가 아니다. 미시작 판정이 이 구분 위에 선다."""
    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert result.zone_id == world["zone_id"]
    assert result.entries == []


def test_없는_존_조회는_404다(world, store_id):
    with pytest.raises(AppException) as raised:
        world["get"].execute(store_id=store_id, zone_id=uuid4())
    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


def test_남의_매장_존_시간표는_없는_것과_같다(world):
    """경계를 넘어 보이면 그것만으로 남의 매장 존 id 의 실재가 새어 나간다."""
    with pytest.raises(AppException) as raised:
        world["get"].execute(store_id=uuid4(), zone_id=world["zone_id"])
    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


def test_조회가_요일_시각_순으로_낸다(world, store_id):
    _save(world, store_id, [_entry(SAT, OPEN, 23), _entry(MON, CLOSE, None), _entry(MON, OPEN, 23)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert [(e.iso_weekday, e.at) for e in result.entries] == [
        (MON, OPEN),
        (MON, CLOSE),
        (SAT, OPEN),
    ]


def test_끄기_전환점이_None_으로_그대로_나온다(world, store_id):
    """`setpoint_c is None` 이 곧 끄기다 — 별도 플래그가 없다."""
    _save(world, store_id, [_entry(MON, CLOSE, None)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert result.entries[0].setpoint_c is None


# ---------------------------------------------------------------------------
# 저장 — 전체 교체(D6)
# ---------------------------------------------------------------------------


def test_저장이_통째로_갈아_끼운다(world, store_id):
    """부분 갱신이 아니다 — 목록에 없는 좌표는 지워진다."""
    _save(world, store_id, [_entry(MON, OPEN, 23), _entry(MON, CLOSE, None)])

    result = _save(world, store_id, [_entry(SAT, OPEN, 24)])

    assert [(e.iso_weekday, e.at, e.setpoint_c) for e in result.entries] == [(SAT, OPEN, 24)]


def test_빈_목록은_전부_지운다는_뜻이다(world, store_id):
    _save(world, store_id, [_entry(MON, OPEN, 23)])

    result = _save(world, store_id, [])

    assert result.entries == []
    assert _stored(world) == []


def test_저장이_좌표의_존_축을_경로에서_정한다(world, store_id):
    """엔티티가 든 `zone_id` 가 아니라 경로가 가리킨 존에 앉아야 한다."""
    result = _save(world, store_id, [_entry(MON, OPEN, 23)])

    assert [schedule.zone_id for schedule in _stored(world)] == [world["zone_id"]]
    assert result.zone_id == world["zone_id"]


def test_범위_밖_설정온도는_400이고_저장이_안_된다(world, store_id):
    """규칙은 엔티티가 지고(D4), 창구는 그 거절을 어휘로 옮기기만 한다."""
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_entry(MON, OPEN, 23), _entry(MON, CLOSE, 35)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_INVALID
    # 어느 전환점이 문제인지가 실려야 사람이 다음 행동을 정한다.
    assert CLOSE.isoformat() in raised.value.message
    assert _stored(world) == [], "400 인데 저장이 됐다"


def test_요일_밖_전환점도_같은_400이다(world, store_id):
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_entry(8, OPEN, 23)])
    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_INVALID


def test_같은_좌표가_둘이면_400이고_저장이_안_된다(world, store_id):
    """PK 가 막지만 그쪽은 INSERT 중간에 터져 무번역 500 이다 — 선판정이 저장 앞에 있다."""
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_entry(MON, OPEN, 23), _entry(MON, OPEN, 24)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE
    assert _stored(world) == [], "선판정이 저장 뒤에 있다"


def test_같은_시각_다른_요일은_충돌이_아니다(world, store_id):
    result = _save(world, store_id, [_entry(MON, OPEN, 23), _entry(SAT, OPEN, 24)])

    assert len(result.entries) == 2


def test_없는_존에_저장하면_404고_저장이_안_된다(world, store_id):
    """확인 없이 교체만 부르면 남의 매장 존에 저장했다는 200 이 나간다(포트 docstring)."""
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_entry(MON, OPEN, 23)], zone_id=uuid4())

    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND
    assert world["schedule_repo"].schedules == {}


def test_남의_매장_존_저장도_같은_404다(world):
    with pytest.raises(AppException) as raised:
        _save(world, uuid4(), [_entry(MON, OPEN, 23)])
    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


# ---------------------------------------------------------------------------
# 감사
# ---------------------------------------------------------------------------


def test_저장이_행위자와_전환점_수를_감사로_남긴다(world, store_id, caplog):
    with caplog.at_level("INFO"):
        _save(world, store_id, [_entry(MON, OPEN, 23), _entry(MON, CLOSE, None)])

    records = audit_records(caplog, "zone_schedule_saved")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id
    assert payload["store_id"] == str(store_id)
    assert payload["zone_id"] == str(world["zone_id"])
    assert payload["entry_count"] == 2
    # 시계를 주입받았으므로 벽시계가 아니라 이 값이어야 한다.
    assert payload["saved_at"] == NOW.isoformat()


def test_거절된_저장은_감사가_안_남는다(world, store_id, caplog):
    """감사는 저장 성공 뒤다 — 거절이 "저장됐다" 로 남으면 감사가 거짓말이 된다."""
    with caplog.at_level("INFO"), pytest.raises(AppException):
        _save(world, store_id, [_entry(MON, OPEN, 35)])

    assert audit_records(caplog, "zone_schedule_saved") == []


# ---------------------------------------------------------------------------
# 이력 — 운영자가 고친 것도 남는다
#
# 안 남기면 사장님 눈에 *"우리가 고친 것"* 과 *"자기가 누른 것"* 이 안 갈리고, 되돌리기가
# 이 저장을 못 봐서 그 앞 묶음을 문다(`test_zone_schedule_change_usecases.py` 가 그
# 시나리오를 잰다).
# ---------------------------------------------------------------------------


def _changes(world) -> list:
    return world["change_repo"].changes


def test_저장이_OPERATOR_이력을_남긴다(world, store_id):
    _save(world, store_id, [_entry(MON, OPEN, 23), _entry(MON, CLOSE, None)])

    recorded = _changes(world)
    assert [(c.iso_weekday, c.at, c.kind, c.before_c, c.after_c) for c in recorded] == [
        (MON, OPEN, ScheduleChangeKind.CREATED, None, 23),
        (MON, CLOSE, ScheduleChangeKind.CREATED, None, None),
    ]
    assert {c.cause for c in recorded} == {ScheduleChangeCause.OPERATOR}
    assert {c.actor_member_id for c in recorded} == {MEMBER_ID}
    assert {c.store_id for c in recorded} == {store_id}
    assert {c.zone_id for c in recorded} == {world["zone_id"]}
    # 감사와 같은 순간이어야 둘이 한 저장을 가리킨다.
    assert {c.created_at for c in recorded} == {NOW}


def test_저장_한_번이_묶음_하나다(world, store_id):
    """되돌리기가 묶음 단위로 돈다 — 한 저장이 묶음 여럿이면 그 일부만 물린다."""
    _save(world, store_id, [_entry(MON, OPEN, 23), _entry(SAT, OPEN, 24)])
    first = {change.group_id for change in _changes(world)}

    _save(world, store_id, [_entry(MON, OPEN, 25), _entry(SAT, OPEN, 26)])
    groups = {change.group_id for change in _changes(world)}

    assert len(first) == 1, "한 저장이 묶음을 여럿 남겼다"
    assert len(groups) == 2, "두 저장이 한 묶음을 나눠 썼다"


def test_안_바뀐_좌표는_이력이_안_남는다(world, store_id):
    """통짜 교체라 여섯 행이 다시 앉지만, 이력이 되는 것은 사람이 건드린 좌표뿐이다."""
    _save(world, store_id, [_entry(MON, OPEN, 23), _entry(MON, CLOSE, None), _entry(SAT, OPEN, 24)])
    before_count = len(_changes(world))

    _save(world, store_id, [_entry(MON, OPEN, 25), _entry(MON, CLOSE, None), _entry(SAT, OPEN, 24)])

    added = _changes(world)[before_count:]
    assert [(c.iso_weekday, c.at, c.before_c, c.after_c) for c in added] == [(MON, OPEN, 23, 25)]


def test_바뀐_것이_없으면_빈_묶음을_안_남긴다(world, store_id):
    """같은 값을 다시 누른 저장이 정상 경로다 — 그때 묶음이 서면 되돌리기가 헛돈다."""
    _save(world, store_id, [_entry(MON, OPEN, 23)])
    before_count = len(_changes(world))

    _save(world, store_id, [_entry(MON, OPEN, 23)])

    assert len(_changes(world)) == before_count


def test_끄기로_바꾼_것과_지운_것이_안_섞인다(world, store_id):
    """`after_c` 가 둘 다 비어 있어 `kind` 없이는 못 가른다(`ScheduleChangeKind` docstring)."""
    _save(world, store_id, [_entry(MON, OPEN, 23), _entry(MON, CLOSE, 24)])
    before_count = len(_changes(world))

    # 07:00 은 끄기로 바뀌고(전환점은 그대로 선다), 20:00 은 목록에서 빠져 사라진다.
    _save(world, store_id, [_entry(MON, OPEN, None)])

    added = _changes(world)[before_count:]
    assert [(c.iso_weekday, c.at, c.kind, c.before_c, c.after_c) for c in added] == [
        (MON, OPEN, ScheduleChangeKind.UPDATED, 23, None),
        (MON, CLOSE, ScheduleChangeKind.DELETED, 24, None),
    ]


def test_빈_목록_저장은_전멸을_이력으로_남긴다(world, store_id):
    _save(world, store_id, [_entry(MON, OPEN, 23), _entry(SAT, OPEN, 24)])
    before_count = len(_changes(world))

    _save(world, store_id, [])

    added = _changes(world)[before_count:]
    assert [(c.iso_weekday, c.kind, c.before_c, c.after_c) for c in added] == [
        (MON, ScheduleChangeKind.DELETED, 23, None),
        (SAT, ScheduleChangeKind.DELETED, 24, None),
    ]


def test_거절된_저장은_이력이_안_남는다(world, store_id):
    """거절은 교체 앞에서 난다 — 이력이 남으면 안 일어난 일이 표에 앉는다."""
    with pytest.raises(AppException):
        _save(world, store_id, [_entry(MON, OPEN, 35)])

    assert _changes(world) == []


# ---------------------------------------------------------------------------
# 경계 — 교체와 이력이 한 트랜잭션이다
#
# 갈리면 시간표만 바뀌고 이력이 없는 상태가 남는다. 그때 되돌리기는 이 저장을 못 보고 그 앞
# 묶음을 물어, 방금 저장한 값 위에 옛 값을 되씌운다 — 형제 세 창구와 같은 모양으로 묶는다.
# ---------------------------------------------------------------------------


def test_저장이_한_트랜잭션_안에서_앉는다(world, store_id):
    _save(world, store_id, [_entry(MON, OPEN, 23)])

    assert (world["unit_of_work"].entered, world["unit_of_work"].committed) == (1, 1)
    assert world["unit_of_work"].rolled_back == 0


def test_이력_기록이_실패하면_시간표도_안_남는다(world, store_id):
    """**이 판의 요점이다.** `record` 가 터지는 세상에서 교체가 살아남으면 안 된다.

    남으면 그 존은 "바뀐 시간표 + 그 변경을 모르는 이력" 상태가 되고, 되돌리기가 그 앞
    묶음을 물어 방금 저장한 값을 덮는다.
    """
    _save(world, store_id, [_entry(MON, OPEN, 23)])
    before = _stored(world)

    world["save"].zone_schedule_change_repository = ExplodingChangeRepository()

    with pytest.raises(ExplodingChangeRepository.Boom):
        _save(world, store_id, [_entry(MON, OPEN, 26)])

    assert world["unit_of_work"].rolled_back == 1
    assert _stored(world) == before, "이력이 못 앉았는데 시간표만 바뀌어 남았다"


def test_바뀐_것이_없는_저장도_경계를_연다(world, store_id):
    """빈 묶음이라 이력은 안 남지만 경로는 하나다 — 교체는 그때도 문장을 낸다."""
    _save(world, store_id, [_entry(MON, OPEN, 23)])
    recorded = len(_changes(world))

    _save(world, store_id, [_entry(MON, OPEN, 23)])

    assert world["unit_of_work"].entered == 2
    assert len(_changes(world)) == recorded, "안 바뀐 저장이 빈 묶음을 남겼다"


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
        get_zone_schedule_usecase=world["get"],
        save_zone_schedule_usecase=world["save"],
    )
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    return TestClient(app, raise_server_exceptions=False)


def test_라우터가_본문을_유즈케이스까지_넘긴다(world, store_id):
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    saved = client.put(
        path,
        json={
            "entries": [
                {"iso_weekday": MON, "at": "07:00:00", "setpoint_c": 23},
                {"iso_weekday": MON, "at": "20:00:00", "setpoint_c": None},
            ]
        },
    )
    assert saved.status_code == 200, saved.text[:200]

    read = client.get(path)
    assert read.status_code == 200, read.text[:200]
    assert [(e["iso_weekday"], e["at"], e["setpoint_c"]) for e in read.json()["data"]["entries"]] == [
        (MON, "07:00:00", 23),
        (MON, "20:00:00", None),
    ]


def test_라우터가_값_규칙_위반을_400으로_낸다(world, store_id):
    """엔티티의 거절이 무번역 500 으로 새지 않는지 — 이 경로에서만 보인다."""
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.put(path, json={"entries": [{"iso_weekday": MON, "at": "07:00", "setpoint_c": 35}]})

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_INVALID"


def test_라우터가_모르는_키를_422로_막는다(world, store_id):
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.put(path, json={"entries": [], "mode": "COOL"})

    assert response.status_code == 422, response.text[:200]
