"""멤버십 컨텍스트로부터 CurrentSession 값객체와 auth/me 응답 페이로드를 조립하는 헬퍼."""

from app.core.domain.models.auth.values.session import CurrentSession
from app.core.ports.repositories.auth_repository import AuthMembershipContext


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
