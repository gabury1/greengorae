"""auth 도메인 조회 포트 계약 — 엔티티 하나로 답할 수 없는 투영만 진다.

정본(`ports/repositories/auth_repository.py`)에서 갈라져 나왔다. 여기 있는 것들은
member+membership+store 세 엔티티를 조인해 화면/세션용으로 조립한 투영이라
어느 한 엔티티의 계약으로 되돌릴 수 없다. 반환 타입은 아직 read_model 그대로다 —
이번 판은 이름과 자리만 가른다.
"""

from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.dto.auth import AuthMembershipContext


@runtime_checkable
class AuthQueries(Protocol):
    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        """Returns:
        활성 멤버십 컨텍스트(회원+매장+멤버십)를 못 찾으면 None. 회원이 없거나,
        회원이 active·미탈퇴가 아니거나, 멤버십이 active가 아니어도 모두 None으로
        수렴한다(원인을 가리지 않는 단순 조회 — 인가 판정은 호출자 몫).
        """
        ...

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        """Returns:
        위와 같되 store_id로도 좁힌다. 그 매장에 대한 활성 멤버십이 없으면 None.
        """
        ...
