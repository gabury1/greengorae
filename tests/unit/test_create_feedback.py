"""`CreateFeedbackUsecase` — 접수 한 건이 세션 아래로 들어가고, 접수증만 나온다.

어휘 매핑은 여기서 안 잰다 — 그건 `FeedbackType` 이 지므로 `test_feedback_type.py` 자리다.
여기가 지키는 것은 **무엇이 저장되고 무엇이 밖으로 나가는가** 둘이다.
"""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.core.application.feedback.create_feedback_usecase import (
    CreateFeedbackUsecase,
    FeedbackReceiptResult,
)
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType

STORE_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"
MEMBER_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a67"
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


def session(**overrides) -> MobileSession:
    data = {"member_id": MEMBER_ID, "store_id": STORE_ID, "store_role": "owner"}
    data.update(overrides)
    return MobileSession(**data)


def usecase(repository) -> CreateFeedbackUsecase:
    return CreateFeedbackUsecase(repository, clock=lambda: READ_AT)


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
