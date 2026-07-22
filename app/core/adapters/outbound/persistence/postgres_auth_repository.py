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
    RefreshToken as _RefreshTokenEntity,
)
from app.core.adapters.outbound.persistence.orm.member import (
    Member as _MemberEntity,
    Membership as _MembershipEntity,
)
from app.core.adapters.outbound.persistence.orm.store import (
    Store as _StoreEntity,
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
        select(_MemberEntity, _StoreEntity, _MembershipEntity)
        .select_from(
            _MembershipEntity.__table__.join(
                _MemberEntity.__table__, _MemberEntity.id == _MembershipEntity.member_id
            ).join(_StoreEntity, _StoreEntity.id == _MembershipEntity.store_id)
        )
        .where(
            _MembershipEntity.member_id == member_id,
            _MembershipEntity.status == "active",
            _MemberEntity.status == "active",
            _MemberEntity.withdrawn_at.is_(None),
        )
        .limit(1)
    )
    if store_id is not None:
        stmt = stmt.where(_MembershipEntity.store_id == store_id)
    return stmt


class PostgresAuthRepository:
    """인증/매장연결 저장소 — O5 ORM화(07-ORM-전환-설계.md §5-1 확장, §8 O5).

    entity CRUD(초대 수락 시 멤버십 생성, 초대키 발급/폐기, refresh token
    생성/조회/회전/폐기)와 초대 lock+검증 read·발급/폐기 가드 read는 모두
    SQLAlchemy 표현식(`select()`/`update()`/`with_for_update()`/`exists()` 등,
    §4-1 select()-only 규약)으로 표현한다. 초대 lock+검증 SELECT
    (`use_invitation_to_create_membership`), `create_store_invitation`/
    `revoke_active_store_invitation`의 `stores` 락(`FOR UPDATE`)·rate-limit·
    존재확인 가드, `_raise_invitation_error`의 진단 read는 raw `text()`에서
    Core 표현식으로 이식됐다 — `FOR UPDATE OF si`는 `.with_for_update(of=
    _StoreInvitationEntity)`, `now() - make_interval(secs => N)` 쿨다운은
    bind되는 `timedelta`(psycopg가 interval로 송신)로 등가 이식한다.

    이제 raw `text()` SQL은 이 어댑터에 하나도 없다 — 아래 세 부류까지 전량
    SQLAlchemy Core 표현식으로 이식됐다(원자성/결과 동일성은 라이브 DB parity로
    검증):
    - `find_or_create_member_by_oauth`의 claim-or-upsert — 조건부 claim
      (`update(...).returning(...).cte("claimed")`) + `pg_insert(...).from_select
      (...).on_conflict_do_update(...)` upsert를 `union_all(...).limit(1)`로 묶은
      단일 CTE 문. `session.add()`로 쪼개지 않아 원자성을 유지한다(O1 INSERT…
      SELECT/O4 `upsert_hub`와 같은 클래스). `:can_claim_pending`/`:pending_subject`
      /`:email_normalized`/`:insert_name`은 이름 있는 `bindparam`으로 실린다.
    - `find_active_membership_context_by_member_id(_and_store_id)` — members+
      stores+memberships 조인 합성 dataclass read를 모듈 레벨
      `_membership_context_select()` Core select로 공유 표현한다.
    - `ensure_dev_membership_context`/`_ensure_dev_mobile_test_data` — dev
      전용 시드 경로. 매핑된 런타임 엔티티(`orm/` 패키지) 대상
      `pg_insert(...).on_conflict_do_update(...)`(부분 유니크 인덱스 타깃은
      `index_where=`로) upsert + `func.jsonb_build_object/array` jsonb 시드 +
      `now() - literal(timedelta)` interval로 표현. 개발 전용 경로도 정책상
      동일하게 표현식화한다.

    `stores`/`aircons`/`hubs`/`nodes`/`control_policies`/`sensor_readings`/
    `comfort_feedback`/`control_decisions`/`device_commands`는 이제 declarative
    엔티티(`orm/` 패키지)로 매핑됐다 — 과거 이 어댑터 상단에
    두던 경량 `table()` Core 핸들 9개를 걷어내고 엔티티로 교체했다. 잠금·가드·
    조인 read는 `select(_StoreEntity.…)`/`.with_for_update()`로 원자성을 그대로
    유지하고, dev seed upsert도 각 엔티티에 `pg_insert`한다. advisory 락
    (`_email_normalized` 클레임)은 O3와 동형으로 `func.pg_advisory_xact_lock(
    func.hashtext(func.lower(...)))`로 이식한다(§7 R5). `members`/`memberships`
    엔티티는 O3(`orm/member.py`)가, `stores`는 O6(`orm/store.py`)가, 나머지는
    `orm/` 패키지의 각 파일이 이미 매핑한 것을 재사용— 같은 테이블을 이 어댑터에서
    다시 매핑하지 않는다. 파일별 테이블 슬라이스는 `orm/__init__.py` docstring이 단일 출처.

    메서드 하나 = `Session` 하나(open→flush→commit/rollback→close, §4-4) —
    구 "메서드=트랜잭션"(`engine.begin()`) 경계를 그대로 보존한다.

    O5는 auth의 독립 엔진(구 `postgres_auth_repository.py:58 create_engine`)을
    완전히 제거한다 — container가 소유한 프로세스 단일 `sessionmaker`를
    주입받는다(§4-3/§4-4, O0-1/O0-2에서 예고된 2엔진→1엔진 병합의 완결).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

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

        dev 전용 seed 구현은 `dev_seed` 모듈로 분리했다(위치만 이동, 동작 동일).
        저장소는 포트 계약(시그니처)만 유지한 채 얇게 위임한다. `dev_seed`가
        저장소의 `_membership_context_select`/`_context`를 재사용하므로, 순환
        import을 피하려 여기서 지연 import 한다(저장소는 top-level에서 dev_seed를
        import하지 않는다).
        """
        from app.core.adapters.outbound.persistence import dev_seed

        return dev_seed.ensure_dev_membership_context(self.session_factory)

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.session_factory() as session:
            session.execute(
                update(_RefreshTokenEntity)
                .where(
                    _RefreshTokenEntity.member_id == member_id,
                    _RefreshTokenEntity.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
            )
            entity = _RefreshTokenEntity(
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
                select(_RefreshTokenEntity).where(_RefreshTokenEntity.id == token_id)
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
                    update(_RefreshTokenEntity)
                    .where(
                        _RefreshTokenEntity.id == current_token_id,
                        _RefreshTokenEntity.revoked_at.is_(None),
                    )
                    .values(revoked_at=func.now())
                ),
            )
            if result.rowcount != 1:
                raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
            entity = _RefreshTokenEntity(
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
                update(_RefreshTokenEntity)
                .where(_RefreshTokenEntity.id == token_id)
                .values(revoked_at=func.coalesce(_RefreshTokenEntity.revoked_at, func.now()))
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
    def _refresh_token_from_entity(entity: _RefreshTokenEntity) -> AuthRefreshToken:
        return AuthRefreshToken(
            id=entity.id,
            member_id=entity.member_id,
            expires_at=entity.expires_at,
            revoked_at=entity.revoked_at,
        )
