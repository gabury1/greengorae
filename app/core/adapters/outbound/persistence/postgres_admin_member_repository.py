"""Postgres 구현 — 회원(member) CRUD 저장소 어댑터.

회원 조회/생성/수정/정지를 ORM(SQLAlchemy select/insert/update) 구문으로 구현한다. 이메일
유일성은 DB 제약이 아니라 advisory lock + 검사로만 지킨다. 회원의 소속 목록 조립·초기 멤버십
동봉 생성·마지막 owner 정지 방어는 `membership_helpers` 공유 모듈의 함수로 같은 트랜잭션(session)
안에서 재사용한다(멤버십 SQL을 복제하지 않는다) — 멤버십 어댑터(PostgresAdminMembershipRepository)도
같은 모듈을 import해서 쓴다. 두 저장소는 서로를 모른다(과거엔 이 파일이 멤버십 어댑터를
생성자로 주입받아 그 private 메서드를 직접 호출했다 — 이제는 불필요해서 뺐다).

container 소유의 단일 `sessionmaker`를 주입받는다(store/device 저장소와 동형) — `write_tx()`로
연 `Session`을 `membership_helpers`의 `session` 매개변수에 그대로 넘긴다(그쪽 계약도 Session,
Connection이 아니다). ORM Core 구문은 `session.execute(select(...))`로 실행하며, 행은 기존과
동일하게 `.mappings()`로 컬럼명 dict로 받아 `_member_from_row` 매퍼를 그대로 재사용한다.

이메일 중복·빈 payload·멤버십 저장 충돌은 `AppException(MemberErrorCode.*)`를 이 저장소가
직접 던진다(전용 도메인 예외 타입을 거치지 않는다) — member 도메인이 소유하는 실패라
저장소가 직접 실어도 무방하다. HTTP로의 실제 번역은 여전히 어댑터 경계
(`app.common.error.error_handler`) 한 곳의 몫이다(Exception 부품 §7).
"""

from uuid import UUID

from sqlalchemy import and_, func, insert, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, MemberErrorCode
from app.core.adapters.outbound.persistence import membership_helpers
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.member.member import Member
from app.core.ports.contracts.member import (
    DashboardInitialMembership,
    DashboardMemberStatus,
    DashboardMember,
    DashboardMemberList,
    DashboardMembership,
)

# _fetch_member·list_users가 공유하는 회원 projection 컬럼 목록(SELECT 목록과 매퍼가 갈리지
# 않도록 한곳에서 정의). 순서·키는 옛 raw SQL과 1:1, `.mappings()` 키는 컬럼명 그대로다.
_USER_COLUMNS = (
    MemberRow.id,
    MemberRow.email,
    MemberRow.name,
    MemberRow.phone,
    MemberRow.oauth_provider,
    MemberRow.oauth_subject,
    MemberRow.is_platform_admin,
    MemberRow.status,
    MemberRow.withdrawn_at,
    MemberRow.created_at,
    MemberRow.updated_at,
)


class PostgresAdminMemberRepository:
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def list_members(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> DashboardMemberList:
        conditions = self._list_filters(query=query, status=status, store_id=store_id)
        with self.session_factory() as session:
            total = session.execute(
                select(func.count()).select_from(MemberRow).where(*conditions)
            ).scalar_one()
            rows = (
                session.execute(
                    select(*_USER_COLUMNS)
                    .where(*conditions)
                    .order_by(MemberRow.created_at.desc(), MemberRow.id.desc())
                    .limit(limit)
                )
                .mappings()
                .all()
            )
            # N+1 회피: 페이지의 회원 id를 한 번에 모아 소속을 배치 조회한 뒤 매핑.
            memberships = membership_helpers.fetch_memberships_for_members(
                session, [row["id"] for row in rows]
            )
            items = [self._member_from_row(row, memberships.get(row["id"], [])) for row in rows]
        return DashboardMemberList(items=items, total=int(total))

    def get_member(self, member_id: UUID) -> DashboardMember | None:
        with self.session_factory() as session:
            return self._fetch_member(session, member_id)

    def create_member(
        self,
        *,
        email: str,
        name: str,
        phone: str | None,
        is_platform_admin: bool,
        membership: DashboardInitialMembership | None = None,
    ) -> DashboardMember:
        member_id = uuid7()
        with write_tx(self.session_factory) as session:
            # 이메일 유일성은 DB가 전혀 강제하지 않는다 — members에 email UNIQUE 인덱스가 없다
            # (`\d members`: pk_members·uq_members_oauth_identity 둘뿐). advisory lock +
            # _ensure_email_available가 유일한 방벽이라, 같은 이메일 경합을 lock으로 직렬화한 뒤
            # 검사해 경쟁 조건(두 요청 동시 통과)을 막는다. 아래 except IntegrityError → EMAIL_TAKEN가
            # 잡는 건 email이 아니라 파생 subject 'pending:<email>'의 uq_members_oauth_identity다.
            self._lock_email_key(session, email)
            self._ensure_email_available(session, email)
            try:
                session.execute(
                    insert(MemberRow).values(
                        id=member_id,
                        email=email,
                        name=name,
                        phone=phone,
                        oauth_provider="google",
                        # 아직 OAuth 로그인 전인 관리자 생성 계정: subject를 'pending:<email>'로 표시해
                        # 실제 인증 완료 전임을 나타냄(공개 응답에선 provider를 숨김 처리, _public_oauth_provider 참고).
                        oauth_subject=f"pending:{email}",
                        is_platform_admin=is_platform_admin,
                        status="active",
                        withdrawn_at=None,
                    )
                )
            except IntegrityError as exc:
                raise AppException(MemberErrorCode.DASHBOARD_USER_EMAIL_TAKEN) from exc
            if membership is not None:
                try:
                    membership_helpers.create_or_reactivate_membership_in_tx(
                        session,
                        member_id=member_id,
                        store_id=membership.store_id,
                        store_role=membership.store_role,
                    )
                except IntegrityError as exc:
                    raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT) from exc
            user = self._fetch_member(session, member_id)
        assert user is not None
        return user

    def update_member(self, member_id: UUID, fields: dict) -> DashboardMember | None:
        if not fields:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

        # 화이트리스트로 갱신 가능 컬럼을 제한 → 임의 필드 주입 차단. 필터 후 빈 payload면 무의미한 UPDATE 방지.
        allowed = {"email", "name", "phone", "is_platform_admin", "status"}
        update_fields = {k: v for k, v in fields.items() if k in allowed}
        if not update_fields:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

        try:
            with write_tx(self.session_factory) as session:
                current = self._lock_member(session, member_id)
                if current is None:
                    return None
                pending_subject = None
                if "email" in update_fields and update_fields["email"] != current["email"]:
                    new_email = update_fields["email"]
                    self._lock_email_key(session, new_email)
                    self._ensure_email_available(
                        session,
                        new_email,
                        exclude_member_id=member_id,
                    )
                    # 아직 OAuth 미완료(pending) 계정이면 이메일 변경 시 pending subject도 새 이메일로 동기화.
                    current_email = (current["email"] or "").strip().lower()
                    if current["oauth_subject"] == f"pending:{current_email}":
                        pending_subject = f"pending:{new_email.strip().lower()}"
                requested_status = update_fields.get("status")
                # active→suspended 전이 시에만 마지막 owner 정지 여부 검증(불필요한 검사 스킵).
                if requested_status == "suspended" and current["status"] != "suspended":
                    membership_helpers.ensure_member_not_last_owner(session, member_id)

                # 화이트리스트 컬럼은 문자열 키 그대로 .values()에 넘긴다(엔티티 미매핑 컬럼이면
                # 로드 시점에 막힌다 — 옛 f-string SET처럼 런타임 UPDATE 실패로 새지 않는다).
                values = dict(update_fields)
                # 상태전이에 따라 withdrawn_at 동기화: active면 해제, suspended면 최초 정지시각 보존(coalesce).
                if requested_status == "active":
                    values["withdrawn_at"] = None
                elif requested_status == "suspended":
                    values["withdrawn_at"] = func.coalesce(MemberRow.withdrawn_at, func.now())
                if pending_subject is not None:
                    values["oauth_subject"] = pending_subject
                values["updated_at"] = func.now()
                session.execute(update(MemberRow).where(MemberRow.id == member_id).values(**values))
                user = self._fetch_member(session, member_id)
            return user
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.DASHBOARD_USER_EMAIL_TAKEN) from exc

    def suspend_member(
        self,
        member_id: UUID,
        *,
        by_member_id: UUID,
        by_is_platform_admin: bool,
    ) -> DashboardMember | None:
        with write_tx(self.session_factory) as session:
            member = self._lock_member_entity(session, member_id)
            if member is None:
                return None
            # 매장에 owner가 없어지는 걸 막는다 — 다른 소속 전체를 세야 아는 규칙이라 도메인 서비스 몫.
            membership_helpers.ensure_member_not_last_owner(session, member_id)
            # 전이 가능성과 자기잠금 판정을 엔티티가 한 번에 진다 — 검사를 여기서 따로
            # 부르지 않으므로 빼먹을 수 없다.
            member.suspend(
                now=utc_now(),
                by_member_id=by_member_id,
                by_is_platform_admin=by_is_platform_admin,
            )
            self._persist(session, member)
            suspended = self._fetch_member(session, member_id)
        return suspended

    def _list_filters(
        self,
        *,
        query: str | None,
        status: DashboardMemberStatus | None,
        store_id: UUID | None,
    ) -> list:
        # 동적 WHERE 조립: 조건 리스트를 select().where(*conditions)로 넘긴다(빈 리스트면 WHERE 없음).
        # 값은 전부 바인딩 파라미터로 들어가므로 인젝션은 아니다.
        conditions: list = []
        if query:
            pattern = f"%{query.strip().lower()}%"
            conditions.append(
                or_(
                    func.lower(func.coalesce(MemberRow.email, "")).like(pattern),
                    func.lower(MemberRow.name).like(pattern),
                    func.lower(func.coalesce(MemberRow.phone, "")).like(pattern),
                )
            )
        if status:
            conditions.append(MemberRow.status == status)
        if store_id:
            # 매장 필터는 '그 매장에 active 소속이 존재'로 해석(EXISTS, m.id로 상관).
            conditions.append(
                select(literal(1))
                .where(
                    MembershipRow.member_id == MemberRow.id,
                    MembershipRow.store_id == store_id,
                    MembershipRow.status == "active",
                )
                .exists()
            )
        return conditions

    def _fetch_member(self, session, member_id: UUID) -> DashboardMember | None:
        row = session.execute(select(*_USER_COLUMNS).where(MemberRow.id == member_id)).mappings().first()
        if row is None:
            return None
        return self._user_from_row_with_session(session, row)

    def _member_from_row(
        self,
        row,
        memberships: list[DashboardMembership],
    ) -> DashboardMember:
        return DashboardMember(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            phone=row["phone"],
            oauth_provider=self._public_oauth_provider(row),
            is_platform_admin=bool(row["is_platform_admin"]),
            status=row["status"],
            withdrawn_at=row["withdrawn_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            memberships=memberships,
        )

    def _user_from_row_with_session(self, session, row) -> DashboardMember:
        return self._member_from_row(row, membership_helpers.fetch_memberships(session, row["id"]))

    @staticmethod
    def _public_oauth_provider(row) -> str | None:
        # pending: 계정은 아직 실제 OAuth 연결 전이므로 provider를 노출하지 않음(외부에 '연결됨'으로 오인 방지).
        oauth_subject = row["oauth_subject"]
        if isinstance(oauth_subject, str) and oauth_subject.startswith("pending:"):
            return None
        return row["oauth_provider"]

    def _lock_member(self, session, member_id: UUID):
        # for update: 회원 수정/정지 트랜잭션 동안 동일 행에 대한 경합을 직렬화.
        return (
            session.execute(
                select(MemberRow.id, MemberRow.email, MemberRow.status, MemberRow.oauth_subject)
                .where(MemberRow.id == member_id)
                .with_for_update()
            )
            .mappings()
            .first()
        )

    def _lock_member_entity(self, session, member_id: UUID) -> Member | None:
        """행을 잠그고 도메인 엔티티로 되살린다.

        `_lock_member`가 4컬럼만 읽는 것과 달리 행 전체를 가져온다 — 엔티티를 세우려면
        전 필드가 필요하기 때문이다. 같은 행·같은 락이라 페이지를 한 번 더 읽지 않으므로
        추가 비용은 사실상 없다.
        """
        row = (
            session.execute(select(MemberRow).where(MemberRow.id == member_id).with_for_update())
            .scalars()
            .first()
        )
        if row is None:
            return None
        return Member.model_validate(row, from_attributes=True)

    @staticmethod
    def _persist(session, member: Member) -> None:
        """엔티티가 정한 상태를 그대로 행에 반영한다.

        어댑터는 무엇이 옳은지 판정하지 않는다 — 엔티티가 이미 판정을 마쳤고, 여기서는
        결과를 옮겨 담기만 한다. 값객체는 저장 형태(문자열)로 풀어서 넣는다.
        """
        session.execute(
            update(MemberRow)
            .where(MemberRow.id == member.id)
            .values(
                email=member.email.value if member.email else None,
                name=member.name,
                phone=member.phone.value if member.phone else None,
                is_platform_admin=member.is_platform_admin,
                status=member.status.value,
                withdrawn_at=member.withdrawn_at,
                updated_at=member.updated_at,
            )
        )

    def _ensure_email_available(
        self,
        session,
        email: str,
        exclude_member_id: UUID | None = None,
    ) -> None:
        # withdrawn(탈퇴)된 회원의 이메일은 재사용 허용 → withdrawn_at is null 인 것만 충돌로 간주.
        # 자기 자신 수정 시 자기 행은 제외(exclude_member_id).
        conditions = [
            func.lower(MemberRow.email) == email,
            MemberRow.withdrawn_at.is_(None),
        ]
        if exclude_member_id is not None:
            conditions.append(MemberRow.id != exclude_member_id)
        exists = session.execute(select(literal(1)).where(and_(*conditions)).limit(1)).first()
        if exists is not None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_EMAIL_TAKEN)

    def _lock_email_key(self, session, email: str) -> None:
        # 트랜잭션 범위 advisory lock: 같은 이메일 문자열을 hashtext로 키화해, DB 유니크 제약이
        # 못 잡는 "동시 삽입 경쟁"을 애플리케이션 레벨에서 직렬화(검사+삽입을 원자적으로 만듦).
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext(func.lower(email.strip())))))
