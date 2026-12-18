"""`CreateFeedbackUsecase` — 접수 한 건이 세션 아래로 들어가고, 그 뜻대로 시간표가 조정된다.

어휘 매핑은 여기서 안 잰다 — 그건 `FeedbackType` 이 지므로 `test_feedback_type.py` 자리다.
조정 폭·가드의 경계도 여기가 아니다(`test_zone_schedule_feedback_service.py`). 여기가 지키는 것은 **무엇이 저장되고 무엇이 밖으로
나가는가** 둘이고, 2026-08-14 로 셋째가 붙었다: **존 귀속이 매장 경계를 넘지 못한다**
(`zone_id` 는 선택이지만, 오면 세션의 매장 것이어야 한다).

넷째가 이 판에서 붙는다 — **누른 것이 시간표를 조정한다.** 그 경로에서 이 파일이 못박는
것은 넷이다: 조정된 값과 이력이 짝을 이루는가 · **꺼진 구간을 조용히 삼키지 않는가** ·
거절(하드리밋 409 · 쿨다운 429)이 `comfort_feedback` 까지 되돌리는가 · **건드리는 좌표가
누른 시각과 그 뒤뿐인가**. 셋째가 특히 이 자리다: `comfort_feedback` 에 남은 누름은 다음
쿨다운 판정의 입력이 아니지만, 조정도 못한 채 남은 행은 사람이 그 표를 읽을 때 "눌렀는데 왜
안 조정됐지"를 되짚을 근거를 흐린다.

넷째가 재는 것은 **범위**다. 한 번 누름이 누른 시각에 전환점을 세우고 그 요일에 남은
전환점들을 같은 폭으로 미니, 한 요청이 남기는 것은 좌표 N+1 개와 이력 N+1 줄이다 — 그것이
**한 묶음·한 경계**인가, 그리고 **누르기 전 시간대로 소급되지 않는가**가 여기서 지켜진다.
"""

from datetime import datetime, time, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.common.clock import to_kst
from app.common.error import AppException, ZoneErrorCode
from app.core.application.feedback.create_feedback_usecase import (
    CreateFeedbackUsecase,
    FeedbackReceiptResult,
)
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.domain.models.zone.values.rule import RuleCondition, ZoneScheduleRule
from app.core.ports.repositories.zone_schedule_change_repository import FEEDBACK_CAUSES
from app.core.domain.services.zone.zone_schedule_feedback_service import ZoneScheduleFeedbackService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_schedule_edit_service import (
    ZoneScheduleEditService,
)
from app.core.domain.models.zone.zone import Zone

STORE_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"
MEMBER_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a67"
ZONE_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a69")
# UTC 03:00 — 유즈케이스가 KST 로 접으면 12:00(같은 요일)이 된다. 그 접힌 시각이 시간표
# 좌표를 찾는 데 쓰이므로(`_plan_adjust`), UTC 시각을 그대로 쓰면 07:00 구간이 아니라
# 엉뚱한 구간에 걸린다 — 실제로 그 결함이 있었다(2026-08-24 정정, 모듈 docstring 참조).
READ_AT = datetime(2026, 6, 7, 3, 0, tzinfo=timezone.utc)
# 저장소가 되읽어 주는 시각 — 우리가 읽은 값과 **일부러 다르게** 둔다. 같게 두면 어느 쪽이
# 응답에 실렸는지 구별되지 않아, DB 시계를 쓴다는 계약이 초록 뒤에 숨는다.
STORED_AT = datetime(2026, 6, 7, 3, 0, 30, tzinfo=timezone.utc)


class FakeFeedbackRepository:
    """저장소 포트 대역 — 받은 엔티티를 쥐고, **저장된 값**을 돌려준다.

    실제 어댑터는 INSERT…RETURNING 으로 DB 가 채운 `created_at` 을 되읽어 준다. 대역이 받은
    것을 그대로 돌려주면 그 차이가 사라지므로, 여기서는 시각을 갈아 끼워 돌려준다.
    """

    def __init__(self):
        self.recorded: ComfortFeedback | None = None

    def create(self, feedback: ComfortFeedback) -> ComfortFeedback:
        self.recorded = feedback
        return feedback.model_copy(update={"created_at": STORED_AT})


class FakeZoneLookup:
    """존 저장소 포트의 **R 슬롯만** 든 대역 — 유즈케이스가 그것 하나만 부른다.

    `tests/conftest.py` 의 `FakeZoneRepository`(다섯 슬롯 전량)를 안 쓰는 것은 의도다.
    여기서 재는 것은 "매장 경계가 걸리나" 하나이고, 그 판정의 재료는 이 슬롯이 `None` 을
    돌려주느냐뿐이다. 전량 대역을 끌어오면 존을 심는 절차가 이 파일의 주제를 덮는다.

    실물과 같은 계약으로 답한다 — 남의 매장 존과 없는 존이 **같은 `None`** 이다.
    """

    def __init__(self, zones: dict[UUID, UUID] | None = None):
        # zone_id → store_id. 안 심으면 어느 매장에도 없는 존이다.
        self.zones = zones or {}
        self.calls: list[dict] = []

    def find(self, *, store_id: UUID, zone_id: UUID, for_update: bool = False):
        self.calls.append({"store_id": store_id, "zone_id": zone_id})
        if self.zones.get(zone_id) != store_id:
            return None
        return Zone.provision(store_id=store_id, name="라운지", now=READ_AT).model_copy(
            update={"id": zone_id}
        )


def session(**overrides) -> MobileSession:
    data = {"member_id": MEMBER_ID, "store_id": STORE_ID, "store_role": "owner"}
    data.update(overrides)
    return MobileSession(**data)


class FakeZoneScheduleRepository:
    """시간표 포트 대역 — 전량 조회와 **행 단위 C/U/D**. 실물 계약을 그대로 흉내낸다.

    2026-08-24 에 저장 단위가 *"존 전량 통짜 교체"* 에서 **전환점 하나**로 바뀌었다. 그
    차이가 이 대역의 본체다 — `replace_all` 이 있던 자리에 `create`·`update`·`delete` 셋이
    있고, 각자 포트가 적어 둔 두 어휘로 답한다:

    - **부재는 값이다** — 없는 좌표를 고치거나 지우면 `None`·`False` 다(예외가 아니다).
    - **좌표 충돌은 `ValueError` 다** — 이미 있는 자리에 세우거나, 옮긴 자리가 차 있으면.
    - **`create` 도 콜백을 받는다** — 세울 값이 락 안에서 정해지는 호출자가 있어서다.

    둘을 안 가르면 되돌리기가 *"되세울 자리가 이미 차 있다"* 를 부재로 읽고 조용히 넘어간다.

    `writes` 는 **무엇을 건드렸는지**를 순서대로 적는다 — 피드백 조정이 전환점 하나만
    건드리는가(그 존의 나머지를 그대로 두는가)를 재는 유일한 재료다.

    존이 사라진 경우는 `vanished=True` 다 — 그때 실물은 쓰기 슬롯의 락 SELECT 가 0행이라
    아무 문장도 안 내고 부재를 값으로 답한다. 읽기는 그대로 답한다(판정은 그 앞에서 끝났다).
    """

    def __init__(self, schedules: list[ZoneSchedule] | None = None, *, vanished: bool = False):
        self.schedules = list(schedules or [])
        self.vanished = vanished
        self.writes: list[tuple[str, tuple[int, time]]] = []

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        return sorted(self.schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))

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
        # 세울 값은 콜백이 존 락 안에서 정한다 — 콜백이 예외를 내면 아무것도 안 세워진다.
        # 콜백은 검증을 마친 **새 인스턴스**를 돌려준다(S3 — `frozen=True` 라 제자리 대입이
        # 없다).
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
        mutate,
    ) -> ZoneSchedule | None:
        if self.vanished:
            return None
        found = self._at(iso_weekday, at)
        if found is None:
            return None
        # 잠근 행을 저장값 그대로 복원해 콜백을 먹인다 — 콜백이 값 규칙을 어기면 새
        # 인스턴스 구성이 그 자리에서 거절하고(S3), 아래 문장은 발행되지 않는다.
        draft = mutate(found.model_copy())
        moved = (draft.iso_weekday, draft.at) != (iso_weekday, at)
        if moved and self._at(draft.iso_weekday, draft.at) is not None:
            raise ValueError("옮긴 좌표에 전환점이 이미 있습니다")
        stored = draft.model_copy(update={"zone_id": zone_id})
        self.schedules[self._index(iso_weekday, at)] = stored
        self.writes.append(("update", (iso_weekday, at)))
        return stored.model_copy()

    def delete(self, *, store_id: UUID, zone_id: UUID, iso_weekday: int, at: time) -> ZoneSchedule | None:
        if self.vanished:
            return None
        removed = self._at(iso_weekday, at)
        if removed is None:
            return None
        del self.schedules[self._index(iso_weekday, at)]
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


class FakeZoneScheduleChangeRepository:
    """이력 포트 대역 — 남기기 · *"마지막 묶음"* · *"피드백 계열의 마지막 조정 시각"*.

    심어 둔 이력을 **저장된 차례대로** 들고 두 조회가 그 목록에서 각자 답한다. 실물처럼
    **갈라서** 답하는 것이 요점이다 — 쿨다운의 재료를 `find_latest_group` 이 낸 목록에서
    거르면 그 앞의 피드백 묶음이 시야에서 사라지고, 그 샘이 대역에서만 초록이 된다.

    `record` 는 이 목록에 안 쌓는다 — 심은 세상을 시험이 손으로 쥐는 대역이고, 쌓으면 한
    요청이 방금 남긴 줄을 자기가 되읽는다.
    """

    def __init__(self, history: list[ZoneScheduleChange] | None = None):
        self.history = list(history or [])
        self.recorded: list[ZoneScheduleChange] = []

    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        self.recorded.extend(changes)
        return list(changes)

    def find_latest_group(self, *, zone_id: UUID) -> list[ZoneScheduleChange]:
        if not self.history:
            return []
        latest_group_id = self.history[-1].group_id
        return [change for change in self.history if change.group_id == latest_group_id]

    def find_last_feedback_adjusted_at(self, *, zone_id: UUID) -> datetime | None:
        return max(
            (change.created_at for change in self.history if change.cause in FEEDBACK_CAUSES),
            default=None,
        )


class RewindingUnitOfWork:
    """트랜잭션 경계 대역 — **합류**하고, 예외로 나가면 원장·시간표 대역을 **되감는다.**

    되감기를 흉내내는 것이 요점이다. 경계가 *열렸는가*(`entered`)만 세는 대역으로는
    *"쓰기가 그 안에 있었는가"* 를 못 잰다 — 이력 `record` 를 `with` 블록 밖으로 빼도
    블록은 여전히 한 번 열리므로 그 대역은 초록으로 남는다. 되감기가 있어야 *"뒤에 오는
    쓰기가 터지면 앞선 쓰기도 사라지는가"* 가 초록에 걸리고, 그것이 곧 한 경계 안이라는
    뜻이다.

    NOTE **중첩을 거절하지 않는다** — 2026-08-24 저장 모델 교체로 안쪽에서 경계를 여는 층이
    생겼다(`ZoneScheduleEditService` 가 전환점 하나와 이력 한 줄을 자기 경계로 묶는다).
    포트 계약이 *"이미 열려 있으면 그 경계에 합류하고, 커밋도 롤백도 가장 바깥이 한다"* 라
    대역도 그렇게 답한다. 거절하는 대역으로 두면 실물이 정상으로 도는 배선에서 시험만
    빨개진다. 대신 `joined` 를 세어 **안쪽이 자기 경계를 새로 열지 않았다**를 잰다.

    한 번이라도 실패한 구간이 있으면 이 경계는 커밋될 수 없다(포트 `__exit__` 규약) —
    안쪽 블록이 예외로 끝난 사실을 `_failed` 가 들고 가장 바깥이 그것을 보고 되감는다.

    대역의 되감기는 실 트랜잭션의 롤백이 아니다 — 그쪽은
    `tests/integration/test_transaction_boundary_db.py` 가 실 DB 로 진다. 여기서 재는 것은
    **쓰기 셋이 같은 블록 안인가**이고, 그 판정에 되감기 대역이 필요할 뿐이다.
    """

    def __init__(self, feedback_repository=None, schedule_repository=None, change_repository=None):
        # 거절 경로(하드리밋·쿨다운)는 경계에 닿지도 않으므로 되감을 대역이 없어도 된다.
        self.feedback_repository = feedback_repository
        self.schedule_repository = schedule_repository
        # 이력도 되감는다 — 좌표 여럿을 건드리는 누름은 뒤엣것이 터질 때 **앞서 남긴 이력
        # 줄**이 사라져야 "전부 아니면 전무" 가 초록에 걸린다.
        self.change_repository = change_repository
        self.depth = 0
        self.entered = 0  # 가장 바깥이 열린 횟수
        self.joined = 0  # 안쪽이 합류한 횟수
        self.committed = 0
        self.rolled_back = 0
        self._failed = False
        self._feedback_snapshot = None
        self._schedule_snapshot: list[ZoneSchedule] = []
        self._writes_snapshot: list[tuple[str, tuple[int, time]]] = []
        self._changes_snapshot: list[ZoneScheduleChange] = []

    def __enter__(self):
        if self.depth:
            self.joined += 1
        else:
            self.entered += 1
            self._failed = False
            if self.feedback_repository is not None:
                self._feedback_snapshot = self.feedback_repository.recorded
            if self.schedule_repository is not None:
                self._schedule_snapshot = list(self.schedule_repository.schedules)
                self._writes_snapshot = list(self.schedule_repository.writes)
            if self.change_repository is not None:
                self._changes_snapshot = list(self.change_repository.recorded)
        self.depth += 1
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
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
        if self.feedback_repository is not None:
            self.feedback_repository.recorded = self._feedback_snapshot
        if self.schedule_repository is not None:
            self.schedule_repository.schedules = self._schedule_snapshot
            self.schedule_repository.writes = self._writes_snapshot
        if self.change_repository is not None:
            self.change_repository.recorded = self._changes_snapshot
        # 예외를 삼키지 않는다 — None 반환(실물과 같다).

    def defer_constraints(self) -> None:  # pragma: no cover - 이 경로가 안 부른다
        raise AssertionError("피드백 접수는 무결성 검사를 미루지 않는다")


class LockObservingScheduleRepository(FakeZoneScheduleRepository):
    """**존 락을 잡는 순간**을 대역에 드러낸다 — 그 순간에 남의 저장이 이미 끝나 있는 세상.

    실물에서 존 락을 잡는 것은 `UnitOfWork` 가 아니라 쓰기 슬롯의 첫 단계다(어댑터
    `_lock_zone`). 그러므로 "락 뒤" 는 `with` 안이 아니라 **콜백 안**이고, 그 앞은 경계
    안이어도 전부 락 밖이다. 세우기와 고치기가 둘 다 그 락을 잡으므로 여기서도 둘 다 감싼다 —
    한쪽만 감싸면 요청의 첫 쓰기가 다른 쪽일 때 이 대역이 아무 창도 안 세운다. `on_lock` 이 그 경계를 대역에서 세우는 손잡이다 — 락을 잡기
    직전에 세상이 한 번 바뀐다(운영자가 저장했거나, 다른 손님의 누름이 커밋됐거나).

    락 밖에서 재는 판정은 이 대역 위에서 **바뀌기 전 세상**을 보고 답한다.
    """

    def __init__(self, schedules=None, *, on_lock=None):
        super().__init__(schedules)
        self.on_lock = on_lock

    def create(self, *, store_id: UUID, zone_id: UUID, schedule: ZoneSchedule, mutate=None):
        if self.on_lock is not None:
            self.on_lock()
        return super().create(store_id=store_id, zone_id=zone_id, schedule=schedule, mutate=mutate)

    def update(self, *, store_id: UUID, zone_id: UUID, iso_weekday: int, at: time, mutate):
        if self.on_lock is not None:
            self.on_lock()
        return super().update(
            store_id=store_id, zone_id=zone_id, iso_weekday=iso_weekday, at=at, mutate=mutate
        )


class OrderRecordingChangeRepository(FakeZoneScheduleChangeRepository):
    """이력 슬롯이 **언제** 불렸는지를 공유 목록에 적는다 — 이 판의 문장이 곧 차례다."""

    def __init__(self, events: list[str], history: list[ZoneScheduleChange] | None = None):
        super().__init__(history)
        self.events = events

    def find_last_feedback_adjusted_at(self, *, zone_id: UUID) -> datetime | None:
        self.events.append("쿨다운 판정")
        return super().find_last_feedback_adjusted_at(zone_id=zone_id)

    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        self.events.append("이력 저장")
        return super().record(changes=changes)


class ExplodingChangeRepository(FakeZoneScheduleChangeRepository):
    """`record` 가 터지는 세상 — 이력 INSERT 실패를 대역 높이에서 세운다."""

    class Boom(RuntimeError):
        pass

    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        raise self.Boom("이력 INSERT 가 터졌다")


def usecase(
    repository,
    zones=None,
    schedules=None,
    changes=None,
    uow=None,
    now=READ_AT,
) -> CreateFeedbackUsecase:
    """배선 한 벌. **도메인 서비스 셋을 여기서 조립한다** — 창구가 그것들을 받는 계약이다.

    같은 시간표·이력 대역을 창구가 받는 서비스들이 나눠 든다. 갈라 주면 판정이 읽는 세상과
    쓰기가 저장되는 세상이 달라져, 조정 뒤에 다시 읽는 자리가 전부 거짓이 된다.

    창구는 시간표 저장소를 직접 안 받는다 — 지금 구간을 찾는 것은 `ZoneScheduleService`,
    조정 폭·쿨다운·확장 대상은 `ZoneScheduleFeedbackService` 가 지고 그 둘이 포트를 대신 든다.
    """
    schedules = schedules if schedules is not None else FakeZoneScheduleRepository()
    changes = changes if changes is not None else FakeZoneScheduleChangeRepository()
    uow = uow if uow is not None else RewindingUnitOfWork(repository, schedules, changes)
    return CreateFeedbackUsecase(
        repository,
        zones or FakeZoneLookup(),
        changes,
        ZoneScheduleService(schedules),
        ZoneScheduleFeedbackService(schedules),
        ZoneScheduleEditService(schedules, changes, uow),
        uow,
        clock=lambda: now,
    )


def test_feedback_is_recorded_under_the_session_store_and_member():
    """귀속은 **세션에서만** 온다 — 요청이 매장·회원을 실어 보내지 않는다.

    NOTE 이 자리에 그물이 없으면 남의 매장으로 적히는 고장이 안 잡힌다. 같은 종류의 구멍이
    최근 이벤트 조회에 실제로 있었다(2026-08-03: `session.store_id` 를 상수로 바꿔도 초록).
    """
    repository = FakeFeedbackRepository()
    other_store = str(uuid4())

    usecase(repository).execute(session(store_id=other_store), FeedbackType.STEP_DOWN)

    assert repository.recorded.store_id == UUID(other_store)
    assert repository.recorded.member_id == UUID(MEMBER_ID)


def test_the_given_vocabulary_is_what_gets_recorded():
    """받은 어휘가 그대로 적힌다 — 유즈케이스가 종류를 다시 고르지 않는다."""
    repository = FakeFeedbackRepository()

    usecase(repository).execute(session(), FeedbackType.STEP_UP)

    assert repository.recorded.feedback_type is FeedbackType.STEP_UP


def test_receipt_carries_the_stored_time_not_the_one_we_read():
    """응답 시각은 **저장소가 되읽어 준 값**이다.

    `comfort_feedback.created_at` 은 DB 시계를 유지한다(30분 창 비교·커서 정렬이 그 값을
    쓴다). 우리가 읽은 시각을 응답에 실으면 앱이 보는 시각과 원장이 다른 자리가 생긴다.
    """
    repository = FakeFeedbackRepository()

    result = usecase(repository).execute(session(), FeedbackType.STEP_UP)

    assert result.created_at == STORED_AT.isoformat()
    assert result.created_at != READ_AT.isoformat()


def test_receipt_carries_the_stored_identifier():
    """접수증의 식별자는 저장된 행의 것이다 — 앱이 이 값으로 되짚는다."""
    repository = FakeFeedbackRepository()

    result = usecase(repository).execute(session(), FeedbackType.STEP_DOWN)

    assert result.feedback_id == str(repository.recorded.id)


def test_receipt_does_not_leak_the_entity():
    """접수증은 **좁힌 모양**이다 — 엔티티를 그대로 돌려주면 매장·회원 식별자가 앱으로 샌다.

    NOTE 이것이 실제로 새는 것을 2026-08-03 에 봤다. 라우터의 `response_model` 은 명세용이라
    거르지 않는다(`success()` 가 JSONResponse 를 직접 돌려준다) — 좁히는 책임이 여기 있다.
    """
    result = usecase(FakeFeedbackRepository()).execute(session(), FeedbackType.STEP_DOWN)

    assert isinstance(result, FeedbackReceiptResult)
    assert set(result.model_dump()) == {"feedback_id", "created_at", "schedule"}


@pytest.mark.parametrize("field", ["store_id", "member_id"])
def test_broken_session_identifiers_do_not_reach_the_port(field):
    """식별자가 uuid 가 아니면 저장소에 닿기 전에 터진다 — 반쯤 적힌 원장이 안 생긴다."""
    repository = FakeFeedbackRepository()

    with pytest.raises(ValueError):
        usecase(repository).execute(session(**{field: "not-a-uuid"}), FeedbackType.STEP_DOWN)

    assert repository.recorded is None


# ────────────────────────────────────────────────────────────────────────────
# 존 귀속 (2026-08-14) — 선택 필드이고, 오면 매장 경계를 넘지 못한다
# ────────────────────────────────────────────────────────────────────────────


def test_feedback_without_a_zone_is_still_accepted():
    """존을 안 보내면 매장 귀속만 남는다 — **앱과 lockstep 이 아니다.**

    앱이 자기 존을 고르는 화면은 아직 없다(미결 Q3). 그동안 이것이 필수가 되면 그날
    이후 모든 피드백이 거절되므로, 이 단언이 그 실수를 막는 자리다.
    """
    repository = FakeFeedbackRepository()
    zones = FakeZoneLookup()

    usecase(repository, zones).execute(session(), FeedbackType.STEP_DOWN)

    assert repository.recorded.zone_id is None
    # 안 보냈으면 존을 **묻지도 않는다** — 물으면 존 저장소가 없는 배선에서도 도는지가
    # 이 경로의 성질인데, 조회가 끼면 그 성질이 조용히 사라진다.
    assert zones.calls == []


def test_the_given_zone_is_what_gets_recorded():
    """이 매장 존이면 그대로 적힌다 — 유즈케이스가 존을 다시 고르지 않는다."""
    repository = FakeFeedbackRepository()
    zones = FakeZoneLookup({ZONE_ID: UUID(STORE_ID)})

    usecase(repository, zones).execute(session(), FeedbackType.STEP_UP, ZONE_ID)

    assert repository.recorded.zone_id == ZONE_ID
    # 경계 인자는 요청이 아니라 **세션**에서 온다 — 요청이 매장을 실어 보내지 않는다.
    assert zones.calls == [{"store_id": UUID(STORE_ID), "zone_id": ZONE_ID}]


@pytest.mark.parametrize(
    ("label", "known_zones"),
    [
        # 남의 매장 존과 아예 없는 존은 **같은 실패**다. 가르면 남의 매장 존 id 를 넣어
        # 보는 것만으로 그 id 의 실재 여부가 새어 나간다.
        ("남의 매장 존", {ZONE_ID: uuid4()}),
        ("없는 존", {}),
    ],
)
def test_a_zone_outside_the_session_store_is_refused_before_anything_is_written(label, known_zones):
    """경계 밖 존은 400 이고, **원장에는 아무것도 안 남는다.**

    이 그물이 없으면 앱이 남의 매장 존 id 를 실어 보내는 것만으로 그 존에 피드백이
    쌓인다 — 제어가 그 존의 입력으로 읽을 값이라, 한 매장의 요청이 다른 매장의 에어컨을
    움직이게 하는 경로가 된다.
    """
    repository = FakeFeedbackRepository()

    with pytest.raises(AppException) as exc_info:
        usecase(repository, FakeZoneLookup(known_zones)).execute(session(), FeedbackType.STEP_DOWN, ZONE_ID)

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_NOT_IN_STORE
    assert repository.recorded is None


# ────────────────────────────────────────────────────────────────────────────
# 시간표 조정 — "1도 내리기·1도 올리기" 가 지금 구간을 한 편집 조정한다
# ────────────────────────────────────────────────────────────────────────────

# `READ_AT` 을 접은 뒤의 요일이다 — raw UTC 요일이 아니다(둘이 갈리는 자정 근처 시각에서
# 이 구별이 실제로 의미가 생긴다). `to_kst` 를 거쳐야 유즈케이스가 실제로 찾는 좌표와
# 이 픽스처가 같은 것을 가리킨다는 게 보장된다.
TODAY = to_kst(READ_AT).isoweekday()
# 읽는 시각(KST 12:00)을 지배하는 전환점이 07:00 이다. 07:00 앞뒤로 하나씩 더 둬서 "지금
# 켜져 있나" 가 실제 전환점으로 판정되는지가 초록에 걸리게 한다.
OPEN_AT = time(7, 0)
# 누른 시각 자체. `READ_AT`(UTC 03:00)을 KST 로 접으면 정확히 이 시각이고, **여기에 전환점이
# 새로 선다** — 누름이 지배 구간의 시작(07:00)으로 소급되지 않는다는 사실이 이 상수로 보인다.
PRESS_AT = time(12, 0)
# 누른 시각 뒤에 남은, 밀 수 있는 전환점. 14:30·20:00 은 끄기라 밀 값이 없다.
LATER_AT = time(16, 0)


def _weekday_schedules(open_c: int | None = 23) -> list[ZoneSchedule]:
    """고객 매장 평일 한 벌 — 07:00 켜기 · 14:30 끄기 · 16:00 켜기 · 20:00 끄기."""
    return [
        ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=OPEN_AT, setpoint_c=open_c),
        ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(14, 30), setpoint_c=None),
        ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(16, 0), setpoint_c=23),
        ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(20, 0), setpoint_c=None),
    ]


def _rule_switch(at: time, rule: ZoneScheduleRule, *, iso_weekday: int = TODAY) -> ZoneSchedule:
    return ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, rule=rule)


# 상한 25 이상 → 23도. S4 C6 의 RULE_RUN 테스트가 쓴다.
SAMPLE_RULE = ZoneScheduleRule(
    rules=[
        RuleCondition(
            id="high-temp",
            comparison=RuleComparison.AT_LEAST,
            threshold_c=25,
            action=RuleAction.SETPOINT,
            setpoint_c=23,
        )
    ]
)


def _known_zone() -> FakeZoneLookup:
    return FakeZoneLookup({ZONE_ID: UUID(STORE_ID)})


def _change(
    created_at: datetime,
    *,
    cause: ScheduleChangeCause = ScheduleChangeCause.FEEDBACK,
    group_id: UUID | None = None,
) -> ZoneScheduleChange:
    """이력 한 줄 — 쿨다운이 보는 것은 `cause` 와 `created_at` 둘이다.

    좌표가 **전·후 두 벌**이고, 값만 바뀐 편집은 두 벌이 같다 — 그래야 `kind` 가
    `UPDATED` 로 유도되고 엔티티 검증을 통과한다(어긋나면 생성자가 거절한다).
    """
    return ZoneScheduleChange(
        id=uuid4(),
        group_id=group_id or uuid4(),
        store_id=UUID(STORE_ID),
        zone_id=ZONE_ID,
        before_iso_weekday=TODAY,
        before_at=OPEN_AT,
        after_iso_weekday=TODAY,
        after_at=OPEN_AT,
        kind=ScheduleChangeKind.UPDATED,
        before_c=24,
        after_c=23,
        cause=cause,
        created_at=created_at,
    )


@pytest.mark.parametrize(
    ("feedback_type", "expected_c"),
    [(FeedbackType.STEP_DOWN, 22), (FeedbackType.STEP_UP, 24)],
)
def test_a_press_plants_a_switch_now_and_moves_the_rest_of_the_day(feedback_type, expected_c):
    """내리기는 내리고 올리기는 올린다 — **누른 시각에 전환점이 서고, 그 뒤가 따라 움직인다.**

    전환점 하나는 다음 전환점까지만 지배하므로 누른 자리만 세우면 조정이 16:00 에서 끊긴다.
    그리고 **앞선 07:00 은 안 건드린다** — 건드리면 손님이 누르기 전 시간대까지 소급된다.
    """
    schedules = FakeZoneScheduleRepository(_weekday_schedules())

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), feedback_type, ZONE_ID
    )

    moved = {(s.iso_weekday, s.at): s.setpoint_c for s in schedules.schedules}
    assert moved[(TODAY, PRESS_AT)] == expected_c, "누른 시각에 전환점이 안 섰다"
    assert moved[(TODAY, LATER_AT)] == expected_c, "그날 남은 전환점이 안 따라왔다"
    assert moved[(TODAY, OPEN_AT)] == 23, "누르기 전 시간대로 소급됐다"
    assert result.schedule.outcome == "APPLIED"
    assert result.schedule.setpoint_c == expected_c
    assert result.schedule.zone_id == ZONE_ID


def test_a_press_touches_only_now_and_what_comes_after():
    """**건드리는 좌표가 누른 시각과 그 뒤뿐이다.** 끄기 전환점은 밀 값이 없어 건너뛴다.

    끄기를 함께 밀면 *"안 켜는 시간대"* 에 온도가 서서 영업이 끝난 뒤 에어컨이 돈다. 값만
    대조하면 *"쓰고 나서 같은 값이 저장됐다"* 와 갈리지 않으므로 **무엇을 건드렸는지**를 센다.
    """
    schedules = FakeZoneScheduleRepository(_weekday_schedules())

    usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert schedules.writes == [("create", (TODAY, PRESS_AT)), ("update", (TODAY, LATER_AT))]
    off_runs = {s.at: s.setpoint_c for s in schedules.schedules if s.at in (time(14, 30), time(20, 0))}
    assert off_runs == {time(14, 30): None, time(20, 0): None}, "끄기 전환점이 밀렸다"


def test_a_press_on_an_existing_switch_moves_it_instead_of_planting_one():
    """누른 시각에 전환점이 **이미 있으면 그것을 고친다.**

    좌표가 PK 라 같은 자리에 또 세우면 저장소가 `ValueError` 를 내고, 그 길에는 번역이 없어
    사장님이 500 을 본다. 세우기와 고치기 중 무엇을 하느냐는 그 좌표가 비었는지가 정한다.
    """
    schedules = FakeZoneScheduleRepository(
        _weekday_schedules()
        + [ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=PRESS_AT, setpoint_c=25)]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert schedules.writes == [("update", (TODAY, PRESS_AT)), ("update", (TODAY, LATER_AT))]
    moved = {(s.iso_weekday, s.at): s.setpoint_c for s in schedules.schedules}
    assert moved[(TODAY, PRESS_AT)] == 24, "이미 있던 전환점의 값에서 한 걸음이 아니다"
    assert result.schedule.setpoint_c == 24


def test_a_press_lands_on_the_minute_even_when_the_wall_clock_carries_microseconds():
    """벽시계가 들고 오는 **초·마이크로초를 잘라낸다.**

    실물 시계는 `12:00:15.115569` 를 준다. 안 자르면 누를 때마다 좌표가 새것이라 위 갈래가
    영영 `None` 이고, 누름마다 전환점이 한 줄씩 영구히 쌓이며(시간표에 날짜가 없어 매주
    재현된다), 점주 편집 화면에 마이크로초짜리 전환점이 분 단위 전환점 사이에 선다.
    """
    schedules = FakeZoneScheduleRepository(
        _weekday_schedules()
        + [ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=PRESS_AT, setpoint_c=25)]
    )

    usecase(
        FakeFeedbackRepository(),
        _known_zone(),
        schedules,
        now=READ_AT.replace(second=15, microsecond=115569),
    ).execute(session(), FeedbackType.STEP_DOWN, ZONE_ID)

    assert schedules.writes == [("update", (TODAY, PRESS_AT)), ("update", (TODAY, LATER_AT))], (
        "초가 실린 시계가 새 좌표를 세웠다 — 잘라내지 않으면 같은 분의 전환점을 못 알아본다"
    )
    assert all(s.at.second == 0 and s.at.microsecond == 0 for s in schedules.schedules)


def test_a_press_with_nothing_left_today_plants_just_the_one_switch():
    """그날 남은 전환점이 0개면(밤늦게 누름) 새 전환점 하나만 선다."""
    schedules = FakeZoneScheduleRepository(
        [ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=OPEN_AT, setpoint_c=23)]
    )

    usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID
    )

    assert schedules.writes == [("create", (TODAY, PRESS_AT))]
    assert {(s.iso_weekday, s.at): s.setpoint_c for s in schedules.schedules}[(TODAY, PRESS_AT)] == 24


def test_a_press_over_an_off_run_says_the_stretch_is_broken():
    """고객 매장 평일에 12시 누름 — **끝나는 시각은 20:00 이고, 그 사이가 한 번 끊긴다.**

    14:30~16:00 이 꺼진 구간이라, 끝나는 시각 하나만 내면 화면이 *"밤 8시까지 22℃"* 라고
    말하게 되고 그 문장은 꺼져 있는 90분까지 켜는 것으로 읽힌다. 끊김을 함께 내야 화면이
    *"오늘 남은 시간"* 쪽으로 갈아탄다.
    """
    schedules = FakeZoneScheduleRepository(_weekday_schedules())

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.effective_until == time(20, 0), "마지막으로 민 16:00 의 다음이 끝이다"
    assert result.schedule.interrupted_by_off_run is True, "14:30 끄기가 안 보였다"


def test_a_press_with_no_off_run_ahead_says_the_stretch_is_whole():
    """끄기가 안 끼면 **같은 끝 시각인데 끊김이 거짓**이다 — 화면이 그때만 시각을 말한다."""
    schedules = FakeZoneScheduleRepository(
        [
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=OPEN_AT, setpoint_c=23),
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(20, 0), setpoint_c=None),
        ]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.effective_until == time(20, 0)
    assert result.schedule.interrupted_by_off_run is False


def test_a_press_with_nothing_left_today_has_no_end_to_say():
    """그날 남은 전환점이 0개면 **끝나는 시각이 없다** — 조정이 그 요일 끝까지 간다."""
    schedules = FakeZoneScheduleRepository(
        [ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=OPEN_AT, setpoint_c=23)]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID
    )

    assert result.schedule.effective_until is None
    assert result.schedule.interrupted_by_off_run is False


# 자정을 넘기는 시각 — UTC 2026-07-04(토) 16:00 이 KST 로는 7/5(일) 01:00 이다.
# UTC 요일과 KST 요일이 갈리는 구간은 UTC 15:00~23:59(=KST 다음 날 00:00~08:59) 하나뿐이고,
# 그 구간이 곧 매장 개점 시간대다. `READ_AT`(KST 12:00)은 두 요일이 같아서 요일을 UTC 로
# 뽑아도 초록이라, 그 절반을 재는 자리가 여기다.
MIDNIGHT_CROSSING_AT = datetime(2026, 7, 4, 16, 0, tzinfo=timezone.utc)
KST_WEEKDAY = 7  # 일요일 — `to_kst` 를 거친 뒤의 요일. 좌표는 이쪽이어야 한다
UTC_WEEKDAY = 6  # 토요일 — 접기 전 요일. 이쪽이 조정되면 손님이 누른 요일이 아니다
CROSSING_SWITCH_AT = time(0, 30)
CROSSING_PRESS_AT = time(1, 0)  # `MIDNIGHT_CROSSING_AT` 을 KST 로 접은 시각 — 전환점이 여기 선다


def test_자정을_넘기는_시각에도_KST_요일에_전환점이_선다():
    """시간표 좌표의 **요일 축**도 매장 벽시계다 — 시각 축만 접으면 절반만 맞다.

    두 요일에 같은 시각의 전환점을 하나씩 심어 둔다. 하나만 두면 어느 요일로 찾아도 그것이
    걸리거나 아무것도 안 걸려, 요일을 UTC 로 뽑아도 초록이 된다. 전환점이 선 쪽과 안 건드린
    쪽을 함께 못박아야 *"KST 요일로 찾았다"* 가 초록에 걸린다.
    """
    schedules = FakeZoneScheduleRepository(
        [
            ZoneSchedule.of_value(
                zone_id=ZONE_ID, iso_weekday=KST_WEEKDAY, at=CROSSING_SWITCH_AT, setpoint_c=23
            ),
            ZoneSchedule.of_value(
                zone_id=ZONE_ID, iso_weekday=UTC_WEEKDAY, at=CROSSING_SWITCH_AT, setpoint_c=26
            ),
        ]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules, now=MIDNIGHT_CROSSING_AT).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert schedules.writes == [("create", (KST_WEEKDAY, CROSSING_PRESS_AT))]
    moved = {(s.iso_weekday, s.at): s.setpoint_c for s in schedules.schedules}
    assert moved[(KST_WEEKDAY, CROSSING_PRESS_AT)] == 22
    assert moved[(UTC_WEEKDAY, CROSSING_SWITCH_AT)] == 26, "UTC 요일의 전환점이 조정됐다"
    assert result.schedule.setpoint_c == 22


def test_자정을_넘기는_시각에_KST_요일의_이력이_남는다():
    """이력 줄들의 좌표도 KST 요일이다 — 추적 화면과 확장이 그 좌표로 되짚는다.

    좌표가 UTC 요일로 남으면 확장이 *"같은 값이던 다른 구간"* 을 엉뚱한 요일에서 찾고,
    되돌리기도 손님이 안 누른 요일을 되돌린다. 세운 줄과 민 줄이 둘 다 같은 요일이어야 한다.
    """
    changes = FakeZoneScheduleChangeRepository()
    schedules = FakeZoneScheduleRepository(
        [
            ZoneSchedule.of_value(
                zone_id=ZONE_ID, iso_weekday=KST_WEEKDAY, at=CROSSING_SWITCH_AT, setpoint_c=23
            ),
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=KST_WEEKDAY, at=time(2, 0), setpoint_c=25),
            ZoneSchedule.of_value(
                zone_id=ZONE_ID, iso_weekday=UTC_WEEKDAY, at=CROSSING_SWITCH_AT, setpoint_c=26
            ),
        ]
    )

    usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes, now=MIDNIGHT_CROSSING_AT).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID
    )

    weekdays = {(change.before_iso_weekday, change.after_iso_weekday) for change in changes.recorded}
    assert weekdays == {(None, KST_WEEKDAY), (KST_WEEKDAY, KST_WEEKDAY)}


def test_the_press_is_recorded_as_one_feedback_group():
    """한 번 누름이 이력 **여러 줄**로 남고, 그 줄들이 **한 묶음**이다.

    묶음이 갈리면 되돌리기가 누른 좌표만 되돌리고 그날 나머지는 조정된 채로 남는다. 세운
    줄은 `CREATED` 고 민 줄은 `UPDATED` 다.

    **세운 줄도 `before_c` 를 든다** — 그 좌표는 비어 있었지만 그 시각에 유효하던 값은
    있었고, 그것이 확장이 *"같은 온도이던 다른 시간대"* 를 고르는 기준이다. 안 실으면 민
    줄에서 가져올 수밖에 없는데, 민 줄의 조정 전 값은 제 구간의 값이라 누른 구간과 다를 수
    있고 민 줄이 0개인 누름에는 아예 없다.
    """
    changes = FakeZoneScheduleChangeRepository()

    result = usecase(
        FakeFeedbackRepository(),
        _known_zone(),
        FakeZoneScheduleRepository(_weekday_schedules()),
        changes,
    ).execute(session(), FeedbackType.STEP_DOWN, ZONE_ID)

    planted, pushed = changes.recorded
    assert {change.cause for change in changes.recorded} == {ScheduleChangeCause.FEEDBACK}
    assert (planted.kind, planted.after_coordinate) == (ScheduleChangeKind.CREATED, (TODAY, PRESS_AT))
    assert (planted.before_c, planted.after_c) == (23, 22)
    assert (pushed.kind, pushed.after_coordinate) == (ScheduleChangeKind.UPDATED, (TODAY, LATER_AT))
    assert (pushed.before_c, pushed.after_c) == (23, 22)
    assert {change.actor_member_id for change in changes.recorded} == {UUID(MEMBER_ID)}
    assert {change.store_id for change in changes.recorded} == {UUID(STORE_ID)}
    # 되돌리기가 `group_id` 한 갈래로 끝나는 근거다 — 접수증이 그 손잡이를 나눠 갖는다.
    assert {change.group_id for change in changes.recorded} == {result.schedule.group_id}


def test_a_press_opens_exactly_one_boundary_and_commits_it():
    """조정 경로가 경계를 **한 번만** 열고 커밋한다 — 좌표마다 열면 반쯤 조정된 하루가 남는다.

    이 단언이 재는 것은 거기까지다(**경계가 열리고 닫혔다**). 쓰기가 그 안에 있었는지는
    아래 되감기 테스트가 진다 — 여는 횟수만으로는 `record` 를 블록 밖으로 빼도 초록이다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    uow = RewindingUnitOfWork(repository, schedules)

    usecase(repository, _known_zone(), schedules, uow=uow).execute(session(), FeedbackType.STEP_DOWN, ZONE_ID)

    assert (uow.entered, uow.committed, uow.rolled_back) == (1, 1, 0)
    # 안쪽 쓰기 서비스는 좌표마다 자기 경계를 새로 열지 않고 **합류한다** — 새로 열면 시간표와
    # 이력이 `comfort_feedback` 과 다른 트랜잭션에 저장되고, 뒤엣것이 터져도 앞엣것이 남는다.
    # 세운 좌표 하나 + 민 좌표 하나라 둘이다.
    assert uow.joined == 2


def test_when_the_history_fails_neither_the_ledger_nor_the_schedule_remains():
    """**이 자리의 요점이다.** 이력이 저장 안 되면 `comfort_feedback` 도 시간표도 안 남는다.

    남으면 그 존은 "조정된 시간표 + 그 조정을 모르는 이력" 이 되어 되돌리기가 그 앞 묶음을
    물고, `comfort_feedback` 에는 "눌렀다" 만 남아 다음 사람이 그 행을 조정된 것으로
    읽는다. 셋이 한 경계 안이라는 문장이 초록에 걸리는 자리가 여기다 — `record` 가 블록
    밖으로 나가면 앞선 둘이 되감기지 않아 이 테스트가 빨개진다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    before = list(schedules.schedules)
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(ExplodingChangeRepository.Boom):
        usecase(repository, _known_zone(), schedules, ExplodingChangeRepository(), uow).execute(
            session(), FeedbackType.STEP_DOWN, ZONE_ID
        )

    assert uow.rolled_back == 1
    assert repository.recorded is None, "이력이 못 저장됐는데 원장에 누름만 남았다"
    assert schedules.writes == [], "이력이 못 저장됐는데 시간표만 조정돼 남았다"
    assert schedules.schedules == before


def test_pressing_in_an_off_run_is_accepted_and_says_so():
    """꺼진 구간에서 누른 것은 **접수되고, 조정하지 못했다고 응답이 말한다.**

    조용히 삼키면 화면은 성공만 보고 아무 말도 못 한다 — 그것이 1차 파일럿 불만 #4
    (*"눌러도 안 올라간다"*)가 났던 모양 그대로다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules(open_c=None))
    changes = FakeZoneScheduleChangeRepository()

    result = usecase(repository, _known_zone(), schedules, changes).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.outcome == "OFF_RUN"
    assert result.schedule.setpoint_c is None
    assert result.schedule.group_id is None
    # 민 것이 없으니 효력을 잃을 때도, 그 사이에 끊길 구간도 없다.
    assert result.schedule.effective_until is None
    assert result.schedule.interrupted_by_off_run is False
    # 접수는 그대로 간다 — 거절이 아니다.
    assert repository.recorded.zone_id == ZONE_ID
    assert schedules.writes == []
    assert changes.recorded == []


def test_pressing_after_closing_time_plants_nothing():
    """영업이 끝난 시각의 누름은 **시간표를 한 톨도 안 건드린다.**

    여기서 전환점을 세우면 꺼져 있어야 할 21시에 에어컨이 켜진다 — 그래서 *"지금 꺼진
    구간인가"* 를 세우기보다 **먼저** 판정한다. 20:00 끄기 뒤라 지배 전환점이 끄기다.
    """
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository()
    # UTC 12:00 = KST 21:00 — 같은 날이라 요일은 그대로다.
    closed_at = READ_AT.replace(hour=12)

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes, now=closed_at).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID
    )

    assert result.schedule.outcome == "OFF_RUN"
    assert schedules.writes == []
    assert changes.recorded == []


def test_a_zone_with_no_schedule_at_all_is_an_off_run():
    """전환점이 하나도 없는 존도 꺼진 구간이다 — 각 요일은 00:00 에 꺼진 상태로 시작한다."""
    result = usecase(FakeFeedbackRepository(), _known_zone(), FakeZoneScheduleRepository()).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID
    )

    assert result.schedule.outcome == "OFF_RUN"


# ---------------------------------------------------------------------------
# RULE_RUN — S4 C6: 규칙 구간에서 누르면 접수만 하고 규칙 값은 안 건드린다(9/18 회의)
# ---------------------------------------------------------------------------


def test_규칙_구간에서_누르면_RULE_RUN이고_시간표를_안_건드린다():
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(
        [
            _rule_switch(OPEN_AT, SAMPLE_RULE),
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(20, 0), setpoint_c=None),
        ]
    )
    changes = FakeZoneScheduleChangeRepository()

    result = usecase(repository, _known_zone(), schedules, changes).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.outcome == "RULE_RUN"
    assert result.schedule.setpoint_c is None
    assert result.schedule.group_id is None
    assert result.schedule.effective_until is None
    assert result.schedule.interrupted_by_off_run is False
    assert result.schedule.stopped_by_rule is False
    # 접수는 그대로 간다 — OFF_RUN 과 같은 원칙이다.
    assert repository.recorded.zone_id == ZONE_ID
    # 규칙 값은 건드리지 않는다 — 시간표에도 이력에도 아무 행이 안 남는다.
    assert schedules.writes == []
    assert changes.recorded == []


def test_규칙_전환점을_만나면_민_구간이_거기서_끊기고_stopped_by_rule이_참이다():
    """정본 문서 §2 #4 — 뒤쪽 전환점을 밀다가 규칙 전환점을 만나면 거기서 멈춘다.

    07:00 SETPOINT · 12:00 누름(`PRESS_AT`) · 14:30 RULE · 16:00 SETPOINT · 20:00 OFF.
    옛 구현은 `later` 를 `kind is SETPOINT` 로만 걸러 14:30 규칙 전환점을 건너뛰고 그 뒤의
    16:00 까지 밀었다 — **규칙 구간을 실제로 덮어쓰면서도** 접수증은 "20시까지 안 끊기고
    간다"(`effective_until=20:00`, `interrupted_by_off_run=False`)고 말했다. 규칙 전환점을
    `last_at`(16:00) **뒤**에 두는 배치(옛 회귀 테스트)로는 이 결함이 안 갈린다 — 그 배치는
    고친 코드와 안 고친 코드가 우연히 같은 답(16:00)을 내기 때문이다. 이 배치는 규칙을
    `last_at` **앞**(14:30 < 16:00)에 두어, 밀 것이 남아 있는데도 멈추는지를 실제로 잰다.
    """
    schedules = FakeZoneScheduleRepository(
        [
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=OPEN_AT, setpoint_c=23),
            _rule_switch(time(14, 30), SAMPLE_RULE),
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(16, 0), setpoint_c=23),
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(20, 0), setpoint_c=None),
        ]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.outcome == "APPLIED"
    assert result.schedule.effective_until == time(14, 30), "16:00·20:00 까지 밀면 규칙 구간을 덮어쓴 것이다"
    assert result.schedule.interrupted_by_off_run is False, "규칙에서 멈춘 것은 꺼짐이 아니다"
    assert result.schedule.stopped_by_rule is True
    # 14:30 규칙과 그 뒤(16:00·20:00)는 손대지 않는다 — 누른 좌표 하나만 새로 선다.
    assert schedules.writes == [("create", (TODAY, PRESS_AT))]
    moved = {(s.iso_weekday, s.at): s.setpoint_c for s in schedules.schedules}
    assert moved[(TODAY, time(16, 0))] == 23, "규칙 뒤의 16:00 설정 온도는 밀리면 안 된다"


def test_규칙_전환점이_없으면_stopped_by_rule은_거짓이다():
    """꺼짐만 끼는 옛 경로는 `stopped_by_rule` 이 안 켜진다 — 새 칸이 기존 동작을 안 건드린다."""
    schedules = FakeZoneScheduleRepository(_weekday_schedules())

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.effective_until == time(20, 0)
    assert result.schedule.interrupted_by_off_run is True
    assert result.schedule.stopped_by_rule is False


def test_규칙_경계_앞의_꺼짐은_last_at_뒤에_있어도_interrupted_by_off_run이_참이다():
    """S5 검수 1번 — `last_at` 과 규칙 전환점 사이의 꺼짐이 감춰지던 결함.

    07:00 SETPOINT 23 · 12:00 누름 · 14:30 OFF · 16:00 RULE · 20:00 SETPOINT. 이 배치에서
    밀 수 있는 설정 온도 전환점이 하나도 없어(14:30 은 OFF, 16:00 은 RULE 이라 그 앞에서
    멈춘다) `last_at` 이 누른 시각(12:00) 자체로 고정된다. 옛 구현은 `switch.at < last_at`
    으로만 꺼짐을 셌으므로 14:30(> 12:00) 이 범위 밖으로 빠져 `interrupted_by_off_run` 이
    거짓으로 나갔다 — 그런데 접수증은 `effective_until=16:00` 이라 "12시부터 16시까지 한
    덩어리로 유효" 라고 말한다. 실제로는 12:00~14:30 만 조정이 살아 있고 14:30~16:00 은
    꺼져 있으므로, 그 90분이 접수증에서 통째로 감춰지는 것이 이 결함이다.

    올바른 기준은 접수증이 말하는 유효 구간(`effective_until`, 규칙 경계 포함) 안에 꺼짐이
    있는지다 — `last_at` 이 아니라.
    """
    schedules = FakeZoneScheduleRepository(
        [
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=OPEN_AT, setpoint_c=23),
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(14, 30), setpoint_c=None),
            _rule_switch(time(16, 0), SAMPLE_RULE),
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(20, 0), setpoint_c=24),
        ]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.outcome == "APPLIED"
    assert result.schedule.effective_until == time(16, 0)
    assert result.schedule.interrupted_by_off_run is True, "14:30~16:00 이 꺼진 채로 감춰졌다"
    assert result.schedule.stopped_by_rule is True


def test_규칙_구간_피드백은_앱_문구와_같은_뜻의_outcome을_낸다():
    """문서 §2 #4 — `outcome` 문자열 자체가 앱이 읽는 계약이다."""
    schedules = FakeZoneScheduleRepository([_rule_switch(OPEN_AT, SAMPLE_RULE)])

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID
    )

    assert result.schedule.outcome == "RULE_RUN"


def test_락_안에서_규칙으로_바뀌면_사실에_맞는_문구로_거절한다():
    """계획할 때는 설정 온도였는데, 락을 잡아 보니 그 사이 규칙으로 바뀌었다.

    옛 문구("이 구간이 꺼져")는 이 경우에 거짓말이다 — 규칙 구간은 꺼진 게 아니다.
    """
    repository = FakeFeedbackRepository()
    schedules = LockObservingScheduleRepository(_weekday_schedules())
    schedules.on_lock = _become_rule(schedules, at=OPEN_AT)
    changes = FakeZoneScheduleChangeRepository()
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, changes, uow).execute(
            session(), FeedbackType.STEP_DOWN, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED
    assert "규칙" in exc_info.value.detail
    assert "꺼져" not in exc_info.value.detail
    assert schedules.writes == []
    assert changes.recorded == []


@pytest.mark.parametrize(
    ("feedback_type", "edge_c", "expected_code"),
    [
        (FeedbackType.STEP_DOWN, 18, ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED),
        (FeedbackType.STEP_UP, 30, ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED),
    ],
)
def test_the_hard_limit_refuses_before_anything_is_written(feedback_type, edge_c, expected_code):
    """한 편집 더 가면 안전 범위 밖 — 409 이고 **`comfort_feedback` 에도 아무것도 안 남는다.**

    남기면 조정하지도 못한 누름이 그 표에 섞여, 나중에 "눌렀는데 왜 안 바뀌었지" 를 되짚는
    사람이 그 행을 조정된 것으로 읽는다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules(open_c=edge_c))
    changes = FakeZoneScheduleChangeRepository()
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, changes, uow).execute(session(), feedback_type, ZONE_ID)

    assert exc_info.value.error_code is expected_code
    assert repository.recorded is None
    assert schedules.writes == []
    assert changes.recorded == []
    # 경계는 열렸다 — 이 판정은 존 락 뒤라야 뜻이 서고, 락은 조정 슬롯이 잡는다. 남는 것이
    # 없다는 보장을 지는 것은 순서가 아니라 **되감기**다.
    assert (uow.entered, uow.committed, uow.rolled_back) == (1, 0, 1)


def test_one_switch_out_of_range_refuses_the_whole_press_and_says_which():
    """**하나라도 안전 범위 밖이면 전부 거절**이고, 그 좌표가 거절 사유에 실린다.

    누른 자리는 멀쩡한데 그날 뒤쪽 30℃ 전환점 하나가 막는 모양이다. 어느 좌표가 막았는지를
    안 실으면 사장님은 *"올리기가 왜 안 되지"* 앞에서 답을 못 얻는다. 그리고 앞서 세운
    전환점도 남으면 안 된다 — 한 번 누름은 전부 아니면 전무다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(
        [
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=OPEN_AT, setpoint_c=23),
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=LATER_AT, setpoint_c=30),
        ]
    )
    changes = FakeZoneScheduleChangeRepository()
    uow = RewindingUnitOfWork(repository, schedules, changes)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, changes, uow).execute(
            session(), FeedbackType.STEP_UP, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED
    assert str(LATER_AT) in (exc_info.value.detail or ""), "막은 좌표가 거절 사유에 없다"
    assert repository.recorded is None
    assert schedules.writes == [], "막힌 누름이 앞쪽 전환점을 남겼다"
    assert changes.recorded == []
    assert (uow.entered, uow.committed, uow.rolled_back) == (1, 0, 1)


def test_a_second_press_within_the_cooldown_is_refused_and_nothing_remains():
    """연타는 429 다 — 에어컨이 반응하기도 전에 여러 칸이 조정되는 것을 막는다.

    거절이 트랜잭션 **안**에서 나므로 `comfort_feedback` 한 행이 들어갔다가 되감긴다. 밖에서
    아무것도 안 남는다는 계약은 그대로이고, 그 보장을 지는 자리만 순서에서 되감기로 옮겼다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository([_change(READ_AT - timedelta(seconds=60))])
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, changes, uow).execute(
            session(), FeedbackType.STEP_DOWN, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_COOLDOWN
    assert repository.recorded is None
    assert schedules.writes == []
    assert (uow.entered, uow.committed, uow.rolled_back) == (1, 0, 1)


def test_an_operator_edit_does_not_start_the_cooldown():
    """**운영자가 고친 직후의 누름은 통과한다.** 사장님은 누른 적이 없다.

    쿨다운이 막는 것은 *"설정을 1℃ 옮긴 결과가 실내에 나타나기 전의 재조작"*
    (`ZoneScheduleFeedbackService` 모듈 docstring)이고, 사장님이 안 누른 편집에는 그 근거가
    없다. 설치 기사가 현장에서 시간표를 손보는 동안 사장님이 더워서 누르면 바로 이
    자리이고, 하필 온보딩 때다.
    """
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository(
        [_change(READ_AT - timedelta(seconds=7), cause=ScheduleChangeCause.OPERATOR)]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.outcome == "APPLIED"


def test_an_owner_edit_does_not_start_the_cooldown():
    """점주가 편집 창구로 직접 고친 것도 안 센다 — 누른 것이 아니라 **고친** 것이다.

    편집은 사장님이 값을 직접 정한 것이라 *"효과를 못 보고 또 누른다"* 가 성립하지 않는다.
    같은 근거로 이관(`MIGRATION`)도 안 센다.
    """
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository(
        [_change(READ_AT - timedelta(seconds=7), cause=ScheduleChangeCause.OWNER)]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.outcome == "APPLIED"


def test_an_expansion_starts_the_cooldown_too():
    """확장으로 함께 밀린 것도 센다 — 그것도 사장님의 승인이 민 값이다."""
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository(
        [_change(READ_AT - timedelta(seconds=60), cause=ScheduleChangeCause.FEEDBACK_EXPAND)]
    )

    with pytest.raises(AppException) as exc_info:
        usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
            session(), FeedbackType.STEP_DOWN, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_COOLDOWN


def test_피드백_뒤에_운영자_편집이_끼어도_그_피드백이_쿨다운을_건다():
    """**마지막 묶음 하나만 보면 이 자리가 샌다.**

    14:00 피드백 · 14:03 운영자 편집 · 14:05 피드백 이면, 마지막 묶음은 운영자 것이라
    거기서 피드백을 거르면 빈손이 되어 쿨다운이 풀린다 — 5분밖에 안 지났는데 통과한다.
    재료를 묶음이 아니라 **피드백 계열의 마지막 시각**으로 직접 묻는 이유가 이것이다.
    """
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository(
        [
            _change(READ_AT - timedelta(minutes=5)),
            _change(READ_AT - timedelta(minutes=2), cause=ScheduleChangeCause.OPERATOR),
        ]
    )

    with pytest.raises(AppException) as exc_info:
        usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
            session(), FeedbackType.STEP_DOWN, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_COOLDOWN


def test_a_press_after_the_cooldown_moves_again():
    """기다림이 지났으면 다시 조정한다 — 쿨다운이 존을 영구히 잠그지 않는다."""
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository([_change(READ_AT - timedelta(hours=2))])

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert result.schedule.outcome == "APPLIED"


# ────────────────────────────────────────────────────────────────────────────
# 판정이 존 락 안이다 — 락 앞에서 읽은 값 위에 서지 않는다
# ────────────────────────────────────────────────────────────────────────────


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


def _operator_edit(schedules: FakeZoneScheduleRepository, *, at: time, setpoint_c: int | None):
    """존 락을 잡는 순간 이미 끝나 있는 운영자 저장 — 대역의 손잡이 하나."""

    def edit() -> None:
        for index, schedule in enumerate(schedules.schedules):
            if (schedule.iso_weekday, schedule.at) == (TODAY, at):
                schedules.schedules[index] = _with(schedule, setpoint_c=setpoint_c)
                return
        raise AssertionError("고칠 전환점이 없다 — 세상이 시험이 세운 모양과 다르다")

    return edit


def _become_rule(schedules: FakeZoneScheduleRepository, *, at: time):
    """존 락을 잡는 순간, 그 좌표가 규칙 구간으로 바뀌어 있는 운영자 저장(S4 C6)."""

    def edit() -> None:
        for index, schedule in enumerate(schedules.schedules):
            if (schedule.iso_weekday, schedule.at) == (TODAY, at):
                schedules.schedules[index] = _with(schedule, setpoint_c=None, rule=SAMPLE_RULE)
                return
        raise AssertionError("고칠 전환점이 없다 — 세상이 시험이 세운 모양과 다르다")

    return edit


def test_세우는_값도_락이_잡은_값에서_한_걸음이다():
    """**±1℃ 는 락 안의 진짜 값 기준이다** — 밖에서 계산한 절대값이 아니다.

    손님이 23 을 읽고 누르는 사이에 운영자가 지금 구간을 27 로 고쳤다. 계획할 때 읽은 값으로
    세우면 새 전환점이 22 로 서고, 운영자의 27 이 −5℃ 걸음으로 조용히 사라진다. 그러면
    *"반대로 누르면 원위치"* 라는 ±1℃ 대칭이 깨지고, 일일 상한을 뺀 근거의 한 축이 함께
    무너진다(`zone_schedule_feedback_service` 모듈 docstring).

    **세우는 갈래가 특히 이 자리다** — 재료가 이 요청이 잠그는 행이 아니라 **앞선 전환점**에
    있어서, 락 안에서 다시 읽지 않으면 그 값을 영영 못 본다.
    """
    schedules = LockObservingScheduleRepository(_weekday_schedules())
    schedules.on_lock = _operator_edit(schedules, at=OPEN_AT, setpoint_c=27)
    changes = FakeZoneScheduleChangeRepository()

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    moved = {(s.iso_weekday, s.at): s.setpoint_c for s in schedules.schedules}
    assert moved[(TODAY, PRESS_AT)] == 26, "락 앞에서 읽은 값으로 전환점을 세웠다"
    # 응답도 저장된 값을 말한다 — 계산한 값을 실으면 화면과 표가 갈린다.
    assert result.schedule.setpoint_c == 26
    planted = changes.recorded[0]
    # 이력의 조정 전 값도 같은 자리에서 온다 — 27 이 아니라 23 이 실리면 확장이 사장님이
    # 본 적 없는 값을 기준으로 형제를 고른다.
    assert (planted.before_c, planted.after_c) == (27, 26)


def test_락_안의_값이_꺼져_있으면_조정하지_않고_접는다():
    """고를 때는 켜져 있었는데 락을 잡아 보니 꺼져 있다 — 조정할 값이 없다.

    그대로 밀면 `None` 에 ±1℃ 를 하려다 터지거나, 밖에서 계산한 값이 *"안 켜는 시간대"* 에
    온도를 세운다. 409 로 접고 아무것도 안 남긴다 — 운영자가 되켜면 같은 요청이 그대로
    성공하므로 값이 잘못된 것(400)이 아니다.
    """
    repository = FakeFeedbackRepository()
    schedules = LockObservingScheduleRepository(_weekday_schedules())
    # 락을 잡는 순간, 지금 구간을 열던 전환점이 꺼졌다.
    schedules.on_lock = _operator_edit(schedules, at=OPEN_AT, setpoint_c=None)
    changes = FakeZoneScheduleChangeRepository()
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, changes, uow).execute(
            session(), FeedbackType.STEP_DOWN, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED
    assert repository.recorded is None
    assert schedules.writes == []
    assert changes.recorded == []


def test_쿨다운은_락을_잡은_뒤에_잰다():
    """**연타를 막는 자리가 락 뒤다.** 락 앞에서 재면 거의 동시에 누른 둘이 다 통과한다.

    같은 존에 손님 둘이 거의 동시에 누르면, 락 앞 판정은 **둘 다** 빈 이력을 읽고 지나간다 —
    락은 쓰기만 줄 세우므로 뒤엣것도 저장되어 10분 안에 ±2℃ 가 먹는다. 이 대역은 그 사이를
    세운다: 락을 잡는 순간 앞 손님의 조정이 이미 커밋돼 있다.
    """
    repository = FakeFeedbackRepository()
    schedules = LockObservingScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository()
    # 락을 잡는 순간, 앞 손님의 조정이 방금 커밋됐다.
    schedules.on_lock = lambda: changes.history.append(_change(READ_AT - timedelta(seconds=60)))
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, changes, uow).execute(
            session(), FeedbackType.STEP_DOWN, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_COOLDOWN
    assert repository.recorded is None, "연타가 원장에 남았다"
    assert schedules.writes == [], "연타가 시간표를 조정했다"
    assert changes.recorded == []


def test_쿨다운_판정이_존_락_뒤에_한_번만_온다():
    """차례를 그대로 못박는다 — 값이 같아 초록인 경로에서도 자리가 지켜지게.

    락(쓰기 슬롯의 첫 단계) → 쿨다운 판정 → 이력 저장, 그리고 뒤 좌표는 락과 이력뿐이다.
    판정을 `with` 앞으로 도로 빼면 첫 두 항목이 뒤집히고, 좌표마다 재면 넷째 자리에 판정이
    끼어든다 — 그때 읽히는 이력은 **이 요청이 방금 남긴 줄**이라 자기 누름이 연타로 거절된다.
    """
    events: list[str] = []
    schedules = LockObservingScheduleRepository(_weekday_schedules(), on_lock=lambda: events.append("존 락"))
    changes = OrderRecordingChangeRepository(events)

    usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
        session(), FeedbackType.STEP_DOWN, ZONE_ID
    )

    assert events == ["존 락", "쿨다운 판정", "이력 저장", "존 락", "이력 저장"]


def test_without_a_zone_the_schedule_is_never_read():
    """존을 안 보내면 시간표를 **묻지도 않는다** — 오늘의 정상 경로가 그대로 남는다."""

    class ExplodingSchedules(FakeZoneScheduleRepository):
        def find_all(self, *, store_id: UUID, zone_id: UUID):
            raise AssertionError("존이 없으면 시간표를 읽을 이유가 없다")

    result = usecase(FakeFeedbackRepository(), schedules=ExplodingSchedules()).execute(
        session(), FeedbackType.STEP_DOWN
    )

    assert result.schedule is None


def test_a_zone_that_vanished_mid_flight_refuses_and_takes_the_ledger_row_with_it():
    """경계 확인과 조정 사이에 존이 사라지면 400 이고, **앞서 저장한 `comfort_feedback` 행도 안 남는다.**

    `comfort_feedback` 행은 시간표 UPDATE 보다 먼저 쓰인다 — 그것이 살아남으면 조정하지도
    못한 누름이 섞인다. 부재를 값(`None`)으로 받는 것이 이 경로이고, 그 값을 성공으로 읽으면
    *"조정했다"* 가 거짓이 된다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules(), vanished=True)
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, uow=uow).execute(
            session(), FeedbackType.STEP_DOWN, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_NOT_IN_STORE
    assert uow.rolled_back == 1
    assert repository.recorded is None


# ────────────────────────────────────────────────────────────────────────────
# 유지 시간 — 누른 시각부터 N분만 조정하고 그 끝에서 원래 값으로 돌아온다
# ────────────────────────────────────────────────────────────────────────────


def _kst(hour: int, minute: int = 0) -> datetime:
    """`TODAY` 의 KST 벽시계 시각을 창구 시계가 주는 UTC 로."""
    local = datetime(2026, 6, 7, hour, minute, tzinfo=timezone(timedelta(hours=9)))
    return local.astimezone(timezone.utc)


def _sp(at: time, setpoint_c: int | None) -> ZoneSchedule:
    return ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=TODAY, at=at, setpoint_c=setpoint_c)


def _table(schedules: FakeZoneScheduleRepository) -> dict[time, int | None]:
    return {
        s.at: s.setpoint_c for s in sorted(schedules.schedules, key=lambda s: s.at) if s.iso_weekday == TODAY
    }


def test_유지_시간이면_누른_시각과_그_끝에_전환점이_둘_선다():
    """12:00 +1·60분 — 12:00 에 25, 13:00 에 원래 값 24 로 돌아온다. 18:00 은 그대로다."""
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24), _sp(time(18, 0), 22)])

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert _table(schedules) == {OPEN_AT: 24, PRESS_AT: 25, time(13, 0): 24, time(18, 0): 22}
    assert schedules.writes == [("create", (TODAY, PRESS_AT)), ("create", (TODAY, time(13, 0)))]
    assert result.schedule.outcome == "APPLIED"
    assert result.schedule.setpoint_c == 25
    assert result.schedule.effective_until == time(13, 0)
    assert (result.schedule.interrupted_by_off_run, result.schedule.stopped_by_rule) == (False, False)


def test_창_안의_설정_온도는_같이_밀고_복귀_값은_그_전환점의_원래_값이다():
    """12:40 의 23 은 24 로 밀리고, 13:00 복귀 값은 밀리기 **전** 23 이다.

    밀기 뒤에 복귀 값을 읽으면 이미 한 걸음 옮긴 24 를 읽어 복귀가 안 된다.
    """
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24), _sp(time(12, 40), 23), _sp(time(18, 0), 22)])

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert _table(schedules) == {
        OPEN_AT: 24,
        PRESS_AT: 25,
        time(12, 40): 24,
        time(13, 0): 23,
        time(18, 0): 22,
    }
    assert schedules.writes == [
        ("create", (TODAY, PRESS_AT)),
        ("update", (TODAY, time(12, 40))),
        ("create", (TODAY, time(13, 0))),
    ]
    assert result.schedule.effective_until == time(13, 0)


def test_창_안의_규칙_전환점에서_멈추고_복귀가_없다():
    """12:30 규칙 — 거기서 멈춘다. 규칙 뒤 18:00 도, 복귀 전환점도 없다."""
    schedules = FakeZoneScheduleRepository(
        [_sp(OPEN_AT, 24), _rule_switch(time(12, 30), SAMPLE_RULE), _sp(time(18, 0), 22)]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert schedules.writes == [("create", (TODAY, PRESS_AT))]
    assert _table(schedules)[time(18, 0)] == 22
    assert result.schedule.stopped_by_rule is True
    assert result.schedule.effective_until == time(12, 30)


def test_창_끝이_원래_꺼져_있으면_복귀가_없다():
    """12:30 끄기 — 13:00 은 원래 꺼져 있던 자리라 켜면 안 된다.

    조정은 그 끄기에서 닫히고 다시 안 이어진다 — 끝은 12:30 이고, 그 끄기는 끝 자체라
    끼어 있다고 세지 않는다(유지 시간 없는 경로와 같은 뜻).
    """
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24), _sp(time(12, 30), None), _sp(time(18, 0), 22)])

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert schedules.writes == [("create", (TODAY, PRESS_AT))]
    assert result.schedule.interrupted_by_off_run is False
    assert result.schedule.effective_until == time(12, 30)


def test_민_설정_온도_뒤에_꺼지면_그_끄기에서_닫힌다():
    """12:20 을 밀고 12:40 에 꺼진다 — 끝은 12:40, 복귀는 없다."""
    schedules = FakeZoneScheduleRepository(
        [_sp(OPEN_AT, 24), _sp(time(12, 20), 23), _sp(time(12, 40), None), _sp(time(18, 0), 22)]
    )

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert schedules.writes == [("create", (TODAY, PRESS_AT)), ("update", (TODAY, time(12, 20)))]
    assert result.schedule.effective_until == time(12, 40)
    assert result.schedule.interrupted_by_off_run is False


def test_창_끝에_이미_전환점이_있으면_복귀를_안_세우고_그것도_안_민다():
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24), _sp(time(13, 0), 22)])

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert schedules.writes == [("create", (TODAY, PRESS_AT))]
    assert _table(schedules) == {OPEN_AT: 24, PRESS_AT: 25, time(13, 0): 22}
    assert result.schedule.effective_until == time(13, 0)


def test_창이_자정을_넘기면_유지_시간이_없을_때와_같다():
    """23:30 +1·60분 — 창이 곧 "그날 끝까지" 라 기존 경로와 결과가 한 글자도 안 다르다."""

    def press(hold_minutes):
        schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24), _sp(time(23, 45), 22)])
        changes = FakeZoneScheduleChangeRepository()
        result = usecase(
            FakeFeedbackRepository(), _known_zone(), schedules, changes, now=_kst(23, 30)
        ).execute(session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=hold_minutes)
        return result.schedule.model_dump(exclude={"group_id"}), _table(schedules), schedules.writes

    held = press(60)

    assert held == press(None)
    assert held[1] == {OPEN_AT: 24, time(23, 30): 25, time(23, 45): 23}


def test_누른_시각에_전환점이_있으면_고치고_복귀는_그_원래_값이다():
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24), _sp(PRESS_AT, 25), _sp(time(18, 0), 22)])

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert schedules.writes == [("update", (TODAY, PRESS_AT)), ("create", (TODAY, time(13, 0)))]
    assert _table(schedules) == {OPEN_AT: 24, PRESS_AT: 26, time(13, 0): 25, time(18, 0): 22}
    assert result.schedule.setpoint_c == 26


def test_창_안에서_또_누르면_두_창이_겹친_자리만_두_걸음이다():
    """14:00 +1·60분 뒤 쿨다운이 지난 14:10 +1·60분.

    14:00 25 · 14:10 26 · 14:40 25 · 15:00 24 · 15:10 23 — 겹친 14:10~15:00 은 +2, 둘째 창만
    닿는 15:00~15:10 은 +1 이다.
    """
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24), _sp(time(14, 40), 23), _sp(time(18, 0), 22)])
    first = FakeZoneScheduleChangeRepository()
    usecase(FakeFeedbackRepository(), _known_zone(), schedules, first, now=_kst(14, 0)).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )
    # 둘째 누름의 쿨다운 판정이 첫 누름의 이력을 본다 — 정확히 10분 뒤라 통과한다.
    second = FakeZoneScheduleChangeRepository(first.recorded)

    usecase(FakeFeedbackRepository(), _known_zone(), schedules, second, now=_kst(14, 10)).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert _table(schedules) == {
        OPEN_AT: 24,
        time(14, 0): 25,
        time(14, 10): 26,
        time(14, 40): 25,
        time(15, 0): 24,
        time(15, 10): 23,
        time(18, 0): 22,
    }


def test_복귀_전환점도_같은_묶음의_피드백_이력으로_남는다():
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24), _sp(time(12, 40), 23), _sp(time(18, 0), 22)])
    changes = FakeZoneScheduleChangeRepository()

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert [change.after_at for change in changes.recorded] == [PRESS_AT, time(12, 40), time(13, 0)]
    assert {change.group_id for change in changes.recorded} == {result.schedule.group_id}
    assert {change.cause for change in changes.recorded} == {ScheduleChangeCause.FEEDBACK}
    restore = changes.recorded[-1]
    assert restore.kind is ScheduleChangeKind.CREATED
    # 조정 전 값은 세우는 순간 그 시각을 지배하던 값(12:40 이 밀린 24), 조정 후는 복귀 값 23.
    assert (restore.before_c, restore.after_c) == (24, 23)


def test_락을_잡는_사이에_창_끝이_꺼지면_복귀를_안_세운다():
    """고를 때는 13:00 이 07:00 의 24 였는데, 락을 잡아 보니 12:50 끄기가 섰다."""
    schedules = LockObservingScheduleRepository([_sp(OPEN_AT, 24), _sp(time(18, 0), 22)])

    def insert_off() -> None:
        if all(s.at != time(12, 50) for s in schedules.schedules):
            schedules.schedules.append(_sp(time(12, 50), None))

    schedules.on_lock = insert_off

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert schedules.writes == [("create", (TODAY, PRESS_AT))]
    assert time(13, 0) not in _table(schedules)
    assert result.schedule.outcome == "APPLIED"


def test_락을_잡는_사이에_창_끝이_차면_복귀만_건너뛰고_나머지는_남긴다():
    """고를 때는 13:00 이 비어 있었는데, 락을 잡아 보니 13:00 21 이 섰다.

    창 끝에 이미 전환점이 있으면 그것이 곧 복귀다 — 누름 전체를 되감지 않는다.
    """
    repository = FakeFeedbackRepository()
    schedules = LockObservingScheduleRepository([_sp(OPEN_AT, 24), _sp(time(18, 0), 22)])
    changes = FakeZoneScheduleChangeRepository()

    def occupy() -> None:
        if all(s.at != time(13, 0) for s in schedules.schedules):
            schedules.schedules.append(_sp(time(13, 0), 21))

    schedules.on_lock = occupy
    uow = RewindingUnitOfWork(repository, schedules, changes)

    result = usecase(repository, _known_zone(), schedules, changes, uow).execute(
        session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60
    )

    assert schedules.writes == [("create", (TODAY, PRESS_AT))]
    assert _table(schedules) == {OPEN_AT: 24, PRESS_AT: 25, time(13, 0): 21, time(18, 0): 22}
    assert repository.recorded is not None
    assert [change.after_at for change in changes.recorded] == [PRESS_AT]
    assert uow.rolled_back == 0
    assert result.schedule.outcome == "APPLIED"
    assert result.schedule.effective_until == time(13, 0)


@pytest.mark.parametrize("hold_minutes", [0, 7, 125])
def test_한도_밖_유지_시간은_아무것도_안_쓰고_400이다(hold_minutes):
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24)])

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules).execute(
            session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=hold_minutes
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_INVALID
    assert repository.recorded is None
    assert schedules.writes == []


@pytest.mark.parametrize(
    ("switches", "zone_id"),
    [
        pytest.param([_sp(OPEN_AT, None)], ZONE_ID, id="OFF_RUN"),
        pytest.param([_rule_switch(OPEN_AT, SAMPLE_RULE)], ZONE_ID, id="RULE_RUN"),
        pytest.param([_sp(OPEN_AT, 24)], None, id="zone_id 없음"),
    ],
)
def test_한도_밖_유지_시간은_구간과_무관하게_400이다(switches, zone_id):
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(switches)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules).execute(
            session(), FeedbackType.STEP_UP, zone_id, hold_minutes=7
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_INVALID
    assert repository.recorded is None
    assert schedules.writes == []


def test_유지_시간이_감사_로그에_실린다(caplog):
    schedules = FakeZoneScheduleRepository([_sp(OPEN_AT, 24)])

    with caplog.at_level("INFO"):
        usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
            session(), FeedbackType.STEP_UP, ZONE_ID, hold_minutes=30
        )

    payloads = [
        r._obs["payload"] for r in caplog.records if getattr(r, "_obs", {}).get("event") == "mobile_feedback"
    ]
    assert payloads[0]["hold_minutes"] == 30
