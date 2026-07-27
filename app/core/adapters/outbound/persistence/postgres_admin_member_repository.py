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
from app.core.domain.models.member.member import (
    Email,
    Member,
    MemberStatus,
)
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
        with write_tx(self.session_factory) as session:
            # 이메일 유일성은 DB가 강제하지 않는다 — members에 email UNIQUE 인덱스가 없다.
            # advisory lock + _ensure_email_available가 유일한 방벽이라, 같은 이메일 경합을
            # lock으로 직렬화한 뒤 검사해 두 요청이 함께 통과하는 것을 막는다. 아래
            # IntegrityError → EMAIL_TAKEN 이 잡는 건 email이 아니라 파생 subject의
            # uq_members_oauth_identity 다.
            self._lock_email_key(session, email)
            self._ensure_email_available(session, email)
            # 아직 소셜 로그인 전인 계정이다. `pending:<이메일>` 규약과 정규화는 엔티티가 진다.
            member = Member.register_pending(
                id=uuid7(),
                name=name,
                email=email,
                phone=phone,
                now=utc_now(),
            )
            if is_platform_admin:
                # 승격은 가입이 아니라 별도 행위라 register 가 인자로 받지 않는다.
                member.grant_platform_admin(now=member.created_at)
            member_id = member.id
            try:
                self._insert(session, member)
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
        """받은 필드를 엔티티 행위로 옮긴다. 무엇이 옳은지는 엔티티가 판정한다.

        전에는 화이트리스트로 컬럼을 걸러 그대로 UPDATE 했다. 그 탓에 `status="active"` 를
        넣으면 `withdrawn_at` 이 지워져 **탈퇴가 되돌려졌고**, "무엇을 바꿀 수 있나"가 도메인이
        아니라 이 파일의 집합 리터럴에 적혀 있었다. 이제 각 필드는 대응하는 엔티티 메서드로
        가고, 갈 수 없는 전이는 거기서 거부된다.
        """
        if not fields:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

        try:
            with write_tx(self.session_factory) as session:
                member = self._lock_member_entity(session, member_id)
                if member is None:
                    return None
                now = utc_now()
                touched = False

                # 상태 — 전이 가능성은 엔티티가 판정한다(탈퇴는 편도, 같은 상태 재전이 금지).
                requested_status = fields.get("status")
                if requested_status is not None:
                    if requested_status == MemberStatus.SUSPENDED:
                        # 매장에 owner 가 없어지는 걸 막는다 — 다른 소속 전체를 세야 아는 규칙.
                        membership_helpers.ensure_member_not_last_owner(session, member_id)
                        member.suspend(now=now)
                    elif requested_status == MemberStatus.ACTIVE:
                        member.reinstate(now=now)
                    touched = True

                # 권한 — 승격·회수는 프로필 수정이 아니라 별도 행위다.
                requested_admin = fields.get("is_platform_admin")
                if requested_admin is not None:
                    if requested_admin:
                        member.grant_platform_admin(now=now)
                    else:
                        member.revoke_platform_admin(now=now)
                    touched = True

                # 프로필 — 이메일이 바뀔 때만 유일성을 확인한다(다른 회원을 봐야 아는 규칙).
                profile = {key: fields[key] for key in ("name", "email", "phone") if key in fields}
                if profile:
                    new_email = profile.get("email")
                    if new_email is not None and Email.model_validate(new_email) != member.email:
                        # 유일성은 다른 회원을 봐야 아는 규칙이라 여기서 확인한다.
                        self._lock_email_key(session, new_email)
                        self._ensure_email_available(session, new_email, exclude_member_id=member_id)
                    # pending 계정이면 subject 도 엔티티가 함께 옮긴다(규약의 소유자가 도메인이다).
                    member.change_profile(now=now, **profile)
                    touched = True

                if not touched:
                    raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

                self._persist(session, member)
                updated = self._fetch_member(session, member_id)
            return updated
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.DASHBOARD_USER_EMAIL_TAKEN) from exc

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
        return self._member_from_row_with_session(session, row)

    def _member_from_row(
        self,
        row,
        memberships: list[DashboardMembership],
    ) -> DashboardMember:
        """행을 엔티티로 세운 뒤 응답 투영으로 옮겨 담는다.

        읽기도 도메인을 거치는 이유는 값 규칙이 응답에 걸리게 하기 위해서다. 전에는 행 값을
        그대로 실어, 저장된 전화번호가 `010-1234-5678` 과 `01012345678` 로 갈린 채 나가고
        목록 검색이 그걸 못 찾았다. 이제 `Phone`·`Email` 값객체가 표기를 한 벌로 모으고,
        "pending 계정인가" 같은 판정도 엔티티 메서드가 답한다(문자열 접두어 비교를 재구현하지 않는다).

        엔티티를 그대로 응답에 싣지는 않는다 — 필요한 것만 골라 옮긴다(Entity 부품 §6).
        """
        member = Member.model_validate(row, from_attributes=True)
        return DashboardMember(
            id=member.id,
            email=member.email.value if member.email else None,
            name=member.name,
            phone=member.phone.value if member.phone else None,
            # pending 계정은 아직 실제 OAuth 연결 전이라 provider 를 노출하지 않는다
            # (외부에 '연결됨'으로 오인되지 않게).
            oauth_provider=None if member.is_oauth_pending() else member.oauth_provider.value,
            is_platform_admin=member.is_platform_admin,
            status=member.status.value,
            withdrawn_at=member.withdrawn_at,
            created_at=member.created_at,
            updated_at=member.updated_at,
            memberships=memberships,
        )

    def _member_from_row_with_session(self, session, row) -> DashboardMember:
        return self._member_from_row(row, membership_helpers.fetch_memberships(session, row["id"]))

    def _lock_member_entity(self, session, member_id: UUID) -> Member | None:
        """행을 잠그고 도메인 엔티티로 되살린다.

        행 전체를 가져온다 — 엔티티를 세우려면 전 필드가 필요하기 때문이다. 같은 행·같은
        락이라 페이지를 한 번 더 읽지 않으므로, 컬럼 몇 개를 더 읽는 값은 사실상 없다.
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
    def _insert(session, member: Member) -> None:
        """엔티티를 새 행으로 넣는다. `_persist`(갱신)의 짝."""
        session.execute(
            insert(MemberRow).values(
                id=member.id,
                email=member.email.value if member.email else None,
                name=member.name,
                phone=member.phone.value if member.phone else None,
                oauth_provider=member.oauth_provider.value,
                oauth_subject=member.oauth_subject,
                is_platform_admin=member.is_platform_admin,
                status=member.status.value,
                withdrawn_at=member.withdrawn_at,
                created_at=member.created_at,
                updated_at=member.updated_at,
            )
        )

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
                # pending 계정은 이메일이 바뀌면 subject 도 따라간다 — 엔티티가 정한 값을 그대로 쓴다.
                oauth_subject=member.oauth_subject,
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
