"""소속 도메인 모델 — Membership.

목적: 그린고래 매장 제어 서버의 인증/조직 축을 이루는 핵심 엔티티를 값 스키마로 고정한다.
핵심 책임:
  - Membership: 회원↔매장(store) 사이의 소속과 역할(store_role)을 잇는 관계 엔티티.
주요 협력자: 자체적으론 순수 모델이라 협력자가 없다. 바깥에서 인증 유스케이스(application)와
  회원/토큰 저장 포트의 구현(outbound adapter)이 이 타입들을 입력·출력으로 주고받는다.
"""

from pydantic import BaseModel
from datetime import datetime
from uuid import UUID


class Membership(BaseModel):
    id: UUID
    # member_id + store_id: 회원과 매장을 잇는 다대다 조인 엔티티의 양쪽 외래키.
    member_id: UUID
    store_id: UUID
    store_role: str
    status: str = "active"
    created_at: datetime
    updated_at: datetime
