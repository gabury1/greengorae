from datetime import datetime, timezone
from uuid import UUID

from pydantic import ValidationError

from app.core.adapters.inbound.dto.mobile_request import (
    BusinessHoursOverrideRequest,
    BusinessHoursRequest,
    FeedbackRequest,
)
from app.core.application.auth import CurrentSession
from app.core.application.feedback import CreateMobileFeedbackUsecase
from app.core.domain.models import ComfortFeedback


class FakeFeedbackRepository:
    def __init__(self):
        self.calls = []

    def create_comfort_feedback(
        self,
        store_id: str,
        member_id: str,
        feedback_type: str,
    ) -> ComfortFeedback:
        self.calls.append(
            {
                "store_id": store_id,
                "member_id": member_id,
                "feedback_type": feedback_type,
            }
        )
        return ComfortFeedback(
            id=UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a66"),
            store_id=UUID(store_id),
            member_id=UUID(member_id),
            feedback_type=feedback_type,
            created_at=datetime(2026, 6, 7, 12, 30, tzinfo=timezone.utc),
        )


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

    first.overrides.append(
        BusinessHoursOverrideRequest(date="2026-09-24", closed=True)
    )

    assert len(first.overrides) == 1
    assert second.overrides == []


def test_create_mobile_feedback_maps_request_type_and_persists_store_scoped_feedback():
    repo = FakeFeedbackRepository()
    usecase = CreateMobileFeedbackUsecase(repo)
    session = CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )

    feedback = usecase.execute(session, FeedbackRequest(type="pause"))

    assert repo.calls == [
        {
            "store_id": session.store_id,
            "member_id": session.member_id,
            "feedback_type": "PAUSE_AUTOMATION",
        }
    ]
    assert feedback.id == UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a66")
    assert feedback.created_at.isoformat() == "2026-06-07T12:30:00+00:00"
