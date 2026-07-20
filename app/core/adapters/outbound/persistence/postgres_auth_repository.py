import hmac
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    bindparam,
    exists,
    false,
    func,
    literal,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, AuthErrorCode, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshToken as _RefreshTokenEntity,
    StoreInvitation as _StoreInvitationEntity,
)
from app.core.adapters.outbound.persistence.orm.member import (
    Member as _MemberEntity,
    Membership as _MembershipEntity,
)
from app.core.adapters.outbound.persistence.orm.store import (
    Store as _StoreEntity,
)
from app.core.ports.auth_repository import (
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthRefreshToken,
    AuthStore,
)


# 같은 매장 owner 연결 키를 연타 발급하지 못하게 하는 최소 간격.
_OWNER_INVITATION_COOLDOWN = timedelta(seconds=30)
_MEMBERSHIP_UNIQUENESS_CONSTRAINTS = frozenset(
    {
        "uq_memberships_active_member_one_store",
        "uq_memberships_member_id_store_id",
    }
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


def _is_membership_uniqueness_integrity_error(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name is not None:
        return constraint_name in _MEMBERSHIP_UNIQUENESS_CONSTRAINTS

    error_text = f"{exc} {orig}"
    return any(constraint in error_text for constraint in _MEMBERSHIP_UNIQUENESS_CONSTRAINTS)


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
      전용 시드 경로. 매핑된 런타임 엔티티(`orm/device.py`·`orm/store.py`) 대상
      `pg_insert(...).on_conflict_do_update(...)`(부분 유니크 인덱스 타깃은
      `index_where=`로) upsert + `func.jsonb_build_object/array` jsonb 시드 +
      `now() - literal(timedelta)` interval로 표현. 개발 전용 경로도 정책상
      동일하게 표현식화한다.

    `stores`/`aircons`/`hubs`/`nodes`/`control_policies`/`sensor_readings`/
    `comfort_feedback`/`control_decisions`/`device_commands`는 이제 declarative
    엔티티(`orm/device.py`·`orm/store.py`)로 매핑됐다 — 과거 이 어댑터 상단에
    두던 경량 `table()` Core 핸들 9개를 걷어내고 엔티티로 교체했다. 잠금·가드·
    조인 read는 `select(_StoreEntity.…)`/`.with_for_update()`로 원자성을 그대로
    유지하고, dev seed upsert도 각 엔티티에 `pg_insert`한다. advisory 락
    (`_email_normalized` 클레임)은 O3와 동형으로 `func.pg_advisory_xact_lock(
    func.hashtext(func.lower(...)))`로 이식한다(§7 R5). `members`/`memberships`
    엔티티는 O3(`orm/member.py`)가, `stores` 등은 O6(`orm/store.py`)가
    이미 매핑한 것을 재사용— 같은 테이블을 이 어댑터에서 다시 매핑하지 않는다.

    메서드 하나 = `Session` 하나(open→flush→commit/rollback→close, §4-4) —
    구 "메서드=트랜잭션"(`engine.begin()`) 경계를 그대로 보존한다.

    O5는 auth의 독립 엔진(구 `postgres_auth_repository.py:58 create_engine`)을
    완전히 제거한다 — container가 소유한 프로세스 단일 `sessionmaker`를
    주입받는다(§4-3/§4-4, O0-1/O0-2에서 예고된 2엔진→1엔진 병합의 완결).
    """

    def __init__(self, session_factory: sessionmaker[Session], invite_code_hash_secret: str):
        if not invite_code_hash_secret:
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        self.session_factory = session_factory
        self._invite_code_hash_secret = invite_code_hash_secret

    def find_or_create_member_by_oauth(
        self,
        oauth_provider: str,
        oauth_subject: str,
        email_normalized: str | None,
        name: str | None,
        resolved_name: str,
        can_claim: bool,
    ) -> AuthMember:
        # 도메인 규칙(정규화·claim 판정·기본 이름)은 usecase 가 적용해 넘긴다 —
        # 저장소는 결과값(email_normalized·resolved_name·can_claim)만 받아 SQL에 싣는다.
        # 아래 둘은 저장소(인프라) 관심사 — uuid 채번 전략, pending 계정 식별 DB 규약.
        new_id = uuid7()
        pending_subject = f"pending:{email_normalized}" if email_normalized else None

        members_t = _MemberEntity.__table__
        return_cols = (
            members_t.c.id,
            members_t.c.email,
            members_t.c.name,
            members_t.c.oauth_provider,
            members_t.c.status,
            members_t.c.withdrawn_at,
        )

        # claimed: 검증된 이메일이 pending 계정을 이 oauth identity로 넘겨받는(claim)
        # 조건부 UPDATE...RETURNING을 CTE로. 구 raw의 서브셀렉트/정렬/락 프리 조건을
        # 그대로 이식한다 — `:can_claim_pending`(bool 바인드)이 false면 매칭 0행.
        pending = members_t.alias("pending")
        existing = members_t.alias("existing")
        pending_id = (
            select(pending.c.id)
            .where(
                bindparam("can_claim_pending", can_claim),
                pending.c.oauth_subject == bindparam("pending_subject", pending_subject),
                # None이어도 `IS NULL`이 아니라 `lower(email) = :param`으로 나가도록
                # bindparam으로 고정 — 구 raw `lower(pending.email) = :email_normalized`와
                # 동일(can_claim_pending=false면 상단 바인드로 어차피 매칭 0).
                func.lower(pending.c.email)
                == bindparam("email_normalized", email_normalized),
                pending.c.is_platform_admin == false(),
                pending.c.status == "active",
                pending.c.withdrawn_at.is_(None),
                ~exists(
                    select(literal(1))
                    .select_from(existing)
                    .where(
                        existing.c.oauth_provider == oauth_provider,
                        existing.c.oauth_subject == oauth_subject,
                    )
                ),
            )
            .order_by(pending.c.created_at.asc(), pending.c.id.asc())
            .limit(1)
            .scalar_subquery()
        )
        claimed = (
            update(members_t)
            .where(members_t.c.id == pending_id)
            .values(
                oauth_provider=oauth_provider,
                oauth_subject=oauth_subject,
                email=func.coalesce(
                    bindparam("claim_email", email_normalized), members_t.c.email
                ),
                name=func.coalesce(bindparam("claim_name", name), members_t.c.name),
                updated_at=func.now(),
            )
            .returning(*return_cols)
            .cte("claimed")
        )

        # upserted: claim이 없을 때만(WHERE NOT EXISTS claimed) 새 oauth identity를
        # INSERT하되 (oauth_provider, oauth_subject) 충돌 시 기존 행을 갱신하는
        # ON CONFLICT DO UPDATE. INSERT...SELECT + 조건부 claim 참조 + upsert를
        # 단일 문으로 유지(원자성).
        insert_source = select(
            literal(new_id),
            literal(oauth_provider),
            literal(oauth_subject),
            bindparam("insert_email", email_normalized),
            bindparam("insert_name", resolved_name),
        ).where(~exists(select(literal(1)).select_from(claimed)))
        upsert_stmt = pg_insert(members_t).from_select(
            ["id", "oauth_provider", "oauth_subject", "email", "name"],
            insert_source,
        )
        upserted = (
            upsert_stmt.on_conflict_do_update(
                index_elements=["oauth_provider", "oauth_subject"],
                set_={
                    "email": func.coalesce(upsert_stmt.excluded.email, members_t.c.email),
                    "name": func.coalesce(
                        bindparam("upsert_name", name), members_t.c.name
                    ),
                },
            )
            .returning(*return_cols)
            .cte("upserted")
        )

        final = (
            select(
                claimed.c.id,
                claimed.c.email,
                claimed.c.name,
                claimed.c.oauth_provider,
                claimed.c.status,
                claimed.c.withdrawn_at,
            )
            .union_all(
                select(
                    upserted.c.id,
                    upserted.c.email,
                    upserted.c.name,
                    upserted.c.oauth_provider,
                    upserted.c.status,
                    upserted.c.withdrawn_at,
                )
            )
            .limit(1)
        )

        with self.session_factory() as session:
            if email_normalized:
                session.execute(
                    select(func.pg_advisory_xact_lock(func.hashtext(func.lower(email_normalized))))
                )
            row = session.execute(final).mappings().first()
            session.commit()
        return self._member(row)

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(
                _membership_context_select(member_id)
            ).first()
        return self._context(row) if row else None

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(
                _membership_context_select(member_id, store_id)
            ).first()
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

    def use_invitation_to_create_membership(
        self,
        member_id: UUID,
        invite_code: str,
    ) -> AuthMembershipContext:
        code_hash = self._hash_invite_code(invite_code)
        membership_id = uuid7()
        try:
            with self.session_factory() as session:
                invitation = session.execute(
                    # 세 엔티티를 통째로 select(컬럼 label 대신) — 각 엔티티가 자기
                    # 네임스페이스를 가져 id/store_id 이름 충돌이 없고, 아래 orm 속성
                    # 접근(invitation_orm.store_id 등)이 문자열 키 정합성 리스크를 없앤다.
                    select(_StoreInvitationEntity, _MemberEntity, _StoreEntity)
                    .select_from(
                        _StoreInvitationEntity.__table__.join(
                            _StoreEntity, _StoreEntity.id == _StoreInvitationEntity.store_id
                        ).join(_MemberEntity.__table__, _MemberEntity.id == member_id)
                    )
                    .where(
                        _StoreInvitationEntity.code_hash == code_hash,
                        _StoreInvitationEntity.revoked_at.is_(None),
                        _StoreInvitationEntity.used_at.is_(None),
                        _StoreInvitationEntity.expires_at >= func.now(),
                        _StoreEntity.status.in_(("ACTIVE", "ONBOARDING")),
                        _MemberEntity.status == "active",
                        _MemberEntity.withdrawn_at.is_(None),
                        ~exists(
                            select(literal(1))
                            .select_from(_MembershipEntity)
                            .where(
                                _MembershipEntity.member_id == member_id,
                                _MembershipEntity.status == "active",
                            )
                        ),
                    )
                    # `FOR UPDATE OF store_invitations` — 초대행만 잠근다(원본 `for update
                    # of si`와 동일 대상). stores/members 조인행은 잠그지 않는다.
                    .with_for_update(of=_StoreInvitationEntity)
                ).first()
                if invitation is None:
                    self._raise_invitation_error(session, code_hash, member_id)

                # (StoreInvitation, Member, Store) 3-튜플 언팩 — orm 속성으로 읽어
                # 오타를 타입체커/런타임이 즉시 잡는다(구 문자열 label dict 대체).
                invitation_orm, member_orm, store_orm = invitation

                # entity CRUD(§5-1 확장): 잠금·유효성 판정은 위 조인 read가 끝냈으니
                # 실제 쓰기(멤버십 생성, 초대 소진 표시)는 ORM으로 치환한다.
                membership_entity = _MembershipEntity(
                    id=membership_id,
                    member_id=member_id,
                    store_id=invitation_orm.store_id,
                    store_role=invitation_orm.invite_role,
                    status="active",
                )
                session.add(membership_entity)
                session.flush()

                session.execute(
                    update(_StoreInvitationEntity)
                    .where(_StoreInvitationEntity.id == invitation_orm.id)
                    .values(used_at=func.now())
                )

                # 방금 만든 membership_entity + 위 read의 member/store 엔티티로 컨텍스트를
                # 직접 조립한다(_context 는 (Member,Store,Membership) 튜플 전용이고, 여기
                # read엔 membership 엔티티가 없어 재사용하지 못한다).
                context = AuthMembershipContext(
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
                        id=membership_entity.id,
                        member_id=membership_entity.member_id,
                        store_id=membership_entity.store_id,
                        store_role=membership_entity.store_role,
                        status=membership_entity.status,
                    ),
                )
                session.commit()
            return context
        except IntegrityError as exc:
            if _is_membership_uniqueness_integrity_error(exc):
                raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE) from exc
            raise

    def create_store_invitation(
        self,
        store_id: UUID,
        connection_key: str,
        invite_role: str,
        expires_at: datetime,
        created_by_member_id: UUID | None,
    ) -> None:
        code_hash = self._hash_invite_code(connection_key)
        invitation_id = uuid7()
        with self.session_factory() as session:
            # stores 락 — `Store` 엔티티(O6, orm/store.py)에 대한 Core select +
            # FOR UPDATE로 행을 잠근다(구 경량 `table()` 핸들 대체).
            store = session.execute(
                select(_StoreEntity.status).where(_StoreEntity.id == store_id).with_for_update()
            ).mappings().first()
            if store is None:
                raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
            # 소비 게이트(ACTIVE/ONBOARDING)에서 영원히 거부될 죽은 키는 발급 자체를 막는다.
            if store["status"] not in ("ACTIVE", "ONBOARDING"):
                raise AppException(DashboardErrorCode.STORE_NOT_CONNECTABLE)

            # 쿨다운 비교는 created_at(server_default now() = DB 시계)과 같은 시계로 —
            # 앱 호스트 시계와 섞으면 clock skew로 rate limit이 죽거나 계속 걸린다.
            # revoked/used 행도 윈도우 안이면 카운트한다(폐기-재발급 스팸도 스로틀).
            recent = session.execute(
                select(literal(1))
                .select_from(_StoreInvitationEntity)
                .where(
                    _StoreInvitationEntity.store_id == store_id,
                    _StoreInvitationEntity.invite_role == "owner",
                    # `now() - make_interval(secs => 30)`과 등가 — DB now()에서 쿨다운
                    # 만큼 뺀 임계시각. bind되는 timedelta를 psycopg가 interval로 보낸다.
                    _StoreInvitationEntity.created_at
                    > func.now() - literal(_OWNER_INVITATION_COOLDOWN),
                )
                .limit(1)
            ).first()
            if recent is not None:
                raise AppException(DashboardErrorCode.INVITATION_RATE_LIMITED)

            # attribution은 있으면 좋은 값 — 세션의 member가 members에 없으면(삭제/dev 엣지)
            # FK 위반으로 500 나는 대신 null로 낮춘다. 발급 자체는 막지 않는다.
            if created_by_member_id is not None:
                member_exists = session.execute(
                    select(literal(1)).where(_MemberEntity.id == created_by_member_id).limit(1)
                ).first()
                if member_exists is None:
                    created_by_member_id = None

            # 아직 안 쓴 미만료 owner 초대는 폐기 — owner 초대코드는 최신 키 하나만 유효.
            session.execute(
                update(_StoreInvitationEntity)
                .where(
                    _StoreInvitationEntity.store_id == store_id,
                    _StoreInvitationEntity.invite_role == "owner",
                    _StoreInvitationEntity.used_at.is_(None),
                    _StoreInvitationEntity.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
            )

            session.add(
                _StoreInvitationEntity(
                    id=invitation_id,
                    store_id=store_id,
                    code_hash=code_hash,
                    invite_role=invite_role,
                    expires_at=expires_at,
                    created_by_member_id=created_by_member_id,
                )
            )
            session.flush()
            session.commit()

    def revoke_active_store_invitation(
        self,
        store_id: UUID,
        invite_role: str,
    ) -> int:
        with self.session_factory() as session:
            store = session.execute(
                select(literal(1)).select_from(_StoreEntity).where(_StoreEntity.id == store_id).with_for_update()
            ).first()
            if store is None:
                raise AppException(DashboardErrorCode.STORE_NOT_FOUND)

            result = cast(
                CursorResult,
                session.execute(
                    update(_StoreInvitationEntity)
                    .where(
                        _StoreInvitationEntity.store_id == store_id,
                        _StoreInvitationEntity.invite_role == invite_role,
                        _StoreInvitationEntity.used_at.is_(None),
                        _StoreInvitationEntity.revoked_at.is_(None),
                        _StoreInvitationEntity.expires_at >= func.now(),
                    )
                    .values(revoked_at=func.now())
                ),
            )
            session.commit()
        return int(result.rowcount or 0)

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
            entity = _RefreshTokenEntity(id=token_id, member_id=member_id, expires_at=expires_at)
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
            entity = _RefreshTokenEntity(id=next_token_id, member_id=member_id, expires_at=expires_at)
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

    def _hash_invite_code(self, invite_code: str) -> str:
        normalized = invite_code.strip().lower()
        return hmac.digest(
            self._invite_code_hash_secret.encode("utf-8"),
            normalized.encode("utf-8"),
            "sha256",
        ).hex()

    def _raise_invitation_error(self, session: Session, code_hash: str, member_id: UUID) -> None:
        row = session.execute(
            # 진단용도 세 엔티티 통째 select — orm 속성 접근으로 문자열 label 제거.
            select(_StoreInvitationEntity, _StoreEntity, _MemberEntity)
            .select_from(
                _StoreInvitationEntity.__table__.join(
                    _StoreEntity, _StoreEntity.id == _StoreInvitationEntity.store_id
                ).join(_MemberEntity.__table__, _MemberEntity.id == member_id)
            )
            .where(_StoreInvitationEntity.code_hash == code_hash)
            .limit(1)
        ).first()
        if row is None:
            raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)
        inv_orm, store_orm, member_orm = row
        if inv_orm.revoked_at is not None:
            raise AppException(AuthErrorCode.AUTH_INVITE_REVOKED)
        if inv_orm.used_at is not None:
            raise AppException(AuthErrorCode.AUTH_INVITE_ALREADY_USED)
        if inv_orm.expires_at < datetime.now(tz=inv_orm.expires_at.tzinfo):
            raise AppException(AuthErrorCode.AUTH_INVITE_EXPIRED)
        if store_orm.status not in ("ACTIVE", "ONBOARDING"):
            raise AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)
        if member_orm.status != "active" or member_orm.withdrawn_at is not None:
            raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)
        active_membership = session.execute(
            select(_MembershipEntity.id)
            .select_from(_MembershipEntity)
            .where(
                _MembershipEntity.member_id == member_id,
                _MembershipEntity.status == "active",
            )
            .limit(1)
        ).first()
        if active_membership is not None:
            raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE)
        raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)

    @staticmethod
    def _member(row) -> AuthMember:
        return AuthMember(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            oauth_provider=row["oauth_provider"],
            status=row["status"],
            withdrawn_at=row["withdrawn_at"],
        )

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
