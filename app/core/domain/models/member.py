# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 회원(Member)·매장소속(Membership)·리프레시토큰(RefreshToken)이라는
#   인증/조직 도메인의 순수 엔티티를 '정의'만 한다. 저장·조회·검증 부작용이나 유스케이스
#   조율은 전혀 없고, 프레임워크를 갈아끼워도 안 바뀌는 사업 개념의 핵(값/식별자/상태)만 담는다.
# 의존 규칙: 도메인은 아무것도 import하지 않아야 한다 — ports/application/adapters 어느 쪽도 모른다.
# 경계 점검: ⚠️ 안쪽 레이어(ports·application·adapters)로의 역참조는 없어 화살표 방향은 정상.
#   다만 member.py:1에서 pydantic BaseModel(외부 검증 프레임워크)에 의존한다 — 순수 도메인
#   원칙("I/O·프레임워크 의존 0")상 이질적. pydantic은 I/O가 없는 선언적 검증 라이브러리라
#   실무에선 흔히 허용되나, 순수하게 뒤집으려면 @dataclass(표준 라이브러리) 값객체로 바꾸고
#   검증은 어댑터 경계(DTO)로 밀어내야 한다. 표준 라이브러리(datetime·typing·uuid) 의존은 무해.
# ═══════════════════════════════════════════════════════
"""회원·소속·토큰 도메인 모델.

목적: 그린고래 매장 제어 서버의 인증/조직 축을 이루는 핵심 엔티티를 값 스키마로 고정한다.
핵심 책임:
  - Member: 플랫폼 회원 신원(OAuth 주체, 약관/개인정보 동의 시각, 탈퇴 상태 등)을 담는 엔티티.
  - Membership: 회원↔매장(store) 사이의 소속과 역할(store_role)을 잇는 관계 엔티티.
  - RefreshToken: 세션 갱신용 토큰의 만료/폐기 시각을 추적하는 값.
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


class Membership(BaseModel):
    id: UUID
    # member_id + store_id: 회원과 매장을 잇는 다대다 조인 엔티티의 양쪽 외래키.
    member_id: UUID
    store_id: UUID
    store_role: str
    status: str = "active"
    created_at: datetime
    updated_at: datetime


class RefreshToken(BaseModel):
    id: UUID
    member_id: UUID
    expires_at: datetime
    # revoked_at: 만료 전 강제 폐기(로그아웃·탈취 대응) 시각. None이면 아직 유효.
    revoked_at: Optional[datetime] = None
    created_at: datetime
