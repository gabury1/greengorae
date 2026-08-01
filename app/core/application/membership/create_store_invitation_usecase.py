"""매장 연결 키(owner 초대코드) 발급 유스케이스.

목적: 매장 소유자를 초대하기 위한 1회용 연결 키를 발급한다.
핵심 책임:
  - 사람이 전화로 받아치기 쉬운 평문 연결 키 생성(혼동 문자 제거 알파벳).
  - 그 키를 **대조 형태(해시)로 옮겨** 초대 엔티티를 세우고 원자 `issue` 에 넘긴다.
  - 평문 키를 담은 결과 DTO를 호출측(inbound 어댑터)에 1회 반환.

**해싱이 왜 여기로 왔나.** 원자 `issue(invitation: StoreInvitation)` 가 엔티티를 받게 되면서
`code_hash` 는 엔티티가 들고 오는 값이 됐다. 원본 키를 만들어 한 번만 노출하는 일이 여기서
일어나므로, 그것을 저장 형태로 옮기는 일도 여기다. 규칙 자체(`strip().lower()` + HMAC)는
도메인이 소유한다 — `domain.services.member.invite_code.hash_invite_code`. 소비 쪽(어댑터의
`redeem`)이 **같은 함수**를 쓰고, 한쪽만 고치면 발급한 키로 합류가 안 된다(예외도 로그도
없이 AUTH_INVITE_INVALID 만 나온다).

주의: 중복 발급·rate limit·매장 부재 같은 실제 규칙 판정은 이 유스케이스가 아니라 원자
      `issue` 안(트랜잭션)에 있다 — 여기서 찾지 말 것.
주요 협력자:
  - ports.repositories.store_invitation_repository.StoreInvitationRepository (원자 `issue`)
  - domain.models.member.store_invitation.StoreInvitation (발급 팩토리)
  - domain.models.auth.read_models.StoreInvitationIssued (발급 결과 DTO)
"""

import secrets
from datetime import timedelta
from uuid import UUID

from app.common.clock import utc_now
from app.core.domain.models.auth.read_models import StoreInvitationIssued
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.domain.services.member.invite_code import hash_invite_code
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository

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


class CreateStoreInvitationUsecase:
    """평문 연결 키를 생성해 해시로 옮겨 저장하고, 평문 키를 한 번만 반환한다."""

    def __init__(
        self,
        store_invitation_repository: StoreInvitationRepository,
        *,
        invite_code_hash_secret: str,
        clock=utc_now,
    ):
        # 구체 구현이 아닌 포트(Protocol)를 주입받아 의존성 역전을 유지.
        self._store_invitation_repository = store_invitation_repository
        # 시크릿은 도메인이 아니다 — 소유자는 `Settings.invite_code_hash_secret` 이고
        # 배선은 container 가 진다(`invite_code.py` 모듈 docstring).
        self._invite_code_hash_secret = invite_code_hash_secret
        # 만료 산정 기준 시각. 전에는 이 파일이 `datetime.now(timezone.utc)` 를 직접 읽었다
        # (clock 규약 §3 의 잔여 인벤토리에 올라 있던 자리) — 주입으로 올린다.
        self.clock = clock

    def execute(
        self,
        store_id: UUID,
        created_by_member_id: str | None,
    ) -> StoreInvitationIssued:
        connection_key = _generate_connection_key()
        # 발급 주체가 없을 수도 있음(시스템/미인증 경로) → None 허용, 있으면 UUID로 정규화.
        created_by = UUID(created_by_member_id) if created_by_member_id else None

        # 만료는 UTC 기준으로 계산 — 서버/DB 타임존 차이로 인한 조기·지연 만료를 방지.
        # 만료 시각의 산정은 엔티티가 진다(판정 `is_expired` 와 같은 자리).
        invitation = StoreInvitation.issue(
            store_id=store_id,
            code_hash=hash_invite_code(connection_key, secret=self._invite_code_hash_secret),
            role=_INVITE_ROLE,
            now=self.clock(),
            ttl=_EXPIRES_IN,
            created_by_member_id=created_by,
        )

        # 매장 부재·비운영·쿨다운 검증은 원자 `issue`(트랜잭션)가 책임진다.
        # ⚠️ 엔티티가 들고 온 `created_at`(앱 시계)은 **저장되지 않는다** — 쿨다운 술어가
        # DB 시계와 비교하기 때문이다(어댑터 `.values()` 옆 주석 · clock 규약 §4·§6).
        self._store_invitation_repository.issue(invitation)

        # 평문 connection_key는 이 반환에서만 노출된다(저장소엔 해시만 남음).
        return StoreInvitationIssued(
            store_id=store_id,
            connection_key=connection_key,
            invite_role=_INVITE_ROLE,
            expires_at=invitation.expires_at,
        )
