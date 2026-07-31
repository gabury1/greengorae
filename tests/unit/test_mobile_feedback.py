from datetime import datetime, timezone
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.common.error import AppException, MobileErrorCode
from app.core.adapters.inbound.dto.mobile_request import (
    BusinessHoursOverrideRequest,
    BusinessHoursRequest,
    FeedbackRequest,
)
from app.core.application.auth import MobileSession
from app.core.application.feedback import CreateMobileFeedbackUsecase
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.feedback.enums import FeedbackType


class FakeFeedbackRepository:
    """정본 포트를 흉내낸다 — **엔티티를 받고, 저장된 값으로 다시 세워 돌려준다.**

    `created_at` 을 일부러 다른 값으로 바꿔 돌려주는 것이 이 가짜의 핵심이다: 실제
    저장소는 그 컬럼에 엔티티 값이 아니라 DB 시계(`server_default now()`)를 넣고
    RETURNING 으로 되읽는다(clock 규약 §6). usecase 가 입력 엔티티를 그대로 반환하도록
    바뀌면 아래 테스트가 빨개진다.
    """

    STORED_CREATED_AT = datetime(2026, 6, 7, 12, 30, tzinfo=timezone.utc)

    def __init__(self):
        self.calls = []

    def create_comfort_feedback(self, feedback: ComfortFeedback) -> ComfortFeedback:
        self.calls.append(feedback)
        return feedback.model_copy(update={"created_at": self.STORED_CREATED_AT})


def test_feedback_request_accepts_only_quick_action_type():
    request = FeedbackRequest(type="hot")

    assert request.type == "hot"

    try:
        FeedbackRequest(type="hot", current_temp_c=27.4)
    except ValidationError:
        pass
    else:
        raise AssertionError("FeedbackRequest must reject client sensor fields")


def test_business_hours_override_accepts_special_hours_without_closed_flag():
    override = BusinessHoursOverrideRequest(
        date="2026-09-25",
        open="12:00",
        close="18:00",
    )

    assert override.closed is None
    assert override.open == "12:00"
    assert override.close == "18:00"


def test_business_hours_request_uses_independent_override_lists():
    weekly = {
        "mon": {"open": "09:00", "close": "22:00"},
        "tue": {"open": "09:00", "close": "22:00"},
        "wed": {"open": "09:00", "close": "22:00"},
        "thu": {"open": "09:00", "close": "22:00"},
        "fri": {"open": "09:00", "close": "22:00"},
        "sat": {"open": "10:00", "close": "22:00"},
        "sun": None,
    }
    first = BusinessHoursRequest(weekly=weekly)
    second = BusinessHoursRequest(weekly=weekly)

    first.overrides.append(BusinessHoursOverrideRequest(date="2026-09-24", closed=True))

    assert len(first.overrides) == 1
    assert second.overrides == []


def test_create_mobile_feedback_maps_request_type_and_persists_store_scoped_feedback():
    repo = FakeFeedbackRepository()
    issued_at = datetime(2026, 6, 7, 9, 0, tzinfo=timezone.utc)
    usecase = CreateMobileFeedbackUsecase(repo, clock=lambda: issued_at)
    session = MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )

    feedback = usecase.execute(session, FeedbackRequest(type="pause"))

    # 포트에 넘어간 것은 스칼라 셋이 아니라 엔티티 하나다 — 식별자와 어휘가 팩토리에서 왔다.
    (recorded,) = repo.calls
    assert isinstance(recorded, ComfortFeedback)
    assert recorded.store_id == UUID(session.store_id)
    assert recorded.member_id == UUID(session.member_id)
    assert recorded.feedback_type is FeedbackType.PAUSE_AUTOMATION
    assert recorded.created_at == issued_at  # 앱 시계 — 저장소는 이 값을 안 쓴다(§6)

    # 반환은 **저장된 값**이다. 입력 엔티티를 그대로 돌려주면 여기가 빨개진다.
    assert feedback.id == recorded.id
    assert feedback.created_at.isoformat() == "2026-06-07T12:30:00+00:00"


def test_create_mobile_feedback_rejects_unmapped_request_type_before_touching_the_port():
    """미지원 type 은 엔티티도 안 세우고 포트도 안 부른다 — 400성 에러로 끝난다."""
    repo = FakeFeedbackRepository()
    usecase = CreateMobileFeedbackUsecase(repo)
    session = MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session, FeedbackRequest.model_construct(type="loud"))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_FEEDBACK_TYPE
    assert repo.calls == []
