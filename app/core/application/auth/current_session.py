#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (인증 세션 조립의 공용 조각)   [폴더: application/auth]
# 왜 이 레이어인가: 로그인/토큰재발급 유스케이스가 공유하는 세션 조립 로직을 모아둔다.
#   AuthMembershipContext(회원·매장·멤버십)를 CurrentSession 값객체와 auth/me 응답 dict 로
#   변환하는 순수 조립 함수들이며, 자기 인프라(DB/프레임워크)는 몰라도 되는 조정자 역할.
#   (토큰쌍 발급 조율은 helpers/session_tokens 로 분리 — 이 파일은 조회·조립·정책상수만 담당.)
# 의존 규칙: application → ports·domain 만 참조. adapters·fastapi·sqlalchemy 직접 import 금지, 도메인/인프라 안쪽으로만 화살표.
# 경계 점검: ✅ import는 app.common.error(크로스커팅)와 app.core.ports.* (계약)뿐 —
#   AuthMembershipContext 라는 포트 계약 타입만 받아 순수 변환하고,
#   구체 어댑터·ORM·프레임워크를 전혀 참조하지 않는다.
#═══════════════════════════════════════════════════════
"""인증 세션 조립 유스케이스의 공용 헬퍼 모음.

목적: 로그인·세션 재발급 등 auth 유스케이스가 공통으로 쓰는 세션 조립 조각을 제공한다.
핵심 책임:
  - AuthMembershipContext → CurrentSession 값객체로 조립.
  - AuthMembershipContext → auth/me 응답 dict(회원·매장·멤버십)로 직렬화.
  - 로그인·재발급 흐름이 공유하는 토큰 TTL 정책 상수를 한곳에 보관.
주요 협력자: ports.auth_repository(AuthMembershipContext), common.error(AppException/AuthErrorCode).
"""

from datetime import timedelta

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_repository import AuthMembershipContext


ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=60)
JOIN_STORE_TOKEN_TTL = timedelta(minutes=10)


# 인증된 요청자의 신원 컨텍스트(회원·매장·역할)를 담는 값객체.
# 라우터가 Depends(get_current_session)로 만들어 유스케이스에 넘기며, 이후 코드는
# 이 객체 하나로 "지금 요청한 사람이 누구/어느 매장/무슨 역할"을 안다.
# dict 를 상속하는 이유는 auth/me 응답 페이로드(auth_me_data)를 그대로 담아
# session[...] 처럼 매핑으로도 쓰고, session.member_id 처럼 속성으로도 쓰기 위함.
# (주의: 이 이중 인터페이스는 타입 불명확성의 원인 — 추후 frozen dataclass 로 분리 검토)
class CurrentSession(dict):
    # dict 상속: auth/me 페이로드를 그대로 담으면서 member_id 등 속성 접근도 열어두기 위함.
    def __init__(
        self,
        member_id: str,
        store_id: str,
        store_role: str,
        auth_me_data: dict | None = None,
    ):
        super().__init__(auth_me_data or {})
        self.member_id = member_id
        self.store_id = store_id
        self.store_role = store_role


# 멤버십 컨텍스트를 auth/me 응답용 dict(회원·매장·멤버십 3블록)로 직렬화한다.
# 프론트가 로그인 직후 사용자·매장 정보를 한 번에 받도록 하는 화면용 페이로드이며,
# null 대신 빈 문자열로 정규화해 프론트가 방어코드 없이 바로 렌더할 수 있게 한다.
def auth_me_data(context: AuthMembershipContext) -> dict:
    # None 을 빈 문자열로 정규화 — 프론트 auth/me 응답이 null 대신 안전한 기본값을 받도록.
    return {
        "member": {
            "id": str(context.member.id),
            "email": context.member.email or "",
            "display_name": context.member.name or "",
            "provider": context.member.oauth_provider,
        },
        "store": {
            "id": str(context.store.id),
            "name": context.store.name,
            "address": context.store.address,
        },
        "membership": {
            "role": context.membership.store_role,
            "status": context.membership.status,
        },
    }


# 멤버십 컨텍스트로부터 CurrentSession 값객체를 조립하는 팩토리.
# 신원 필드(member_id/store_id/store_role)와 화면용 auth_me_data 를 한데 묶어,
# 이후 유스케이스·라우터가 CurrentSession 하나만 들고 다니면 되게 만든다.
def build_current_session(context: AuthMembershipContext) -> CurrentSession:
    return CurrentSession(
        member_id=str(context.member.id),
        store_id=str(context.store.id),
        store_role=context.membership.store_role,
        auth_me_data=auth_me_data(context),
    )
