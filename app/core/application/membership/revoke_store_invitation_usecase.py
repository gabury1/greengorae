"""application · Usecase — 특정 매장의 **살아 있는** owner 초대(연결 키)를 무효화한다.

핵심 책임:
  - 매장 존재 판정(없으면 404) → 열린 초대 조회 → 만료 제외 → 폐기를 한 트랜잭션으로 조율.
  - **실제로 폐기된 건수**를 담은 결과 DTO 구성 — 후보 수가 아니라 잠근 뒤의 판정 결과다.

**조율이 왜 여기로 왔나**(2026-08-02). 구 원자 `StoreInvitationRepository.revoke` 는
"매장 행 잠금 + 존재 판정 + 조건부 UPDATE" 를 한 메서드에 묶고 그 조건 안에
`expires_at > now()` 라는 **도메인 판정을 SQL 술어로** 들고 있었다. 그 판정의 정본은
`StoreInvitation.is_expired(now)` 다 — 경계(`<=`)도 거기 있다. 여기서 걷는 이유가 그것이다.

NOTE **404 계약을 유지한다.** 구 `revoke` 는 매장 행이 없으면 `STORE_NOT_FOUND` 를 냈다.
그 자리를 여기 (1)이 받는다 — 빼면 없는 매장에 대한 DELETE 가 `revoked_count=0` 인 **200**
이 되어 wire 계약이 조용히 바뀐다(`tests/integration/test_dashboard_invitation_api_db.py`
의 `test_i4g_delete_unknown_store_returns_404` · `tests/unit/test_dashboard_invitation_router.py`
의 `test_delete_invitation_unknown_store_returns_404` 가 그 자리를 잡는다).

NOTE **존재 판정은 `StoreQueries.exists` 다.** 폐기는 매장 상태를 가리지 않으므로 행 내용이
필요 없고, 엔티티로 읽으면 깨진 `schedule` JSONB 를 가진 매장에서 404 도 200 도 아닌 500 이
된다(포트 `StoreRepository.find` 가 적은 것과 같은 근거).

주의: **이제 `now` 를 쓴다.** 구 판본은 "그 문장은 `expires_at > now()` 로 거르고
`revoked_at = now()` 로 찍는데 둘 다 DB 시계" 라 인자를 일부러 안 받았다. 그 근거는 이 판에서
사라졌다 — 만료 판정이 엔티티로 올라왔고 `revoked_at` 도 엔티티가 정한 앱 시계 값이 된다
(clock 규약 §6 의 `store_invitations` 문단).

주요 협력자:
  - ports.unit_of_work.UnitOfWork (조회 + 폐기의 트랜잭션 경계)
  - ports.repositories.store_invitation_repository.StoreInvitationRepository (find_all·update)
  - ports.queries.store_queries.StoreQueries.exists (매장 존재 판정 — 404 의 자리)
  - 계약/DTO: StoreInvitationRevokedResult (유스케이스 결과 표현)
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
            폐기 결과. `revoked_count` 는 **0 도 정상이다** — 이미 없거나 만료됐다는 뜻이다.
        Raises:
            AppException: 매장이 없으면 `STORE_NOT_FOUND`.
        """
        now = self.clock()
        with self._unit_of_work:
            # (1) 매장 존재 판정 — 구 원자가 매장 행을 잠그고 내던 404 의 자리다.
            #     폐기는 매장 **상태**를 가리지 않으므로 존재만 묻는다.
            if not self._store_queries.exists(store_id):
                raise AppException(StoreErrorCode.STORE_NOT_FOUND)

            # (2) 그 (매장, 역할) 자리를 차지한 열린 초대. 부분 UNIQUE 상 0 아니면 1이다.
            open_ones = self._store_invitation_repository.find_all(
                store_id=store_id,
                invite_role=_INVITE_ROLE,
                used_at=None,
                revoked_at=None,
            )
            # (3) **폐기는 만료된 것을 세지 않는다** — 그 판정은 엔티티에게 묻는다.
            #     재발급 경로(`CreateStoreInvitationUsecase`)는 반대로 만료된 열린 행까지
            #     걷는다(그래야 부분 UNIQUE 슬롯이 빈다). 전 판본은 그 비대칭이 **SQL 두
            #     문장에 흩어져** 있었고 어댑터 주석이 "원래부터 있었다"로 넘겼다.
            live = [invitation for invitation in open_ones if not invitation.is_expired(now)]

            # (4) **세는 값은 잠근 뒤의 판정 결과다.** (2)의 `find_all` 은 잠그지 않는
            #     읽기라, 그 결과와 아래 `update` 의 `FOR UPDATE` 사이는 열려 있다 — 그
            #     사이 그 키로 합류가 커밋되면 복원되는 엔티티는 **이미 쓰인 행**이고
            #     `revoke` 는 no-op 이다(엔티티 docstring). `len(live)` 를 세면 그때
            #     "살아 있는 키를 껐다"고 거짓 보고한다. 구 판본은 조건부 UPDATE 의
            #     rowcount 라 그 자리가 저절로 맞았다.
            #     판정은 **엔티티에게 다시 묻는다**(`is_open`) — `revoke` 의 가드와 같은
            #     술어여야 세는 수와 실제 쓰기가 갈리지 않는다.
            closed_here: list[bool] = []

            def _revoke(entity: StoreInvitation) -> None:
                closed_here.append(entity.is_open())
                entity.revoke(now=now)

            for invitation in live:
                self._store_invitation_repository.update(invitation.id, _revoke)

        # 몇 건이 무효화됐는지 회신 — 0이면 이미 없거나 폐기·소비·만료된 상태다.
        # 부분 UNIQUE 상 항상 0 또는 1이지만 **세어서** 낸다: "찾았으면 1" 로 고정하면
        # 그 수가 무엇을 세는지가 코드에서 사라진다.
        return StoreInvitationRevokedResult(
            store_id=store_id,
            invite_role=_INVITE_ROLE,
            revoked_count=sum(closed_here),
        )
