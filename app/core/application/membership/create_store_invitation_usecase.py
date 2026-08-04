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

import secrets
from datetime import timedelta
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.common.clock import utc_now
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.domain.services.member.invite_code import hash_invite_code
from app.core.domain.services.member_service import ensure_store_invitable
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.unit_of_work import UnitOfWork

# Crockford Base32에서 헷갈리는 문자(I·L·O·U)와 0·1을 뺀 30자.
# 전화기로 받아치기 쉽고 대소문자/혼동 오타에 강하다.
_CONNECTION_KEY_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
_CONNECTION_KEY_LENGTH = 8
# owner 연결 키만 발급한다. 유스케이스가 고정 상수로 못박아, 호출측이 임의 역할을 넘겨
# 다른 역할 초대를 만드는 실수를 원천 차단한다(`revoke` 쪽과 같은 규율).
_INVITE_ROLE = StoreRole.OWNER
_EXPIRES_IN = timedelta(days=7)


def _generate_connection_key() -> str:
    # secrets.choice = CSPRNG. 초대코드는 추측 시 매장 탈취로 이어지므로 random 대신 필수.
    return "".join(secrets.choice(_CONNECTION_KEY_ALPHABET) for _ in range(_CONNECTION_KEY_LENGTH))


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
        connection_key = _generate_connection_key()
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

            # (2) 지금 그 (매장, 역할) 자리를 차지한 열린 초대를 걷는다. 부분 UNIQUE
            #     `uq_store_invitations_open_per_store_role` 상 0 아니면 1이다.
            #     ⚠️ **만료를 거르지 않는다** — 만료된 열린 행도 그 자리를 차지하고 있어서,
            #     안 걷으면 아래 INSERT 가 부분 UNIQUE 에 걸린다. 폐기(delete 엔드포인트)와
            #     술어가 다른 자리이고, 그 차이가 SQL 두 문장이 아니라 여기 한 줄로 산다.
            #     ⚠️ 이 읽기는 **잠그지 않는다.** 여기와 `update` 의 `FOR UPDATE` 사이에
            #     그 키로 합류가 커밋되면 잠긴 행은 이미 쓰인 행인데, 그때 폐기를 찍으면
            #     안 된다 — 판정은 엔티티가 진다(`StoreInvitation.revoke` 의 `is_open`
            #     가드). 소비된 행은 이미 부분 UNIQUE 슬롯을 비웠으므로 아래 INSERT 는
            #     그대로 지나간다.
            for open_one in self._store_invitation_repository.find_all(
                store_id=store_id,
                invite_role=_INVITE_ROLE,
                used_at=None,
                revoked_at=None,
            ):
                self._store_invitation_repository.update(
                    open_one.id, lambda invitation: invitation.revoke(now=now)
                )

            # (3) 만료 시각의 산정은 엔티티가 진다(판정 `is_expired` 와 같은 자리).
            #     ⚠️ 엔티티가 들고 온 `created_at`(앱 시계)은 **저장되지 않는다** — 쿨다운
            #     술어가 DB 시계와 비교하기 때문이다(어댑터 `.values()` 옆 주석 · 규약 §6).
            created = self._store_invitation_repository.create(
                StoreInvitation.issue(
                    store_id=store_id,
                    code_hash=hash_invite_code(connection_key, secret=self._invite_code_hash_secret),
                    role=_INVITE_ROLE,
                    now=now,
                    ttl=_EXPIRES_IN,
                    created_by_member_id=created_by,
                )
            )

        # 평문 connection_key는 이 반환에서만 노출된다(저장소엔 해시만 남음).
        # 만료 시각은 **저장된 행**의 값이다 — C 슬롯이 RETURNING 으로 재구성해 준다.
        return StoreInvitationIssued(
            store_id=store_id,
            connection_key=connection_key,
            invite_role=_INVITE_ROLE,
            expires_at=created.expires_at,
        )
