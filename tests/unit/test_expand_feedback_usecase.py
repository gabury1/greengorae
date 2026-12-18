"""확장 창구(`ExpandFeedbackUsecase`)의 단위 테스트 — Fake 저장소로 돈다.

여기서 재는 것은 **유즈케이스가 소유한 것들**이다: 승인의 주어를 어떻게 확인하는가,
어느 상태를 409 로 접는가, 확장이 **같은 묶음**으로 기록되는가, 그리고 *"같은 값"* 의
기준을 **이력의 `before_c`** 에서 가져오는가 — 지금 목록의 값이 아니라.

2026-08-24 저장 모델 교체로 그 기준이 문장이 됐다. 저장 단위가 *"존 전량 통짜 교체"* 에서
**전환점 하나**로 바뀌면서, 확장이 형제 구간을 고르는 재료가 시간표가 아니라 이력이 됐기
때문이다 — 확장은 피드백이 이미 조정한 **뒤**에 오므로 지금 목록에서 물으면 형제가 하나도
안 잡힌다.

**여기서 안 재는 것**: 쓰기 한 편집의 원자성(`ZoneScheduleEditService` 자기 테스트),
발행 SQL·락 순서(`test_zone_schedule_change_repository_contract.py`), 응답 바이트
(`tests/wire/`), 시간표 편집 창구 자체(`test_zone_schedule_usecases.py`).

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
from app.core.application.feedback.create_feedback_usecase import CreateFeedbackUsecase
from app.core.application.zone.schedule.expand_feedback_usecase import ExpandFeedbackUsecase
from app.core.application.zone.schedule.save_zone_schedule_usecase import (
    SaveZoneScheduleUsecase,
    ScheduleOpKind,
    ZoneScheduleOp,
)
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.comfort_feedback import ComfortFeedback
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import (
    Coordinate,
    ZoneScheduleChange,
    kind_of,
)
from app.core.domain.services.zone.zone_schedule_feedback_service import ZoneScheduleFeedbackService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_schedule_edit_service import (
    ZoneScheduleEditService,
)
from tests.conftest import FakeZoneScheduleChangeRepository

# UTC 03:00 — 창구가 KST 로 접으면 같은 날 12:00 이 된다. 2026-08-24 는 월요일이라 누른
# 좌표가 (월, 12:00) 이고, 그 시각이 곧 아래 시간표의 점심 구간이다.
NOW = datetime(2026, 8, 24, 3, 0, 0, tzinfo=timezone.utc)
STORE_ID = UUID("019700aa-0000-7000-8000-0000000000a1")
OTHER_STORE_ID = UUID("019700aa-0000-7000-8000-0000000000a2")
MEMBER_ID = UUID("019700aa-0000-7000-8000-0000000000b1")
ZONE_ID = UUID("019700aa-0000-7000-8000-0000000000c1")
OTHER_ZONE_ID = UUID("019700aa-0000-7000-8000-0000000000c2")

MON, TUE, WED = 1, 2, 3
OPEN, MID, CLOSE = time(7, 0), time(16, 0), time(20, 0)
PRESS_AT = time(12, 0)  # 누른 시각(KST) — `NOW` 를 접은 값이다
BASE_C = 23  # 누르기 전 그 구간의 값. 확장이 *"같은 온도이던"* 으로 찾는 잣대다
STEPPED_C = 24  # 한 걸음 올린 값

SESSION = MobileSession(member_id=str(MEMBER_ID), store_id=str(STORE_ID), store_role="owner")


class FakeFeedbackRepository:
    """피드백 정본의 대역 — 접수(`create`)와 조회(`find`) 둘.

    **접수 슬롯이 여기 있는 것은 이 파일의 세상을 누름이 세우기 때문이다.** 확장이 읽는
    이력의 모양(누른 좌표 하나 + 그 뒤 전환점들)은 손으로 세우면 실물과 갈리므로, 픽스처가
    접수 창구를 실제로 불러 그 모양을 만든다.

    조회는 실물과 같은 계약으로 답한다 — 남의 매장 피드백과 없는 피드백이 **같은 `None`** 이다.
    """

    def __init__(self, feedbacks: list[ComfortFeedback] | None = None):
        self.feedbacks = {feedback.id: feedback for feedback in (feedbacks or [])}
        self.calls: list[dict] = []

    def create(self, feedback: ComfortFeedback) -> ComfortFeedback:
        self.feedbacks[feedback.id] = feedback
        return feedback

    def find(self, *, store_id: UUID, feedback_id: UUID) -> ComfortFeedback | None:
        self.calls.append({"store_id": store_id, "feedback_id": feedback_id})
        feedback = self.feedbacks.get(feedback_id)
        if feedback is None or feedback.store_id != store_id:
            return None
        return feedback


class FakeZoneLookup:
    """존 정본의 **R 슬롯만** 든 대역 — 편집 창구가 **실재 확인**으로 부른다.

    `for_update` 를 실물 포트대로 받아 두지만 대역이 잠글 것은 없다 — 이 파일의 소비자는
    `for_update=False` 하나뿐이다.

    실물과 같은 계약으로 답한다 — 없는 존과 남의 매장 존이 **같은 `None`** 이다(C3).
    """

    def __init__(self, zone_ids: set[UUID], *, store_id: UUID = STORE_ID):
        self.zone_ids = set(zone_ids)
        self.store_id = store_id

    def find(self, *, store_id: UUID, zone_id: UUID, for_update: bool = False):
        if store_id != self.store_id or zone_id not in self.zone_ids:
            return None
        return SimpleNamespace(id=zone_id, store_id=store_id)


class FakeZoneScheduleRepository:
    """시간표 포트 대역 — 전량 조회와 **행 단위 C/U/D**. 실물 계약을 그대로 흉내낸다.

    `replace_all` 이 있던 자리다. 저장 단위가 전환점 하나로 바뀌면서 셋으로 갈렸고, 각자
    포트가 적어 둔 두 어휘로 답한다:

    - **부재는 값이다** — 없는 좌표를 고치거나 지우면 `None`·`False` 다(예외가 아니다).
    - **좌표 충돌은 `ValueError` 다** — 이미 있는 자리에 세우거나, 옮긴 자리가 차 있으면.

    둘을 안 가르는 대역으로는 이 파일의 문장 하나가 통째로 죽는다: 확장이 부재를 값으로
    받아 넘기면(`vanished`) *"번졌다"* 가 거짓인 채 초록으로 지나간다.

    `writes` 는 **무엇을 건드렸는지**를 순서대로 적는다 — 확장이 형제 구간 말고 다른 좌표를
    안 건드리는가를 재는 재료이고, 값 대조로는 *"쓰고 나서 같은 값이 저장됐다"* 와 안 갈린다.

    존이 사라진 경우는 `vanished=True` 다 — 그때 실물은 쓰기 슬롯의 락 SELECT 가 0행이라
    아무 문장도 안 내고 부재를 값으로 답한다. 읽기는 그대로 답한다.

    `on_lock` 은 **존 락을 잡는 순간**을 시험이 쥐는 손잡이다. 실물에서 그 락을 잡는 것은
    `UnitOfWork` 가 아니라 쓰기 슬롯의 첫 단계이므로(어댑터 `_lock_zone`), "락 뒤" 는 `with`
    안이 아니라 **콜백 안**이다 — 이 손잡이는 그 직전에 세상을 한 번 바꿔, 락 밖에서 고른
    목록이 이미 낡은 상황을 세운다.
    """

    def __init__(self, schedules: list[ZoneSchedule] | None = None, *, vanished: bool = False):
        self.schedules = list(schedules or [])
        self.vanished = vanished
        self.writes: list[tuple[str, Coordinate]] = []
        self.on_lock: Callable[[], None] | None = None

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        return self._sorted(self.schedules)

    def create(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        schedule: ZoneSchedule,
        mutate=None,
    ) -> ZoneSchedule | None:
        if self.vanished:
            return None
        if self._at(schedule.iso_weekday, schedule.at) is not None:
            raise ValueError("그 좌표에 전환점이 이미 있습니다")
        # 세울 값을 락 안에서 정하는 호출자를 위한 자리 — 확장은 안 넘긴다. 콜백은 검증을
        # 마친 **새 인스턴스**를 돌려준다(S3 — `frozen=True` 라 제자리 대입이 없다).
        if mutate is not None:
            schedule = mutate(schedule)
        # 좌표의 존 축은 인자가 정한다 — 실물과 같다.
        stored = schedule.model_copy(update={"zone_id": zone_id})
        self.schedules.append(stored)
        self.writes.append(("create", (stored.iso_weekday, stored.at)))
        return stored.model_copy()

    def update(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        mutate: Callable[[ZoneSchedule], ZoneSchedule],
    ) -> ZoneSchedule | None:
        if self.on_lock is not None:
            # 존 락을 잡는 순간 — 그 앞의 저장은 이미 끝나 있다.
            self.on_lock()
        if self.vanished:
            return None
        index = self._index(iso_weekday, at)
        if index is None:
            return None
        # 잠근 행을 저장값 그대로 복원해 콜백을 먹인다 — 콜백이 값 규칙을 어기면 새
        # 인스턴스 구성이 그 자리에서 거절하고(S3), 아래 문장은 발행되지 않는다.
        draft = mutate(self.schedules[index].model_copy())
        moved = (draft.iso_weekday, draft.at) != (iso_weekday, at)
        if moved and self._at(draft.iso_weekday, draft.at) is not None:
            raise ValueError("옮긴 좌표에 전환점이 이미 있습니다")
        stored = draft.model_copy(update={"zone_id": zone_id})
        self.schedules[index] = stored
        self.writes.append(("update", (iso_weekday, at)))
        return stored.model_copy()

    def delete(self, *, store_id: UUID, zone_id: UUID, iso_weekday: int, at: time) -> ZoneSchedule | None:
        if self.vanished:
            return None
        index = self._index(iso_weekday, at)
        if index is None:
            return None
        removed = self.schedules[index]
        del self.schedules[index]
        self.writes.append(("delete", (iso_weekday, at)))
        # 지운 행을 되읽어 준다 — 실물의 `RETURNING` 자리다.
        return removed.model_copy()

    def _at(self, iso_weekday: int, at: time) -> ZoneSchedule | None:
        index = self._index(iso_weekday, at)
        return None if index is None else self.schedules[index]

    def _index(self, iso_weekday: int, at: time) -> int | None:
        for index, schedule in enumerate(self.schedules):
            if (schedule.iso_weekday, schedule.at) == (iso_weekday, at):
                return index
        return None

    @staticmethod
    def _sorted(schedules: list[ZoneSchedule]) -> list[ZoneSchedule]:
        return sorted(schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))


class RewindingUnitOfWork:
    """경계 대역 — **합류**하고, 예외로 나가면 시간표 대역을 **되감는다**.

    `tests/conftest.py` 의 `FakeUnitOfWork` 를 안 쓴다. 그쪽은 되감기를 일부러 흉내내지
    않는데(그 클래스 docstring), 이 파일이 재는 문장 둘이 *"시간표와 이력이 한 블록 안이다"*
    라 되감기가 없으면 쓰기를 블록 밖으로 도로 빼도 초록으로 남는다.

    NOTE **중첩을 거절하지 않는다.** 2026-08-24 저장 모델 교체로 안쪽에서 경계를 여는 층이
    생겼다 — `ZoneScheduleEditService` 가 전환점 하나와 이력 한 줄을 자기 경계로 묶고, 그
    편집 여럿이 한 덩어리인 것은 창구의 경계가 진다. 포트 계약이 *"이미 열려 있으면 그
    경계에 합류하고, 커밋도 롤백도 가장 바깥이 한다"* 라 대역도 그렇게 답한다. 거절하는
    대역으로 두면 실물이 정상으로 도는 배선에서 시험만 빨개진다. 대신 `joined` 를 세어
    **안쪽이 자기 경계를 새로 열지 않았다**를 잰다.

    한 번이라도 실패한 구간이 있으면 이 경계는 커밋될 수 없다(포트 `__exit__` 규약) —
    안쪽 블록이 예외로 끝난 사실을 `_failed` 가 들고 가장 바깥이 그것을 보고 되감는다.

    되감기 대역이 실 트랜잭션의 롤백은 아니다 — 그것은
    `tests/integration/test_transaction_boundary_db.py` 가 실 DB 로 잰다. 여기서 재는 것은
    **시간표와 이력이 같은 블록 안인가**이고, 그 판정에 되감기 대역이 필요할 뿐이다.
    """

    def __init__(self, schedule_repository: FakeZoneScheduleRepository):
        self.schedule_repository = schedule_repository
        self.depth = 0
        self.entered = 0  # 가장 바깥이 열린 횟수
        self.joined = 0  # 안쪽이 합류한 횟수
        self.committed = 0
        self.rolled_back = 0
        self._failed = False
        self._snapshot: list[ZoneSchedule] = []
        self._writes_snapshot: list[tuple[str, Coordinate]] = []

    def __enter__(self) -> "RewindingUnitOfWork":
        if self.depth:
            self.joined += 1
        else:
            self.entered += 1
            self._failed = False
            self._snapshot = list(self.schedule_repository.schedules)
            self._writes_snapshot = list(self.schedule_repository.writes)
        self.depth += 1
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.depth -= 1
        if exc_type is not None:
            self._failed = True
        if self.depth:
            # 합류한 블록은 커밋도 롤백도 하지 않는다 — 실패 사실만 바깥으로 들고 간다.
            return
        if not self._failed:
            self.committed += 1
            return
        self.rolled_back += 1
        self.schedule_repository.schedules = self._snapshot
        self.schedule_repository.writes = self._writes_snapshot
        # 예외를 삼키지 않는다 — None 반환(실물과 같다).


class OrderRecordingChangeRepository(FakeZoneScheduleChangeRepository):
    """이력 슬롯이 **언제** 불렸는지를 공유 목록에 적는다 — 이 판의 문장이 곧 차례다."""

    def __init__(self, events: list[str], changes: list[ZoneScheduleChange] | None = None):
        super().__init__(changes)
        self.events = events

    def find_latest_group(self, *, zone_id: UUID) -> list[ZoneScheduleChange]:
        self.events.append("최신 묶음 판정")
        return super().find_latest_group(zone_id=zone_id)

    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        self.events.append("이력 저장")
        return super().record(changes=changes)


class ExplodingChangeRepository(FakeZoneScheduleChangeRepository):
    """`record` 가 터지는 세상 — 이력 INSERT 실패를 대역 높이에서 세운다.

    읽기 슬롯은 그대로 둔다. 확장은 판정 재료를 이력에서 읽으므로 빈 대역으로 갈아끼우면
    쓰기에 닿기 전에 404 로 접힌다.

    NOTE **갈아끼우는 자리가 쓰기 서비스다.** 이력을 남기는 것은 이제 창구가 아니라
    `ZoneScheduleEditService` 라, 창구의 참조만 바꾸면 읽기만 터지고 쓰기는 멀쩡히 저장된다.
    """

    class Boom(RuntimeError):
        pass

    def record(self, *, changes: list) -> list:
        raise self.Boom("이력 INSERT 가 터졌다")


def _switch(iso_weekday: int, at: time, setpoint_c: int | None) -> ZoneSchedule:
    return ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _change(
    *,
    group_id: UUID,
    cause: ScheduleChangeCause,
    before: Coordinate | None = None,
    after: Coordinate | None = None,
    before_c: int | None = 23,
    after_c: int | None = 24,
    zone_id: UUID | None = ZONE_ID,
    store_id: UUID = STORE_ID,
) -> ZoneScheduleChange:
    """이력 한 줄. **좌표가 전·후 두 벌이고, `kind` 는 거기서 유도된다.**

    `kind` 를 인자로 안 받는다 — 엔티티 검증기가 좌표와 어긋난 `kind` 를 거절하므로, 손으로
    적으면 이 헬퍼가 못 저장되는 행을 만드는 자리가 된다. 값만 바뀐 편집은 두 좌표를 같게 준다.
    """
    return ZoneScheduleChange(
        id=uuid7(),
        group_id=group_id,
        store_id=store_id,
        zone_id=zone_id,
        before_iso_weekday=before[0] if before else None,
        before_at=before[1] if before else None,
        after_iso_weekday=after[0] if after else None,
        after_at=after[1] if after else None,
        kind=kind_of(before, after),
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
        feedback_type=FeedbackType.STEP_DOWN,
        created_at=NOW,
    )


# 평일 셋이 같은 모양을 든 시간표 — 고객 매장 실측이 이 모양이라 확장이 실제로 번질 자리다.
def _weekday_schedules() -> list[ZoneSchedule]:
    return [
        _switch(weekday, at, setpoint_c)
        for weekday in (MON, TUE, WED)
        for at, setpoint_c in ((OPEN, BASE_C), (MID, BASE_C), (CLOSE, None))
    ]


def _press(world) -> None:
    """월요일 점심에 「1도 올리기」를 누른다 — **접수 창구를 실제로 부른다.**

    이력을 손으로 심지 않는 것이 이 픽스처의 요점이다. 한 번 누름이 남기는 것은 누른 좌표의
    `CREATED` 한 줄과 그 뒤 전환점들의 `UPDATED` 여러 줄인데, 확장은 그중 **누른 줄**의
    조정 전 값을 잣대로 삼는다 — 손으로 `UPDATED` 한 줄만 세운 세상에서는 그 잣대가 어디서
    오는지가 시험에 아예 안 걸린다.
    """
    receipt = world["create"].execute(SESSION, FeedbackType.STEP_UP, ZONE_ID)
    world["feedback_id"] = UUID(receipt.feedback_id)
    world["group_id"] = receipt.schedule.group_id
    # 픽스처가 세운 누름은 이 판의 측정 대상이 아니다 — 계수기와 쓰기 기록을 0으로 되돌려
    # 아래 단언들이 **확장이 한 일**만 보게 한다.
    unit_of_work = world["unit_of_work"]
    unit_of_work.entered = unit_of_work.committed = unit_of_work.joined = 0
    world["schedules"].writes = []


def _wiring(schedules: FakeZoneScheduleRepository) -> dict:
    """창구 넷과 그들이 나눠 드는 대역 한 벌.

    **같은 쓰기 서비스를 나눠 든다** — 실물 배선과 같다. 편집 하나가 시간표와 이력을 한
    덩어리로 저장하는 것은 그쪽이 지고, 편집들끼리 한 덩어리인 것은 창구가 진다.

    확장 창구는 시간표 저장소를 직접 안 든다 — 번질 대상을 고르는 `ZoneScheduleFeedbackService`
    가 같은 대역을 대신 든다. 갈라 주면 고르는 세상과 저장되는 세상이 달라진다.
    """
    changes = FakeZoneScheduleChangeRepository()
    feedbacks = FakeFeedbackRepository()
    unit_of_work = RewindingUnitOfWork(schedules)
    zones = FakeZoneLookup({ZONE_ID})
    write = ZoneScheduleEditService(schedules, changes, unit_of_work)
    return {
        "feedbacks": feedbacks,
        "zones": zones,
        "schedules": schedules,
        "changes": changes,
        "unit_of_work": unit_of_work,
        "write": write,
        "create": CreateFeedbackUsecase(
            feedbacks,
            zones,
            changes,
            ZoneScheduleService(schedules),
            ZoneScheduleFeedbackService(schedules),
            write,
            unit_of_work,
            clock=lambda: NOW,
        ),
        "expand": ExpandFeedbackUsecase(
            feedbacks,
            changes,
            ZoneScheduleFeedbackService(schedules),
            write,
            unit_of_work,
            clock=lambda: NOW,
        ),
        "save": SaveZoneScheduleUsecase(zones, schedules, write, unit_of_work, clock=lambda: NOW),
    }


def _pressed_world(schedules: list[ZoneSchedule]) -> dict:
    """그 시간표 위에서 월요일 점심을 누른 세상."""
    world = _wiring(FakeZoneScheduleRepository(schedules))
    _press(world)
    return world


@pytest.fixture
def world():
    """월요일 점심에 「1도 올리기」를 누른 직후의 세상 — **그 누름이 직접 세운다.**

    누른 뒤 월요일은 07:00 이 23 그대로(누르기 전이라 안 밀린다) · 12:00 이 새로 선 24 ·
    16:00 이 밀린 24 다. 화·수는 아직 23 을 둘씩 들어, 확장이 번질 자리가 다섯이다.
    """
    return _pressed_world(_weekday_schedules())


def _expand(world):
    return world["expand"].execute(
        session=SESSION, feedback_id=world["feedback_id"], group_id=world["group_id"]
    )


def _stored(world) -> dict[Coordinate, int | None]:
    return {
        (schedule.iso_weekday, schedule.at): schedule.setpoint_c for schedule in world["schedules"].schedules
    }


def _expanded(world) -> list[ZoneScheduleChange]:
    """확장이 남긴 이력 — 원래 조정(`FEEDBACK`)과 갈라서 본다."""
    return [
        change for change in world["changes"].changes if change.cause is ScheduleChangeCause.FEEDBACK_EXPAND
    ]


# ---------------------------------------------------------------------------
# 확장
# ---------------------------------------------------------------------------


# 누른 묶음이 이미 조정한 좌표 둘을 뺀, 아직 23 이던 자리 전부 — 확장이 물을 대상이다.
SIBLINGS = [(MON, OPEN), (TUE, OPEN), (TUE, MID), (WED, OPEN), (WED, MID)]


def test_확장은_같은_값이던_다른_구간을_함께_조정한다(world):
    """*"같은 값이던"* 은 **조정 전** 값이다 — 지금 목록에서 물으면 형제가 안 잡힌다.

    누른 좌표의 이력은 빈 자리에 세운 `CREATED` 라 *"이전 값"* 이 저절로 안 남는다. 그 줄이
    조정 전 값을 안 들면 기준이 `None` 이 되고, 그때 확장은 형제를 하나도 못 찾아 409 로
    접힌다 — 사장님 눈에는 창구가 통째로 죽은 것이다.
    """
    result = _expand(world)

    stored = _stored(world)
    assert [stored[coordinate] for coordinate in SIBLINGS] == [STEPPED_C] * len(SIBLINGS)
    # 누른 묶음이 이미 옮긴 자리는 그대로고, 꺼진 구간은 함께 안 움직인다.
    assert (stored[(MON, PRESS_AT)], stored[(MON, MID)]) == (STEPPED_C, STEPPED_C)
    assert stored[(MON, CLOSE)] is None
    assert [(entry.iso_weekday, entry.at) for entry in result.entries] == SIBLINGS
    assert result.setpoint_c == STEPPED_C


def test_확장의_기준은_이력의_before_c_다(world):
    """**형제를 고르는 잣대가 이력의 `before_c`** 다 — 지금 목록의 값이 아니다.

    확장은 피드백이 이미 조정한 **뒤**에 온다. 지금 목록에서 그 구간의 값을 읽으면 조정 후
    값(24)이 나오고, 형제 구간들은 아직 옛 값(23)이라 **하나도 안 잡힌다.**

    그 결함이 조용한 이유가 이 세상에 심어 둔 미끼다 — 수요일 12:00 이 이미 24 를 들고 있어
    조정 후 값으로 물으면 *"번질 데가 있다"* 는 답이 나온다. 값만 대조하면 그 미끼는 24 를
    24 로 다시 써도 눈에 안 띄므로, **무엇을 건드렸는지**(`writes`)로 잰다.
    """
    world["schedules"].schedules.append(_switch(WED, PRESS_AT, STEPPED_C))

    result = _expand(world)

    assert world["schedules"].writes == [("update", coordinate) for coordinate in SIBLINGS], (
        "조정 후 값(24)을 기준으로 형제를 골랐다 — 미끼가 잡히고 진짜 형제가 빠졌다"
    )
    assert [(entry.iso_weekday, entry.at) for entry in result.entries] == SIBLINGS


def test_뒤_전환점이_없는_조정_뒤에도_확장이_돈다():
    """그날 남은 전환점이 **0개**인 누름 — 묶음에 `CREATED` 한 줄뿐이어도 기준값이 선다.

    누름이 미는 줄이 하나도 없으면 묶음에 남는 것은 누른 좌표의 `CREATED` 한 줄이다. 그
    줄이 조정 전 값을 안 들면 이 세상에서는 기준을 **어디서도** 못 읽고, 확장은 번질 자리가
    다섯이나 있는데도 *"같은 온도이던 다른 시간대가 없습니다"* 로 접힌다.
    """
    world = _pressed_world(
        [_switch(MON, OPEN, BASE_C)]
        + [
            _switch(weekday, at, setpoint_c)
            for weekday in (TUE, WED)
            for at, setpoint_c in ((OPEN, BASE_C), (MID, BASE_C), (CLOSE, None))
        ]
    )
    group = world["changes"].find_by_group(store_id=STORE_ID, group_id=world["group_id"])
    assert [change.kind for change in group] == [ScheduleChangeKind.CREATED], (
        "민 줄이 섞였다 — 뒤 전환점 0개라는 전제가 안 선 세상이다"
    )

    result = _expand(world)

    assert [(entry.iso_weekday, entry.at) for entry in result.entries] == [
        (MON, OPEN),
        (TUE, OPEN),
        (TUE, MID),
        (WED, OPEN),
        (WED, MID),
    ]
    assert {entry.setpoint_c for entry in result.entries} == {STEPPED_C}


def test_기준은_누른_줄의_조정_전_값이다():
    """묶음 안에 조정 전 값이 여럿이면 **누른 줄의 것**이 기준이다.

    한 번 누름이 좌표마다 **제 값에서** 한 걸음씩 옮기므로, 민 줄이 든 조정 전 값은 누른
    구간의 값과 다를 수 있다. 여기서는 민 줄(월 16:00)이 21 이고 누른 구간이 23 이다 —
    민 줄에서 기준을 가져오면 21 이던 자리를 찾게 되고, 사장님이 승인한 *"23이던 데를 24로"*
    와 다른 자리가 번지거나(있으면) 번질 데가 없다고 접힌다(없으면).
    """
    world = _pressed_world(
        [_switch(MON, OPEN, BASE_C), _switch(MON, MID, 21), _switch(MON, CLOSE, None)]
        + [
            _switch(weekday, at, setpoint_c)
            for weekday in (TUE, WED)
            for at, setpoint_c in ((OPEN, BASE_C), (MID, BASE_C), (CLOSE, None))
        ]
    )

    result = _expand(world)

    assert [(entry.iso_weekday, entry.at) for entry in result.entries] == [
        (MON, OPEN),
        (TUE, OPEN),
        (TUE, MID),
        (WED, OPEN),
        (WED, MID),
    ]
    assert _stored(world)[(MON, MID)] == 22, "민 줄의 조정 전 값(21)을 기준으로 삼았다"


def test_그_누름이_이미_민_좌표는_확장이_다시_안_민다():
    """같은 승인 하나로 한 좌표가 **두 걸음** 움직이지 않는다.

    월 16:00 이 22 였다가 누름에 밀려 23 이 됐다. 기준값도 23 이라 지금 목록에서 보면 형제로
    보이지만, 사장님이 본 시간표에서 그 칸은 23 이던 적이 없다 — 22 였다. 함께 밀면 그 칸만
    24 가 되어 한 번 누름에 2℃ 가 움직인다.
    """
    world = _pressed_world(
        [_switch(MON, OPEN, BASE_C), _switch(MON, MID, 22), _switch(MON, CLOSE, None)]
        + [_switch(TUE, OPEN, BASE_C), _switch(TUE, CLOSE, None)]
    )
    assert _stored(world)[(MON, MID)] == BASE_C, "민 칸이 기준값과 같아지는 세상이 아니다"

    result = _expand(world)

    assert [(entry.iso_weekday, entry.at) for entry in result.entries] == [(MON, OPEN), (TUE, OPEN)]
    assert _stored(world)[(MON, MID)] == BASE_C, "그 누름이 이미 민 칸을 확장이 또 밀었다"


def test_유지_시간_묶음도_누른_줄이_기준이고_복귀_좌표는_다시_안_민다():
    """유지 시간 누름은 묶음에 복귀 전환점의 `CREATED` 줄이 하나 더 든다.

    그 줄은 누른 좌표보다 늦은 시각이라 기준(가장 이른 좌표)이 안 바뀐다 — 기준값은 누른 줄의
    조정 전 23 이다. 복귀 좌표는 그 묶음이 이미 건드린 좌표라 23 이어도 확장이 안 민다.
    """
    world = _wiring(FakeZoneScheduleRepository(_weekday_schedules()))
    receipt = world["create"].execute(SESSION, FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60)
    world["feedback_id"] = UUID(receipt.feedback_id)
    world["group_id"] = receipt.schedule.group_id
    restore_at = time(13, 0)
    group = world["changes"].find_by_group(store_id=STORE_ID, group_id=world["group_id"])
    assert [change.after_coordinate for change in group] == [(MON, PRESS_AT), (MON, restore_at)], (
        "누른 좌표와 복귀 좌표 두 줄이 든 묶음이 아니다"
    )

    result = _expand(world)

    touched = {(entry.iso_weekday, entry.at) for entry in result.entries}
    assert (MON, restore_at) not in touched, "그 묶음이 세운 복귀 좌표를 확장이 또 밀었다"
    assert (MON, PRESS_AT) not in touched
    assert {(TUE, OPEN), (WED, OPEN)} <= touched, "누른 줄의 조정 전 값(23)으로 형제를 못 골랐다"
    assert result.setpoint_c == STEPPED_C
    assert _stored(world)[(MON, restore_at)] == BASE_C


def test_확장은_같은_묶음으로_기록된다(world):
    """확장은 **원래 조정의 묶음에 얹힌다** — 한 사건이 한 줄로 읽히는 근거다.

    새 묶음을 만들면 갈리는 것이 둘이다. 추적 화면이 한 번의 조정을 두 건으로 그리고,
    확장 자신의 *"마지막 묶음만 번진다"* 판정이 자기가 만든 새 묶음을 보게 된다.
    """
    result = _expand(world)

    expanded = _expanded(world)
    assert result.group_id == world["group_id"]
    assert {change.group_id for change in expanded} == {world["group_id"]}
    assert [(change.before_c, change.after_c) for change in expanded] == [(BASE_C, STEPPED_C)] * len(SIBLINGS)
    # 값만 바뀐 편집이라 좌표 두 벌이 같고, 그래서 `kind` 가 `UPDATED` 로 유도된다.
    assert {change.kind for change in expanded} == {ScheduleChangeKind.UPDATED}
    assert {change.before_coordinate for change in expanded} == set(SIBLINGS)
    assert {change.before_coordinate == change.after_coordinate for change in expanded} == {True}
    assert {change.actor_member_id for change in expanded} == {MEMBER_ID}


def test_확장은_한_트랜잭션_안에서_저장된다(world):
    """이력이 못 저장되면 번진 값도 안 남아야 한다 — 재는 것은 **편집들이 한 블록인가**다.

    `entered == 1` 만 재면 쓰기를 블록 밖으로 빼도 초록이라, 되감는 경계 대역
    (`RewindingUnitOfWork`) 위에서 이력을 터뜨려 잰다. 대상이 둘이라 첫 단계은 이미 저장된
    뒤인데, 그 편집까지 되감기는가가 곧 *"편집들끼리도 한 덩어리"* 다.
    """
    before = _stored(world)
    world["write"].zone_schedule_change_repository = ExplodingChangeRepository()

    with pytest.raises(ExplodingChangeRepository.Boom):
        _expand(world)

    assert (world["unit_of_work"].entered, world["unit_of_work"].rolled_back) == (1, 1)
    assert _stored(world) == before, "이력이 못 저장됐는데 번진 값만 남았다"
    assert world["schedules"].writes == []


def test_확장은_경계를_한_번만_연다(world):
    """중첩도 두 번 열기도 아니다 — 성공 경로는 바깥 블록 하나로 끝난다.

    편집마다 쓰기 서비스가 경계를 부르지만 그것은 **합류**다(`joined`). 새로 열면 대상
    둘이 서로 다른 트랜잭션에 저장돼, 한쪽만 번진 확장이 남는다 — 추적 화면은 그 묶음을
    반쪽으로 그리고, 사장님이 승인한 것과 시간표에 저장된 것이 갈린다.
    """
    _expand(world)

    assert (world["unit_of_work"].entered, world["unit_of_work"].committed) == (1, 1)
    assert world["unit_of_work"].rolled_back == 0
    assert world["unit_of_work"].joined == len(SIBLINGS), "편집이 자기 경계를 새로 열었다"


def test_확장은_쿨다운을_재지_않는다(world):
    """승인 탭은 피드백 직후에 온다 — 여기서 기다림을 요구하면 물어보자마자 429 다."""
    result = _expand(world)

    assert result.entries != []


# ---------------------------------------------------------------------------
# 판정이 존 락 안이다 — 고른 목록 위에 그냥 덮지 않는다
# ---------------------------------------------------------------------------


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


def _operator_edit(world, *, iso_weekday: int, at: time, setpoint_c: int | None):
    """존 락을 잡는 순간 이미 끝나 있는 운영자 저장 — 대역의 손잡이 하나."""
    schedules = world["schedules"]

    def edit() -> None:
        for index, schedule in enumerate(schedules.schedules):
            if (schedule.iso_weekday, schedule.at) == (iso_weekday, at):
                schedules.schedules[index] = _with(schedule, setpoint_c=setpoint_c)
                return

    return edit


def test_락_안에서_값이_달라진_대상은_안_덮는다(world):
    """**대상 선정은 락 밖이지만 덮는 것은 락 안이다.**

    사장님이 승인한 것은 *"23이던 데를 24로"* 다. 고르고 나서 락을 잡는 사이에 운영자가 수
    07:00 을 26 으로 고쳤다면, 그 칸을 24 로 내리는 것은 승인의 뜻 밖이다 — 26 은 사장님이
    본 적 없는 값이다. 락이 잡은 값이 기준값과 다르면 그 요청은 통째로 접힌다.

    화 07:00 은 이미 저장된 뒤에 걸리므로, 되감기까지 함께 재는 자리이기도 하다. 대역의
    되감기는 남의 트랜잭션이 커밋한 26 까지 되돌리므로(실물은 안 그런다) 여기서 재는 것은
    **우리가 아무것도 안 덮었다**(`writes`)이다.
    """
    world["schedules"].on_lock = _operator_edit(world, iso_weekday=WED, at=OPEN, setpoint_c=26)

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE
    assert world["schedules"].writes == [], "락 안에서 값이 달라진 칸을 승인이 덮었다"
    assert (world["unit_of_work"].entered, world["unit_of_work"].rolled_back) == (1, 1)


def test_락_안에서_묶음이_밀려나면_접는다(world):
    """*"아직 마지막 묶음인가"* 를 **락 뒤에서 다시 묻는다.**

    밖에서 한 번 물었어도 그 답은 락 앞이라, 그 뒤에 저장된 편집을 못 본다. 그 사이에 운영자
    저장이 끝났으면 지금 번지는 값은 사장님이 본 적 없는 시간표 위에 서는 것이고, 옛 묶음에
    새 행을 얹어 추적 목록의 차례까지 뒤집는다.
    """
    stray_group = uuid7()
    world["schedules"].on_lock = lambda: world["changes"].changes.append(
        _change(
            group_id=stray_group,
            cause=ScheduleChangeCause.OPERATOR,
            before=(MON, CLOSE),
            after=(MON, CLOSE),
            before_c=None,
            after_c=22,
        )
    )

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE
    assert world["schedules"].writes == []


def test_최신_묶음을_존_락_뒤에서_다시_묻는다(world):
    """차례를 그대로 못박는다 — 값이 같아 초록인 경로에서도 자리가 지켜지게.

    밖의 판정(값싼 선거절) → 존 락 → **되물음** → 이력 저장. 되물음을 지우면 이 목록에서
    가운데 한 줄이 사라진다.
    """
    events: list[str] = []
    recorder = OrderRecordingChangeRepository(events, world["changes"].changes)
    world["expand"].zone_schedule_change_repository = recorder
    world["write"].zone_schedule_change_repository = recorder
    world["schedules"].on_lock = lambda: events.append("존 락")

    _expand(world)

    assert events[:4] == ["최신 묶음 판정", "존 락", "최신 묶음 판정", "이력 저장"]
    # 대상이 둘인데 되물음은 한 번이다 — 락은 첫 편집이 잡고 커밋까지 쥔다.
    assert events.count("최신 묶음 판정") == 2


def test_없는_피드백은_404(world):
    with pytest.raises(AppException) as error:
        world["expand"].execute(session=SESSION, feedback_id=uuid7(), group_id=world["group_id"])

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND
    assert world["schedules"].writes == []


def test_남의_매장_피드백은_같은_404(world):
    """가르면 남의 매장 id 를 넣어 보는 것만으로 실재 여부가 샌다."""
    outsider = _feedback(uuid7(), store_id=OTHER_STORE_ID)
    world["feedbacks"].feedbacks[outsider.id] = outsider

    with pytest.raises(AppException) as error:
        world["expand"].execute(session=SESSION, feedback_id=outsider.id, group_id=world["group_id"])

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND


def test_다른_존의_묶음을_가리키면_404(world):
    """승인의 주어와 무를 대상이 갈리면 사장님이 승인한 적 없는 변경이 번진다."""
    stray_group = uuid7()
    world["changes"].changes.append(
        _change(
            group_id=stray_group,
            cause=ScheduleChangeCause.FEEDBACK,
            before=(TUE, OPEN),
            after=(TUE, OPEN),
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
    """운영자 편집이 만든 묶음에는 *"내가 누른 데"* 가 없다."""
    operator_group = uuid7()
    world["changes"].changes.append(
        _change(
            group_id=operator_group,
            cause=ScheduleChangeCause.OPERATOR,
            before=(MON, OPEN),
            after=(MON, OPEN),
        )
    )

    with pytest.raises(AppException) as error:
        world["expand"].execute(session=SESSION, feedback_id=world["feedback_id"], group_id=operator_group)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE


def test_피드백이_전환점을_지운_묶음은_409(world):
    """후 좌표가 없는 묶음은 확장할 대상이 아니다 — 지운 자리에 *"같은 값"* 이 없다."""
    deleted_group = uuid7()
    world["changes"].changes.append(
        _change(
            group_id=deleted_group,
            cause=ScheduleChangeCause.FEEDBACK,
            before=(MON, CLOSE),
            after=None,
            before_c=23,
            after_c=None,
        )
    )

    with pytest.raises(AppException) as error:
        world["expand"].execute(session=SESSION, feedback_id=world["feedback_id"], group_id=deleted_group)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE
    assert world["schedules"].writes == []


def test_같은_값이던_구간이_없으면_409(world):
    world["schedules"].schedules = [_switch(MON, OPEN, 24), _switch(MON, CLOSE, None)]

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE
    assert world["schedules"].writes == []


def test_확장_직전에_존이_사라지면_404(world):
    """판정과 쓰기 사이에 존이 사라지면 쓰기 슬롯이 부재를 값으로 답한다 — 그것을 성공으로
    읽으면 *"번졌다"* 가 거짓이 된다."""
    world["schedules"].vanished = True

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND


# ---------------------------------------------------------------------------
# 확장이 남기는 것 — 시계와 감사 로그
# ---------------------------------------------------------------------------


def test_주입된_시계를_쓴다(world):
    """이력의 앱 시계 값은 저장소가 버리지만, 안 넘기면 엔티티가 세워지지 않는다."""
    _expand(world)

    assert {change.created_at for change in _expanded(world)} == {NOW}


def test_확장_감사_로그가_남는다(world, caplog):
    with caplog.at_level("INFO"):
        _expand(world)

    records = [
        record
        for record in caplog.records
        if getattr(record, "_obs", {}).get("event") == "zone_schedule_feedback_expanded"
    ]
    assert len(records) == 1
    assert records[0]._obs["payload"]["expanded_count"] == len(SIBLINGS)


# ---------------------------------------------------------------------------
# 운영자 저장 ↔ 확장
#
# 확장은 *"마지막 묶음만 문다"* 를 지고 `find_latest_group` 으로 잰다. 편집 창구가 이력을
# 안 남기면 확장이 **그 저장을 못 본다** — 마지막 묶음이 여전히 피드백 것이라, 편집 창구가
# 방금 저장한 값 위에 그 묶음의 `before_c` 가 형제 구간까지 번진다.
# ---------------------------------------------------------------------------


def _operator_save(world, ops: list[ZoneScheduleOp]):
    return world["save"].execute(
        actor_member_id=MEMBER_ID,
        cause=ScheduleChangeCause.OPERATOR,
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        ops=ops,
    )


def _set_mon_open(setpoint_c: int) -> list[ZoneScheduleOp]:
    """운영자가 월 07:00 의 값만 고치는 편집 — 편집 하나다."""
    return [ZoneScheduleOp(op=ScheduleOpKind.UPDATE, iso_weekday=MON, at=OPEN, setpoint_c=setpoint_c)]


def test_운영자_저장_뒤에는_옛_묶음을_확장할_수_없다(world):
    """① 피드백이 조정하고 ② 운영자가 편집 창구로 저장한 뒤 ① 을 확장하려는 자리다.

    ② 가 이력을 남기면 ① 의 묶음은 더 이상 마지막이 아니라 409 로 접힌다. 안 남기면
    확장이 ① 의 `before_c` 를 형제 구간에 번지게 하고, 그동안 ② 가 저장한 값은 사장님이
    승인한 적 없는 조정 옆에 남는다.
    """
    _operator_save(world, _set_mon_open(25))

    with pytest.raises(AppException) as error:
        _expand(world)

    assert error.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE
    stored = _stored(world)
    assert stored[(MON, OPEN)] == 25, "확장이 편집 창구가 저장한 값을 지웠다"
    assert (stored[(TUE, OPEN)], stored[(WED, OPEN)]) == (23, 23), "옛 묶음의 값이 형제 구간에 번졌다"
