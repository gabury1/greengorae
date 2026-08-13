"""domain · Entity — 손님 쾌적도 피드백.

손님이 남긴 반응 한 건. 식별자로 추적되지만 낸 뒤로는 안 바뀌는 불변 이력이라
전이 메서드는 없다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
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
    # 어느 공간에서 낸 반응인가. **없을 수 있다** — 앱이 존을 아직 안 보내는 동안도
    # 피드백은 받는다(`comfort_feedback.zone_id` nullable, 20260814_0002). 매장 귀속은
    # 이것과 무관하게 `store_id` 가 늘 지므로, 여기가 None 이어도 행은 미아가 아니다.
    zone_id: Optional[UUID] = None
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
        zone_id: UUID | None = None,
    ) -> ComfortFeedback:
        """손님 반응 한 건을 기록한다. 식별자는 여기서 만든다.

        `zone_id` 는 **기본값이 있다** — 안 넘기면 매장 귀속만 남는다. 그 존이 이 매장
        것인지는 여기서 안 본다(엔티티가 다른 행을 조회할 수 없다). 그 판정은 저장 전에
        유즈케이스가 지고, 마지막 그물은 FK `fk_comfort_feedback_zone_id_zones` 다.
        """
        return cls(
            id=uuid7(),
            store_id=store_id,
            member_id=member_id,
            zone_id=zone_id,
            feedback_type=FeedbackType(feedback_type),
            created_at=now,
        )
