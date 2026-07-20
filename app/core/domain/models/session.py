#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: "지금 요청한 주체가 누구/어느 매장/무슨 역할인가"라는 인증 세션의
#   신원 컨텍스트를 담는 값객체. 특정 기술(HTTP/DB/토큰)이 뭐든 안 바뀌는 사업 개념 —
#   요청자의 신원과 권한을 한 덩어리로 들고 다니게 하는 도메인 타입이다.
# 의존 규칙: 도메인은 아무것도 밖으로 import하지 않는다. 이 파일은 표준 라이브러리(dict)만
#   쓰고 ports·application·adapters 어느 것도 참조하지 않아 화살표가 안쪽으로만 향한다.
# 경계 점검: ⚠️ dict 상속은 auth/me 응답 페이로드를 그대로 담기 위한 과도기 설계(이중
#   인터페이스 = 타입 불명확성의 원인). 순수 도메인으로 굳히려면 frozen dataclass 로 바꾸고
#   화면용 페이로드는 어댑터 경계의 응답 DTO 로 분리해야 한다(추후, 값객체 승격과 함께).
#═══════════════════════════════════════════════════════
"""현재 세션 신원 값객체.

목적: 인증을 통과한 요청자의 "누구/어느 매장/무슨 역할"을 한 객체로 표현해,
  이후 유스케이스·라우터가 이 하나만 들고 다니면 되게 한다.
핵심 책임:
  - member_id/store_id/store_role: 요청 주체의 신원·매장·역할 식별자.
  - (과도기) auth/me 응답 페이로드를 dict 본문으로도 실어 화면이 바로 렌더하게 함.
주요 협력자: application/auth.build_current_session 이 멤버십 컨텍스트로부터 이 객체를 조립한다.
"""


# 인증된 요청자의 신원 컨텍스트(회원·매장·역할)를 담는 값객체.
# 라우터가 Depends(get_current_session)로 만들어 유스케이스에 넘기며, 이후 코드는
# 이 객체 하나로 "지금 요청한 사람이 누구/어느 매장/무슨 역할"을 안다.
# dict 를 상속하는 이유는 auth/me 응답 페이로드(auth_me_data)를 그대로 담아
# session[...] 처럼 매핑으로도 쓰고, session.member_id 처럼 속성으로도 쓰기 위함.
# (주의: 이 이중 인터페이스는 타입 불명확성의 원인 — 추후 frozen dataclass 로 분리 검토)
class CurrentSession(dict):
    """요청자의 신원(member/store/role) + auth/me 페이로드를 겸하는 세션 값객체."""

    def __init__(
        self,
        member_id: str,
        store_id: str,
        store_role: str,
        auth_me_data: dict | None = None,
    ):
        """신원 식별자 3개를 속성으로, auth/me 페이로드를 dict 본문으로 담는다."""
        super().__init__(auth_me_data or {})
        self.member_id = member_id
        self.store_id = store_id
        self.store_role = store_role
