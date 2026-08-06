"""application · Usecase — 대시보드가 보낸 매장을 등록하고, 요청하면 소유자 초대까지 낸다.

원시 입력을 `Store` 엔티티로 세워 정본 C 로 저장하고, `issue_owner_invitation` 이 참이면
같은 트랜잭션 안에서 연결 키 한 장을 발급한다. 식별자·초기 상태·지역 규칙은 팩토리가
정한다 — 여기서 짓지 않는다.

- 밟는 순서: `Store.register` 로 조립 → `StoreRepository.create` 저장 →
  (요청 시) `StoreInvitationIssueService.issue` 발급 → 감사 로그 → Result 조립
- 규칙을 맡기는 자리: `Store.register`(식별자·`region=""`·초기 상태) ·
  `InviteCode.hashed`(평문 키 → 대조 형태) · `StoreInvitationIssueService`(재발급 규칙)
- 트랜잭션 경계: **이 유즈케이스가 연다**(`UnitOfWork`). 매장 INSERT 와 초대 INSERT 가
  한 덩어리여야 하기 때문이다 — 갈리면 초대가 실패해도 매장 행만 남는다
- 부작용: `stores` + `control_policies` (+ 요청 시 `store_invitations`). 되돌릴 수 없는
  관리 이벤트라 감사 로그를 남긴다
- NOTE **발급 가능한 매장인지 묻지 않는다.** 단독 발급 경로
  (`CreateStoreInvitationUsecase`)는 `StoreStatus.is_connectable` 을 묻는데 여기는 안
  태운다 — 방금 `Store.register` 가 세운 매장이고 그 팩토리가 `ONBOARDING` 을 못박으며
  그 상태는 연결 가능이다. 태워도 참일 수밖에 없어 죽은 방어가 된다.
"""

import logging
from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel

from app.common.clock import utc_now
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import InviteCode, StoreInvitation
from app.core.domain.models.store.store import Store
from app.core.domain.services.membership.store_invitation_issue_service import (
    StoreInvitationIssueService,
)
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


class OwnerInvitationResult(BaseModel):
    """`StoreCreatedResult.owner_invitation` — 매장 생성에 딸려 발급된 연결 키 한 장.

    품는 것이 `StoreCreatedResult` 하나뿐이라 `result/` 로 가르지 않고 여기 둔다.

    NOTE 단독 발급 라우트(`POST /stores/{id}/invitations`)는 아직 어댑터 DTO
    `StoreInvitationResponse` 를 쓴다. 필드가 같지만 **합치지 않았다** — 그쪽은 membership
    갈래이고, 그 유즈케이스의 반환 타입(`StoreInvitationIssuedResult`)부터 `Result` 로 세우는
    것이 선행이다. 그 판이 오면 이 중첩이 그쪽으로 접힌다.
    """

    store_id: UUID  # 이 키가 붙은 매장. 위 `id` 와 같은 값이다.
    connection_key: str  # 점주에게 전달할 평문 키. **다시 조회할 수 없다.**
    invite_role: StoreRole  # 이 키로 합류하면 받는 역할. 오늘은 owner 뿐이다.
    expires_at: datetime  # 만료 시각(UTC). 저장된 행의 값이다.


class StoreCreatedResult(BaseModel):
    """application · Result — 등록된 매장과, 요청했다면 함께 발급된 소유자 초대.

    `CreateStoreUsecase` 하나만 돌려주므로 이 파일에 산다. 이 모양이 그대로 응답 본문이다.
    """

    id: str  # 매장 식별자. UUID 의 문자열 표현이다 — 팩토리가 정한다.
    name: str  # 저장된 상호. 앞뒤 공백은 팩토리가 다듬은 뒤의 값이다.
    # 요청에 `issue_owner_invitation` 이 없었으면 없다. 응답에서 키 자체가 빠진다
    # (`response_model_exclude_none=True`).
    owner_invitation: Optional[OwnerInvitationResult] = None


class CreateStoreUsecase:
    def __init__(
        self,
        store_repository: StoreRepository,
        invitation_issue_service: StoreInvitationIssueService,
        unit_of_work: UnitOfWork,
        *,
        invite_code_hash_secret: str,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        # 구체 DB 클래스가 아니라 포트 타입을 받는다 → 의존성 역전 유지.
        self.store_repository = store_repository
        # 재발급 규칙은 도메인 서비스가 진다 — 이 유즈케이스는 경계와 순서만 쥔다.
        self._invitation_issue_service = invitation_issue_service
        self._unit_of_work = unit_of_work
        # 발급(여기·`CreateStoreInvitationUsecase`)과 소비(`RedeemStoreInvitationUsecase`)가
        # **같은 값**을 받아야 한다 — 갈리면 발급한 키로 합류가 안 되고, 예외도 로그도 없이
        # INVITE_INVALID 만 나온다. 배선이 컨테이너 한 곳인 이유다.
        self._invite_code_hash_secret = invite_code_hash_secret
        # NOTE 이 시각의 **매장 쪽 절반은 저장되지 않는다.** `Store.register` 가 요구하는
        # `created_at`/`updated_at` 을 채우지만 저장소는 그 값을 `.values()` 에 안 넣고
        # `server_default now()`(DB 시계)를 받는다 — 규약 §6 판정 (b), 매장 목록 정렬
        # 키라 두 시계가 섞이면 안 된다. 초대 쪽 `expires_at` 은 반대로 이 시각에서
        # 산정돼 저장된다.
        self.clock = clock

    def execute(
        self,
        *,
        name: str,
        store_type: str,
        address: str = "",
        issue_owner_invitation: bool = False,
        created_by_member_id: str | None = None,
    ) -> StoreCreatedResult:
        """매장을 등록하고, 요청했으면 소유자 연결 키를 같은 트랜잭션에서 발급한다.

        1. 시각을 한 번 읽는다 — 매장 시각과 초대 만료 산정이 같은 값을 쓰게 한다.
        2. 트랜잭션을 연다. 아래 둘이 한 덩어리다.
        3. `Store.register` 로 엔티티를 세워 정본 C 로 저장한다.
        4. 요청했으면 연결 키를 발급한다 — 평문 키를 만들고 대조 형태로 옮겨 넘긴다.
           **여기서 실패하면 3도 함께 롤백된다.**
        5. 감사 로그를 남긴다 — 커밋된 뒤라야 실제로 생긴 매장만 적힌다.
        6. `StoreCreatedResult` 로 옮겨 담는다. 평문 키는 이 반환에서만 나간다.

        Args:
            name: 상호.
            store_type: 업종 어휘.
            address: 주소. 대시보드 폼이 "(선택)"으로 받아 빈 값이 온다.
            issue_owner_invitation: 참이면 소유자 초대를 함께 발급한다.
            created_by_member_id: 발급한 관리자. 초대를 안 낼 거면 안 쓴다.
        Returns:
            등록된 매장과, 발급했다면 그 초대. 평문 연결 키가 여기 실린다.
        Raises:
            AppException: 상호·업종이 공백뿐이면 `STORE_PROFILE_FIELD_EMPTY`(팩토리).
                초대 발급이 30초 쿨다운에 걸리면 429(어댑터) — 그때 매장도 안 생긴다.
        """
        # 1 한 번만 읽어 매장 시각과 초대 만료 산정이 같은 값을 쓰게 한다.
        now = self.clock()
        # 평문 키는 트랜잭션 밖에서 만든다 — CSPRNG 호출이라 경계 안에 둘 이유가 없고,
        # 저장되는 것은 아래 해시뿐이다.
        connection_key = InviteCode.generate() if issue_owner_invitation else None

        # 2·3 경계를 열고 정본 C 로 저장한다. **되돌릴 수 없는 지점이다** — C 슬롯이
        #     매장 행과 기본 정책 행을 한 덩어리로 넣는다. 어댑터의 `write_tx` 가 이
        #     경계의 세션에 합류하므로 여기서 따로 커밋되지 않는다.
        with self._unit_of_work:
            store = self.store_repository.create(
                Store.register(
                    name=name,
                    store_type=store_type,
                    address=address,
                    now=now,
                )
            )

            # 4 요청했으면 같은 덩어리 안에서 발급한다.
            #   **경계가 왜 여기 있나** — 규약상 여는 자리는 도메인 서비스다(`Service.md` §8).
            #   여기가 예외인 이유 둘: 경계 안이 쓰기뿐이라(3·4) 내려보내도 도메인 서비스가
            #   소유할 판정이 없고, store 와 membership **두 도메인에 걸쳐** 있어서 내리면
            #   store 서비스가 membership 서비스를 부르게 된다.
            invitation = None
            if connection_key is not None:
                created = self._invitation_issue_service.issue(
                    store_id=store.id,
                    code_hash=connection_key.hashed(secret=self._invite_code_hash_secret),
                    created_by_member_id=UUID(created_by_member_id) if created_by_member_id else None,
                    now=now,
                )
                invitation = OwnerInvitationResult(
                    store_id=store.id,
                    connection_key=connection_key.value,
                    invite_role=StoreInvitation.ISSUABLE_ROLE,
                    # 저장된 행의 값이다 — C 슬롯이 RETURNING 으로 재구성해 준다.
                    expires_at=created.expires_at,
                )

        store_id = str(store.id)

        # 5 되돌릴 수 없는 관리 이벤트라 audit 그룹으로 남긴다(Loki 가 그 키로 집계한다).
        #   **경계 밖이다** — 안에서 적으면 롤백된 생성도 로그에 남는다.
        logger.info(
            "매장 생성",
            extra={
                "_obs": {
                    "event": "store_created",
                    "log_group": "audit",
                    "payload": {
                        "store_id": store_id,
                        "store_name": store.name,
                        "store_type": store.store_type,
                        "owner_invitation_issued": invitation is not None,
                    },
                }
            },
        )
        # 6 평문 키는 이 반환에서만 노출된다(저장소엔 해시만 남는다).
        return StoreCreatedResult(id=store_id, name=store.name, owner_invitation=invitation)
