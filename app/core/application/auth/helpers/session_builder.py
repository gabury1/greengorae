"""application · Helper — 멤버십 컨텍스트로부터 세션 관련 값을 조립한다.

발급 흐름 셋(소셜 로그인·매장 합류·개발용 발급)이 나눠 쓰는 조립만 담는다. 판정은 없다 —
"이 세션을 열어도 되는가"는 도메인 서비스가 이미 걸렀고, 여기서는 통과한 컨텍스트를 모양으로
옮겨 담기만 한다.
"""

from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.contracts.session import SessionIssued, SessionTokens
from app.core.ports.repositories.refresh_token_repository import SessionContextView


def auth_me_data(context: SessionContextView) -> dict:
    """로그인 직후 화면이 한 번에 읽을 회원·매장·소속 3블록을 만든다.

    `None` 을 빈 문자열로 정규화한다 — 이름·이메일·주소는 비어 있을 수 있고, 그대로 내보내면
    받는 쪽이 블록마다 null 방어를 쓴다.

    Args:
        context: 세션 허용 판정을 이미 통과한 멤버십 컨텍스트.
    Returns:
        `member`·`store`·`membership` 세 키를 가진 dict. 값이 없던 자리는 `""` 다.
    """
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


def session_issued(context: SessionContextView, tokens: SessionTokens) -> SessionIssued:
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


def build_current_session(context: SessionContextView) -> MobileSession:
    """신원 셋과 화면용 페이로드를 한 값으로 묶는다.

    묶어 두는 이유는 이 뒤로 유스케이스·라우터가 컨텍스트를 다시 풀 일이 없게 하기 위해서다
    — `MobileSession` 하나만 들고 다니면 된다.

    Args:
        context: 세션 허용 판정을 이미 통과한 멤버십 컨텍스트.
    Returns:
        신원(회원·매장·역할)과 `auth_me_data` 를 품은 모바일 세션 값.
    """
    return MobileSession(
        member_id=str(context.member.id),
        store_id=str(context.store.id),
        store_role=context.membership.store_role,
        auth_me_data=auth_me_data(context),
    )
