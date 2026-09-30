"""존 시간표 창구 둘의 단위 테스트 — Fake 저장소로 돈다.

여기서 재는 것은 **유즈케이스가 소유한 것들**이다: 빈 시간표와 존 부재를 가르는가(C3),
값 규칙 위반과 좌표 충돌을 어느 어휘로 옮기는가, 고칠 전환점이 없을 때 무엇이라 말하는가,
감사가 저장 뒤인가, 주입된 시계를 실제로 쓰는가, **편집 하나가 이력 한 줄인가**,
**편집들이 한 묶음이자 한 경계인가**, 그리고 **보낸 차례가 지켜지는가**.

**통짜 교체를 재던 판이 아니다**(D6 정정, 2026-08-24). 저장은 목록 전량을 갈아 끼우지 않고
편집 목록(`ZoneScheduleOp`)을 순서대로 적용한다 — 그래서 *"안 보낸 좌표가 지워지는가"* ·
*"빈 목록이 전멸인가"* · *"저장 전후 대조가 바뀐 것만 골라내는가"* 를 재던 자리는 여기서
사라졌고, 그 자리를 *"안 건드린 좌표는 애초에 이력에 안 온다"* 가 대신한다.

**여기서 안 재는 것**: 발행 SQL·락 순서(`tests/unit/test_zone_schedule_repository_contract.py` ·
`tests/integration/test_postgres_zone_schedule_repository_db.py`)와 응답 바이트(`tests/wire/`),
그리고 시간표 한 행과 이력 한 줄을 묶는 규칙 자체(`ZoneScheduleEditService` 의 제 테스트) —
여기서 재는 것은 창구가 그 슬롯들을 **부르고 한 묶음으로 저장하는가**다.

NOTE `FakeZoneScheduleRepository` 는 2026-09-16 에 `tests/conftest.py` 로 올라갔다 —
    존 생성 창구가 이레의 `00:00` 전환점을 함께 세우게 되면서 `test_zone_usecases.py` 가
    두 번째 소비자가 됐다. 그 파일의 NOTE 가 예고한 그대로다.
"""

from datetime import datetime, time, timezone
from types import SimpleNamespace
from typing import Optional
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.common.dependencies import get_current_session, get_dashboard_admin_session
from app.common.error import AppException, ZoneErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.zone.schedule.get_zone_schedule_usecase import GetZoneScheduleUsecase
from app.core.application.zone.schedule.save_zone_schedule_usecase import (
    SaveZoneScheduleUsecase,
    ScheduleOpKind,
    ZoneScheduleOp,
)
from app.core.domain.models.auth.values.session import DashboardSession, MobileSession
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import (
    DAY_START,
    MAX_MEMO_LENGTH,
    MAX_SETPOINT_C,
    ZoneSchedule,
)
from app.core.domain.services.zone.zone_schedule_edit_service import (
    ZoneScheduleEditService,
)
from app.core.domain.services.zone.zone_service import ZoneService
from tests.conftest import (
    FakeStoreQueries,
    FakeZoneRepository,
    FakeZoneScheduleChangeRepository,
    FakeZoneScheduleRepository,
)

# `member_id` 는 회원 UUID 의 문자열 표기다 — 이력의 `actor_member_id` 가 그것을 UUID 로
# 되돌려 담으므로 아무 문자열이나 쓰면 실물이 안 세우는 세상을 재게 된다.
MEMBER_ID = UUID("019700aa-0000-7000-8000-0000000000b1")
ADMIN = DashboardSession(member_id=str(MEMBER_ID), email="a@example.com", is_platform_admin=True)
NOW = datetime(2026, 8, 21, 9, 0, 0, tzinfo=timezone.utc)

MON, SAT = 1, 6
# `EARLY` 는 격자에 없는 시각이다 — 시각을 옮기는 편집(`MOVED`)이 이 값으로 간다.
EARLY, OPEN, CLOSE = time(6, 50), time(7, 0), time(20, 0)

# 조건 하나짜리 규칙 — HTTP 모양 검증 테스트가 공유한다(C5·C6). 값 자체의 규칙(조건
# 개수·비교·범위)은 여기서 안 잰다 — 그 주인은 도메인 `ZoneScheduleRule` 하나다.
_RULE_BODY = {
    "rules": [
        {"id": "hot", "comparison": "AT_LEAST", "threshold_c": 28, "action": "SETPOINT", "setpoint_c": 24}
    ]
}


class RecordingUnitOfWork:
    """경계 대역 — **중첩은 합류**하고, 최상위가 예외로 나가면 시간표 대역을 되감는다.

    `tests/conftest.py` 의 `FakeUnitOfWork` 를 안 쓴다. 근거가 둘이다. 하나, 그쪽은 중첩을
    거절하는데 이 판의 쓰기는 **반드시 중첩**이다 — 창구가 편집 전체를 한 경계로 열고 그
    안에서 `ZoneScheduleEditService` 가 편집마다 자기 경계를 연다(포트의 `__enter__` 가
    *"이미 열려 있으면 합류한다"* 고 적었다). 둘, 그쪽은 되감기를 일부러 흉내내지 않는데
    (그 클래스 docstring) 이 판이 재려는 문장이 바로 *"이력이 못 저장되면 시간표도 안 남는다"*
    라, 되감기가 없으면 `record` 를 블록 밖으로 도로 빼도 초록으로 남는다.

    되감기를 흉내낸 대역으로 재는 것이 실 트랜잭션의 롤백은 아니다 — 그것은
    `tests/integration/test_transaction_boundary_db.py` 가 실 DB 로 잰다. 여기서 재는 것은
    **편집들과 이력이 같은 경계 안인가**이고, 그 판정에 되감기 대역이 필요할 뿐이다.

    안쪽에서 난 예외가 삼켜져도 최상위는 커밋하지 않는다(`_rollback_only`) — 실물의
    rollback-only 딱지와 같은 자리다.
    """

    def __init__(self, schedule_repository: "FakeZoneScheduleRepository"):
        self.schedule_repository = schedule_repository
        self.depth = 0
        self.entered = 0  # `__enter__` 총 횟수 — 안쪽 편집까지 센다
        self.opened = 0  # 최상위 경계만
        self.max_depth = 0
        self.committed = 0
        self.rolled_back = 0
        self._snapshot: dict[UUID, list[ZoneSchedule]] = {}
        self._rollback_only = False

    def __enter__(self) -> "RecordingUnitOfWork":
        if self.depth == 0:
            self._snapshot = {
                zone_id: list(rows) for zone_id, rows in self.schedule_repository.schedules.items()
            }
            self._rollback_only = False
            self.opened += 1
        self.depth += 1
        self.entered += 1
        self.max_depth = max(self.max_depth, self.depth)
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if exc_type is not None:
            self._rollback_only = True
        self.depth -= 1
        if self.depth:
            # 합류 중이었다 — 커밋도 되감기도 최상위 몫이다.
            return
        if self._rollback_only:
            self.rolled_back += 1
            self.schedule_repository.schedules = self._snapshot
        else:
            self.committed += 1
        # 예외를 삼키지 않는다 — None 반환(실물과 같다).


def _with(schedule: ZoneSchedule, **changes) -> ZoneSchedule:
    """테스트 전용 새 인스턴스 헬퍼 — `ZoneSchedule` 이 `frozen=True` 라(그 모듈 docstring)
    `model_copy(update=...)` 로 대역을 세우면 검증을 건너뛴다(pydantic v2). `setpoint_c` 만
    갈아 끼우고 `kind` 를 그대로 두면 `kind=SETPOINT` 인데 `setpoint_c=None` 인 것처럼
    도메인도 DB 도 거절할 조합이 생길 수 있다 — 이 헬퍼는 `kind` 를 명시로 안 주면 바뀐
    `setpoint_c`·`rule` 에서 다시 고른다(`ZoneSchedule.of_value` 와 같은 규칙). 같은 헬퍼가
    `tests/unit/test_zone_schedule_repository_contract.py` ·
    `tests/integration/test_postgres_zone_schedule_repository_db.py` 에도 있다.
    """
    merged = schedule.model_dump()
    merged.update(changes)
    if "kind" not in changes and ("setpoint_c" in changes or "rule" in changes):
        if merged.get("rule") is not None:
            merged["kind"] = ScheduleKind.RULE
        elif merged.get("setpoint_c") is not None:
            merged["kind"] = ScheduleKind.SETPOINT
        else:
            merged["kind"] = ScheduleKind.OFF
    return ZoneSchedule(**merged)


class LateEditedScheduleRepository(FakeZoneScheduleRepository):
    """지우는 슬롯이 **존 락을 잡는 순간** 남의 저장이 이미 끝나 있는 세상.

    존 락은 `UnitOfWork` 가 아니라 쓰기 슬롯의 첫 단계가 잡는다(어댑터 `_lock_zone`). 그래서
    락 앞에서 읽은 값은 이 순간 이미 낡았을 수 있다 — 지우기가 요청의 첫 편집이면 그 사이에
    남의 저장이 통째로 들어온다. 이 대역은 그 사이를 `delete` 진입 시점에 값을 갈아 끼워
    세운다: 락 앞 읽기로 `before_c` 를 정하는 코드는 여기서 **없어진 값**을 이력에 싣는다.
    """

    def __init__(self, zones: FakeZoneRepository, *, late_setpoint_c: int) -> None:
        super().__init__(zones)
        self.late_setpoint_c = late_setpoint_c

    def delete(self, *, store_id: UUID, zone_id: UUID, iso_weekday: int, at: time) -> Optional[ZoneSchedule]:
        rows = self.schedules.get(zone_id, [])
        found = self._index_of(rows, iso_weekday, at)
        if found is not None:
            rows[found] = _with(rows[found], setpoint_c=self.late_setpoint_c)
        return super().delete(store_id=store_id, zone_id=zone_id, iso_weekday=iso_weekday, at=at)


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
    edit_service = ZoneScheduleEditService(schedules, changes, unit_of_work)
    # **시간표가 빈 존을 세운다** — `CreateZoneUsecase` 를 안 쓰고 도메인 서비스로 바로
    # 만드는 것은 그 창구가 이레의 `00:00` 전환점을 함께 세우기 때문이다. 이 파일이 재는
    # 것은 저장 창구가 **받은 편집을 어떻게 다루나**라, 배경에 일곱 행이 깔리면 모든 표가
    # 그 일곱 줄을 되풀이하면서 무엇을 재는 판인지가 가려진다. 그 일곱 행이 실제로 서는지는
    # `test_zone_usecases.py` 가 잰다.
    zone = ZoneService(fake_zone_repo, fake_store_queries).create(store_id, "라운지", now=NOW)
    return {
        "zone_repo": fake_zone_repo,
        "schedule_repo": schedules,
        "change_repo": changes,
        "edit_service": edit_service,
        "unit_of_work": unit_of_work,
        "zone_id": zone.id,
        "get": GetZoneScheduleUsecase(fake_zone_repo, schedules),
        "save": SaveZoneScheduleUsecase(
            fake_zone_repo, schedules, edit_service, unit_of_work, clock=lambda: NOW
        ),
    }


def audit_records(caplog, event: str) -> list:
    return [record for record in caplog.records if getattr(record, "_obs", {}).get("event") == event]


def _create(
    iso_weekday: int,
    at: time,
    setpoint_c: int | None = None,
    *,
    rule: dict | None = None,
    memo: str | None = None,
) -> ZoneScheduleOp:
    return ZoneScheduleOp(
        op=ScheduleOpKind.CREATE,
        iso_weekday=iso_weekday,
        at=at,
        setpoint_c=setpoint_c,
        rule=rule,
        memo=memo,
    )


def _update(
    iso_weekday: int,
    at: time,
    *,
    setpoint_c: int | None = None,
    to_iso_weekday: int | None = None,
    to_at: time | None = None,
    memo: str | None = None,
) -> ZoneScheduleOp:
    return ZoneScheduleOp(
        op=ScheduleOpKind.UPDATE,
        iso_weekday=iso_weekday,
        at=at,
        to_iso_weekday=to_iso_weekday,
        to_at=to_at,
        setpoint_c=setpoint_c,
        memo=memo,
    )


def _delete(iso_weekday: int, at: time) -> ZoneScheduleOp:
    return ZoneScheduleOp(op=ScheduleOpKind.DELETE, iso_weekday=iso_weekday, at=at)


def _save(world, store_id, ops, *, zone_id=None, cause=ScheduleChangeCause.OPERATOR):
    return world["save"].execute(
        actor_member_id=MEMBER_ID,
        cause=cause,
        store_id=store_id,
        zone_id=world["zone_id"] if zone_id is None else zone_id,
        ops=ops,
    )


def _stored(world) -> list[ZoneSchedule]:
    """대역에 실제로 저장돼 있는 행들 — **값 사본**으로 뜬다.

    되감기 판정에 쓰는 자리라 산 목록을 그대로 들면 안 된다: 되감기 전에 뜬 목록이
    그 사이의 대입을 함께 보고 움직여, 되감겼는지가 비교로 안 갈린다.
    """
    rows = world["schedule_repo"].schedules.get(world["zone_id"], [])
    return [row.model_copy() for row in rows]


def _changes(world) -> list:
    return world["change_repo"].changes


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
    _save(world, store_id, [_create(SAT, OPEN, 23), _create(MON, CLOSE), _create(MON, OPEN, 23)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert [(e.iso_weekday, e.at) for e in result.entries] == [
        (MON, OPEN),
        (MON, CLOSE),
        (SAT, OPEN),
    ]


def test_끄기_전환점이_None_으로_그대로_나온다(world, store_id):
    """`setpoint_c is None` 이 곧 끄기다 — 별도 플래그가 없다."""
    _save(world, store_id, [_create(MON, CLOSE, None)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert result.entries[0].setpoint_c is None


# ---------------------------------------------------------------------------
# kind — S2: `ZoneScheduleEntryResult` 가 엔티티의 계산 속성을 그대로 낸다
# ---------------------------------------------------------------------------


def test_설정온도_전환점의_kind는_SETPOINT다(world, store_id):
    _save(world, store_id, [_create(MON, OPEN, 23)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert result.entries[0].kind is ScheduleKind.SETPOINT


def test_끄기_전환점의_kind는_OFF다(world, store_id):
    _save(world, store_id, [_create(MON, CLOSE, None)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert result.entries[0].kind is ScheduleKind.OFF


def test_규칙을_실은_CREATE는_kind가_RULE이고_rule이_그대로_왕복한다(world, store_id):
    """S3(C3-b·C4) — `SaveZoneScheduleUsecase` 가 `rule` 을 받아 `kind=RULE` 로 저장하고,
    조회가 그 조건 목록을 그대로 되돌려 준다. `setpoint_c` 는 `RULE` 과 완전 배타적이라
    `None` 이어야 한다(정본 문서 §3)."""
    rule = {
        "rules": [
            {
                "id": "hot",
                "comparison": "AT_LEAST",
                "threshold_c": 28,
                "action": "SETPOINT",
                "setpoint_c": 24,
            },
            {
                "id": "cool-enough",
                "comparison": "AT_MOST",
                "threshold_c": 26,
                "action": "OFF",
                "setpoint_c": None,
            },
        ]
    }

    _save(world, store_id, [_create(MON, OPEN, rule=rule)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    entry = result.entries[0]
    assert entry.kind is ScheduleKind.RULE
    assert entry.setpoint_c is None
    assert entry.rule is not None
    assert entry.rule.model_dump() == rule

    stored = _stored(world)[0]
    assert stored.kind is ScheduleKind.RULE
    assert stored.setpoint_c is None
    assert stored.rule is not None
    assert stored.rule.model_dump() == rule


# ---------------------------------------------------------------------------
# 메모 — 전환점에 붙는다(저장 단위가 전환점이라서)
# ---------------------------------------------------------------------------


def test_적은_메모가_조회에_그대로_나온다(world, store_id):
    """사장님이 온도 바꾸기 시트에 적은 문장이 저장을 왕복해 그대로 돌아온다."""
    _save(world, store_id, [_create(MON, OPEN, 23, memo="점심 손님 몰릴 때라 1도 낮춤")])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert [(e.at, e.setpoint_c, e.memo) for e in result.entries] == [
        (OPEN, 23, "점심 손님 몰릴 때라 1도 낮춤")
    ]


def test_메모_없이_저장하면_None_이다(world, store_id):
    """안 적은 전환점이 정상이고 그 뜻이 `None` 이다 — 빈 문자열로 접지 않는다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])

    assert result.entries[0].memo is None


def test_메모만_바꾸는_편집은_설정_온도를_안_건드린다(world, store_id):
    """편집이 바꾼 뒤의 상태를 통째로 싣는 모양이라, 온도를 함께 실어야 그대로 남는다."""
    _save(world, store_id, [_create(MON, OPEN, 23, memo="처음 적은 까닭")])

    _save(world, store_id, [_update(MON, OPEN, setpoint_c=23, memo="손님이 춥다고 해서 그대로 둠")])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])
    assert [(e.iso_weekday, e.at, e.setpoint_c, e.memo) for e in result.entries] == [
        (MON, OPEN, 23, "손님이 춥다고 해서 그대로 둠")
    ]


def test_메모를_null_로_보내면_적혀_있던_문장이_지워진다(world, store_id):
    """`None` 이 *"안 적었다"* 이자 *"지운다"* 다 — 부분 갱신 어휘가 없어서다."""
    _save(world, store_id, [_create(MON, OPEN, 23, memo="처음 적은 까닭")])

    _save(world, store_id, [_update(MON, OPEN, setpoint_c=23, memo=None)])

    result = world["get"].execute(store_id=store_id, zone_id=world["zone_id"])
    assert result.entries[0].memo is None
    assert result.entries[0].setpoint_c == 23


def test_상한을_넘는_메모는_400_이다(world, store_id):
    """길이 규칙의 주인은 엔티티 하나다 — 창구가 다시 재지 않고 그 거절을 어휘로 옮긴다."""
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(MON, OPEN, 23, memo="가" * (MAX_MEMO_LENGTH + 1))])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_INVALID
    assert _stored(world) == []


# ---------------------------------------------------------------------------
# 편집의 모양 — 아직 저장소에 닿기 전이다
# ---------------------------------------------------------------------------


def test_DELETE_편집은_설정_온도를_못_싣는다():
    """조용히 무시하면 *"온도도 같이 바꾼 줄 알았는데 지워졌다"* 가 된다."""
    with pytest.raises(ValidationError):
        ZoneScheduleOp(op=ScheduleOpKind.DELETE, iso_weekday=MON, at=OPEN, setpoint_c=23)


def test_새로_세우는_좌표에_초가_실리면_거절한다():
    """점주가 고르는 눈금은 분이고, 피드백이 세우는 좌표도 분으로 자른다."""
    with pytest.raises(ValidationError):
        ZoneScheduleOp(op=ScheduleOpKind.CREATE, iso_weekday=MON, at=time(7, 0, 30), setpoint_c=23)


def test_자정에_한_틱_붙은_좌표도_거절한다():
    """**이레의 자정 칸이 하나씩**이라는 불변식이 여기서 깨진다.

    `00:00:00.000001` 은 `DAY_START` 와 다른 좌표라 자정 가드를 지나간다. 그러면 그 요일에
    자정 행이 둘이 되고, `run_of` 가 `at <= 지금` 으로 고르므로 **둘째 행이 자정 직후를
    지배한다** — 점주가 자정 칸을 켜기로 돌려 둬도 그 값이 안 나간다.
    """
    with pytest.raises(ValidationError):
        ZoneScheduleOp(op=ScheduleOpKind.CREATE, iso_weekday=MON, at=time(0, 0, 0, 1), setpoint_c=23)


def test_옮길_자리에_초가_실려도_거절한다():
    with pytest.raises(ValidationError):
        ZoneScheduleOp(
            op=ScheduleOpKind.UPDATE, iso_weekday=MON, at=OPEN, to_at=time(8, 0, 15), setpoint_c=23
        )


def test_초가_실린_옛_행은_가리킬_수_있다():
    """가리키는 좌표까지 막으면 **손댈 수 없는 행**이 된다.

    절삭이 들어오기 전에 앉은 행이 실제로 있다(무대에서 `03:30:35.072171` 관측). 그것을
    지우거나 고치려면 그 좌표를 그대로 보내야 한다.
    """
    stale = time(3, 30, 35, 72171)

    ZoneScheduleOp(op=ScheduleOpKind.DELETE, iso_weekday=MON, at=stale)
    ZoneScheduleOp(op=ScheduleOpKind.UPDATE, iso_weekday=MON, at=stale, setpoint_c=23)


def test_DELETE_편집은_메모도_못_싣는다():
    """지우는 편집에 메모가 실려 오면 화면은 *"고쳤다"* 를 보낸 것이다."""
    with pytest.raises(ValidationError):
        ZoneScheduleOp(op=ScheduleOpKind.DELETE, iso_weekday=MON, at=OPEN, memo="지우면서 남기는 말")


def test_DELETE_편집은_옮길_좌표도_못_싣는다():
    with pytest.raises(ValidationError):
        ZoneScheduleOp(op=ScheduleOpKind.DELETE, iso_weekday=MON, at=OPEN, to_at=EARLY)


def test_CREATE_편집은_옮길_좌표를_못_싣는다():
    """세울 자리가 곧 좌표다 — `to_*` 가 오면 화면과 서버가 다른 일을 하고 있다."""
    with pytest.raises(ValidationError):
        ZoneScheduleOp(op=ScheduleOpKind.CREATE, iso_weekday=MON, at=OPEN, to_at=EARLY)


def test_UPDATE_편집은_제자리_편집을_허용한다():
    """옮길 좌표를 안 보내는 것이 정상이다 — 값만 바꾸는 편집이 그 모양이다."""
    op = _update(MON, OPEN, setpoint_c=24)

    assert (op.to_iso_weekday, op.to_at) == (None, None)


# ---------------------------------------------------------------------------
# 저장 — 편집 목록(D6 정정)
# ---------------------------------------------------------------------------


def test_CREATE_편집이_전환점을_세운다(world, store_id):
    result = _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, None)])

    assert [(e.iso_weekday, e.at, e.setpoint_c) for e in result.entries] == [
        (MON, OPEN, 23),
        (MON, CLOSE, None),
    ]


def test_안_보낸_좌표는_그대로_남는다(world, store_id):
    """**이 판의 요점이다** — 통짜 교체가 아니다. 편집이 가리킨 좌표만 움직인다."""
    _save(world, store_id, [_create(MON, OPEN, 23), _create(SAT, OPEN, 24)])

    result = _save(world, store_id, [_update(MON, OPEN, setpoint_c=25)])

    assert [(e.iso_weekday, e.at, e.setpoint_c) for e in result.entries] == [
        (MON, OPEN, 25),
        (SAT, OPEN, 24),
    ]


def test_빈_편집_목록은_아무것도_안_한다(world, store_id):
    """빈 목록은 전멸이 아니다 — 통짜 교체 시절과 정확히 뜻이 뒤집힌 자리다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])
    before_changes = len(_changes(world))

    result = _save(world, store_id, [])

    assert [(e.iso_weekday, e.at, e.setpoint_c) for e in result.entries] == [(MON, OPEN, 23)]
    assert len(_changes(world)) == before_changes


def test_DELETE_편집이_전환점을_지운다(world, store_id):
    _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, None)])

    result = _save(world, store_id, [_delete(MON, CLOSE)])

    assert [(e.iso_weekday, e.at) for e in result.entries] == [(MON, OPEN)]


# ---------------------------------------------------------------------------
# 요일 경계(00:00) — 지울 수 없고, 값은 바꿀 수 있다
#
# 존마다 이레의 `00:00` 에 전환점이 하나씩 있는 것이 시간표의 불변식이다
# (`ZoneSchedule` 모듈 docstring). 그 칸이 사라지면 5분 틱이 자정 직후마다 끄기를 쏜다.
# ---------------------------------------------------------------------------


def test_자정_전환점을_지우는_편집은_업무_오류로_거절한다(world, store_id):
    """**500 이 아니다** — 화면이 읽을 수 있는 코드로 나가야 한다."""
    _save(world, store_id, [_create(MON, DAY_START, None)])

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_delete(MON, DAY_START)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DAY_START_UNDELETABLE
    assert [(row.iso_weekday, row.at) for row in _stored(world)] == [(MON, DAY_START)]


def test_자정_전환점의_값_바꾸기는_통과한다(world, store_id):
    """막으면 24시간 영업 매장이 그 칸을 켜기로 못 돌린다."""
    _save(world, store_id, [_create(MON, DAY_START, None)])

    result = _save(world, store_id, [_update(MON, DAY_START, setpoint_c=24)])

    assert [(e.iso_weekday, e.at, e.setpoint_c) for e in result.entries] == [(MON, DAY_START, 24)]


def test_자정_전환점을_다른_시각으로_옮기는_편집도_거절한다(world, store_id):
    """옮기는 것도 없애는 것이다 — 그 좌표가 비면 지운 것과 같은 결과다."""
    _save(world, store_id, [_create(MON, DAY_START, None)])

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_update(MON, DAY_START, to_at=EARLY, setpoint_c=23)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DAY_START_UNDELETABLE
    assert [(row.iso_weekday, row.at) for row in _stored(world)] == [(MON, DAY_START)]


def test_자정_전환점을_다른_요일의_자정으로_옮기는_편집도_거절한다(world, store_id):
    """**시각 축만 보면 빠져나가는 편집이다** — `to_at` 이 `00:00` 이라서다.

    옮겨 갈 좌표가 이미 차 있으므로 저장소가 막기는 하지만, 그때 나가는 어휘는 좌표
    충돌(`ZONE_SCHEDULE_DUPLICATE`)이다. 사장님이 받는 문장이 *"같은 시각에 전환점이 둘
    이상"* 이면 실제 이유(**월요일의 경계를 없앤다**)를 말하지 않는다.
    """
    _save(world, store_id, [_create(MON, DAY_START, None), _create(SAT, DAY_START, None)])

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_update(MON, DAY_START, to_iso_weekday=SAT, setpoint_c=23)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DAY_START_UNDELETABLE
    assert [(row.iso_weekday, row.at) for row in _stored(world)] == [(MON, DAY_START), (SAT, DAY_START)]


def test_대상_요일의_자정_행이_없어도_요일_축_이동을_막는다(world, store_id):
    """**저장소가 안 막아 주는 세상이다.** 옮겨 갈 좌표가 비어 있으면 저장은 성공하고,
    원래 요일의 경계가 사라진 채로 구멍이 요일을 옮겨 간다. 막는 자리는 여기뿐이다."""
    _save(world, store_id, [_create(MON, DAY_START, None)])

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_update(MON, DAY_START, to_iso_weekday=SAT, setpoint_c=23)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DAY_START_UNDELETABLE
    assert [(row.iso_weekday, row.at) for row in _stored(world)] == [(MON, DAY_START)]


def test_자정이_아닌_전환점을_다른_요일로_옮기는_것은_통과한다(world, store_id):
    """가드가 요일 축까지 보되 **자정 한 좌표에만** 걸리는지 — 넓게 걸면 요일을 옮기는
    정상 편집이 통째로 막힌다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])

    result = _save(world, store_id, [_update(MON, OPEN, to_iso_weekday=SAT, setpoint_c=23)])

    assert [(e.iso_weekday, e.at) for e in result.entries] == [(SAT, OPEN)]


def test_자정이_아닌_전환점은_그대로_지워진다(world, store_id):
    """거절이 자정 한 좌표에만 걸리는지 — 넓게 걸면 편집 창구가 통째로 막힌다."""
    _save(world, store_id, [_create(MON, DAY_START, None), _create(MON, OPEN, 23)])

    result = _save(world, store_id, [_delete(MON, OPEN)])

    assert [(e.iso_weekday, e.at) for e in result.entries] == [(MON, DAY_START)]


def test_UPDATE_편집이_시각을_옮긴다(world, store_id):
    """지우고 다시 세우는 것이 아니다 — 한 사건이라 이력도 한 줄이어야 한다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])

    result = _save(world, store_id, [_update(MON, OPEN, to_at=EARLY, setpoint_c=23)])

    assert [(e.iso_weekday, e.at, e.setpoint_c) for e in result.entries] == [(MON, EARLY, 23)]


def test_편집_순서가_보낸_그대로_지켜진다(world, store_id):
    """**이 판의 요점이다.** 좌표를 서로 넘겨주는 편집은 순서가 곧 성립 조건이다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])

    # 07:00 을 06:50 으로 비켜 준 **뒤에** 그 자리에 새 전환점이 선다.
    result = _save(
        world,
        store_id,
        [_update(MON, OPEN, to_at=EARLY, setpoint_c=23), _create(MON, OPEN, 24)],
    )

    assert [(e.at, e.setpoint_c) for e in result.entries] == [(EARLY, 23), (OPEN, 24)]


def test_순서를_뒤집으면_충돌한다(world, store_id):
    """서버가 재배열하지 않는다는 증거다 — 재배열하면 이 요청이 초록이 된다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])

    with pytest.raises(AppException) as raised:
        _save(
            world,
            store_id,
            [_create(MON, OPEN, 24), _update(MON, OPEN, to_at=EARLY, setpoint_c=23)],
        )

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE


def test_저장이_좌표의_존_축을_경로에서_정한다(world, store_id):
    """편집은 존을 말할 자리가 없다 — 경로가 가리킨 존에 저장돼야 한다."""
    result = _save(world, store_id, [_create(MON, OPEN, 23)])

    assert [schedule.zone_id for schedule in _stored(world)] == [world["zone_id"]]
    assert result.zone_id == world["zone_id"]


# ---------------------------------------------------------------------------
# 저장 — 거절 어휘
# ---------------------------------------------------------------------------


def test_범위_밖_설정온도는_400이고_저장이_안_된다(world, store_id):
    """규칙은 엔티티가 지고(D4), 창구는 그 거절을 어휘로 옮기기만 한다."""
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, 35)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_INVALID
    # 어느 전환점이 문제인지가 실려야 사람이 다음 행동을 정한다.
    assert CLOSE.isoformat() in raised.value.message
    assert _stored(world) == [], "400 인데 앞 편집이 저장돼 남았다"


def test_요일_밖_전환점도_같은_400이다(world, store_id):
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(8, OPEN, 23)])
    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_INVALID


def test_값_규칙_거절은_걸린_칸만_우리말로_말한다(world, store_id):
    """사장님이 읽는 문장이라 **검증기 원문이 새면 안 된다.**

    `str(ValidationError)` 를 그대로 실으면 *"Input should be less than or equal to 30"* 이
    나간다 — 영어인 것도 문제지만 **상한 숫자를 들고 있어**, 그 숫자의 정본이 엔티티라는 규칙
    까지 함께 어긴다(상한을 옮기는 날 응답만 옛 값을 말한다). 2026-09-16 무대 검증에서 실제로
    새어 나갔다.
    """
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(MON, OPEN, MAX_SETPOINT_C + 1)])

    message = raised.value.message
    assert "설정 온도" in message, "어느 칸이 걸렸는지를 말해야 사장님이 다음 행동을 정한다"
    assert str(MAX_SETPOINT_C) not in message, "상한 숫자가 실렸다 — 정본은 엔티티다"
    assert "Input should be" not in message, "검증기 원문이 그대로 샜다"


def test_메모가_길면_그_칸을_짚는다(world, store_id):
    """걸린 칸이 온도가 아니라 메모일 때 다른 말이 나온다 — 한 문장으로 뭉치면 못 고친다."""
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(MON, OPEN, 23, memo="가" * (MAX_MEMO_LENGTH + 1))])

    assert "메모" in raised.value.message
    assert "설정 온도" not in raised.value.message


def test_UPDATE_의_값_규칙_위반은_충돌이_아니라_400이다(world, store_id):
    """둘 다 `ValueError` 로 오므로 **엔티티를 먼저 세우는 순서**가 그 구분을 만든다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_update(MON, OPEN, setpoint_c=35)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_INVALID
    assert [(s.iso_weekday, s.at, s.setpoint_c) for s in _stored(world)] == [(MON, OPEN, 23)]


def test_이미_찬_좌표에_세우면_400이다(world, store_id):
    """PK 가 막는 자리다 — 저장소가 낸 `ValueError` 를 창구가 어휘로 옮긴다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(MON, OPEN, 24)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE
    assert [(s.at, s.setpoint_c) for s in _stored(world)] == [(OPEN, 23)]


def test_찬_좌표로_옮겨도_같은_400이다(world, store_id):
    _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, 24)])

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_update(MON, OPEN, to_at=CLOSE, setpoint_c=23)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE


def test_같은_시각_다른_요일은_충돌이_아니다(world, store_id):
    result = _save(world, store_id, [_create(MON, OPEN, 23), _create(SAT, OPEN, 24)])

    assert len(result.entries) == 2


def test_없는_전환점을_고치면_404다(world, store_id):
    """**새 어휘다.** 400 으로 접으면 *"값이 틀렸다"* 로 읽혀 화면이 값을 고쳐 다시 보낸다."""
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_update(MON, OPEN, setpoint_c=23)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_SWITCH_NOT_FOUND


def test_없는_전환점을_지워도_같은_404다(world, store_id):
    _save(world, store_id, [_create(MON, OPEN, 23)])

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_delete(MON, CLOSE)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_SWITCH_NOT_FOUND
    assert len(_stored(world)) == 1, "404 인데 다른 전환점이 딸려 지워졌다"


def test_없는_존에_저장하면_404고_저장이_안_된다(world, store_id):
    """확인 없이 편집만 부르면 남의 매장 존에 저장했다는 200 이 나간다(포트 docstring)."""
    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(MON, OPEN, 23)], zone_id=uuid4())

    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND
    assert world["schedule_repo"].schedules == {}


def test_남의_매장_존_저장도_같은_404다(world):
    with pytest.raises(AppException) as raised:
        _save(world, uuid4(), [_create(MON, OPEN, 23)])
    assert raised.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND


# ---------------------------------------------------------------------------
# 감사
# ---------------------------------------------------------------------------


def test_저장이_행위자와_편집_수를_감사로_남긴다(world, store_id, caplog):
    with caplog.at_level("INFO"):
        _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, None)])

    records = audit_records(caplog, "zone_schedule_saved")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id
    assert payload["store_id"] == str(store_id)
    assert payload["zone_id"] == str(world["zone_id"])
    # 편집 수와 저장 뒤 전환점 수는 다른 축이다 — 지우는 편집이 오면 둘이 갈린다.
    assert payload["op_count"] == 2
    assert payload["entry_count"] == 2
    # 시계를 주입받았으므로 벽시계가 아니라 이 값이어야 한다.
    assert payload["saved_at"] == NOW.isoformat()


def test_감사가_받은_까닭을_싣는다(world, store_id, caplog):
    """두 채널이 같은 사건 이름으로 남으므로 로그에서 채널을 가르는 것은 `cause` 다."""
    with caplog.at_level("INFO"):
        _save(world, store_id, [_create(MON, OPEN, 23)], cause=ScheduleChangeCause.FEEDBACK)

    payload = audit_records(caplog, "zone_schedule_saved")[0]._obs["payload"]
    assert payload["cause"] == "FEEDBACK"


def test_지우는_편집이면_편집_수와_전환점_수가_갈린다(world, store_id, caplog):
    _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, 24)])

    with caplog.at_level("INFO"):
        _save(world, store_id, [_delete(MON, CLOSE)])

    payload = audit_records(caplog, "zone_schedule_saved")[0]._obs["payload"]
    assert (payload["op_count"], payload["entry_count"]) == (1, 1)


def test_거절된_저장은_감사가_안_남는다(world, store_id, caplog):
    """감사는 저장 성공 뒤다 — 거절이 "저장됐다" 로 남으면 감사가 거짓말이 된다."""
    with caplog.at_level("INFO"), pytest.raises(AppException):
        _save(world, store_id, [_create(MON, OPEN, 35)])

    assert audit_records(caplog, "zone_schedule_saved") == []


# ---------------------------------------------------------------------------
# 이력 — 편집 하나가 이력 한 줄이다
#
# 안 남기면 사장님 눈에 *"우리가 고친 것"* 과 *"자기가 누른 것"* 이 안 갈리고, 확장이
# 이 저장을 못 봐서 그 앞 묶음을 번지게 한다(`test_expand_feedback_usecase.py` 가 그
# 시나리오를 잰다).
# ---------------------------------------------------------------------------


def _coordinates(change) -> tuple:
    return (change.before_coordinate, change.after_coordinate, change.kind)


def test_CREATE_편집이_OPERATOR_이력을_남긴다(world, store_id):
    _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, None)])

    recorded = _changes(world)
    assert [_coordinates(c) + (c.before_c, c.after_c) for c in recorded] == [
        (None, (MON, OPEN), ScheduleChangeKind.CREATED, None, 23),
        (None, (MON, CLOSE), ScheduleChangeKind.CREATED, None, None),
    ]
    assert {c.cause for c in recorded} == {ScheduleChangeCause.OPERATOR}
    assert {c.actor_member_id for c in recorded} == {MEMBER_ID}
    assert {c.store_id for c in recorded} == {store_id}
    assert {c.zone_id for c in recorded} == {world["zone_id"]}
    # 감사와 같은 순간이어야 둘이 한 저장을 가리킨다.
    assert {c.created_at for c in recorded} == {NOW}


def test_받은_까닭이_그대로_이력에_남는다(world, store_id):
    """`cause` 는 부르는 쪽이 정한다 — 유즈케이스가 한 값으로 덮으면 채널이 안 갈린다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])
    before_count = len(_changes(world))

    _save(
        world,
        store_id,
        [_update(MON, OPEN, setpoint_c=24), _create(SAT, OPEN, 25)],
        cause=ScheduleChangeCause.FEEDBACK,
    )

    assert [c.cause for c in _changes(world)[before_count:]] == [
        ScheduleChangeCause.FEEDBACK,
        ScheduleChangeCause.FEEDBACK,
    ]


def test_값만_바꾼_UPDATE_는_UPDATED_로_남는다(world, store_id):
    _save(world, store_id, [_create(MON, OPEN, 23)])
    before_count = len(_changes(world))

    _save(world, store_id, [_update(MON, OPEN, setpoint_c=25)])

    added = _changes(world)[before_count:]
    assert [_coordinates(c) + (c.before_c, c.after_c) for c in added] == [
        ((MON, OPEN), (MON, OPEN), ScheduleChangeKind.UPDATED, 23, 25),
    ]


def test_시각을_옮긴_UPDATE_는_MOVED_로_남는다(world, store_id):
    """**새로 못박는 자리다.** 좌표 두 벌이 `kind` 를 정하므로 옮김이 한 줄로 읽혀야 한다.

    쪼개서 지우고 다시 세우면 같은 사건이 `DELETED` + `CREATED` 두 줄이 되고, 되돌리기가
    그 둘을 한 번에 못 읽는다.
    """
    _save(world, store_id, [_create(MON, OPEN, 23)])
    before_count = len(_changes(world))

    _save(world, store_id, [_update(MON, OPEN, to_at=EARLY, setpoint_c=24)])

    added = _changes(world)[before_count:]
    assert [_coordinates(c) + (c.before_c, c.after_c) for c in added] == [
        ((MON, OPEN), (MON, EARLY), ScheduleChangeKind.MOVED, 23, 24),
    ]


def test_요일을_옮긴_것도_MOVED_다(world, store_id):
    _save(world, store_id, [_create(MON, OPEN, 23)])
    before_count = len(_changes(world))

    _save(world, store_id, [_update(MON, OPEN, to_iso_weekday=SAT, setpoint_c=23)])

    added = _changes(world)[before_count:]
    assert [_coordinates(c) for c in added] == [((MON, OPEN), (SAT, OPEN), ScheduleChangeKind.MOVED)]


def test_저장_한_번이_묶음_하나다(world, store_id):
    """되돌리기가 묶음 단위로 돈다 — 한 저장이 묶음 여럿이면 그 일부만 물린다."""
    _save(world, store_id, [_create(MON, OPEN, 23), _create(SAT, OPEN, 24)])
    first = {change.group_id for change in _changes(world)}

    _save(world, store_id, [_update(MON, OPEN, setpoint_c=25), _delete(SAT, OPEN)])
    groups = {change.group_id for change in _changes(world)}

    assert len(first) == 1, "한 저장이 묶음을 여럿 남겼다"
    assert len(groups) == 2, "두 저장이 한 묶음을 나눠 썼다"


def test_안_건드린_좌표는_이력에_안_온다(world, store_id):
    """**모양 자체가 이것을 진다** — 편집이 곧 이력이라 대조할 것이 없다."""
    _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, None), _create(SAT, OPEN, 24)])
    before_count = len(_changes(world))

    _save(world, store_id, [_update(MON, OPEN, setpoint_c=25)])

    added = _changes(world)[before_count:]
    assert [_coordinates(c) + (c.before_c, c.after_c) for c in added] == [
        ((MON, OPEN), (MON, OPEN), ScheduleChangeKind.UPDATED, 23, 25),
    ]


def test_끄기로_바꾼_것과_지운_것이_안_섞인다(world, store_id):
    """`after_c` 가 둘 다 비어 있어 `kind` 없이는 못 가른다(`ScheduleChangeKind` docstring)."""
    _save(world, store_id, [_create(MON, OPEN, 23), _create(MON, CLOSE, 24)])
    before_count = len(_changes(world))

    # 07:00 은 끄기로 바뀌고(전환점은 그대로 선다), 20:00 은 전환점째 사라진다.
    _save(world, store_id, [_update(MON, OPEN, setpoint_c=None), _delete(MON, CLOSE)])

    added = _changes(world)[before_count:]
    assert [_coordinates(c) + (c.before_c, c.after_c) for c in added] == [
        ((MON, OPEN), (MON, OPEN), ScheduleChangeKind.UPDATED, 23, None),
        ((MON, CLOSE), None, ScheduleChangeKind.DELETED, 24, None),
    ]


def test_지우는_편집의_이력은_락_안에서_지워진_값을_싣는다(world, store_id):
    """**이력의 `before_c` 는 지우는 문장이 되읽어 준 값이다** — 락 앞에서 읽어 둔 값이 아니다.

    지우기가 요청의 첫 편집이면 그 앞의 어떤 읽기도 존 락 앞이다(락은 쓰기 슬롯이 잡는다).
    그 값을 이력에 실으면 추적 화면이 *"23℃ 이던 것을 지웠다"* 로 거짓을 말한다 — 실제로
    지워진 것은 운영자가 방금 저장한 27℃ 다.

    되돌리면(이력의 값을 미리 읽은 목록에서 가져오면) 23 이 실려 이 단언이 빨개진다.
    """
    schedules = LateEditedScheduleRepository(world["zone_repo"], late_setpoint_c=27)
    changes = FakeZoneScheduleChangeRepository()
    unit_of_work = RecordingUnitOfWork(schedules)
    save = SaveZoneScheduleUsecase(
        world["zone_repo"],
        schedules,
        ZoneScheduleEditService(schedules, changes, unit_of_work),
        unit_of_work,
        clock=lambda: NOW,
    )
    zone_id = world["zone_id"]
    operator = {"actor_member_id": MEMBER_ID, "cause": ScheduleChangeCause.OPERATOR}
    save.execute(**operator, store_id=store_id, zone_id=zone_id, ops=[_create(MON, CLOSE, 23)])

    save.execute(**operator, store_id=store_id, zone_id=zone_id, ops=[_delete(MON, CLOSE)])

    removal = [change for change in changes.changes if change.kind is ScheduleChangeKind.DELETED]
    assert [change.before_c for change in removal] == [27], "락 앞에서 읽은 옛 값이 이력에 실렸다"


def test_이력_순서가_편집_순서다(world, store_id):
    """추적 목록이 사람이 한 차례로 읽혀야 한다 — 서버가 재배열하지 않는다."""
    _save(world, store_id, [_create(SAT, OPEN, 24), _create(MON, OPEN, 23), _delete(SAT, OPEN)])

    assert [_coordinates(c)[2] for c in _changes(world)] == [
        ScheduleChangeKind.CREATED,
        ScheduleChangeKind.CREATED,
        ScheduleChangeKind.DELETED,
    ]


def test_빈_편집_목록은_이력을_안_남긴다(world, store_id):
    """빈 묶음이 서면 되돌리기가 헛돈다."""
    _save(world, store_id, [])

    assert _changes(world) == []


def test_거절된_저장은_이력이_안_남는다(world, store_id):
    """거절은 쓰기 앞에서 나거나 되감긴다 — 남으면 안 일어난 일이 표에 저장된다."""
    with pytest.raises(AppException):
        _save(world, store_id, [_create(MON, OPEN, 35)])

    assert _changes(world) == []


# ---------------------------------------------------------------------------
# 경계 — 편집들과 이력이 한 트랜잭션이다
#
# 갈리면 시간표만 바뀌고 이력이 없는 상태가 남는다. 그때 되돌리기는 이 저장을 못 보고 그 앞
# 묶음을 물어, 방금 저장한 값 위에 옛 값을 되씌운다 — 형제 세 창구와 같은 모양으로 묶는다.
# ---------------------------------------------------------------------------


def test_편집이_여럿이어도_경계는_하나다(world, store_id):
    """안쪽 편집들이 자기 경계를 열지만 **합류**한다 — 커밋은 가장 바깥이 한 번."""
    _save(world, store_id, [_create(MON, OPEN, 23), _create(SAT, OPEN, 24)])

    unit_of_work = world["unit_of_work"]
    assert (unit_of_work.opened, unit_of_work.committed) == (1, 1)
    assert unit_of_work.rolled_back == 0
    assert unit_of_work.max_depth >= 2, "안쪽 편집이 자기 경계를 안 열었다 — 합류를 못 재고 있다"


def test_이력_기록이_실패하면_시간표도_안_남는다(world, store_id):
    """**이 판의 요점이다.** `record` 가 터지는 세상에서 쓰기가 살아남으면 안 된다.

    남으면 그 존은 "바뀐 시간표 + 그 변경을 모르는 이력" 상태가 되고, 되돌리기가 그 앞
    묶음을 물어 방금 저장한 값을 덮는다.
    """
    _save(world, store_id, [_create(MON, OPEN, 23)])
    before = _stored(world)

    world["edit_service"].zone_schedule_change_repository = ExplodingChangeRepository()

    with pytest.raises(ExplodingChangeRepository.Boom):
        _save(world, store_id, [_update(MON, OPEN, setpoint_c=26)])

    assert world["unit_of_work"].rolled_back == 1
    assert _stored(world) == before, "이력이 못 저장됐는데 시간표만 바뀌어 남았다"


def test_뒤_편집이_거절되면_앞_편집도_되감긴다(world, store_id):
    """**한 요청이 한 덩어리다** — 절반만 저장된 편집은 되돌리기가 한 묶음으로 못 무른다."""
    _save(world, store_id, [_create(MON, OPEN, 23)])
    before = _stored(world)
    before_changes = len(_changes(world))

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(SAT, OPEN, 24), _delete(MON, CLOSE)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_SWITCH_NOT_FOUND
    assert world["unit_of_work"].rolled_back == 1
    assert _stored(world) == before, "앞 편집이 저장된 채로 남았다"
    # 이력 대역은 되감기를 흉내내지 않는다(실 DB 가 잰다) — 여기서 재는 것은 시간표 쪽이다.
    assert len(_changes(world)) == before_changes + 1


def test_빈_편집_목록도_경계를_연다(world, store_id):
    """경로는 하나다 — 편집 수로 갈래가 갈리면 그중 덜 밟히는 쪽이 조용히 썩는다."""
    _save(world, store_id, [])

    assert world["unit_of_work"].opened == 1
    assert world["unit_of_work"].committed == 1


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


def test_자정_삭제_거절이_라우터에서_400_으로_나간다(world, store_id):
    """거절이 채널까지 업무 오류로 도착하는지 — 여기까지 재야 *"500 이 아니다"* 가 참이다."""
    _save(world, store_id, [_create(MON, DAY_START, None)])
    client = _wired_client(world)

    response = client.patch(
        f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule",
        json={"ops": [{"op": "DELETE", "iso_weekday": MON, "at": "00:00"}]},
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_DAY_START_UNDELETABLE"


def test_라우터가_편집을_유즈케이스까지_넘긴다(world, store_id):
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    saved = client.patch(
        path,
        json={
            "ops": [
                {"op": "CREATE", "iso_weekday": MON, "at": "07:00:00", "setpoint_c": 23},
                {"op": "CREATE", "iso_weekday": MON, "at": "20:00:00", "setpoint_c": None},
            ]
        },
    )
    assert saved.status_code == 200, saved.text[:200]
    # 대시보드 창구는 운영자 편집이다 — 세션의 회원이 행위자로 남는다.
    assert {(c.cause, c.actor_member_id) for c in _changes(world)} == {
        (ScheduleChangeCause.OPERATOR, MEMBER_ID)
    }

    read = client.get(path)
    assert read.status_code == 200, read.text[:200]
    assert [(e["iso_weekday"], e["at"], e["setpoint_c"]) for e in read.json()["data"]["entries"]] == [
        (MON, "07:00:00", 23),
        (MON, "20:00:00", None),
    ]


def test_라우터가_옮기는_편집도_그대로_넘긴다(world, store_id):
    """`to_at` 이 라우터에서 떨어지면 옮김이 조용히 제자리 편집이 된다."""
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"
    client.patch(path, json={"ops": [{"op": "CREATE", "iso_weekday": MON, "at": "07:00", "setpoint_c": 23}]})

    moved = client.patch(
        path,
        json={
            "ops": [
                {
                    "op": "UPDATE",
                    "iso_weekday": MON,
                    "at": "07:00",
                    "to_at": "06:50",
                    "setpoint_c": 23,
                }
            ]
        },
    )

    assert moved.status_code == 200, moved.text[:200]
    assert [e["at"] for e in moved.json()["data"]["entries"]] == ["06:50:00"]


def test_라우터가_값_규칙_위반을_400으로_낸다(world, store_id):
    """엔티티의 거절이 무번역 500 으로 새지 않는지 — 이 경로에서만 보인다."""
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.patch(
        path,
        json={"ops": [{"op": "CREATE", "iso_weekday": MON, "at": "07:00", "setpoint_c": 35}]},
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_INVALID"


@pytest.mark.parametrize(
    ("op_body", "sent_field"),
    [
        ({"op": "DELETE", "iso_weekday": MON, "at": "20:00", "setpoint_c": 22}, "setpoint_c"),
        ({"op": "DELETE", "iso_weekday": MON, "at": "20:00", "to_at": "06:50"}, "to_at"),
        ({"op": "CREATE", "iso_weekday": MON, "at": "07:00", "to_at": "06:50"}, "to_at"),
        # S3(C5) — DELETE 는 지울 좌표만 말한다. rule 이 실리면 화면이 *"규칙으로 바꿨다"*
        # 를 보낸 것이고, 조용히 무시하면 지운 줄 알았는데 규칙이 서 있는 사고가 난다.
        (
            {"op": "DELETE", "iso_weekday": MON, "at": "20:00", "rule": _RULE_BODY},
            "rule",
        ),
        # S3(C5) — setpoint_c 와 rule 은 완전 배타적이다(정본 문서 §3). 둘 다 오면 서버가
        # 조용히 한쪽을 고르는 대신 거절한다.
        (
            {"op": "CREATE", "iso_weekday": MON, "at": "07:00", "setpoint_c": 23, "rule": _RULE_BODY},
            "setpoint_c+rule",
        ),
    ],
)
def test_라우터가_모양_규칙_위반을_400으로_낸다(world, store_id, op_body, sent_field):
    """모양 규칙의 거절은 pydantic `ValidationError` 라 **핸들러가 모르는 종류**다.

    `RequestValidationError` 의 하위가 아니므로 라우터가 안 옮기면 포괄 핸들러를 타고
    사용자 잘못이 500 + traceback 으로 나간다. 그 번역을 재는 자리는 여기뿐이다 —
    `ZoneScheduleOp` 를 손으로 세워 거절만 보는 테스트는 HTTP 번역을 안 지난다.
    """
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.patch(path, json={"ops": [op_body]})

    assert response.status_code == 400, f"{sent_field}: {response.text[:200]}"
    assert response.json()["code"] == "ZONE_SCHEDULE_OP_SHAPE_INVALID"


def test_모양_규칙_거절_문구는_사람이_읽을_한_문장이다(world, store_id):
    """`validate_shape` 가 쓴 한국어가 그대로 가고, 보낸 값과 pydantic 내부는 안 간다.

    `str(error)` 를 통째로 실으면 `input_value=` 와 pydantic 문서 URL 이 응답에 새는데,
    그것은 이 경계가 검증 실패에 요청 원문을 안 싣기로 한 정책과 어긋난다.
    """
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.patch(
        path,
        json={"ops": [{"op": "DELETE", "iso_weekday": MON, "at": "20:00", "setpoint_c": 22}]},
    )

    message = response.json()["message"]
    assert message == "DELETE 편집은 옮길 좌표나 설정 온도·규칙·메모를 싣지 않습니다"
    assert "input_value" not in message and "pydantic" not in message


def test_앞_편집이_성해도_뒤_편집의_모양_위반이_전체를_막는다(world, store_id):
    """하나만 위반해도 그 요청은 통째로 거절이다 — 절반만 저장되는 자리가 없다."""
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.patch(
        path,
        json={
            "ops": [
                {"op": "CREATE", "iso_weekday": MON, "at": "07:00", "setpoint_c": 23},
                {"op": "DELETE", "iso_weekday": MON, "at": "20:00", "setpoint_c": 22},
            ]
        },
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_OP_SHAPE_INVALID"
    # 모양은 저장소에 닿기 전에 본다 — 앞 편집도 저장되면 안 된다.
    read = client.get(path)
    assert read.json()["data"]["entries"] == []


def test_라우터가_없는_전환점_편집을_404로_낸다(world, store_id):
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.patch(
        path,
        json={"ops": [{"op": "DELETE", "iso_weekday": MON, "at": "07:00"}]},
    )

    assert response.status_code == 404, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_SWITCH_NOT_FOUND"


def test_라우터가_모르는_키를_422로_막는다(world, store_id):
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.patch(path, json={"ops": [], "mode": "COOL"})

    assert response.status_code == 422, response.text[:200]


def test_라우터가_모르는_편집_종류를_422로_막는다(world, store_id):
    """`op` 어휘가 셋뿐인 것은 DTO 계약이다 — 새 낱말이 유즈케이스까지 새면 안 된다."""
    client = _wired_client(world)
    path = f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"

    response = client.patch(path, json={"ops": [{"op": "REPLACE_ALL", "iso_weekday": MON, "at": "07:00"}]})

    assert response.status_code == 422, response.text[:200]


# ---------------------------------------------------------------------------
# 모바일 조회·편집 관통 — 매장 경계와 행위자는 세션이 진다
#
# 모바일 경로에는 매장이 없다. 유즈케이스는 받은 `store_id` 의 출처를 모르므로, 라우터가
# 세션 밖의 값을 넘기면 남의 매장 시간표가 열린다 — 그 경계는 이 경로에서만 보인다.
# ---------------------------------------------------------------------------


def _mobile_client(world, session: MobileSession):
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(
        get_zone_schedule_usecase=world["get"],
        save_zone_schedule_usecase=world["save"],
    )
    app.dependency_overrides[get_current_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def _owner_of(store_id: UUID) -> MobileSession:
    return MobileSession(member_id=str(MEMBER_ID), store_id=str(store_id), store_role="owner")


def test_모바일_라우터가_자기_매장_존_시간표를_낸다(world, store_id):
    _save(world, store_id, [_create(MON, CLOSE), _create(MON, OPEN, 23)])
    client = _mobile_client(world, _owner_of(store_id))

    response = client.get(f"/api/v1/mobile/zones/{world['zone_id']}/schedule")

    assert response.status_code == 200, response.text[:200]
    data = response.json()["data"]
    assert data["zone_id"] == str(world["zone_id"])
    assert [(e["iso_weekday"], e["at"], e["setpoint_c"]) for e in data["entries"]] == [
        (MON, "07:00:00", 23),
        (MON, "20:00:00", None),
    ]


def test_모바일_라우터가_남의_매장_존_id_를_404로_낸다(world, store_id, fake_store_queries):
    """남의 매장 존에 전환점이 있어도 안 보인다 — 빈 목록도 아니고 없는 존과 같은 404 다."""
    other_store_id = uuid4()
    fake_store_queries.stores.add(other_store_id)
    other_zone = ZoneService(world["zone_repo"], fake_store_queries).create(other_store_id, "주방", now=NOW)
    _save(world, other_store_id, [_create(MON, OPEN, 23)], zone_id=other_zone.id)
    client = _mobile_client(world, _owner_of(store_id))

    response = client.get(f"/api/v1/mobile/zones/{other_zone.id}/schedule")

    assert response.status_code == 404, response.text[:200]
    assert response.json()["code"] == "ZONE_NOT_FOUND"


def test_모바일_라우터가_자기_매장_존_시간표를_고치고_점주_편집으로_남긴다(world, store_id):
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{world['zone_id']}/schedule",
        json={
            "ops": [
                {"op": "CREATE", "iso_weekday": MON, "at": "07:00", "setpoint_c": 23},
                {"op": "CREATE", "iso_weekday": MON, "at": "20:00"},
            ]
        },
    )

    assert response.status_code == 200, response.text[:200]
    assert [(e["iso_weekday"], e["at"], e["setpoint_c"]) for e in response.json()["data"]["entries"]] == [
        (MON, "07:00:00", 23),
        (MON, "20:00:00", None),
    ]
    assert [(row.iso_weekday, row.at, row.setpoint_c) for row in _stored(world)] == [
        (MON, OPEN, 23),
        (MON, CLOSE, None),
    ]
    # 사장님이 앱에서 직접 고친 것이다 — 운영자 편집과 이력에서 갈려야 한다.
    assert {(c.cause, c.actor_member_id, c.store_id) for c in _changes(world)} == {
        (ScheduleChangeCause.OWNER, MEMBER_ID, store_id)
    }


def test_모바일_라우터가_남의_매장_존_편집을_404로_막고_아무것도_안_남긴다(
    world, store_id, fake_store_queries
):
    other_store_id = uuid4()
    fake_store_queries.stores.add(other_store_id)
    other_zone = ZoneService(world["zone_repo"], fake_store_queries).create(other_store_id, "주방", now=NOW)
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{other_zone.id}/schedule",
        json={"ops": [{"op": "CREATE", "iso_weekday": MON, "at": "07:00", "setpoint_c": 23}]},
    )

    assert response.status_code == 404, response.text[:200]
    assert response.json()["code"] == "ZONE_NOT_FOUND"
    assert world["schedule_repo"].schedules.get(other_zone.id, []) == []
    assert _changes(world) == []


def test_모바일_라우터가_모양_규칙_위반을_400으로_막고_아무것도_안_남긴다(world, store_id):
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{world['zone_id']}/schedule",
        json={
            "ops": [
                {"op": "CREATE", "iso_weekday": MON, "at": "07:00", "setpoint_c": 23},
                {"op": "DELETE", "iso_weekday": MON, "at": "20:00", "setpoint_c": 22},
            ]
        },
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_OP_SHAPE_INVALID"
    assert _stored(world) == []
    assert _changes(world) == []


def test_모바일_라우터도_DELETE에_실린_rule을_400으로_막는다(world, store_id):
    """S3(C5) — 점주 앱도 운영자 창구와 같은 모양 규칙을 탄다(`ZoneScheduleOp` 공유)."""
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{world['zone_id']}/schedule",
        json={"ops": [{"op": "DELETE", "iso_weekday": MON, "at": "20:00", "rule": _RULE_BODY}]},
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_OP_SHAPE_INVALID"
    assert _stored(world) == []
    assert _changes(world) == []


def test_모바일_라우터도_setpoint_c와_rule_동시_전송을_400으로_막는다(world, store_id):
    """S3(C5) — 완전 배타(정본 문서 §3)가 점주 앱 경로에서도 지켜진다."""
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{world['zone_id']}/schedule",
        json={
            "ops": [
                {
                    "op": "CREATE",
                    "iso_weekday": MON,
                    "at": "07:00",
                    "setpoint_c": 23,
                    "rule": _RULE_BODY,
                }
            ]
        },
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_OP_SHAPE_INVALID"
    assert _stored(world) == []
    assert _changes(world) == []


# --- 편집이 종류를 명시한다 ---
#
# 편집은 `kind` 를 실어 종류를 직접 말할 수 있다. 안 실으면 `setpoint_c`·`rule` 의 모양에서
# 정한다 — `kind` 를 모르는 앱 빌드가 보내는 요청이 그 모양이라 그 길은 그대로 남는다.


@pytest.mark.parametrize(
    ("kind", "values", "expected"),
    [
        ("SETPOINT", {"setpoint_c": 23}, ScheduleKind.SETPOINT),
        ("OFF", {}, ScheduleKind.OFF),
        ("RULE", {"rule": _RULE_BODY}, ScheduleKind.RULE),
    ],
)
def test_종류를_명시한_편집은_그_종류로_저장된다(world, store_id, kind, values, expected):
    op = ZoneScheduleOp(op=ScheduleOpKind.CREATE, iso_weekday=MON, at=time(7, 0), kind=kind, **values)

    _save(world, store_id, [op])

    assert [row.kind for row in _stored(world)] == [expected]


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        ("SETPOINT", {}),
        ("SETPOINT", {"rule": _RULE_BODY}),
        ("OFF", {"setpoint_c": 23}),
        ("OFF", {"rule": _RULE_BODY}),
        ("RULE", {}),
        ("RULE", {"setpoint_c": 23}),
    ],
)
def test_명시한_종류와_값이_어긋나면_편집을_세우지_못한다(kind, values):
    """어긋난 채로 받으면 서버가 둘 중 하나를 조용히 고르게 된다 — 화면이 생각한 종류와 다를 수 있다."""
    with pytest.raises(ValidationError, match="종류"):
        ZoneScheduleOp(op=ScheduleOpKind.UPDATE, iso_weekday=MON, at=time(7, 0), kind=kind, **values)


def test_DELETE_편집은_종류를_싣지_않는다():
    with pytest.raises(ValidationError, match="DELETE"):
        ZoneScheduleOp(op=ScheduleOpKind.DELETE, iso_weekday=MON, at=time(7, 0), kind="OFF")


def test_모바일_라우터가_종류를_명시한_편집을_받는다(world, store_id):
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{world['zone_id']}/schedule",
        json={
            "ops": [
                {"op": "CREATE", "iso_weekday": MON, "at": "07:00", "kind": "SETPOINT", "setpoint_c": 23},
                {"op": "CREATE", "iso_weekday": MON, "at": "20:00", "kind": "OFF"},
            ]
        },
    )

    assert response.status_code == 200, response.text[:200]
    assert [(row.at, row.kind) for row in _stored(world)] == [
        (time(7, 0), ScheduleKind.SETPOINT),
        (time(20, 0), ScheduleKind.OFF),
    ]


def test_대시보드_라우터가_종류를_명시한_편집을_받는다(world, store_id):
    client = _wired_client(world)

    response = client.patch(
        f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule",
        json={
            "ops": [{"op": "CREATE", "iso_weekday": MON, "at": "07:00", "kind": "SETPOINT", "setpoint_c": 23}]
        },
    )

    assert response.status_code == 200, response.text[:200]
    assert [row.kind for row in _stored(world)] == [ScheduleKind.SETPOINT]


def test_모바일_라우터가_종류와_값이_어긋난_편집을_400으로_막고_아무것도_안_남긴다(world, store_id):
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{world['zone_id']}/schedule",
        json={"ops": [{"op": "CREATE", "iso_weekday": MON, "at": "07:00", "kind": "OFF", "setpoint_c": 23}]},
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_OP_SHAPE_INVALID"
    assert _stored(world) == []
    assert _changes(world) == []


def test_모바일_라우터가_모르는_종류를_422로_막는다(world, store_id):
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{world['zone_id']}/schedule",
        json={"ops": [{"op": "CREATE", "iso_weekday": MON, "at": "07:00", "kind": "TURBO"}]},
    )

    assert response.status_code == 422, response.text[:200]
    assert _stored(world) == []


# --- 추론할 수 없는 종류의 전환점은 종류를 실어야 고친다 ---
#
# 종류를 안 실은 편집은 값 모양에서 종류를 정한다. 그 추론이 낼 수 있는 종류는 정해져 있고
# (`ZoneSchedule.INFERABLE_KINDS`), 저장된 전환점이 그 밖의 종류면 추론으로 덮어쓰지 않고
# 거절한다 — 덮어쓰면 그 전환점이 화면이 모르는 사이에 다른 종류로 바뀐다.
#
# 추론 밖의 종류를 세우려고 집합을 좁혀 쓴다(`_narrow_inferable`): 규칙 전환점을 추론 밖으로
# 밀어내면 규칙 자체는 어휘가 무엇이든 그대로 재진다.


def _narrow_inferable(monkeypatch) -> None:
    """추론할 수 있는 종류를 온도·끄기 둘로 좁힌다 — 규칙 전환점이 추론 밖이 된다."""
    monkeypatch.setattr(ZoneSchedule, "INFERABLE_KINDS", frozenset({ScheduleKind.SETPOINT, ScheduleKind.OFF}))


def _rule_op(op: ScheduleOpKind, at: time, **fields) -> ZoneScheduleOp:
    return ZoneScheduleOp(op=op, iso_weekday=MON, at=at, rule=_RULE_BODY, **fields)


def test_추론할_수_있는_종류는_값_모양_추론이_내는_종류_전부다():
    inferred = {
        ZoneSchedule.kind_of_value(setpoint_c=23, rule=None),
        ZoneSchedule.kind_of_value(setpoint_c=None, rule=None),
        ZoneSchedule.kind_of_value(setpoint_c=None, rule=_RULE_BODY),
    }

    assert ZoneSchedule.INFERABLE_KINDS == inferred


def test_of_value는_받은_종류로_세우고_안_받으면_값에서_정한다():
    given = ZoneSchedule.of_value(zone_id=uuid4(), iso_weekday=MON, at=OPEN, kind=ScheduleKind.OFF)
    inferred = ZoneSchedule.of_value(zone_id=uuid4(), iso_weekday=MON, at=OPEN, setpoint_c=23)

    assert given.kind is ScheduleKind.OFF
    assert inferred.kind is ScheduleKind.SETPOINT


def test_of_value가_받은_종류도_값과_짝이_맞아야_한다():
    with pytest.raises(ValidationError):
        ZoneSchedule.of_value(zone_id=uuid4(), iso_weekday=MON, at=OPEN, kind=ScheduleKind.OFF, setpoint_c=23)


@pytest.mark.parametrize(
    "fields",
    [
        {"memo": "메모만 고친다"},
        {"to_at": EARLY},
    ],
    ids=["메모만", "시각만"],
)
def test_종류_없는_UPDATE가_추론_밖_종류의_전환점을_가리키면_409이고_그대로_남는다(
    world, store_id, monkeypatch, fields
):
    _save(world, store_id, [_rule_op(ScheduleOpKind.CREATE, OPEN, memo="원래 메모")])
    before = _stored(world)
    before_changes = len(_changes(world))
    _narrow_inferable(monkeypatch)

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_rule_op(ScheduleOpKind.UPDATE, OPEN, **fields)])

    # 좌표 충돌(`ZONE_SCHEDULE_DUPLICATE`)로 접히지 않는다 — 고칠 것이 좌표가 아니라 보낸 칸이다.
    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED
    assert raised.value.status == 409
    assert _stored(world) == before
    assert len(_changes(world)) == before_changes, "거절된 편집이 이력을 남겼다"
    assert world["unit_of_work"].rolled_back == 1


def test_종류_없는_UPDATE가_거절되면_같은_요청의_앞선_편집도_되감긴다(world, store_id, monkeypatch):
    _save(world, store_id, [_rule_op(ScheduleOpKind.CREATE, OPEN)])
    before = _stored(world)
    _narrow_inferable(monkeypatch)

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_create(SAT, OPEN, 24), _rule_op(ScheduleOpKind.UPDATE, OPEN, memo="메모")])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED
    assert _stored(world) == before, "앞 편집이 저장된 채로 남았다"


def test_종류를_실은_UPDATE는_추론_밖_종류의_전환점도_고친다(world, store_id, monkeypatch):
    _save(world, store_id, [_rule_op(ScheduleOpKind.CREATE, OPEN)])
    _narrow_inferable(monkeypatch)

    _save(world, store_id, [_rule_op(ScheduleOpKind.UPDATE, OPEN, kind=ScheduleKind.RULE, memo="메모")])
    assert [(row.kind, row.memo) for row in _stored(world)] == [(ScheduleKind.RULE, "메모")]

    # 다른 종류로 바꾸는 편집도 종류를 실으면 받는다.
    _save(
        world,
        store_id,
        [ZoneScheduleOp(op=ScheduleOpKind.UPDATE, iso_weekday=MON, at=OPEN, kind="SETPOINT", setpoint_c=24)],
    )
    assert [(row.kind, row.setpoint_c) for row in _stored(world)] == [(ScheduleKind.SETPOINT, 24)]


def test_종류_없는_DELETE는_추론_밖_종류의_전환점도_지운다(world, store_id, monkeypatch):
    _save(world, store_id, [_rule_op(ScheduleOpKind.CREATE, OPEN)])
    _narrow_inferable(monkeypatch)

    _save(world, store_id, [_delete(MON, OPEN)])

    assert _stored(world) == []


def test_종류_없는_UPDATE가_가리킨_전환점이_없으면_여전히_404다(world, store_id, monkeypatch):
    _narrow_inferable(monkeypatch)

    with pytest.raises(AppException) as raised:
        _save(world, store_id, [_update(MON, OPEN, setpoint_c=23)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_SWITCH_NOT_FOUND


@pytest.mark.parametrize(
    ("stored", "sent", "expected"),
    [
        ({"setpoint_c": 23}, {"setpoint_c": 25}, (ScheduleKind.SETPOINT, 25)),
        ({"setpoint_c": 23}, {}, (ScheduleKind.OFF, None)),
        ({}, {"setpoint_c": 25}, (ScheduleKind.SETPOINT, 25)),
        ({"rule": _RULE_BODY}, {"setpoint_c": 25}, (ScheduleKind.SETPOINT, 25)),
        ({"rule": _RULE_BODY}, {"rule": _RULE_BODY}, (ScheduleKind.RULE, None)),
        ({}, {"rule": _RULE_BODY}, (ScheduleKind.RULE, None)),
    ],
)
def test_종류_없는_UPDATE는_추론할_수_있는_종류_사이에서_값_모양대로_고친다(
    world, store_id, stored, sent, expected
):
    """`kind` 를 모르는 앱 빌드가 보내는 편집 — 온도·끄기·규칙 사이에서는 지금까지와 같다."""
    _save(world, store_id, [ZoneScheduleOp(op=ScheduleOpKind.CREATE, iso_weekday=MON, at=OPEN, **stored)])

    _save(world, store_id, [ZoneScheduleOp(op=ScheduleOpKind.UPDATE, iso_weekday=MON, at=OPEN, **sent)])

    assert [(row.kind, row.setpoint_c) for row in _stored(world)] == [expected]


def test_모바일_라우터가_종류_없는_UPDATE의_거절을_409로_낸다(world, store_id, monkeypatch):
    _save(world, store_id, [_rule_op(ScheduleOpKind.CREATE, OPEN)])
    before = _stored(world)
    _narrow_inferable(monkeypatch)
    client = _mobile_client(world, _owner_of(store_id))

    response = client.patch(
        f"/api/v1/mobile/zones/{world['zone_id']}/schedule",
        json={"ops": [{"op": "UPDATE", "iso_weekday": MON, "at": "07:00", "rule": _RULE_BODY}]},
    )

    assert response.status_code == 409, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_KIND_REQUIRED"
    assert _stored(world) == before


def test_대시보드_라우터도_같은_거절을_409로_낸다(world, store_id, monkeypatch):
    _save(world, store_id, [_rule_op(ScheduleOpKind.CREATE, OPEN)])
    _narrow_inferable(monkeypatch)
    client = _wired_client(world)

    response = client.patch(
        f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule",
        json={"ops": [{"op": "UPDATE", "iso_weekday": MON, "at": "07:00", "rule": _RULE_BODY}]},
    )

    assert response.status_code == 409, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_KIND_REQUIRED"
