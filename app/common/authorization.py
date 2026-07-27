"""HTTP 인가 가드 — "이 요청자가 이 대상에 이 행위를 해도 되나".

`dependencies.py` 와 층은 같지만 성격이 다르다. 그쪽은 조립된 객체를 꺼내주는 provider 배선이고,
여기는 조건이 안 맞으면 **요청을 막는** 문지기다. 한 파일에 두면 "무엇을 주는 곳"과
"무엇을 막는 곳"이 섞여, 가드가 늘어날수록 배선 사이에 규칙이 묻힌다.

도메인 규칙과 가르는 축:

    어기면 **데이터가 모순된다**  → 엔티티      (탈퇴는 편도 · 같은 상태로 재전이 금지)
    어기면 **사람이 곤란해진다**  → 여기(인가)  (관리자가 자기 자신을 잠그는 것)

자기잠금을 한때 엔티티에 넣었다가 뺐다. 어겨도 데이터는 멀쩡하고 관리자만 곤란해지는 규칙이라
도메인이 아니었고, 무엇보다 그 축을 한 번 넘으면 "본인이나 관리자만 수정" 같은 인가 규칙이
줄줄이 엔티티로 따라 들어와 도메인이 인가 코드로 뒤덮인다.

라우트 선언에 `dependencies=[Depends(...)]` 로 건다. 유스케이스가 검사를 손으로 부르면 경로가
늘 때 빠지는데, 이렇게 두면 빠져도 그 엔드포인트 하나만 열리고 나머지는 그대로다.
"""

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
        raise AppException(MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
