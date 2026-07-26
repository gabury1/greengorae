from collections.abc import Callable
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    func,
    select,
    update,
)
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, AuthErrorCode
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshTokenRow,
)
from app.core.adapters.outbound.persistence.orm.member import (
    MemberRow,
    MembershipRow,
)
from app.core.adapters.outbound.persistence.orm.store import (
    StoreRow,
)
from app.core.ports.repositories.auth_repository import (
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthRefreshToken,
    AuthStore,
)


def _membership_context_select(member_id: UUID, store_id: UUID | None = None):
    """활성 멤버십 컨텍스트 조인 read(members+stores+memberships)를 Core select로.

    `find_active_membership_context_by_member_id(_and_store_id)`와
    `ensure_dev_membership_context`의 컨텍스트 확인 SELECT가 공유한다 —
    구 raw SQL(`from memberships mship join members m ... join stores s ...`)과
    동일한 조인/필터를 표현식으로 낸다. 세 엔티티를 통째로 select 하므로
    컬럼 label(문자열)이 필요 없고, `_context()` 매퍼가 orm 객체 속성으로 읽어
    문자열 키 정합성 리스크가 없다.
    `store_id`가 주어지면 특정 매장으로 좁힌다(구 `_and_store_id` 변형).
    """
    # 세 엔티티를 통째로 select 한다(컬럼 label 대신). 각 엔티티가 자기 네임스페이스를
    # 가지므로 id/store_id 이름 충돌이 없고, _context() 매퍼가 orm 객체 속성(member.id 등)으로
    # 읽어 문자열 키(row["member_id"]) 정합성 리스크를 제거한다.
    stmt = (
        select(MemberRow, StoreRow, MembershipRow)
        .select_from(
            MembershipRow.__table__.join(MemberRow.__table__, MemberRow.id == MembershipRow.member_id).join(
                StoreRow, StoreRow.id == MembershipRow.store_id
            )
        )
        .where(
            MembershipRow.member_id == member_id,
            MembershipRow.status == "active",
            MemberRow.status == "active",
            MemberRow.withdrawn_at.is_(None),
        )
        .limit(1)
    )
    if store_id is not None:
        stmt = stmt.where(MembershipRow.store_id == store_id)
    return stmt


class PostgresAuthRepository:
    """인증 저장소 어댑터 — 활성 멤버십 컨텍스트 조회와 refresh token 수명주기를
    Postgres에 SQLAlchemy 표현식으로 구현한다(포트 `AuthRepository` 구현).

    공개 메서드:
    - `find_active_membership_context_by_member_id` /
      `find_active_membership_context_by_member_id_and_store_id` — members+stores+
      memberships 조인 read. 둘 다 모듈 레벨 `_membership_context_select()`를
      공유하고, `_context()`가 orm 엔티티 튜플을 포트 값객체
      `AuthMembershipContext`로 변환한다. `_and_store_id` 변형은 특정 매장으로
      좁힌다.
    - `ensure_dev_membership_context` — dev 전용 시드 경로. 실제 구현(`dev_seed`
      모듈의 함수)은 이 저장소가 import하지 않는다 — container가 생성자로
      주입한 `dev_seed_fn` 콜러블을 호출만 한다. 이 저장소는 `dev_seed`가 무엇인지
      몰라도 되고(어댑터가 다른 어댑터를 아는 게 아니라 포트 뒤에서 협력하는 것), `dev_seed`
      쪽은 이 모듈의 `_membership_context_select`/`_context`를 그대로 재사용한다
      (dev 전용 코드가 프로덕션 코드를 아는 방향 — 반대는 아니다).
    - `create_refresh_token` / `find_refresh_token` / `rotate_refresh_token` /
      `revoke_refresh_token` — refresh token 발급·조회·회전·폐기. 발급은 같은
      member의 기존 활성 토큰을 먼저 폐기(`revoked_at`)한 뒤 새 토큰을 넣는다.
      회전은 현재 토큰이 활성일 때만 성공하고(그렇지 않으면
      `AUTH_REFRESH_TOKEN_REVOKED`), 새 토큰을 넣는다. 폐기는 멱등이다
      (`coalesce`로 이미 폐기된 시각을 보존).

    메서드 하나 = `Session` 하나(open→flush→commit/rollback→close) — 메서드=트랜잭션
    경계를 유지한다. 생성자로 주입받은 `sessionmaker`를 사용한다.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        dev_seed_fn: Callable[[sessionmaker[Session]], AuthMembershipContext] | None = None,
    ):
        self.session_factory = session_factory
        # dev 전용 시드 구현(`dev_seed.ensure_dev_membership_context`)은 container가
        # 주입한다 — 이 저장소가 `dev_seed` 모듈을 top-level/지연 어느 쪽으로도 import하지
        # 않게 하기 위함(어댑터가 다른 어댑터를 직접 부르지 않는다는 규율).
        self._dev_seed_fn = dev_seed_fn

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(_membership_context_select(member_id)).first()
        return self._context(row) if row else None

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(_membership_context_select(member_id, store_id)).first()
        return self._context(row) if row else None

    def ensure_dev_membership_context(self) -> AuthMembershipContext:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment.

        dev 전용 seed 구현은 `dev_seed` 모듈에 있다(위치만 이동, 동작 동일). 저장소는
        포트 계약(시그니처)만 유지한 채 생성자로 주입받은 `dev_seed_fn`을 호출만 한다 —
        `dev_seed` 모듈 자체를 import하지 않는다(어댑터가 다른 어댑터를 직접 부르지
        않는다는 규율. 배선은 container가 한다).

        Raises:
            RuntimeError: `dev_seed_fn`이 주입되지 않은 채(container를 거치지 않고)
                호출되면.
        """
        if self._dev_seed_fn is None:
            raise RuntimeError(
                "ensure_dev_membership_context requires dev_seed_fn to be injected (see container.py)"
            )
        return self._dev_seed_fn(self.session_factory)

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.session_factory() as session:
            session.execute(
                update(RefreshTokenRow)
                .where(
                    RefreshTokenRow.member_id == member_id,
                    RefreshTokenRow.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
            )
            entity = RefreshTokenRow(
                id=token_id,
                member_id=member_id,
                expires_at=expires_at,
            )
            session.add(entity)
            session.flush()
            token = self._refresh_token_from_entity(entity)
            session.commit()
        return token

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None:
        with self.session_factory() as session:
            entity = session.execute(
                select(RefreshTokenRow).where(RefreshTokenRow.id == token_id)
            ).scalar_one_or_none()
        return self._refresh_token_from_entity(entity) if entity is not None else None

    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.session_factory() as session:
            result = cast(
                CursorResult,
                session.execute(
                    update(RefreshTokenRow)
                    .where(
                        RefreshTokenRow.id == current_token_id,
                        RefreshTokenRow.revoked_at.is_(None),
                    )
                    .values(revoked_at=func.now())
                ),
            )
            if result.rowcount != 1:
                raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
            entity = RefreshTokenRow(
                id=next_token_id,
                member_id=member_id,
                expires_at=expires_at,
            )
            session.add(entity)
            session.flush()
            token = self._refresh_token_from_entity(entity)
            session.commit()
        return token

    def revoke_refresh_token(self, token_id: UUID) -> None:
        with self.session_factory() as session:
            session.execute(
                update(RefreshTokenRow)
                .where(RefreshTokenRow.id == token_id)
                .values(revoked_at=func.coalesce(RefreshTokenRow.revoked_at, func.now()))
            )
            session.commit()

    @staticmethod
    def _context(row) -> AuthMembershipContext:
        # row = (MemberOrm, StoreOrm, MembershipOrm) 튜플. 각 orm 엔티티 속성으로 읽어
        # 포트 값객체로 변환한다 — 오타는 속성접근이라 타입체커/런타임이 즉시 잡는다.
        member_orm, store_orm, membership_orm = row
        return AuthMembershipContext(
            member=AuthMember(
                id=member_orm.id,
                email=member_orm.email,
                name=member_orm.name,
                oauth_provider=member_orm.oauth_provider,
                status=member_orm.status,
                withdrawn_at=member_orm.withdrawn_at,
            ),
            store=AuthStore(
                id=store_orm.id,
                name=store_orm.name,
                address=store_orm.address,
                status=store_orm.status,
            ),
            membership=AuthMembership(
                id=membership_orm.id,
                member_id=membership_orm.member_id,
                store_id=membership_orm.store_id,
                store_role=membership_orm.store_role,
                status=membership_orm.status,
            ),
        )

    @staticmethod
    def _refresh_token_from_entity(entity: RefreshTokenRow) -> AuthRefreshToken:
        return AuthRefreshToken(
            id=entity.id,
            member_id=entity.member_id,
            expires_at=entity.expires_at,
            revoked_at=entity.revoked_at,
        )
