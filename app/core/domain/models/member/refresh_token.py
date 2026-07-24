"""토큰 도메인 모델 — RefreshToken.

목적: 그린고래 매장 제어 서버의 인증/조직 축을 이루는 핵심 엔티티를 값 스키마로 고정한다.
핵심 책임:
  - RefreshToken: 세션 갱신용 토큰의 만료/폐기 시각을 추적하는 값.
주요 협력자: 자체적으론 순수 모델이라 협력자가 없다. 바깥에서 인증 유스케이스(application)와
  회원/토큰 저장 포트의 구현(outbound adapter)이 이 타입들을 입력·출력으로 주고받는다.
"""

from pydantic import BaseModel
from datetime import datetime
from typing import Optional
from uuid import UUID


class RefreshToken(BaseModel):
    id: UUID
    member_id: UUID
    expires_at: datetime
    # revoked_at: 만료 전 강제 폐기(로그아웃·탈취 대응) 시각. None이면 아직 유효.
    revoked_at: Optional[datetime] = None
    created_at: datetime
