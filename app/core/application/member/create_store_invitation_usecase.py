"""매장 연결 키(owner 초대코드) 발급 유즈케이스 모듈.

목적: 매장 소유자를 초대하기 위한 1회용 연결 키를 발급한다.
핵심책임:
  - 사람이 전화로 받아치기 쉬운 평문 연결 키 생성(혼동 문자 제거 알파벳).
  - 만료시각·역할 등 발급 메타를 확정하고 포트에 저장을 위임.
  - 평문 키를 담은 결과 DTO를 호출측(inbound 어댑터)에 1회 반환.
주의: 중복 발급·rate limit·매장 부재 같은 실제 규칙 판정은 이 유스케이스가 아니라
      저장소(어댑터) 쪽에 있다 — 여기서 찾지 말 것.
주요 협력자:
  - ports.repositories.member_repository.MemberRepository (저장/검증을 담당하는 outbound 포트)
  - domain.models.auth.StoreInvitationIssued (발급 결과 DTO)
"""

import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.core.domain.models.auth import StoreInvitationIssued
from app.core.ports.repositories.member_repository import MemberRepository

# Crockford Base32에서 헷갈리는 문자(I·L·O·U)와 0·1을 뺀 30자.
# 전화기로 받아치기 쉽고 대소문자/혼동 오타에 강하다.
_CONNECTION_KEY_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
_CONNECTION_KEY_LENGTH = 8
_INVITE_ROLE = "owner"
_EXPIRES_IN = timedelta(days=7)


def _generate_connection_key() -> str:
    # secrets.choice = CSPRNG. 초대코드는 추측 시 매장 탈취로 이어지므로 random 대신 필수.
    return "".join(secrets.choice(_CONNECTION_KEY_ALPHABET) for _ in range(_CONNECTION_KEY_LENGTH))


class CreateStoreInvitationUsecase:
    """매장 연결 키(owner 초대코드) 발급 유즈케이스.

    평문 연결 키를 생성해 repository에 넘기고(저장은 해시만), 평문 키를 한 번만 반환한다.
    소유자 중복·rate limit·매장 부재 검증은 repository 트랜잭션에서 이뤄진다.
    """

    def __init__(self, member_repository: MemberRepository):
        # 구체 구현이 아닌 포트(Protocol/ABC)를 주입받아 의존성 역전을 유지.
        self._member_repository = member_repository

    def execute(
        self,
        store_id: UUID,
        created_by_member_id: str | None,
    ) -> StoreInvitationIssued:
        connection_key = _generate_connection_key()
        # 만료는 UTC 기준으로 계산 — 서버/DB 타임존 차이로 인한 조기·지연 만료를 방지.
        expires_at = datetime.now(timezone.utc) + _EXPIRES_IN
        # 발급 주체가 없을 수도 있음(시스템/미인증 경로) → None 허용, 있으면 UUID로 정규화.
        created_by = UUID(created_by_member_id) if created_by_member_id else None

        # 저장 시 중복/rate limit/매장부재 검증은 포트 구현(트랜잭션)이 책임진다.
        self._member_repository.create_store_invitation(
            store_id=store_id,
            connection_key=connection_key,
            invite_role=_INVITE_ROLE,
            expires_at=expires_at,
            created_by_member_id=created_by,
        )

        # 평문 connection_key는 이 반환에서만 노출된다(저장소엔 해시만 남음).
        return StoreInvitationIssued(
            store_id=store_id,
            connection_key=connection_key,
            invite_role=_INVITE_ROLE,
            expires_at=expires_at,
        )
