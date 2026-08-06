"""application · Usecase — 특정 매장의 **살아 있는** owner 초대(연결 키)를 무효화한다.

매장 존재를 묻고, 열린 초대를 읽어 만료된 것을 걷고, 남은 것을 폐기하며 **실제로 닫힌 수**를
세어 돌려준다. 폐기 대상 역할은 호출측이 못 고르게 모듈 상수로 못박는다.

- 존재 확인(`StoreQueries.exists` — 폐기는 매장 상태를 가리지 않아 행 내용이 필요 없다) →
  열린 초대 조회 → 만료 제외 → 폐기 → 닫힌 수 조립.
- 판정은 짓지 않는다: 만료는 `StoreInvitation.is_expired`, 실제로 닫혔는지는 `is_open` —
  `revoke` 의 가드와 같은 술어여야 세는 수와 실제 쓰기가 갈리지 않는다.
- 트랜잭션은 여기서 연다(`UnitOfWork`) — 존재 판정부터 폐기까지가 한 덩어리다.
- NOTE 매장이 없으면 `STORE_NOT_FOUND`(404)다. 이 판정을 빼면 없는 매장에 대한 DELETE 가
  `revoked_count=0` 인 **200** 이 되어 wire 계약이 조용히 바뀐다.
- NOTE `find_all` 은 잠그지 않는 읽기라 그 결과와 `update` 의 `FOR UPDATE` 사이가 열려 있다.
  그래서 세는 값은 후보 수가 아니라 **잠근 뒤** 엔티티에게 다시 물은 결과다.
"""

from dataclasses import dataclass
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, StoreErrorCode
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.unit_of_work import UnitOfWork

# owner 역할 초대만 폐기 대상. 유스케이스가 고정 상수로 못박아, 호출측이 임의 역할을
# 넘겨 다른 역할 초대를 건드리는 실수를 원천 차단한다.
# 발급과 **같은 어휘**를 써야 자기가 안 낸 초대를 폐기하지 않는다 —
# 정본은 엔티티다(`StoreInvitation.ISSUABLE_ROLE`).
_INVITE_ROLE = StoreInvitation.ISSUABLE_ROLE


@dataclass(frozen=True)
class StoreInvitationRevokedResult:
    """폐기 한 번의 결과 — 몇 장이 닫혔는지까지 답한다."""

    store_id: UUID  # 폐기가 일어난 매장
    invite_role: StoreRole  # 폐기 대상 역할
    revoked_count: int  # 실제로 닫힌 초대 수. **0 도 정상이다**(이미 없거나 만료됨)


class RevokeStoreInvitationUsecase:
    def __init__(
        self,
        store_invitation_repository: StoreInvitationRepository,
        store_queries: StoreQueries,
        unit_of_work: UnitOfWork,
        *,
        clock=utc_now,
    ):
        self._store_invitation_repository = store_invitation_repository
        self._store_queries = store_queries
        self._unit_of_work = unit_of_work
        self.clock = clock

    def execute(self, *, store_id: UUID) -> StoreInvitationRevokedResult:
        """그 매장의 살아 있는 owner 연결 키를 무효화한다. 몇 장이 닫혔는지까지 답한다.

        1. 매장 존재를 묻는다 — 구 원자가 내던 404 의 자리다.
        2. 그 (매장, 역할) 자리의 열린 초대를 읽는다. 부분 UNIQUE 상 0 아니면 1이다.
        3. 만료된 것을 걷는다 — 그 판정의 정본은 엔티티다.
        4. 남은 것을 폐기하며 **잠근 뒤의 판정**을 센다.

        Args:
            store_id: 폐기 대상 매장.
        Returns:
            폐기 결과. `revoked_count` 는 **0 도 정상이다** — 이미 없거나 폐기·소비·만료된
            상태라는 뜻이다.
        Raises:
            AppException: 매장이 없으면 `STORE_NOT_FOUND`.
        """

        now = self.clock()
        with self._unit_of_work:
            # 1 폐기는 매장 상태를 가리지 않는다 — 행 내용 없이 존재만 물으면 된다.
            if not self._store_queries.exists(store_id):
                raise AppException(StoreErrorCode.STORE_NOT_FOUND)

            # 2 잠그지 않는 읽기다 — 세는 값은 아래 update 가 잠근 행 위에서 다시 판정한다.
            open_ones = self._store_invitation_repository.find_all(
                store_id=store_id,
                invite_role=_INVITE_ROLE,
                used_at=None,
                revoked_at=None,
            )

            # 3 만료 판정의 정본은 엔티티다 — 같은 술어를 여기서 다시 짓지 않는다.
            live = [invitation for invitation in open_ones if not invitation.is_expired(now)]

            # 4 세는 것은 후보 수가 아니라 잠근 뒤 엔티티가 답한 is_open 이다.
            closed_here: list[bool] = []

            def _revoke(entity: StoreInvitation) -> None:
                closed_here.append(entity.is_open())
                entity.revoke(now=now)

            for invitation in live:
                self._store_invitation_repository.update(invitation.id, _revoke)

        return StoreInvitationRevokedResult(
            store_id=store_id,
            invite_role=_INVITE_ROLE,
            revoked_count=sum(closed_here),
        )
