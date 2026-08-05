"""매장 연결 키(owner 초대코드) 발급 유스케이스.

목적: 매장 소유자를 초대하기 위한 1회용 연결 키를 발급한다.
핵심 책임:
  - 사람이 전화로 받아치기 쉬운 평문 연결 키 생성(혼동 문자 제거 알파벳).
  - 그 키를 **대조 형태(해시)로 옮겨** 초대 엔티티를 세운다.
  - **재발급 조율** — 선행 열린 초대 폐기 + 새 행 생성을 `UnitOfWork` 로 한 트랜잭션에 둔다.
  - 평문 키를 담은 결과 DTO를 호출측(inbound 어댑터)에 1회 반환.

**조율이 왜 여기로 왔나**(2026-08-02). 전에는 원자 `StoreInvitationRepository.issue` 가
"매장 상태 판정 + 쿨다운 + 선행 폐기 + INSERT" 를 한 메서드에 묶고 있었다. 묶여 있던 이유는
원자성이 아니라 **트랜잭션 경계가 어댑터에만 있어서**였고, `UnitOfWork` 가 그것을 푼다.
그래서 판정은 도메인(`ensure_store_invitable`)이, 조율은 여기가, 저장은 어댑터가 진다.

⚠️ **쿨다운(30초)만 어댑터에 남았다.** 층이 아니라 **시계** 때문이다 — 술어가
`created_at > now() - 30s` 로 DB 시계끼리 비교한다(어댑터 `_ensure_not_rate_limited`).
그래서 429 는 아래 `create` 호출에서 나오고, 그 시점엔 선행 폐기 UPDATE 가 이미
발행돼 있다 — 예외가 UoW 블록을 빠져나가며 **롤백**되므로 밖에서 본 결과는 전과 같다
(429 + 아무것도 안 바뀜).

**해싱이 왜 여기인가.** 원본 키를 만들어 한 번만 노출하는 일이 여기서 일어나므로, 그것을
저장 형태로 옮기는 일도 여기다. 규칙 자체(`strip().lower()` + HMAC)는 도메인이 소유한다 —
`domain.services.member.invite_code.hash_invite_code`. 소비 쪽
(`application/auth/redeem_store_invitation_usecase.py`)이 **같은 함수·같은 시크릿**을 쓰고,
한쪽만 고치면 발급한 키로 합류가 안 된다(예외도 로그도 없이 AUTH_INVITE_INVALID 만 나온다).

주요 협력자:
  - ports.unit_of_work.UnitOfWork (폐기 + 발급의 트랜잭션 경계)
  - ports.repositories.store_invitation_repository.StoreInvitationRepository (find_all·update·create)
  - ports.repositories.store_repository.StoreRepository (발급 대상 매장을 엔티티로 읽는다)
  - domain.services.member_service.ensure_store_invitable (매장 존재·연결 가능 판정)
  - domain.models.member.store_invitation.StoreInvitation (발급 팩토리)
  - domain.models.auth.read_models.StoreInvitationIssued (발급 결과 DTO)
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.membership.store_invitation_issuing import (
    issue_owner_invitation_in_transaction,
)
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.services.member.invite_code import generate_invite_code, hash_invite_code
from app.core.domain.services.member_service import ensure_store_invitable
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.unit_of_work import UnitOfWork


@dataclass(frozen=True)
class StoreInvitationIssued:
    """발급된 연결 키 한 장 — 화면이 그대로 보여준다.

    ⚠️ `connection_key` 는 **평문 그대로 나가는 유일한 순간**이다. 저장은 해시로 하므로
    이 응답을 놓치면 같은 키를 다시 볼 수 없다(재발급만 가능).
    """

    store_id: UUID  # 이 키가 붙은 매장
    connection_key: str  # 점주에게 전달할 평문 키. 다시 조회할 수 없다
    invite_role: StoreRole  # 이 키로 합류하면 받는 역할
    expires_at: datetime  # 만료 시각(UTC). 지나면 소비되지 않는다


class CreateStoreInvitationUsecase:
    """평문 연결 키를 생성해 해시로 옮겨 저장하고, 평문 키를 한 번만 반환한다."""

    def __init__(
        self,
        store_invitation_repository: StoreInvitationRepository,
        store_repository: StoreRepository,
        unit_of_work: UnitOfWork,
        *,
        invite_code_hash_secret: str,
        clock=utc_now,
    ):
        # 구체 구현이 아닌 포트(Protocol)를 주입받아 의존성 역전을 유지.
        self._store_invitation_repository = store_invitation_repository
        # 발급 대상 매장의 **상태**가 필요하다 — `StoreQueries.exists` 로는 답이 안 된다
        # (그쪽은 존재만 말한다). 그래서 R 슬롯으로 엔티티를 읽는다.
        self._store_repository = store_repository
        self._unit_of_work = unit_of_work
        # 시크릿은 도메인이 아니다 — 소유자는 `Settings.invite_code_hash_secret` 이고
        # 배선은 container 가 진다(`invite_code.py` 모듈 docstring).
        self._invite_code_hash_secret = invite_code_hash_secret
        self.clock = clock

    def execute(
        self,
        store_id: UUID,
        created_by_member_id: str | None,
    ) -> StoreInvitationIssued:
        connection_key = generate_invite_code()
        # 발급 주체가 없을 수도 있음(시스템/미인증 경로) → None 허용, 있으면 UUID로 정규화.
        created_by = UUID(created_by_member_id) if created_by_member_id else None
        # 한 번만 읽어 폐기 시각·발급 시각·만료 산정이 같은 값을 쓰게 한다.
        now = self.clock()

        with self._unit_of_work:
            # (1) 매장 존재·연결 가능 판정. **판정은 도메인이 진다** — 여기는 엔티티에서
            #     읽은 상태 문자열(또는 매장이 없으면 None)을 넘길 뿐이다.
            #     ⚠️ 이 읽기는 저장값 그대로의 엄격한 재구성이라, 깨진 `schedule` JSONB 를
            #     가진 매장에서는 409/404 대신 번역 없는 500 이 난다. 존재만 묻는 자리
            #     (`StoreQueries.exists`)와 달리 여기는 **상태**가 필요해 피할 수 없다.
            store = self._store_repository.find(store_id)
            ensure_store_invitable(store.status.value if store is not None else None)

            # (2) 선 초대 폐기 + 새 행. 매장 생성에 딸린 발급(`CreateStoreUsecase`)이 같은
            #     조립을 자기 트랜잭션 안에서 쓰므로 경계를 안 여는 헬퍼로 갈라 뒀다.
            created = issue_owner_invitation_in_transaction(
                self._store_invitation_repository,
                store_id=store_id,
                code_hash=hash_invite_code(connection_key, secret=self._invite_code_hash_secret),
                created_by_member_id=created_by,
                now=now,
            )

        # 평문 connection_key는 이 반환에서만 노출된다(저장소엔 해시만 남음).
        # 만료 시각은 **저장된 행**의 값이다 — C 슬롯이 RETURNING 으로 재구성해 준다.
        return StoreInvitationIssued(
            store_id=store_id,
            connection_key=connection_key,
            invite_role=StoreInvitation.ISSUABLE_ROLE,
            expires_at=created.expires_at,
        )
