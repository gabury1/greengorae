"""`CreateFeedbackUsecase` — 접수 한 건이 세션 아래로 들어가고, 그 뜻대로 시간표가 조정된다.

어휘 매핑은 여기서 안 잰다 — 그건 `FeedbackType` 이 지므로 `test_feedback_type.py` 자리다.
조정 폭·가드의 경계도 여기가 아니다(`test_feedback_adjust_service.py` ·
`test_feedback_guard_service.py`). 여기가 지키는 것은 **무엇이 저장되고 무엇이 밖으로
나가는가** 둘이고, 2026-08-14 로 셋째가 붙었다: **존 귀속이 매장 경계를 넘지 못한다**
(`zone_id` 는 선택이지만, 오면 세션의 매장 것이어야 한다).

넷째가 이 판에서 붙는다 — **누른 것이 시간표를 조정한다.** 그 경로에서 이 파일이 못박는
것은 셋이다: 조정된 값과 이력이 짝을 이루는가 · **꺼진 구간을 조용히 삼키지 않는가** ·
거절(하드리밋 409 · 쿨다운 429)이 `comfort_feedback` 까지 되돌리는가. 마지막 것이 특히
이 자리다: `comfort_feedback` 에 남은 누름은 다음 쿨다운 판정의 입력이 아니지만, 조정도
못한 채 남은 행은 사람이 그 표를 읽을 때 "눌렀는데 왜 안 조정됐지"를 되짚을 근거를
흐린다.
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
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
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
    """시간표 포트 대역 — 전량 조회와 통짜 교체 둘만. 유즈케이스가 그 둘만 부른다.

    `replace_all` 이 **받은 목록을 그대로 되돌려주는** 것은 실물 계약과 같다(RETURNING 행으로
    재구성한 것이라 값이 같다). 존이 사라진 경우를 흉내 내려면 `vanished=True` 를 세운다 —
    그때 실물은 아무것도 지우지 않고 아무것도 넣지 않은 채 빈 목록을 준다.
    """

    def __init__(self, schedules: list[ZoneSchedule] | None = None, *, vanished: bool = False):
        self.schedules = list(schedules or [])
        self.vanished = vanished
        self.replaced: list[ZoneSchedule] | None = None

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        return list(self.schedules)

    def replace_all(
        self, *, store_id: UUID, zone_id: UUID, schedules: list[ZoneSchedule]
    ) -> list[ZoneSchedule]:
        if self.vanished:
            return []
        self.replaced = list(schedules)
        self.schedules = list(schedules)
        return list(schedules)


class FakeZoneScheduleChangeRepository:
    """이력 포트 대역 — 남기기와 *"마지막 묶음"* 둘만.

    `find_latest_group` 이 심어 둔 목록을 그대로 주는 것은 쿨다운의 재료를 시험이 손으로
    쥐기 위해서다 — 실물은 그 존의 가장 최근 묶음을 준다.
    """

    def __init__(self, latest: list[ZoneScheduleChange] | None = None):
        self.latest = list(latest or [])
        self.recorded: list[ZoneScheduleChange] = []

    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        self.recorded.extend(changes)
        return list(changes)

    def find_latest_group(self, *, zone_id: UUID) -> list[ZoneScheduleChange]:
        return list(self.latest)


class RewindingUnitOfWork:
    """트랜잭션 경계 대역 — 중첩을 거절하고, 예외로 나가면 **원장·시간표 대역을 되감는다.**

    되감기를 흉내내는 것이 요점이다. 경계가 *열렸는가*(`entered`)만 세는 대역으로는
    *"쓰기가 그 안에 있었는가"* 를 못 잰다 — 이력 `record` 를 `with` 블록 밖으로 빼도
    블록은 여전히 한 번 열리므로 그 대역은 초록으로 남는다. 되감기가 있어야 *"뒤에 오는
    쓰기가 터지면 앞선 쓰기도 사라지는가"* 가 초록에 걸리고, 그것이 곧 한 경계 안이라는
    뜻이다(형제 파일 `test_zone_schedule_usecases.py` 의 `RecordingUnitOfWork` 와 같은 모양).

    대역의 되감기는 실 트랜잭션의 롤백이 아니다 — 그쪽은
    `tests/integration/test_transaction_boundary_db.py` 가 실 DB 로 진다. 여기서 재는 것은
    **쓰기 셋이 같은 블록 안인가**이고, 그 판정에 되감기 대역이 필요할 뿐이다.
    """

    def __init__(self, feedback_repository=None, schedule_repository=None):
        # 거절 경로(하드리밋·쿨다운)는 경계에 닿지도 않으므로 되감을 대역이 없어도 된다.
        self.feedback_repository = feedback_repository
        self.schedule_repository = schedule_repository
        self.depth = 0
        self.entered = 0
        self.committed = 0
        self.rolled_back = 0
        self._feedback_snapshot = None
        self._schedule_snapshot: list[ZoneSchedule] = []
        self._replaced_snapshot: list[ZoneSchedule] | None = None

    def __enter__(self):
        if self.depth:
            raise AssertionError("중첩은 허용하지 않는다")
        self.depth += 1
        self.entered += 1
        if self.feedback_repository is not None:
            self._feedback_snapshot = self.feedback_repository.recorded
        if self.schedule_repository is not None:
            self._schedule_snapshot = list(self.schedule_repository.schedules)
            replaced = self.schedule_repository.replaced
            self._replaced_snapshot = None if replaced is None else list(replaced)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.depth -= 1
        if exc_type is None:
            self.committed += 1
            return
        self.rolled_back += 1
        if self.feedback_repository is not None:
            self.feedback_repository.recorded = self._feedback_snapshot
        if self.schedule_repository is not None:
            self.schedule_repository.schedules = self._schedule_snapshot
            self.schedule_repository.replaced = self._replaced_snapshot
        # 예외를 삼키지 않는다 — None 반환(실물과 같다).

    def defer_constraints(self) -> None:  # pragma: no cover - 이 경로가 안 부른다
        raise AssertionError("피드백 접수는 무결성 검사를 미루지 않는다")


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
) -> CreateFeedbackUsecase:
    schedules = schedules if schedules is not None else FakeZoneScheduleRepository()
    return CreateFeedbackUsecase(
        repository,
        zones or FakeZoneLookup(),
        schedules,
        changes or FakeZoneScheduleChangeRepository(),
        uow or RewindingUnitOfWork(repository, schedules),
        clock=lambda: READ_AT,
    )


def test_feedback_is_recorded_under_the_session_store_and_member():
    """귀속은 **세션에서만** 온다 — 요청이 매장·회원을 실어 보내지 않는다.

    NOTE 이 자리에 그물이 없으면 남의 매장으로 적히는 고장이 안 잡힌다. 같은 종류의 구멍이
    최근 이벤트 조회에 실제로 있었다(2026-08-03: `session.store_id` 를 상수로 바꿔도 초록).
    """
    repository = FakeFeedbackRepository()
    other_store = str(uuid4())

    usecase(repository).execute(session(store_id=other_store), FeedbackType.TOO_HOT)

    assert repository.recorded.store_id == UUID(other_store)
    assert repository.recorded.member_id == UUID(MEMBER_ID)


def test_the_given_vocabulary_is_what_gets_recorded():
    """받은 어휘가 그대로 적힌다 — 유즈케이스가 종류를 다시 고르지 않는다."""
    repository = FakeFeedbackRepository()

    usecase(repository).execute(session(), FeedbackType.PAUSE_AUTOMATION)

    assert repository.recorded.feedback_type is FeedbackType.PAUSE_AUTOMATION


def test_receipt_carries_the_stored_time_not_the_one_we_read():
    """응답 시각은 **저장소가 되읽어 준 값**이다.

    `comfort_feedback.created_at` 은 DB 시계를 유지한다(30분 창 비교·커서 정렬이 그 값을
    쓴다). 우리가 읽은 시각을 응답에 실으면 앱이 보는 시각과 원장이 다른 자리가 생긴다.
    """
    repository = FakeFeedbackRepository()

    result = usecase(repository).execute(session(), FeedbackType.TOO_COLD)

    assert result.created_at == STORED_AT.isoformat()
    assert result.created_at != READ_AT.isoformat()


def test_receipt_carries_the_stored_identifier():
    """접수증의 식별자는 저장된 행의 것이다 — 앱이 이 값으로 되짚는다."""
    repository = FakeFeedbackRepository()

    result = usecase(repository).execute(session(), FeedbackType.TOO_HOT)

    assert result.feedback_id == str(repository.recorded.id)


def test_receipt_does_not_leak_the_entity():
    """접수증은 **좁힌 모양**이다 — 엔티티를 그대로 돌려주면 매장·회원 식별자가 앱으로 샌다.

    NOTE 이것이 실제로 새는 것을 2026-08-03 에 봤다. 라우터의 `response_model` 은 명세용이라
    거르지 않는다(`success()` 가 JSONResponse 를 직접 돌려준다) — 좁히는 책임이 여기 있다.
    """
    result = usecase(FakeFeedbackRepository()).execute(session(), FeedbackType.TOO_HOT)

    assert isinstance(result, FeedbackReceiptResult)
    assert set(result.model_dump()) == {"feedback_id", "created_at", "schedule"}


@pytest.mark.parametrize("field", ["store_id", "member_id"])
def test_broken_session_identifiers_do_not_reach_the_port(field):
    """식별자가 uuid 가 아니면 저장소에 닿기 전에 터진다 — 반쯤 적힌 원장이 안 생긴다."""
    repository = FakeFeedbackRepository()

    with pytest.raises(ValueError):
        usecase(repository).execute(session(**{field: "not-a-uuid"}), FeedbackType.TOO_HOT)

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

    usecase(repository, zones).execute(session(), FeedbackType.TOO_HOT)

    assert repository.recorded.zone_id is None
    # 안 보냈으면 존을 **묻지도 않는다** — 물으면 존 저장소가 없는 배선에서도 도는지가
    # 이 경로의 성질인데, 조회가 끼면 그 성질이 조용히 사라진다.
    assert zones.calls == []


def test_the_given_zone_is_what_gets_recorded():
    """이 매장 존이면 그대로 적힌다 — 유즈케이스가 존을 다시 고르지 않는다."""
    repository = FakeFeedbackRepository()
    zones = FakeZoneLookup({ZONE_ID: UUID(STORE_ID)})

    usecase(repository, zones).execute(session(), FeedbackType.TOO_COLD, ZONE_ID)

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
        usecase(repository, FakeZoneLookup(known_zones)).execute(session(), FeedbackType.TOO_HOT, ZONE_ID)

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_NOT_IN_STORE
    assert repository.recorded is None


# ────────────────────────────────────────────────────────────────────────────
# 시간표 조정 — "덥다·춥다" 가 지금 구간을 한 걸음 조정한다
# ────────────────────────────────────────────────────────────────────────────

# `READ_AT` 을 접은 뒤의 요일이다 — raw UTC 요일이 아니다(둘이 갈리는 자정 근처 시각에서
# 이 구별이 실제로 의미가 생긴다). `to_kst` 를 거쳐야 유즈케이스가 실제로 찾는 좌표와
# 이 픽스처가 같은 것을 가리킨다는 게 보장된다.
TODAY = to_kst(READ_AT).isoweekday()
# 읽는 시각(KST 12:00)을 지배하는 전환점이 07:00 이다. 07:00 앞뒤로 하나씩 더 둬서 "앞선
# 마지막" 이 실제로 골라지는지가 초록에 걸리게 한다 — 하나만 두면 무엇을 골라도 통과한다.
OPEN_AT = time(7, 0)


def _weekday_schedules(open_c: int | None = 23) -> list[ZoneSchedule]:
    """본죽 평일 한 벌 — 07:00 켜기 · 14:30 끄기 · 16:00 켜기 · 20:00 끄기."""
    return [
        ZoneSchedule(zone_id=ZONE_ID, iso_weekday=TODAY, at=OPEN_AT, setpoint_c=open_c),
        ZoneSchedule(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(14, 30), setpoint_c=None),
        ZoneSchedule(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(16, 0), setpoint_c=23),
        ZoneSchedule(zone_id=ZONE_ID, iso_weekday=TODAY, at=time(20, 0), setpoint_c=None),
    ]


def _known_zone() -> FakeZoneLookup:
    return FakeZoneLookup({ZONE_ID: UUID(STORE_ID)})


def _change(created_at: datetime) -> ZoneScheduleChange:
    """쿨다운의 재료 한 줄 — 값은 안 보고 `created_at` 만 본다."""
    return ZoneScheduleChange(
        id=uuid4(),
        group_id=uuid4(),
        store_id=UUID(STORE_ID),
        zone_id=ZONE_ID,
        iso_weekday=TODAY,
        at=OPEN_AT,
        kind=ScheduleChangeKind.UPDATED,
        before_c=24,
        after_c=23,
        cause=ScheduleChangeCause.FEEDBACK,
        created_at=created_at,
    )


@pytest.mark.parametrize(
    ("feedback_type", "expected_c"),
    [(FeedbackType.TOO_HOT, 22), (FeedbackType.TOO_COLD, 24)],
)
def test_a_complaint_moves_the_running_run_by_one_degree(feedback_type, expected_c):
    """덥다는 내리고 춥다는 올린다 — **지금 도는 전환점 하나만** 움직인다.

    형제 전환점(16:00 도 23℃ 다)이 함께 조정되면 그것은 확장이고, 확장은 명시 승인이라
    자동으로 안 번진다. 그 경계가 여기서 지켜진다.
    """
    schedules = FakeZoneScheduleRepository(_weekday_schedules())

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules).execute(
        session(), feedback_type, ZONE_ID
    )

    moved = {(s.iso_weekday, s.at): s.setpoint_c for s in schedules.replaced}
    assert moved[(TODAY, OPEN_AT)] == expected_c
    assert moved[(TODAY, time(16, 0))] == 23
    assert result.schedule.outcome == "APPLIED"
    assert result.schedule.setpoint_c == expected_c
    assert result.schedule.zone_id == ZONE_ID


def test_the_move_is_recorded_as_one_feedback_group():
    """조정 한 번이 이력 한 줄로 남고, 그 줄이 되돌리기 손잡이를 접수증과 나눠 갖는다."""
    changes = FakeZoneScheduleChangeRepository()

    result = usecase(
        FakeFeedbackRepository(),
        _known_zone(),
        FakeZoneScheduleRepository(_weekday_schedules()),
        changes,
    ).execute(session(), FeedbackType.TOO_HOT, ZONE_ID)

    (recorded,) = changes.recorded
    assert recorded.cause is ScheduleChangeCause.FEEDBACK
    assert recorded.kind is ScheduleChangeKind.UPDATED
    assert (recorded.iso_weekday, recorded.at) == (TODAY, OPEN_AT)
    assert (recorded.before_c, recorded.after_c) == (23, 22)
    assert recorded.actor_member_id == UUID(MEMBER_ID)
    assert recorded.store_id == UUID(STORE_ID)
    # 단건도 자기 묶음을 가진다 — 되돌리기가 `group_id` 한 갈래로 끝나는 근거다.
    assert recorded.group_id == result.schedule.group_id


def test_a_press_opens_exactly_one_boundary_and_commits_it():
    """조정 경로가 경계를 **한 번만** 열고 커밋한다 — 셋이 각자 열면 되돌릴 수 없는 조정이 생긴다.

    이 단언이 재는 것은 거기까지다(**경계가 열리고 닫혔다**). 쓰기가 그 안에 있었는지는
    아래 되감기 테스트가 진다 — 여는 횟수만으로는 `record` 를 블록 밖으로 빼도 초록이다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    uow = RewindingUnitOfWork(repository, schedules)

    usecase(repository, _known_zone(), schedules, uow=uow).execute(session(), FeedbackType.TOO_HOT, ZONE_ID)

    assert (uow.entered, uow.committed, uow.rolled_back) == (1, 1, 0)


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
            session(), FeedbackType.TOO_HOT, ZONE_ID
        )

    assert uow.rolled_back == 1
    assert repository.recorded is None, "이력이 못 앉았는데 원장에 누름만 남았다"
    assert schedules.replaced is None, "이력이 못 저장됐는데 시간표만 조정돼 남았다"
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
        session(), FeedbackType.TOO_HOT, ZONE_ID
    )

    assert result.schedule.outcome == "OFF_RUN"
    assert result.schedule.setpoint_c is None
    assert result.schedule.group_id is None
    # 접수는 그대로 간다 — 거절이 아니다.
    assert repository.recorded.zone_id == ZONE_ID
    assert schedules.replaced is None
    assert changes.recorded == []


def test_a_zone_with_no_schedule_at_all_is_an_off_run():
    """전환점이 하나도 없는 존도 꺼진 구간이다 — 각 요일은 00:00 에 꺼진 상태로 시작한다."""
    result = usecase(FakeFeedbackRepository(), _known_zone(), FakeZoneScheduleRepository()).execute(
        session(), FeedbackType.TOO_COLD, ZONE_ID
    )

    assert result.schedule.outcome == "OFF_RUN"


@pytest.mark.parametrize(
    ("feedback_type", "edge_c", "expected_code"),
    [
        (FeedbackType.TOO_HOT, 18, ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED),
        (FeedbackType.TOO_COLD, 30, ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED),
    ],
)
def test_the_hard_limit_refuses_before_anything_is_written(feedback_type, edge_c, expected_code):
    """한 걸음 더 가면 안전 범위 밖 — 409 이고 **`comfort_feedback` 에도 아무것도 안 남는다.**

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
    assert schedules.replaced is None
    assert changes.recorded == []
    # 경계를 아예 안 열었다 — 거절이 쓰기 앞이라는 뜻이다.
    assert uow.entered == 0


def test_a_second_press_within_the_cooldown_is_refused_before_anything_is_written():
    """연타는 429 다 — 에어컨이 반응하기도 전에 여러 칸이 조정되는 것을 막는다."""
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository([_change(READ_AT - timedelta(seconds=60))])
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, changes, uow).execute(
            session(), FeedbackType.TOO_HOT, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_COOLDOWN
    assert repository.recorded is None
    assert schedules.replaced is None
    assert uow.entered == 0


def test_a_press_after_the_cooldown_moves_again():
    """기다림이 지났으면 다시 조정한다 — 쿨다운이 존을 영구히 잠그지 않는다."""
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository([_change(READ_AT - timedelta(hours=2))])

    result = usecase(FakeFeedbackRepository(), _known_zone(), schedules, changes).execute(
        session(), FeedbackType.TOO_HOT, ZONE_ID
    )

    assert result.schedule.outcome == "APPLIED"


def test_pause_automation_does_not_touch_the_schedule():
    """`PAUSE_AUTOMATION` 은 이 판에서 시간표를 건드리지 않는다 — 흡수 여부는 축 3 이 정한다."""
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules())
    changes = FakeZoneScheduleChangeRepository()

    result = usecase(repository, _known_zone(), schedules, changes).execute(
        session(), FeedbackType.PAUSE_AUTOMATION, ZONE_ID
    )

    assert result.schedule is None
    assert schedules.replaced is None
    assert changes.recorded == []
    assert repository.recorded.feedback_type is FeedbackType.PAUSE_AUTOMATION


def test_without_a_zone_the_schedule_is_never_read():
    """존을 안 보내면 시간표를 **묻지도 않는다** — 오늘의 정상 경로가 그대로 남는다."""

    class ExplodingSchedules(FakeZoneScheduleRepository):
        def find_all(self, *, store_id: UUID, zone_id: UUID):
            raise AssertionError("존이 없으면 시간표를 읽을 이유가 없다")

    result = usecase(FakeFeedbackRepository(), schedules=ExplodingSchedules()).execute(
        session(), FeedbackType.TOO_HOT
    )

    assert result.schedule is None


def test_a_zone_that_vanished_mid_flight_refuses_and_takes_the_ledger_row_with_it():
    """경계 확인과 교체 사이에 존이 사라지면 400 이고, **앞서 저장한 `comfort_feedback` 행도 안 남는다.**

    `comfort_feedback` 행은 교체보다 먼저 쓰인다 — 그것이 살아남으면 조정하지도 못한 누름이 섞인다.
    """
    repository = FakeFeedbackRepository()
    schedules = FakeZoneScheduleRepository(_weekday_schedules(), vanished=True)
    uow = RewindingUnitOfWork(repository, schedules)

    with pytest.raises(AppException) as exc_info:
        usecase(repository, _known_zone(), schedules, uow=uow).execute(
            session(), FeedbackType.TOO_HOT, ZONE_ID
        )

    assert exc_info.value.error_code is ZoneErrorCode.ZONE_NOT_IN_STORE
    assert uow.rolled_back == 1
    assert repository.recorded is None
