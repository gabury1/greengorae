"""피드백 도메인 엔티티 — ComfortFeedback.

목적: 손님이 남긴 쾌적도 반응을 표현하는 순수 엔티티를 정의한다.
핵심 책임: 손님 쾌적도 피드백(ComfortFeedback)의 데이터 형태와 기본값을 고정한다.
협력자: 이 모델들은 application 유스케이스와 outbound 어댑터(DB/MQTT)가 주고받는
    계약 데이터로 쓰인다 — 단, 이 파일 자신은 그들을 import하지 않는다(의존 역전).
"""

from pydantic import BaseModel
from datetime import datetime
from uuid import UUID


class ComfortFeedback(BaseModel):
    id: UUID
    store_id: UUID
    member_id: UUID
    feedback_type: str  # 손님 반응("추워요"/"더워요" 등)의 종류.
    created_at: datetime
