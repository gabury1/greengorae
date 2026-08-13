"""`CreateFeedbackUsecase` — 접수 한 건이 세션 아래로 들어가고, 접수증만 나온다.

어휘 매핑은 여기서 안 잰다 — 그건 `FeedbackType` 이 지므로 `test_feedback_type.py` 자리다.
여기가 지키는 것은 **무엇이 저장되고 무엇이 밖으로 나가는가** 둘이다. 2026-08-14 로
셋째가 붙었다: **존 귀속이 매장 경계를 넘지 못한다**(`zone_id` 는 선택이지만, 오면 세션의
매장 것이어야 한다).
"""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, ZoneErrorCode
from app.core.application.feedback.create_feedback_usecase import (
    CreateFeedbackUsecase,
    FeedbackReceiptResult,
)
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.zone import Zone

STORE_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"
MEMBER_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a67"
ZONE_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a69")
READ_AT = datetime(2026, 6, 7, 12, 0, tzinfo=timezone.utc)
# 저장소가 되읽어 주는 시각 — 우리가 읽은 값과 **일부러 다르게** 둔다. 같게 두면 어느 쪽이
# 응답에 실렸는지 구별되지 않아, DB 시계를 쓴다는 계약이 초록 뒤에 숨는다.
STORED_AT = datetime(2026, 6, 7, 12, 0, 30, tzinfo=timezone.utc)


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

    `tests/conftest.py` 의 `FakeZoneRepository`(여섯 슬롯 전량)를 안 쓰는 것은 의도다.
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


def usecase(repository, zones=None) -> CreateFeedbackUsecase:
    return CreateFeedbackUsecase(repository, zones or FakeZoneLookup(), clock=lambda: READ_AT)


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
    assert set(result.model_dump()) == {"feedback_id", "created_at"}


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
