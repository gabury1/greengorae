"""application · Helper — 멤버십 컨텍스트로부터 세션 관련 값을 조립한다.

발급 흐름 셋(소셜 로그인·매장 합류·개발용 발급)이 나눠 쓰는 조립만 담는다. 판정은 없다 —
"이 세션을 열어도 되는가"는 도메인 서비스가 이미 걸렀고, 여기서는 통과한 컨텍스트를 모양으로
옮겨 담기만 한다.
"""

from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.contracts.session import SessionIssued, SessionTokens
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


# 멤버십 컨텍스트로부터 MobileSession 값객체를 조립하는 팩토리.
# 신원 필드(member_id/store_id/store_role)와 화면용 auth_me_data 를 한데 묶어,
# 이후 유스케이스·라우터가 MobileSession 하나만 들고 다니면 되게 만든다.
def session_issued(context: AuthMembershipContext, tokens: SessionTokens) -> SessionIssued:
    """발행된 토큰쌍에 컨텍스트의 신원·매장을 얹어 채널 밖으로 나갈 결과를 만든다.

    도메인 발급기는 컨텍스트를 쥐지 않아 토큰 문자열만 돌려준다. 그 두 조각을 합치는 일이
    발급 흐름 셋에 똑같이 필요해서 여기 모았다 — 각자 적으면 어느 필드를 싣는지가 갈린다.

    Args:
        context: 세션 허용 판정을 이미 통과한 멤버십 컨텍스트.
        tokens: 도메인 발급기가 만든 access/refresh 토큰쌍.
    Returns:
        라우터가 응답 본문으로 옮길 결과.
    """
    return SessionIssued(
        member_id=context.member.id,
        store_id=context.store.id,
        store_role=context.membership.store_role,
        membership_status=context.membership.status,
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
    )


def build_current_session(context: AuthMembershipContext) -> MobileSession:
    """멤버십 컨텍스트에서 신원 필드 + auth/me 페이로드를 묶어 MobileSession 을 만든다."""
    return MobileSession(
        member_id=str(context.member.id),
        store_id=str(context.store.id),
        store_role=context.membership.store_role,
        auth_me_data=auth_me_data(context),
    )
