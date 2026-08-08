"""domain · Vo — 세션(인증을 통과한 요청자의 신원).

정체성이 없고 담은 값이 곧 그 요청자라 값객체다. `frozen=True` 로 불변이며, 만든 뒤
바꾸려면 새로 세운다.

- **검증이 없다.** 여기 오는 값은 인증 경로가 이미 확인한 사실이라, 이 타입은 그것을
  요청 처리 내내 실어 나르는 운반체다.
- 채널마다 인증 체계가 달라 **두 벌이다** — 모바일은 우리가 토큰을 발급·회전하고,
  대시보드는 외부(Supabase) 토큰을 검증만 한다. 담는 것도 다르다: 모바일은 매장 스코프
  (어느 매장의 무슨 역할), 대시보드는 플랫폼 관리자 신원.
- 두 벌이 한 벌이 되는 건 이름을 고쳐서가 아니라 인증을 합쳐야 되는 일이다. 그때까지는
  이름에 채널을 드러내 둔다 — 합칠 자리가 어디인지 보이게.
"""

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
