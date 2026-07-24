"""회원 도메인 모델 — Member.

목적: 그린고래 매장 제어 서버의 인증/조직 축을 이루는 핵심 엔티티를 값 스키마로 고정한다.
핵심 책임:
  - Member: 플랫폼 회원 신원(OAuth 주체, 약관/개인정보 동의 시각, 탈퇴 상태 등)을 담는 엔티티.
주요 협력자: 자체적으론 순수 모델이라 협력자가 없다. 바깥에서 인증 유스케이스(application)와
  회원/토큰 저장 포트의 구현(outbound adapter)이 이 타입들을 입력·출력으로 주고받는다.
"""

from pydantic import BaseModel
from datetime import date, datetime
from typing import Optional
from uuid import UUID


class Member(BaseModel):
    id: UUID
    email: Optional[str] = None
    name: str
    phone: Optional[str] = None
    birthdate: Optional[date] = None
    gender: Optional[str] = None
    region: Optional[str] = None
    # OAuth 신원의 축: provider(카카오/구글 등)+subject(공급자 내 고유 id) 쌍이 실질 로그인 키.
    oauth_provider: str
    oauth_subject: str
    is_platform_admin: bool = False
    # status/withdrawn_at: 하드 삭제 대신 소프트 상태 관리 — 탈퇴해도 이력·감사 목적상 레코드는 남긴다.
    status: str = "active"
    withdrawn_at: Optional[datetime] = None
    # 동의 시각을 bool이 아닌 timestamp로 보관 — 법적 증빙(언제 동의했나)이 필요하기 때문.
    terms_agreed_at: Optional[datetime] = None
    privacy_agreed_at: Optional[datetime] = None
    marketing_opt_in: bool = False
    created_at: datetime
    updated_at: datetime
