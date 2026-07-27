"""인증을 통과한 요청자의 신원(누구/어느 매장/무슨 역할)을 담는 현재 세션 값객체."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CurrentSession:
    """요청자의 신원(member/store/role) 값객체 — 매장 스코프의 단일 소스(불변)."""

    member_id: str
    store_id: str  # TODO : 다중 매장을 고려한 설계로 바꿔야함. 심각도 : LOW
    store_role: str  # TODO : 다중 매장을 고려한 설계로 바꿔야함. 심각도 : LOW
    # auth/me 화면 페이로드(회원·매장·멤버십 3블록). 신원 3필드와 달리 표현 계층 관심사라
    # 부속으로만 실어 나른다 — /me 라우터가 이 필드를 응답으로 쓴다. 없으면 빈 dict.
    auth_me_data: dict = field(default_factory=dict)
