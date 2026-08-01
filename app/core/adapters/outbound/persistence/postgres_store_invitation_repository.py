"""StoreInvitationRepository 포트의 Postgres 어댑터 — 매장 연결 키.

`PostgresMemberRepository` 에서 초대 세 연산(`create_store_invitation` ·
`revoke_active_store_invitation` · `use_invitation_to_create_membership`)을 떼어냈다.
엔티티가 다르면 포트가 다르다 — 회원 한 사람과 연결 키 한 장은 같은 슬롯표를 못 쓴다.

초대코드 해싱 시크릿을 소유한다. 원본 키는 발급 시 한 번만 노출되고 저장되지 않으므로,
소비 경로(`redeem`)가 원본 키를 대조 형태로 옮기는 자리가 여기다. 옮기는 규칙 자체
(`strip().lower()` + HMAC)는 도메인이 소유한다 —
`app.core.domain.services.member.invite_code.hash_invite_code`. 발급 쪽(usecase)이 같은
함수를 쓰지 않으면 발급한 키로 합류가 안 된다.

업무 판정(매장 존재·연결 가능 상태, 초대 실패 원인 진단)은 여기가 갖지 않고
`app.core.domain.services.member_service` 에 위임한다 — 이 판정들은 행 잠금을 쥔 채 이
메서드의 트랜잭션 안에서 확정돼야 해(원자성) usecase 로 미리 뺄 수 없는 예외적 경우라,
저장소가 그 무상태 domain 함수를 트랜잭션 내부에서 호출하는 형태로 둔다(D29/D-member,
member_service.py 상단 주석 참조).
"""

from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    func,
    insert,
    literal,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, AuthErrorCode, MemberErrorCode
from app.core.adapters.outbound.persistence import membership_helpers
from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.invitation import (
    StoreInvitationRow,
)
from app.core.adapters.outbound.persistence.orm.member import (
    MemberRow,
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
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.domain.services.member.invite_code import hash_invite_code
from app.core.domain.services.member_service import (
    ensure_invitation_member_allowed,
    ensure_invitation_not_expired,
    ensure_invitation_not_revoked,
    ensure_invitation_not_used,
    ensure_invitation_store_active,
    ensure_store_exists,
    ensure_store_invitable,
)
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository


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


class PostgresStoreInvitationRepository(StoreInvitationRepository):
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        invite_code_hash_secret: str,
    ):
        if not invite_code_hash_secret:
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        self.session_factory = session_factory
        self._invite_code_hash_secret = invite_code_hash_secret

    # ------------------------------------------------------------------ #
    # 원자 — issue                                                         #
    # ------------------------------------------------------------------ #

    def issue(self, invitation: StoreInvitation) -> None:
        with write_tx(self.session_factory) as session:
            # stores 락 — `StoreRow` 엔티티(orm/store.py)에 대한 Core select +
            # FOR UPDATE로 행을 잠근다.
            store = (
                session.execute(
                    select(StoreRow.status).where(StoreRow.id == invitation.store_id).with_for_update()
                )
                .mappings()
                .first()
            )
            # 매장 존재·연결 가능 상태 판정은 domain(member_service)이 진다 — 여기는
            # 잠근 행에서 읽은 원시값(status 또는 None)을 그대로 넘길 뿐이다.
            ensure_store_invitable(store["status"] if store is not None else None)

            self._ensure_not_rate_limited(session, invitation.store_id)
            created_by_member_id = self._attributable(session, invitation.created_by_member_id)
            self._revoke_open_for_reissue(session, invitation.store_id)

            # ⚠️ `created_at` 을 **일부러 안 넣는다** — `server_default now()`(DB 시계)를
            # 받는다. C 슬롯이 엔티티를 받게 된 지금도 이 컬럼만은 엔티티 값으로 옮기지
            # 마라(clock 규약 §4 (a)).
            #
            # 함정: `StoreInvitation.issue()` 는 **이미 `created_at=now`(앱 시계)를 채워
            # 놓는다.** 엔티티가 들고 온 필드를 그대로 `.values()` 에 옮겨 적는 게
            # 자연스러운데, 그 순간 위 `_ensure_not_rate_limited` 의 쿨다운 술어
            # (`StoreInvitationRow.created_at > func.now() - literal(_OWNER_INVITATION_COOLDOWN)`,
            # DB 시계)가 앱-DB skew 만큼 어긋난다 —
            # 앱 시계가 **뒤처지면** 행이 창에서 Δ만큼 일찍 빠져나가 owner 초대 스팸
            # 스로틀이 30초를 못 채우고 샌다. **앞서면** 반대로 30+Δ초 동안 잡혀 있다.
            # (2026-08-01 라이브 Postgres 실측: 앱 −5s → 26초에 통과, 앱 +5s → 32초에도 거절.)
            # 비교 대상과 같은 시계로 찍혀야 한다.
            # 규약 정본: app/common/clock.py
            #
            # 나머지 8컬럼은 전부 엔티티 값이다 — 드리프트 래칫
            # (`tests/unit/test_orm_conventions.py` 의 `_ATOMIC_CREATE_SLOTS`)이 이 키
            # 집합을 테이블 컬럼과 맞댄다. `revoked_at`·`used_at` 은 갓 발급된 초대에선
            # `None` 이지만 **이름을 적어 둔다** — 안 적으면 그 두 컬럼이 검사 범위 밖이 된다.
            session.execute(
                insert(StoreInvitationRow).values(
                    id=invitation.id,
                    store_id=invitation.store_id,
                    code_hash=invitation.code_hash,
                    invite_role=invitation.invite_role.value,
                    expires_at=invitation.expires_at,
                    revoked_at=invitation.revoked_at,
                    used_at=invitation.used_at,
                    created_by_member_id=created_by_member_id,
                )
            )

    @staticmethod
    def _ensure_not_rate_limited(session, store_id: UUID) -> None:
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

    @staticmethod
    def _attributable(session, created_by_member_id: UUID | None) -> UUID | None:
        """발급자 귀속을 저장 가능한 값으로 낮춘다.

        attribution은 있으면 좋은 값 — 세션의 member가 members에 없으면(삭제/dev 엣지)
        FK 위반으로 500 나는 대신 null로 낮춘다. 발급 자체는 막지 않는다.

        **엔티티 필드를 그대로 INSERT 하면 이 완충이 사라진다** — 그래서 `.values()` 로
        가기 전에 여기를 한 번 거친다.
        """
        if created_by_member_id is None:
            return None
        member_exists = session.execute(
            select(literal(1)).where(MemberRow.id == created_by_member_id).limit(1)
        ).first()
        return created_by_member_id if member_exists is not None else None

    @staticmethod
    def _revoke_open_for_reissue(session, store_id: UUID) -> None:
        """아직 안 쓴 미만료 owner 초대는 폐기 — owner 초대코드는 최신 키 하나만 유효.

        ⚠️ 공개 `revoke` 와 조건이 다르다. 이쪽은 `expires_at > now()` 를 **안 건다** —
        만료된 열린 행까지 함께 닫아야 부분 UNIQUE(`uq_store_invitations_open_per_store_role`)
        슬롯이 비고 새 행이 들어갈 수 있기 때문이다. 그 비대칭이 원래부터 있었고 그대로 옮긴다.
        """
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

    # ------------------------------------------------------------------ #
    # 원자 — revoke                                                        #
    # ------------------------------------------------------------------ #

    def revoke(self, *, store_id: UUID, invite_role: StoreRole) -> int:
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

    # ------------------------------------------------------------------ #
    # 원자 — redeem                                                        #
    # ------------------------------------------------------------------ #

    def redeem(self, *, code: str, member_id: UUID, now: datetime) -> AuthMembershipContext:
        code_hash = self._hash_invite_code(code)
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

                # 잠금·유효성 판정은 위 조인 read가 끝냈다. 실제 쓰기(멤버십 생성, 초대 소진
                # 표시)만 남는다. 소속은 **엔티티 팩토리**가 만든다 — 식별자·초기 상태를 정하는
                # 자리가 하나여야 `grant`·`transfer_owner` 와 규칙이 안 갈린다.
                membership = Membership.grant(
                    member_id=member_id,
                    store_id=invitation_orm.store_id,
                    role=StoreRole(invitation_orm.invite_role),
                    now=now,
                )
                membership_helpers.insert_membership(session, membership)
                session.flush()

                session.execute(
                    update(StoreInvitationRow)
                    .where(StoreInvitationRow.id == invitation_orm.id)
                    .values(used_at=func.now())
                )

                # 방금 만든 소속 + 위 read의 member/store 행으로 컨텍스트를 직접 조립한다.
                # 커밋 뒤 재조회로 미루면 "어느 매장에 합류했나"가 흔들린다 — 한 회원이
                # 여러 매장에 동시에 활성일 수 있다(포트 docstring 의 ⚠️ 참조).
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
                        id=membership.id,
                        member_id=membership.member_id,
                        store_id=membership.store_id,
                        store_role=membership.store_role,
                        status=membership.status,
                    ),
                )
            return context
        except IntegrityError as exc:
            if _is_membership_uniqueness_integrity_error(exc):
                raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE) from exc
            raise

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _hash_invite_code(self, invite_code: str) -> str:
        return hash_invite_code(invite_code, secret=self._invite_code_hash_secret)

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
