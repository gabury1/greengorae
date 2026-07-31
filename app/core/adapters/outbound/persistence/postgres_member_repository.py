"""member 도메인(회원 생성·매장 초대·멤버십 생성) Postgres 어댑터."""

import hmac
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    func,
    literal,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, AuthErrorCode, MemberErrorCode
from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.domain.models.member.member import Member
from app.core.adapters.outbound.persistence.orm.invitation import (
    StoreInvitationRow,
)
from app.core.adapters.outbound.persistence.orm.member import (
    MemberRow,
    MembershipRow,
)
from app.core.adapters.outbound.persistence.orm.store import (
    StoreRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.auth.read_models import (
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthStore,
)
from app.core.domain.services.member_service import (
    ensure_invitation_member_allowed,
    ensure_invitation_not_expired,
    ensure_invitation_not_revoked,
    ensure_invitation_not_used,
    ensure_invitation_store_active,
    ensure_store_exists,
    ensure_store_invitable,
)


# 같은 매장 owner 연결 키를 연타 발급하지 못하게 하는 최소 간격.
_OWNER_INVITATION_COOLDOWN = timedelta(seconds=30)
_MEMBERSHIP_UNIQUENESS_CONSTRAINTS = frozenset(
    {
        # 같은 (회원, 매장) 쌍의 중복 행만 남았다. "회원당 활성 매장 1곳"을 강제하던
        # uq_memberships_active_member_one_store 는 20260728_0001에서 철거됐다.
        "uq_memberships_member_id_store_id",
    }
)


def _is_membership_uniqueness_integrity_error(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name is not None:
        return constraint_name in _MEMBERSHIP_UNIQUENESS_CONSTRAINTS

    error_text = f"{exc} {orig}"
    return any(constraint in error_text for constraint in _MEMBERSHIP_UNIQUENESS_CONSTRAINTS)


class PostgresMemberRepository:
    """회원/매장초대/멤버십생성 저장소 — auth 어댑터에서 member 도메인을 분리한 바운디드 컨텍스트.

    회원 확정(find_or_create), 초대 lock+검증 후 멤버십 생성(use_invitation),
    매장 연결 키 발급/폐기(create/revoke_store_invitation)를 SQLAlchemy Core/ORM
    표현식으로 수행한다. 메서드 하나 = `Session` 하나(open→flush→commit/rollback
    →close). 초대코드 해싱 시크릿을 소유한다.

    업무 판정(매장 존재·연결 가능 상태, 초대 실패 원인 진단)은 여기가 갖지 않고
    `app.core.domain.services.member_service`에 위임한다 — 이 판정들은 행 잠금을
    쥔 채 이 메서드의 트랜잭션 안에서 확정돼야 해(원자성) usecase로 미리 뺄 수
    없는 예외적 경우라, 저장소가 그 무상태 domain 함수를 트랜잭션 내부에서
    호출하는 형태로 둔다(D29/D-member, member_service.py 상단 주석 참조).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        invite_code_hash_secret: str,
    ):
        if not invite_code_hash_secret:
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        self.session_factory = session_factory
        self._invite_code_hash_secret = invite_code_hash_secret

    def find_or_create_member_by_oauth(self, member: Member) -> Member:
        """소셜 신원으로 회원을 찾고, 없으면 넘겨받은 엔티티를 저장한다.

        **아는 신원이면 아무것도 쓰지 않는다.** 전에는 `ON CONFLICT DO UPDATE` 로 매 로그인마다
        provider 가 준 이름·이메일을 `coalesce` 로 덮었는데, 그 갱신은 값보다 위험이 컸다 —
        관리자가 대시보드에서 고친 이름이 그 사람의 다음 로그인에 되돌아갔고, 이 경로엔
        대시보드 경로(`_ensure_email_available`)와 달리 이메일 중복 검사가 없어 남의 이메일과
        같은 값을 조용히 써넣을 수 있었다(`members.email` 에 UNIQUE 인덱스가 없다).
        회원 프로필은 우리 것이고, provider 는 신원 확인만 한다.
        """
        with write_tx(self.session_factory) as session:
            # 이메일 단위 직렬화. 같은 사람이 동시에 두 번 로그인할 때 회원이 둘 생기는 것을 막는다.
            # 락 키에 lower() 를 유지하는 것은 값객체가 이미 정규화했더라도 키 계산을 한 가지
            # 형태로 못박아 두기 위해서다.
            if member.email is not None:
                session.execute(
                    select(func.pg_advisory_xact_lock(func.hashtext(func.lower(member.email.value))))
                )

            # ① 이미 아는 신원인가(재로그인). 있으면 넘겨받은 엔티티는 버리고 저장된 쪽을 쓴다.
            known = self._find_member_by_identity(session, member.oauth_provider.value, member.oauth_subject)
            if known is not None:
                return known

            # ② 처음 보는 신원 — 엔티티가 정한 값을 그대로 행에 옮긴다.
            #    NOTE: 이 매핑은 `postgres_admin_member_repository._insert` 와 같은 표다.
            #          저장소끼리 import 는 계약("Postgres 저장소 어댑터는 서로 무관하다")이 막아
            #          지금은 두 벌로 둔다 — 공용 자리를 만들지는 별도 판단.
            inserted = (
                session.execute(
                    pg_insert(MemberRow.__table__)
                    .values(
                        id=member.id,
                        email=member.email.value if member.email else None,
                        name=member.name,
                        phone=member.phone.value if member.phone else None,
                        birthdate=member.birthdate,
                        gender=member.gender,
                        region=member.region,
                        oauth_provider=member.oauth_provider.value,
                        oauth_subject=member.oauth_subject,
                        is_platform_admin=member.is_platform_admin,
                        status=member.status.value,
                        withdrawn_at=member.withdrawn_at,
                        terms_agreed_at=member.terms_agreed_at,
                        privacy_agreed_at=member.privacy_agreed_at,
                        marketing_opt_in=member.marketing_opt_in,
                        created_at=member.created_at,
                        updated_at=member.updated_at,
                    )
                    # 이메일이 없는 신원(애플 비공개 릴레이 등)은 위 advisory lock 이 안 걸려
                    # 동시 삽입이 가능하다. 그 경합은 유니크 제약이 받아내고, 진 쪽은 ①로 되돌아가
                    # 이미 만들어진 행을 읽는다.
                    .on_conflict_do_nothing(index_elements=["oauth_provider", "oauth_subject"])
                    .returning(MemberRow.id)
                )
                .scalars()
                .first()
            )
            if inserted is None:
                return self._find_member_by_identity(
                    session, member.oauth_provider.value, member.oauth_subject
                )
            return member

    @staticmethod
    def _find_member_by_identity(session, oauth_provider: str, oauth_subject: str) -> Member | None:
        """(provider, subject) 로 저장된 회원을 엔티티로 되살린다.

        행 전체를 읽는다 — 엔티티를 세우려면 전 필드가 필요하기 때문이다. 같은 행이라 페이지를
        더 읽지 않으므로 컬럼 몇 개를 더 가져오는 값은 사실상 없다.
        """
        row = (
            session.execute(
                select(MemberRow).where(
                    MemberRow.oauth_provider == oauth_provider,
                    MemberRow.oauth_subject == oauth_subject,
                )
            )
            .scalars()
            .first()
        )
        return None if row is None else Member.model_validate(row, from_attributes=True)

    def use_invitation_to_create_membership(
        self,
        member_id: UUID,
        invite_code: str,
    ) -> AuthMembershipContext:
        code_hash = self._hash_invite_code(invite_code)
        membership_id = uuid7()
        try:
            with write_tx(self.session_factory) as session:
                invitation = session.execute(
                    # 세 엔티티를 통째로 select(컬럼 label 대신) — 각 엔티티가 자기
                    # 네임스페이스를 가져 id/store_id 이름 충돌이 없고, 아래 orm 속성
                    # 접근(invitation_orm.store_id 등)이 문자열 키 정합성 리스크를 없앤다.
                    select(StoreInvitationRow, MemberRow, StoreRow)
                    .select_from(
                        StoreInvitationRow.__table__.join(
                            StoreRow, StoreRow.id == StoreInvitationRow.store_id
                        ).join(MemberRow.__table__, MemberRow.id == member_id)
                    )
                    .where(
                        StoreInvitationRow.code_hash == code_hash,
                        StoreInvitationRow.revoked_at.is_(None),
                        StoreInvitationRow.used_at.is_(None),
                        StoreInvitationRow.expires_at > func.now(),
                        StoreRow.status.in_(("ACTIVE", "ONBOARDING")),
                        usable_member(MemberRow),
                        # 여기 있던 `~exists(active membership)` 게이트는 20260728_0001에서
                        # 규칙째 철거했다 — 한 회원은 여러 매장에 동시에 소속될 수 있다
                        # (다점포 점주·겸직). 같은 매장 중복 가입만 남은 제약
                        # `uq_memberships_member_id_store_id`가 INSERT 시점에 막는다.
                    )
                    # `FOR UPDATE OF store_invitations` — 초대행만 잠근다.
                    # stores/members 조인행은 잠그지 않는다.
                    .with_for_update(of=StoreInvitationRow)
                ).first()
                if invitation is None:
                    self._raise_invitation_error(session, code_hash, member_id)

                # (StoreInvitationRow, MemberRow, StoreRow) 3-튜플 언팩 — orm 속성으로 읽어
                # 오타를 타입체커/런타임이 즉시 잡는다.
                invitation_orm, member_orm, store_orm = invitation

                # entity CRUD: 잠금·유효성 판정은 위 조인 read가 끝냈으니
                # 실제 쓰기(멤버십 생성, 초대 소진 표시)는 ORM으로 치환한다.
                membership_entity = MembershipRow(
                    id=membership_id,
                    member_id=member_id,
                    store_id=invitation_orm.store_id,
                    store_role=invitation_orm.invite_role,
                    status="active",
                )
                session.add(membership_entity)
                session.flush()

                session.execute(
                    update(StoreInvitationRow)
                    .where(StoreInvitationRow.id == invitation_orm.id)
                    .values(used_at=func.now())
                )

                # 방금 만든 membership_entity + 위 read의 member/store 엔티티로 컨텍스트를
                # 직접 조립한다(_context 는 (MemberRow,StoreRow,MembershipRow) 튜플 전용이고, 여기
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
        with write_tx(self.session_factory) as session:
            # stores 락 — `StoreRow` 엔티티(orm/store.py)에 대한 Core select +
            # FOR UPDATE로 행을 잠근다.
            store = (
                session.execute(select(StoreRow.status).where(StoreRow.id == store_id).with_for_update())
                .mappings()
                .first()
            )
            # 매장 존재·연결 가능 상태 판정은 domain(member_service)이 진다 — 여기는
            # 잠근 행에서 읽은 원시값(status 또는 None)을 그대로 넘길 뿐이다.
            ensure_store_invitable(store["status"] if store is not None else None)

            # 쿨다운 비교는 created_at(server_default now() = DB 시계)과 같은 시계로 —
            # 앱 호스트 시계와 섞으면 clock skew로 rate limit이 죽거나 계속 걸린다.
            # revoked/used 행도 윈도우 안이면 카운트한다(폐기-재발급 스팸도 스로틀).
            recent = session.execute(
                select(literal(1))
                .select_from(StoreInvitationRow)
                .where(
                    StoreInvitationRow.store_id == store_id,
                    StoreInvitationRow.invite_role == "owner",
                    # `now() - make_interval(secs => 30)`과 등가 — DB now()에서 쿨다운
                    # 만큼 뺀 임계시각. bind되는 timedelta를 psycopg가 interval로 보낸다.
                    StoreInvitationRow.created_at > func.now() - literal(_OWNER_INVITATION_COOLDOWN),
                )
                .limit(1)
            ).first()
            if recent is not None:
                raise AppException(MemberErrorCode.INVITATION_RATE_LIMITED)

            # attribution은 있으면 좋은 값 — 세션의 member가 members에 없으면(삭제/dev 엣지)
            # FK 위반으로 500 나는 대신 null로 낮춘다. 발급 자체는 막지 않는다.
            if created_by_member_id is not None:
                member_exists = session.execute(
                    select(literal(1)).where(MemberRow.id == created_by_member_id).limit(1)
                ).first()
                if member_exists is None:
                    created_by_member_id = None

            # 아직 안 쓴 미만료 owner 초대는 폐기 — owner 초대코드는 최신 키 하나만 유효.
            session.execute(
                update(StoreInvitationRow)
                .where(
                    StoreInvitationRow.store_id == store_id,
                    StoreInvitationRow.invite_role == "owner",
                    StoreInvitationRow.used_at.is_(None),
                    StoreInvitationRow.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
            )

            # ⚠️ `created_at` 을 **일부러 안 넣는다** — `server_default now()`(DB 시계)를
            # 받는다. C 슬롯이 엔티티를 받게 돼도(`create_store_invitation(invitation:
            # StoreInvitation)`) 이 컬럼만은 엔티티 값으로 옮기지 마라(clock 규약 §4 (a)).
            #
            # 함정: `StoreInvitation.issue()` 는 **이미 `created_at=now`(앱 시계)를 채워
            # 놓는다.** 엔티티가 들고 온 필드를 그대로 `.values()` 에 옮겨 적는 게
            # 자연스러운데, 그 순간 이 메서드 위쪽의 쿨다운 술어
            # (`StoreInvitationRow.created_at > func.now() - literal(_OWNER_INVITATION_COOLDOWN)`,
            # DB 시계)가 앱-DB skew 만큼 어긋난다 —
            # 앱 시계가 **뒤처지면** 행이 창에서 Δ만큼 일찍 빠져나가 owner 초대 스팸
            # 스로틀이 30초를 못 채우고 샌다. **앞서면** 반대로 30+Δ초 동안 잡혀 있다.
            # (2026-08-01 라이브 Postgres 실측: 앱 −5s → 26초에 통과, 앱 +5s → 32초에도 거절.)
            # 비교 대상과 같은 시계로 찍혀야 한다.
            # 규약 정본: app/common/clock.py
            session.add(
                StoreInvitationRow(
                    id=invitation_id,
                    store_id=store_id,
                    code_hash=code_hash,
                    invite_role=invite_role,
                    expires_at=expires_at,
                    created_by_member_id=created_by_member_id,
                )
            )
            session.flush()

    def revoke_active_store_invitation(
        self,
        store_id: UUID,
        invite_role: str,
    ) -> int:
        with write_tx(self.session_factory) as session:
            store = session.execute(
                select(literal(1)).select_from(StoreRow).where(StoreRow.id == store_id).with_for_update()
            ).first()
            # 폐기는 매장 상태를 가리지 않는다 — 존재 여부만 domain(member_service)에 위임.
            ensure_store_exists(store is not None)

            result = cast(
                CursorResult,
                session.execute(
                    update(StoreInvitationRow)
                    .where(
                        StoreInvitationRow.store_id == store_id,
                        StoreInvitationRow.invite_role == invite_role,
                        StoreInvitationRow.used_at.is_(None),
                        StoreInvitationRow.revoked_at.is_(None),
                        StoreInvitationRow.expires_at > func.now(),
                    )
                    .values(revoked_at=func.now())
                ),
            )
        return int(result.rowcount or 0)

    def _hash_invite_code(self, invite_code: str) -> str:
        normalized = invite_code.strip().lower()
        return hmac.digest(
            self._invite_code_hash_secret.encode("utf-8"),
            normalized.encode("utf-8"),
            "sha256",
        ).hex()

    def _raise_invitation_error(
        self,
        session: Session,
        code_hash: str,
        member_id: UUID,
    ) -> None:
        row = session.execute(
            # 진단용도 세 엔티티 통째 select — orm 속성 접근으로 문자열 label 제거.
            select(StoreInvitationRow, StoreRow, MemberRow)
            .select_from(
                StoreInvitationRow.__table__.join(StoreRow, StoreRow.id == StoreInvitationRow.store_id).join(
                    MemberRow.__table__, MemberRow.id == member_id
                )
            )
            .where(StoreInvitationRow.code_hash == code_hash)
            .limit(1)
        ).first()
        if row is None:
            # code_hash 자체가 안 맞거나 member_id가 없는 경우 — 아직 원인을 가를
            # 근거(초대/매장/회원 행)가 없으므로 여기서 바로 갈린다.
            raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)
        inv_orm, store_orm, member_orm = row
        # 원인 판정(어느 조건에 걸렸는지) 자체는 domain(member_service)이 진다 — 여기는
        # 이 트랜잭션에서 읽은 행의 원시값만 넘긴다. 순서를 원래대로 유지해, 마지막
        # 조건(활성 멤버십 조회)은 그 앞이 전부 통과했을 때만 조회하도록 지연시킨다.
        ensure_invitation_not_revoked(inv_orm.revoked_at)
        ensure_invitation_not_used(inv_orm.used_at)
        ensure_invitation_not_expired(inv_orm.expires_at, datetime.now(tz=inv_orm.expires_at.tzinfo))
        ensure_invitation_store_active(store_orm.status)
        ensure_invitation_member_allowed(member_orm.status, member_orm.withdrawn_at)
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
