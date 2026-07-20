#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: "지금 요청한 주체가 누구/어느 매장/무슨 역할인가"라는 인증 세션의
#   신원 값객체. 특정 기술(HTTP/DB/토큰)이 뭐든 안 바뀌는 사업 개념이며, 모든 매장 스코프
#   요청이 store_id 로 멀티테넌트 격리를 거는 인가 앵커다(겉은 단순 값객체, 역할은 보안 중심축).
# 의존 규칙: 도메인은 아무것도 밖으로 import하지 않는다. 이 파일은 표준 라이브러리(dataclasses)만
#   쓰고 ports·application·adapters 어느 것도 참조하지 않아 화살표가 안쪽으로만 향한다.
# 경계 점검: ⚠️ auth_me_data 는 /me 화면 페이로드(표현 계층 관심사)라 도메인 값객체가 품기엔
#   이질적 — 신원 3필드(member/store/role)와 성격이 다르다. 지금은 부속 필드로 실어 나르되,
#   완전 순수화하려면 응답 DTO 로 분리해야 한다(추후, 값객체 승격과 함께).
#═══════════════════════════════════════════════════════
"""현재 세션 신원 값객체.

목적: 인증을 통과한 요청자의 "누구/어느 매장/무슨 역할"을 한 객체로 표현해,
  이후 유스케이스·라우터가 이 하나만 들고 다니면 되게 한다(매장 스코프의 단일 소스).
핵심 책임:
  - member_id/store_id/store_role: 요청 주체의 신원·매장·역할 식별자(불변).
  - auth_me_data: (표현용 부속) auth/me 응답 페이로드를 함께 실어 /me 라우터가 바로 쓰게 함.
주요 협력자: application/auth.build_current_session 이 멤버십 컨텍스트로부터 이 객체를 조립한다.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CurrentSession:
    """요청자의 신원(member/store/role) 값객체 — 매장 스코프의 단일 소스(불변)."""

    member_id: str
    store_id: str
    store_role: str
    # auth/me 화면 페이로드(회원·매장·멤버십 3블록). 신원 3필드와 달리 표현 계층 관심사라
    # 부속으로만 실어 나른다 — /me 라우터가 이 필드를 응답으로 쓴다. 없으면 빈 dict.
    auth_me_data: dict = field(default_factory=dict)
