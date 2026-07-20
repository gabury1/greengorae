#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · 헬퍼 (세션 뷰 조립)   [폴더: application/auth/helpers]
# 왜 이 레이어인가: 멤버십 컨텍스트(회원·매장·멤버십)를 요청자용 표현으로 조립하는 함수들.
#   AuthMembershipContext(포트 계약 타입)를 받아 도메인 값객체 CurrentSession 과 auth/me
#   응답 dict 로 변환한다. 포트 타입을 입력으로 받으므로 도메인엔 못 들어가고(화살표 역행 방지)
#   application 이 제자리 — "타입은 도메인, 그 타입을 경계입력에서 조립하는 함수는 밖".
# 의존 규칙: application → ports·domain 만 참조. adapters·fastapi·sqlalchemy 직접 import 금지, 안쪽으로만 화살표.
# 경계 점검: ✅ import는 domain.models.session(CurrentSession)과 ports.auth_repository
#   (AuthMembershipContext)뿐 — 구체 어댑터·프레임워크 참조 0.
#═══════════════════════════════════════════════════════
"""세션 뷰 조립 헬퍼.

목적: 멤버십 컨텍스트로부터 요청자 신원 값객체(CurrentSession)와 auth/me 화면 페이로드를 만든다.
핵심 책임:
  - auth_me_data: AuthMembershipContext → auth/me 응답 dict(회원·매장·멤버십 3블록) 직렬화.
  - build_current_session: AuthMembershipContext → CurrentSession 값객체 조립(신원 필드 + 페이로드).
주요 협력자: domain.models.session(CurrentSession), ports.auth_repository(AuthMembershipContext).
"""

from app.core.domain.models.session import CurrentSession
from app.core.ports.auth_repository import AuthMembershipContext


# 멤버십 컨텍스트를 auth/me 응답용 dict(회원·매장·멤버십 3블록)로 직렬화한다.
# 프론트가 로그인 직후 사용자·매장 정보를 한 번에 받도록 하는 화면용 페이로드이며,
# null 대신 빈 문자열로 정규화해 프론트가 방어코드 없이 바로 렌더할 수 있게 한다.
def auth_me_data(context: AuthMembershipContext) -> dict:
    """멤버십 컨텍스트를 auth/me 응답 dict(회원·매장·멤버십)로 직렬화한다(None→"" 정규화)."""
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
    """멤버십 컨텍스트에서 신원 필드 + auth/me 페이로드를 묶어 CurrentSession 을 만든다."""
    return CurrentSession(
        member_id=str(context.member.id),
        store_id=str(context.store.id),
        store_role=context.membership.store_role,
        auth_me_data=auth_me_data(context),
    )
