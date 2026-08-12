"""domain · Entity — 손님 쾌적도 피드백.

손님이 남긴 반응 한 건. 식별자로 추적되지만 낸 뒤로는 안 바뀌는 불변 이력이라
전이 메서드는 없다.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.core.domain.models.feedback.enums import FeedbackType


class ComfortFeedback(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 남긴 반응은 안 바뀌는 이력이라 대입 경로가 없지만, 켜 두는 쪽이 다른 엔티티와
    # 같은 계약이다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    store_id: UUID
    member_id: UUID
    feedback_type: FeedbackType
    created_at: datetime

    @classmethod
    def record(
        cls,
        *,
        store_id: UUID,
        member_id: UUID,
        feedback_type: FeedbackType | str,
        now: datetime,
    ) -> ComfortFeedback:
        """손님 반응 한 건을 기록한다. 식별자는 여기서 만든다."""
        return cls(
            id=uuid7(),
            store_id=store_id,
            member_id=member_id,
            feedback_type=FeedbackType(feedback_type),
            created_at=now,
        )
