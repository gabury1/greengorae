"""domain · Vo — 세션(인증을 통과한 요청자의 신원)."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class MobileSession:
    """모바일(점주 앱) 요청자 — 매장 스코프의 단일 소스(불변)."""

    member_id: str
    store_id: str  # TODO : 다중 매장을 고려한 설계로 바꿔야함. 심각도 : LOW
    store_role: str  # TODO : 다중 매장을 고려한 설계로 바꿔야함. 심각도 : LOW
    # auth/me 화면 페이로드(회원·매장·멤버십 3블록). 신원 3필드와 달리 표현 계층 관심사라
    # 부속으로만 실어 나른다 — /me 라우터가 이 필드를 응답으로 쓴다. 없으면 빈 dict.
    # **도메인이 안을 안 깐다**(키를 읽는 코드가 0) 이라 dict 로 둔다 — Entity.md §2 의 예외.
    auth_me_data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class DashboardSession:
    """대시보드(플랫폼 관리자) 요청자.

    매장에 속하지 않는다 — 관리자는 전 매장을 본다. 그래서 모바일 세션과 달리 매장 필드가 없다.

    권한을 실어 나른다. 인증 때 이미 확인한 사실이라(활성 platform admin 만 세션이 만들어진다)
    쓰는 쪽이 회원을 다시 읽지 않아도 된다 — 모바일 세션이 `store_role` 을 싣는 것과 같은 이유다.
    """

    member_id: str
    email: str
    # 기본값을 두지 않는다. 실제로는 항상 참인데(조회 셋 전부 `is_platform_admin is True` 조건)
    # 기본값이 False면 어딘가에서 빠뜨렸을 때 self-lockout 판정이 조용히 꺼진다.
    is_platform_admin: bool
