"""확장·되돌리기 창구 둘의 단위 테스트 — Fake 저장소로 돈다.

여기서 재는 것은 **유즈케이스가 소유한 것들**이다: 승인의 주어를 어떻게 확인하는가,
어느 상태를 409 로 접는가, 확장이 **같은 묶음**으로 기록되는가, 되돌리기가 원행을 안 지우고
`REVERT` 를 쌓는가, 그리고 같은 묶음을 두 번 무는 길이 막혔는가.

**여기서 안 재는 것**: 되짚기 셋의 규칙(`test_zone_schedule_change_service.py`), 발행
SQL·락 순서(`test_zone_schedule_change_repository_contract.py`), 응답 바이트(`tests/wire/`).

NOTE 이력 대역(`FakeZoneScheduleChangeRepository`)은 `tests/conftest.py` 에 있다 —
    시간표 저장 창구도 이력을 남기면서 소비자가 둘이 됐다. 나머지 대역은 오늘 쓰는
    테스트가 여기뿐이라 이 파일에 둔다. 두 번째 소비자가 생기면 그때 올린다.
"""

from datetime import datetime, time, timezone
from types import SimpleNamespace
from typing import Callable
from uuid import UUID

import pytest
from uuid6 import uuid7

from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.expand_feedback_usecase import ExpandFeedbackUsecase
from app.core.application.zone.revert_schedule_change_usecase import RevertScheduleChangeUsecase
from app.core.application.zone.save_zone_schedule_usecase import (
    SaveZoneScheduleUsecase,
    ZoneScheduleEntry,
)
from app.core.domain.models.auth.values.session import DashboardSession, MobileSession
from app.core.domain.models.feedback.comfort_feedback import ComfortFeedback
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from tests.conftest import FakeZoneScheduleChangeRepository

NOW = datetime(2026, 8, 21, 9, 0, 0, tzinfo=timezone.utc)
STORE_ID = UUID("019700aa-0000-7000-8000-0000000000a1")
OTHER_STORE_ID = UUID("019700aa-0000-7000-8000-0000000000a2")
MEMBER_ID = UUID("019700aa-0000-7000-8000-0000000000b1")
ZONE_ID = UUID("019700aa-0000-7000-8000-0000000000c1")
OTHER_ZONE_ID = UUID("019700aa-0000-7000-8000-0000000000c2")

MON, TUE, WED = 1, 2, 3
OPEN, CLOSE = time(7, 0), time(20, 0)

SESSION = MobileSession(member_id=str(MEMBER_ID), store_id=str(STORE_ID), store_role="owner")
# 편집 창구는 대시보드 세션을 받는다 — `member_id` 는 회원 UUID 의 문자열 표기다.
ADMIN = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)


class FakeFeedbackLookup:
    """피드백 정본의 **R 슬롯만** 든 대역 — 확장 창구가 그것 하나만 부른다.

    실물과 같은 계약으로 답한다 — 남의 매장 피드백과 없는 피드백이 **같은 `None`** 이다.
    """

    def __init__(self, feedbacks: list[ComfortFeedback] | None = None):
        self.feedbacks = {feedback.id: feedback for feedback in (feedbacks or [])}
        self.calls: list[dict] = []

    def find(self, *, store_id: UUID, feedback_id: UUID) -> ComfortFeedback | None:
        self.calls.append({"store_id": store_id, "feedback_id": feedback_id})
        feedback = self.feedbacks.get(feedback_id)
        if feedback is None or feedback.store_id != store_id:
            return None
        return feedback


class FakeZoneLookup:
    """존 정본의 **R 슬롯만** 든 대역 — 두 창구가 각자 다른 뜻으로 부른다.

    편집 창구는 **실재 확인**으로 부르고(`for_update=False`), 되돌리기는 **자물쇠**로
    부른다(`for_update=True`). 대역이 잠글 것은 없지만 `locked` 에 그 호출을 적어 둔다 —
    되돌리기가 판정보다 **먼저** 잠그는지를 재는 유일한 재료다.

    실물과 같은 계약으로 답한다 — 없는 존과 남의 매장 존이 **같은 `None`** 이다(C3).
    """

    def __init__(self, zone_ids: set[UUID], *, store_id: UUID = STORE_ID):
        self.zone_ids = set(zone_ids)
        self.store_id = store_id
        self.locked: list[UUID] = []

    def find(self, *, store_id: UUID, zone_id: UUID, for_update: bool = False):
        if for_update:
            self.locked.append(zone_id)
        if store_id != self.store_id or zone_id not in self.zone_ids:
            return None
        return SimpleNamespace(id=zone_id, store_id=store_id)


class FakeZoneScheduleRepository:
    """시간표 포트 대역 — 전량 조회와 통짜 교체 둘만.

    `replace_all` 이 **부재와 빈 저장에 똑같이 빈 목록**을 내는 것도 실물과 같다. 존이
    사라진 경우를 흉내 내려면 `vanished=True` 를 세운다.
    """

    def __init__(self, schedules: list[ZoneSchedule] | None = None, *, vanished: bool = False):
        self.schedules = list(schedules or [])
        self.vanished = vanished
        self.replaced: list[ZoneSchedule] | None = None

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        return self._sorted(self.schedules)

    def replace_all(
        self, *, store_id: UUID, zone_id: UUID, schedules: list[ZoneSchedule]
    ) -> list[ZoneSchedule]:
        if self.vanished:
            return []
        # 좌표의 존 축은 인자가 정한다 — 실물과 같다.
        stored = [schedule.model_copy(update={"zone_id": zone_id}) for schedule in schedules]
        self.replaced = list(stored)
        self.schedules = list(stored)
        return self._sorted(stored)

    @staticmethod
    def _sorted(schedules: list[ZoneSchedule]) -> list[ZoneSchedule]:
        return sorted(schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))


class RewindingUnitOfWork:
    """경계 대역 — 중첩을 거절하고, 예외로 나가면 시간표 대역을 **되감는다**.

    `tests/conftest.py` 의 `FakeUnitOfWork` 를 안 쓴다. 그쪽은 되감기를 일부러 흉내내지
    않는데(그 클래스 docstring), 이 파일이 재는 문장 둘이 *"교체와 이력이 한 블록 안이다"*
    라 되감기가 없으면 쓰기를 블록 밖으로 도로 빼도 초록으로 남는다.

    형제 판(`tests/unit/test_zone_schedule_usecases.py` 의 `RecordingUnitOfWork`)과 뜻이
    같은데 `tests/conftest.py` 로 안 올린 것은 되감을 대상인 **시간표 대역의 모양이
    다르기 때문**이다 — 저쪽은 존별 dict 를 들고 여기는 목록 하나를 든다. 한 벌로 올리려면
    시간표 대역부터 합쳐야 하고 그 대역은 아직 파일마다 소비자가 하나씩이다
    (`tests/conftest.py` docstring 의 *"두 번째 소비자가 생기면 올린다"*).

    되감기 대역이 실 트랜잭션의 롤백은 아니다 — 그것은
    `tests/integration/test_transaction_boundary_db.py` 가 실 DB 로 잰다. 여기서 재는 것은
    **교체와 이력이 같은 블록 안인가**이고, 그 판정에 되감기 대역이 필요할 뿐이다.
    """

    def __init__(self, schedule_repository: FakeZoneScheduleRepository):
        self.schedule_repository = schedule_repository
        self.depth = 0
        self.entered = 0
        self.committed = 0
        self.rolled_back = 0
        # 경계가 열리는 **순간**에 세상을 바꾸는 훅. 대역이 한 스레드라 "남이 그 사이에
        # 커밋했다" 를 세울 수 없어서 두는 재료다 — 이것으로 재는 것은 경합 자체가 아니라
        # **판정 재료를 언제 읽는가**이고, 창이 실제로 닫혔는지는 실 DB 그물이 진다
        # (`tests/integration/test_zone_schedule_revert_concurrency_db.py`).
        self.on_enter: Callable[[], None] | None = None
        self._snapshot: list[ZoneSchedule] = []

    def __enter__(self) -> "RewindingUnitOfWork":
        if self.depth:
            raise RuntimeError("UnitOfWork 가 이미 열려 있다. 중첩은 허용하지 않는다.")
        self.depth += 1
        self.entered += 1
        self._snapshot = list(self.schedule_repository.schedules)
        if self.on_enter is not None:
            self.on_enter()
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
    """`record` 가 터지는 세상 — 이력 INSERT 실패를 대역 높이에서 세운다.

    읽기 슬롯은 그대로 둔다. 확장·되돌리기는 판정 재료를 이력에서 읽으므로 빈 대역으로
    갈아끼우면 쓰기에 닿기 전에 404 로 접힌다.
    """

    class Boom(RuntimeError):
        pass

    def record(self, *, changes: list) -> list:
        raise self.Boom("이력 INSERT 가 터졌다")


def _switch(iso_weekday: int, at: time, setpoint_c: int | None) -> ZoneSchedule:
    return ZoneSchedule(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _change(
    *,
    group_id: UUID,
    iso_weekday: int,
    at: time,
    cause: ScheduleChangeCause,
    kind: ScheduleChangeKind = ScheduleChangeKind.UPDATED,
    before_c: int | None = 23,
    after_c: int | None = 24,
    zone_id: UUID | None = ZONE_ID,
    store_id: UUID = STORE_ID,
) -> ZoneScheduleChange:
    return ZoneScheduleChange(
        id=uuid7(),
        group_id=group_id,
        store_id=store_id,
        zone_id=zone_id,
        iso_weekday=iso_weekday,
        at=at,
        kind=kind,
        before_c=before_c,
        after_c=after_c,
        cause=cause,
        actor_member_id=MEMBER_ID,
        created_at=NOW,
    )


def _feedback(feedback_id: UUID, *, zone_id: UUID | None = ZONE_ID, store_id: UUID = STORE_ID):
    return ComfortFeedback(
        id=feedback_id,
        store_id=store_id,
        member_id=MEMBER_ID,
        zone_id=zone_id,
        feedback_type=FeedbackType.TOO_HOT,
        created_at=NOW,
    )


# 평일 셋이 같은 모양을 든 시간표 — 본죽 실측이 이 모양이라 확장이 실제로 번질 자리다.
def _weekday_schedules(mon_open_c: int) -> list[ZoneSchedule]:
    return [
        _switch(MON, OPEN, mon_open_c),
        _switch(MON, CLOSE, None),
        _switch(TUE, OPEN, 23),
        _switch(TUE, CLOSE, None),
        _switch(WED, OPEN, 23),
        _switch(WED, CLOSE, None),
    ]


@pytest.fixture
def world():
    """월요일 07:00 이 방금 23 → 24 로 조정된 세상. 화·수 07:00 은 아직 23 이다."""
    group_id = uuid7()
    feedback_id = uuid7()
    changes = FakeZoneScheduleChangeRepository(
        [
            _change(
                group_id=group_id,
                iso_weekday=MON,
                at=OPEN,
                cause=ScheduleChangeCause.FEEDBACK,
            )
        ]
    )
    schedules = FakeZoneScheduleRepository(_weekday_schedules(24))
    feedbacks = FakeFeedbackLookup([_feedback(feedback_id)])
    unit_of_work = RewindingUnitOfWork(schedules)
    # 존 대역 하나를 저장 창구와 되돌리기가 나눠 쓴다 — 뜻이 갈린다(실재 확인 vs 자물쇠)
    # 지만 대역은 같은 슬롯 하나다.
    zones = FakeZoneLookup({ZONE_ID})
    return {
        "group_id": group_id,
        "feedback_id": feedback_id,
        "feedbacks": feedbacks,
        "zones": zones,
        "schedules": schedules,
        "changes": changes,
        "unit_of_work": unit_of_work,
        "expand": ExpandFeedbackUsecase(feedbacks, schedules, changes, unit_of_work, clock=lambda: NOW),
        "revert": RevertScheduleChangeUsecase(zones, schedules, changes, unit_of_work, clock=lambda: NOW),
        "save": SaveZoneScheduleUsecase(zones, schedules, changes, unit_of_work, clock=lambda: NOW),
    }


def _expand(world):
    return world["expand"].execute(
        session=SESSION, feedback_id=world["feedback_id"], group_id=world["group_id"]
    )


def _stored(world) -> dict[tuple[int, time], int | None]:
    return {
        (schedule.iso_weekday, schedule.at): schedule.setpoint_c for schedule in world["schedules"].schedules
    }


# ---------------------------------------------------------------------------
# 확장
# ---------------------------------------------------------------------------


def test_확장은_같은_값이던_다른_구간을_함께_조정한다(world):
    """*"같은 값이던"* 은 **조정 전** 값이다 — 지금 목록에서 물으면 형제가 안 잡힌다."""
    result = world["expand"].execute(
        session=SESSION, feedback_id=world["feedback_id"], group_id=world["group_id"]
    )

    assert _stored(world)[(TUE, OPEN)] == 24
    assert _stored(world)[(WED, OPEN)] == 24
    # 원래 걸음은 그대로고, 꺼진 구간은 함께 안 움직인다.
    assert _stored(world)[(MON, OPEN)] == 24
    assert _stored(world)[(MON, CLOSE)] is None
    assert [(entry.iso_weekday, entry.at) for entry in result.entries] == [(TUE, OPEN), (WED, OPEN)]
    assert result.setpoint_c == 24


def test_확장은_같은_묶음으로_기록된다(world):
    """새 묶음을 만들면 되돌리기가 확장분만 무르고 원래 조정이 반영된 채 남는다."""
    result = _expand(world)

    expanded = [
        change for change in world["changes"].changes if change.cause is ScheduleChangeCause.FEEDBACK_EXPAND
    ]
    assert result.group_id == world["group_id"]
    assert {change.group_id for change in expanded} == {world["group_id"]}
    assert [(change.before_c, change.after_c) for change in expanded] == [(23, 24), (23, 24)]
    assert {change.kind for change in expanded} == {ScheduleChangeKind.UPDATED}
    assert {change.actor_member_id for change in expanded} == {MEMBER_ID}


def test_확장은_한_트랜잭션_안에서_앉는다(world):
    """이력이 못 앉으면 번진 값도 안 남아야 한다 — 재는 것은 **교체와 이력이 한 블록인가**다.

    `entered == 1` 만 재면 쓰기를 블록 밖으로 빼도 초록이라, 되감는 경계 대역
    (`RewindingUnitOfWork`) 위에서 이력을 터뜨려 잰다.
    """
    before = _stored(world)
    world["expand"].zone_schedule_change_repository = ExplodingChangeRepository(
        list(world["changes"].changes)
    )

    with pytest.raises(ExplodingChangeRepository.Boom):
        _expand(world)

    assert (world["unit_of_work"].entered, world["unit_of_work"].rolled_back) == (1, 1)
    assert _stored(world) == before, "이력이 못 앉았는데 번진 값만 남았다"


def test_확장은_경계를_한_번만_연다(world):
    """중첩도 두 번 열기도 아니다 — 성공 경로는 블록 하나로 끝난다."""
    _expand(world)

    assert (world["unit_of_work"].entered, world["unit_of_work"].committed) == (1, 1)
    assert world["unit_of_work"].rolled_back == 0


def test_확장은_쿨다운을_재지_않는다(world):
    """승인 탭은 피드백 직후에 온다 — 여기서 기다림을 요구하면 물어보자마자 429 다."""
    result = _expand(world)

    assert result.entries != []


def test_없는_피드백은_404(world):
    with pytest.raises(AppException) as error:
        world["expand"].execute(session=SESSION, feedback_id=uuid7(), group_id=world["group_id"])

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND
    assert world["schedules"].replaced is None


def test_남의_매장_피드백은_같은_404(world):
    """가르면 남의 매장 id 를 넣어 보는 것만으로 실재 여부가 샌다."""
    outsider = _feedback(uuid7(), store_id=OTHER_STORE_ID)
    world["feedbacks"].feedbacks[outsider.id] = outsider

    with pytest.raises(AppException) as error:
        world["expand"].execute(session=SESSION, feedback_id=outsider.id, group_id=world["group_id"])

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND


def test_다른_존의_묶음을_가리키면_404(world):
    """승인의 주어와 무를 대상이 갈리면 사장님이 승인한 적 없는 걸음이 번진다."""
    stray_group = uuid7()
    world["changes"].changes.append(
        _change(
            group_id=stray_group,
            iso_weekday=TUE,
            at=OPEN,
            cause=ScheduleChangeCause.FEEDBACK,
            zone_id=OTHER_ZONE_ID,
        )
    )

    with pytest.raises(AppException) as error:
        world["expand"].execute(session=SESSION, feedback_id=world["feedback_id"], group_id=stray_group)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND


def test_이미_확장한_묶음은_409(world):
    _expand(world)

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE


def test_피드백이_민_묶음이_아니면_409(world):
    """운영자 편집·되돌리기가 만든 묶음에는 *"내가 누른 데"* 가 없다."""
    operator_group = uuid7()
    world["changes"].changes.append(
        _change(
            group_id=operator_group,
            iso_weekday=MON,
            at=OPEN,
            cause=ScheduleChangeCause.OPERATOR,
        )
    )

    with pytest.raises(AppException) as error:
        world["expand"].execute(session=SESSION, feedback_id=world["feedback_id"], group_id=operator_group)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE


def test_같은_값이던_구간이_없으면_409(world):
    world["schedules"].schedules = [_switch(MON, OPEN, 24), _switch(MON, CLOSE, None)]

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE
    assert world["schedules"].replaced is None


def test_확장_직전에_존이_사라지면_404(world):
    world["schedules"].vanished = True

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND


# ---------------------------------------------------------------------------
# 되돌리기
# ---------------------------------------------------------------------------


def _revert(world, group_id: UUID | None = None):
    return world["revert"].execute(
        session=SESSION, group_id=world["group_id"] if group_id is None else group_id
    )


def test_되돌리기는_묶음째_되돌린다(world):
    """확장까지 한 건이므로 확장분과 원래 걸음이 함께 돌아간다."""
    _expand(world)

    result = _revert(world)

    stored = _stored(world)
    assert stored[(MON, OPEN)] == 23
    assert stored[(TUE, OPEN)] == 23
    assert stored[(WED, OPEN)] == 23
    assert result.reverted_group_id == world["group_id"]
    assert [(entry.iso_weekday, entry.at) for entry in result.schedule.entries] == [
        (MON, OPEN),
        (MON, CLOSE),
        (TUE, OPEN),
        (TUE, CLOSE),
        (WED, OPEN),
        (WED, CLOSE),
    ]


def test_되돌리기는_원행을_안_지우고_REVERT_를_쌓는다(world):
    before_count = len(world["changes"].changes)

    result = _revert(world)

    reverted = [change for change in world["changes"].changes if change.cause is ScheduleChangeCause.REVERT]
    assert len(world["changes"].changes) == before_count + 1
    assert [(change.before_c, change.after_c) for change in reverted] == [(24, 23)]
    assert {change.group_id for change in reverted} == {result.group_id}
    assert result.group_id != world["group_id"]


def test_되돌리기의_kind_는_동작을_말한다(world):
    """지운 것을 되세운 이력이 `DELETED` 로 남으면 추적 목록이 거꾸로 읽힌다."""
    created_group = uuid7()
    world["changes"].changes.append(
        _change(
            group_id=created_group,
            iso_weekday=MON,
            at=time(14, 30),
            cause=ScheduleChangeCause.OPERATOR,
            kind=ScheduleChangeKind.CREATED,
            before_c=None,
            after_c=25,
        )
    )
    world["schedules"].schedules.append(_switch(MON, time(14, 30), 25))

    _revert(world, created_group)

    reverted = [change for change in world["changes"].changes if change.cause is ScheduleChangeCause.REVERT]
    assert [change.kind for change in reverted] == [ScheduleChangeKind.DELETED]
    assert (MON, time(14, 30)) not in _stored(world)


def test_없는_묶음은_404(world):
    with pytest.raises(AppException) as error:
        _revert(world, uuid7())

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND


def test_남의_매장_묶음은_같은_404(world):
    outsider_group = uuid7()
    world["changes"].changes.append(
        _change(
            group_id=outsider_group,
            iso_weekday=MON,
            at=OPEN,
            cause=ScheduleChangeCause.OPERATOR,
            store_id=OTHER_STORE_ID,
        )
    )

    with pytest.raises(AppException) as error:
        _revert(world, outsider_group)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND


def test_이미_되돌린_묶음은_409(world):
    """되돌리기가 남긴 `REVERT` 묶음이 그 위에 앉아 있다."""
    _revert(world)

    with pytest.raises(AppException) as error:
        _revert(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_REVERT_STALE


def test_마지막_묶음이_아니면_409(world):
    """그보다 앞선 묶음을 무는 것은 그 사이 변경을 조용히 덮는 일이다."""
    world["changes"].changes.append(
        _change(
            group_id=uuid7(),
            iso_weekday=TUE,
            at=OPEN,
            cause=ScheduleChangeCause.OPERATOR,
        )
    )

    with pytest.raises(AppException) as error:
        _revert(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_REVERT_STALE
    assert world["schedules"].replaced is None


def test_되돌리기의_되돌리기는_원래_값으로_돌아간다(world):
    """정상 왕복이다 — `REVERT` 묶음도 마지막이면 무를 수 있다."""
    first = _revert(world)

    _revert(world, first.group_id)

    assert _stored(world)[(MON, OPEN)] == 24


def test_존_귀속이_풀린_묶음은_404(world):
    orphan_group = uuid7()
    world["changes"].changes.append(
        _change(
            group_id=orphan_group,
            iso_weekday=MON,
            at=OPEN,
            cause=ScheduleChangeCause.OPERATOR,
            zone_id=None,
        )
    )

    with pytest.raises(AppException) as error:
        _revert(world, orphan_group)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND


def test_되돌리기는_한_트랜잭션_안에서_앉는다(world):
    """`REVERT` 이력이 못 앉으면 되돌린 시간표도 안 남아야 한다.

    갈리면 *"되돌렸는데 되돌린 기록이 없다"* 가 되고, 그때 그 묶음은 다시 되돌릴 수 있는
    것처럼 보인다(창구 모듈 docstring). `entered == 1` 만 재면 그 자리가 안 잡힌다.
    """
    before = _stored(world)
    world["revert"].zone_schedule_change_repository = ExplodingChangeRepository(
        list(world["changes"].changes)
    )

    with pytest.raises(ExplodingChangeRepository.Boom):
        _revert(world)

    assert (world["unit_of_work"].entered, world["unit_of_work"].rolled_back) == (1, 1)
    assert _stored(world) == before, "이력이 못 앉았는데 되돌린 시간표만 남았다"


def test_되돌리기는_경계를_한_번만_연다(world):
    _revert(world)

    assert (world["unit_of_work"].entered, world["unit_of_work"].committed) == (1, 1)
    assert world["unit_of_work"].rolled_back == 0


def test_되돌리기_직전에_존이_사라지면_404(world):
    world["schedules"].vanished = True

    with pytest.raises(AppException) as error:
        _revert(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND


def test_잠글_존이_없으면_404(world):
    """잠글 행이 없다 = 존이 없거나 남의 매장 것이다 — 되돌릴 시간표도 없다.

    시간표 교체가 빈 목록으로 답해 접히던 자리를 **락이 먼저** 접는다. 갈리는 것은 순서고,
    사장님이 보는 답은 같은 404 다.
    """
    world["zones"].zone_ids.clear()

    with pytest.raises(AppException) as error:
        _revert(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND
    assert world["schedules"].replaced is None, "잠그지도 못했는데 시간표를 만졌다"


# ---------------------------------------------------------------------------
# 되돌리기 — 판정이 락 뒤인가
# ---------------------------------------------------------------------------
#
# 아래 셋은 **경합을 세우지 않는다.** 대역이 한 스레드라 그럴 수 없고, 창이 실제로 닫혔는지는
# 실 Postgres 두 세션이 잰다(`tests/integration/test_zone_schedule_revert_concurrency_db.py`).
# 여기서 재는 것은 그 앞의 성질 — **판정 재료를 언제·무엇 뒤에 읽는가**다. 그 성질이 무너지면
# 락은 쓰기만 줄 세우고 되돌리기는 낡은 값을 되쓴다.


class _OrderRecordingChangeRepository(FakeZoneScheduleChangeRepository):
    """읽기 슬롯이 불릴 때 **그 시점까지 잠근 존의 수**를 함께 적는다.

    "락 뒤에서 다시 잰다" 는 문장을 대역 높이에서 잴 수 있는 유일한 모양이다 — 순서를
    시각으로 재면 대역에서는 전부 같은 순간이다.
    """

    def __init__(self, changes: list[ZoneScheduleChange], zones: FakeZoneLookup):
        super().__init__(changes)
        self.zones = zones
        self.reads: list[tuple[str, int]] = []

    def find_by_group(self, *, store_id: UUID, group_id: UUID) -> list[ZoneScheduleChange]:
        self.reads.append(("find_by_group", len(self.zones.locked)))
        return super().find_by_group(store_id=store_id, group_id=group_id)

    def find_latest_group(self, *, zone_id: UUID) -> list[ZoneScheduleChange]:
        self.reads.append(("find_latest_group", len(self.zones.locked)))
        return super().find_latest_group(zone_id=zone_id)


def test_되돌리기는_경계를_연_뒤_최신_묶음_판정보다_먼저_존을_잠근다(world):
    """순서가 `경계 → 존 락 → 최신 묶음 재확인` 이다.

    묶음 읽기만 락 앞이다 — 잠글 존이 무엇인지를 그 읽기가 정하기 때문이고, 그 값(이력 행의
    `zone_id`)은 앉은 뒤로 안 바뀌므로 락 앞에서 읽어도 낡지 않는다.
    """
    recording = _OrderRecordingChangeRepository(list(world["changes"].changes), world["zones"])
    world["revert"].zone_schedule_change_repository = recording
    locks_at_open: list[int] = []
    world["unit_of_work"].on_enter = lambda: locks_at_open.append(len(world["zones"].locked))

    _revert(world)

    assert locks_at_open == [0], "경계를 열기 전에 잠갔다 — 그 락은 경계 밖이라 커밋까지 안 이어진다"
    assert world["zones"].locked == [ZONE_ID], "존을 안 잠갔다 — 락 없이 재는 판정은 쓰기를 못 지킨다"
    assert recording.reads == [("find_by_group", 0), ("find_latest_group", 1)], (
        "최신 묶음 판정이 존 락보다 앞이다 — 그 사이가 그대로 창이다"
    )


def test_경계가_열린_뒤_새_묶음이_보이면_409(world):
    """판정 재료를 **경계 안에서** 읽는다는 증거 — 그 전에 읽으면 이 묶음이 안 보인다.

    대역이 경계를 여는 순간 운영자 저장 한 건이 앉는다. 실물에서 그 자리는 존 락 앞이고,
    락 뒤 재확인이 그것을 보고 접는 것이 이 창구의 계약이다.
    """

    def _operator_save_lands():
        world["changes"].changes.append(
            _change(
                group_id=uuid7(),
                iso_weekday=TUE,
                at=OPEN,
                cause=ScheduleChangeCause.OPERATOR,
                before_c=23,
                after_c=30,
            )
        )

    world["unit_of_work"].on_enter = _operator_save_lands

    with pytest.raises(AppException) as error:
        _revert(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_REVERT_STALE
    assert world["schedules"].replaced is None, "낡은 판정으로 통짜 교체가 나갔다"


def test_되쓸_값도_경계_안에서_읽은_시간표로_센다(world):
    """`restored` 의 재료도 경계 안에서 읽는다 — 밖에서 읽으면 그 사이 값이 덮인다.

    경계가 열린 뒤 화 07:00 이 30 으로 바뀐다. 되돌리는 것은 월 07:00 뿐이므로 화의 30 은
    **살아야** 한다. 시간표를 경계 밖에서 읽으면 그 30 을 못 보고 23 으로 되쓴다 — 사장님이
    방금 누른 값이 되돌리기 한 번에 사라지는 모양이 그것이다.
    """

    def _setpoint_moves():
        world["schedules"].schedules = [
            schedule.model_copy(update={"setpoint_c": 30})
            if (schedule.iso_weekday, schedule.at) == (TUE, OPEN)
            else schedule
            for schedule in world["schedules"].schedules
        ]

    world["unit_of_work"].on_enter = _setpoint_moves

    _revert(world)

    stored = _stored(world)
    assert stored[(TUE, OPEN)] == 30, "경계 밖에서 읽은 낡은 시간표로 되썼다"
    assert stored[(MON, OPEN)] == 23, "정작 되돌려야 할 좌표가 안 돌아갔다"


def test_주입된_시계를_쓴다(world):
    """이력의 앱 시계 값은 저장소가 버리지만, 안 넘기면 엔티티가 세워지지 않는다."""
    _revert(world)

    reverted = [change for change in world["changes"].changes if change.cause is ScheduleChangeCause.REVERT]
    assert {change.created_at for change in reverted} == {NOW}


def test_감사_로그가_저장_뒤에_남는다(world, caplog):
    with caplog.at_level("INFO"):
        _revert(world)

    records = [
        record
        for record in caplog.records
        if getattr(record, "_obs", {}).get("event") == "zone_schedule_change_reverted"
    ]
    assert len(records) == 1
    assert records[0]._obs["payload"]["reverted_group_id"] == str(world["group_id"])


def test_확장_감사_로그도_남는다(world, caplog):
    with caplog.at_level("INFO"):
        _expand(world)

    records = [
        record
        for record in caplog.records
        if getattr(record, "_obs", {}).get("event") == "zone_schedule_feedback_expanded"
    ]
    assert len(records) == 1
    assert records[0]._obs["payload"]["expanded_count"] == 2


# ---------------------------------------------------------------------------
# 운영자 저장 ↔ 되돌리기
#
# 편집 창구가 이력을 안 남기면 되돌리기가 **그 저장을 못 본다** — 마지막 묶음이 여전히
# 피드백 것이라, 사장님이 방금 저장한 값 위에 그 묶음의 `before_c` 가 되씌워진다.
# ---------------------------------------------------------------------------


def _operator_save(world, schedules: list[ZoneSchedule]):
    return world["save"].execute(
        admin=ADMIN,
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        entries=[
            ZoneScheduleEntry(iso_weekday=s.iso_weekday, at=s.at, setpoint_c=s.setpoint_c) for s in schedules
        ],
    )


def test_운영자_저장_뒤에는_옛_묶음이_마지막이_아니다(world):
    """① 피드백이 조정하고 ② 사장님이 편집 창구로 저장한 뒤 ③ 되돌리기를 누른 자리다.

    ② 가 이력을 남기면 ① 의 묶음은 더 이상 마지막이 아니라 409 로 접힌다. 안 남기면
    ③ 이 ① 을 물어 사장님이 방금 저장한 값을 옛 값으로 덮는다.
    """
    _operator_save(world, _weekday_schedules(25))

    with pytest.raises(AppException) as error:
        _revert(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_REVERT_STALE
    assert _stored(world)[(MON, OPEN)] == 25, "되돌리기가 사장님이 저장한 값을 덮었다"


def test_운영자_저장이_남긴_묶음은_되돌릴_수_있다(world):
    """저장이 이력을 남기니 되돌리기가 그 저장을 본다 — 무르면 **저장 직전** 값으로 간다."""
    _operator_save(world, _weekday_schedules(25))
    operator_group_id = world["changes"].changes[-1].group_id

    world["revert"].execute(session=SESSION, group_id=operator_group_id)

    # ① 피드백이 조정한 24 다 — ① 이전의 23 이 아니다. 무른 것은 ② 한 번의 조정뿐이다.
    assert _stored(world)[(MON, OPEN)] == 24


# ---------------------------------------------------------------------------
# 확장 ↔ 되돌리기 불변식
#
# 되돌리기는 *"마지막 묶음만 문다"* 를 지고 `find_latest_group` 으로 잰다. 확장이 그 술어를
# 안 재면 옛 묶음에 새 행을 얹어 그 묶음을 다시 최신으로 되살리고, 그 뒤의 걸음이 되돌리기
# 한 번에 조용히 사라진다.
# ---------------------------------------------------------------------------


def test_되돌린_묶음은_확장할_수_없다(world):
    """무른 값이 형제 구간에 되살아나면 사장님이 방금 무른 일이 취소된다.

    되돌리기는 원행을 안 지우므로 그 묶음은 이력에 그대로 남아 있다 — 확장이 `REVERT` 가
    위에 저장된 것을 못 보면 그 묶음을 아직 조정할 수 있는 것으로 읽는다.
    """
    _revert(world)

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE
    stored = _stored(world)
    assert (stored[(TUE, OPEN)], stored[(WED, OPEN)]) == (23, 23), "무른 값이 형제 구간에 되살아났다"


def test_운영자_저장_뒤에는_옛_묶음을_확장할_수_없다(world):
    """① 피드백 ② 운영자 저장 뒤에 ① 을 확장하면 ① 이 다시 최신 묶음이 된다.

    그러면 형제 판(`test_운영자_저장_뒤에는_옛_묶음이_마지막이_아니다`)이 세운 409 가 풀려
    ① 되돌리기가 통하고, ② 가 저장한 값이 이력에 남은 채 시간표에서만 사라진다.
    """
    _operator_save(world, _weekday_schedules(25))

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE
    # 옛 묶음이 최신으로 안 뒤집혔다 — 되돌리기의 409 가 그대로 서 있다.
    with pytest.raises(AppException) as stale:
        _revert(world)
    assert stale.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_REVERT_STALE
    assert _stored(world)[(MON, OPEN)] == 25, "확장이 사장님이 저장한 값을 지웠다"
