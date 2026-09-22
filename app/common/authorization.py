"""HTTP 인가 가드 — "이 요청자가 이 대상에 이 행위를 해도 되나"."""

from uuid import UUID

from fastapi import Security

from app.common.dependencies import get_dashboard_admin_session
from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.auth.values.session import DashboardSession


def forbid_self_target(
    member_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
) -> None:
    """관리자가 자기 자신을 대상으로 삼는 것을 막는다.

    끊고 나면 본인은 대시보드에 못 들어오고 아무도 풀어줄 수 없다.

    경로 파라미터 이름이 `member_id` 인 라우트에만 쓸 수 있다.
    """
    if str(member_id) == str(admin.member_id):
        raise AppException(MemberErrorCode.SELF_LOCKOUT_FORBIDDEN)
