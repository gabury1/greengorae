"""플랫폼 대시보드 관리자(platform admin) 조회·바인딩용 Postgres 아웃바운드 어댑터.

핵심 책임:
- OAuth (provider, subject)로 활성 platform admin 세션을 조회한다.
- 최초 로그인 시 `pending:<email>` 자리표시 계정을 실제 oauth_subject로 승격(바인딩)한다.
- dev 모드용으로 seed된 활성 admin 아무나 1명을 반환한다.

주요 협력자:
- 포트: `app.core.ports.external.dashboard_auth.DashboardAdminSession` (반환 값객체 계약)
- 외부: SQLAlchemy `Engine` (DI로 주입받는 Postgres 커넥션 소스)
"""

from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.engine import Engine

from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.ports.external.dashboard_auth import DashboardAdminSession


class PostgresAdminAuthRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def find_active_dashboard_admin_by_subject(
        self,
        oauth_provider: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    # 활성 조건 3중: platform admin + status active + 미탈퇴.
                    # 탈퇴/비활성 계정이 로그인 세션을 얻지 못하도록 SQL에서 걸러낸다.
                    # id는 원본 raw SQL의 `id::text`와 동일하게 CAST(... AS TEXT)로
                    # 포트 계약(`DashboardAdminSession.member_id: str`)을 맞춘다.
                    select(
                        cast(MemberRow.id, Text).label("member_id"),
                        MemberRow.email,
                    )
                    .where(
                        MemberRow.oauth_provider == oauth_provider,
                        MemberRow.oauth_subject == oauth_subject,
                        MemberRow.is_platform_admin.is_(True),
                        MemberRow.status == "active",
                        MemberRow.withdrawn_at.is_(None),
                    )
                    .limit(1)
                )
                .mappings()
                .first()
            )

        return self._session_or_none(row)

    def bind_pending_dashboard_admin_by_email(
        self,
        oauth_provider: str,
        email: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None:
        # 관리자를 미리 email로 seed할 때 oauth_subject는 아직 모르므로
        # `pending:<email>` 자리표시값을 넣어둔다. 최초 실제 로그인 시 이 값을
        # 진짜 subject로 교체(승격)하는 것이 이 메서드의 목적.
        pending_subject = f"pending:{email}"
        # 서브쿼리로 대상 1행을 확정(order by created_at, limit 1)한 뒤
        # 그 id만 update — 동명 pending 다수 시 가장 먼저 만든 하나만 바인딩.
        target_id = (
            select(MemberRow.id)
            .where(
                MemberRow.oauth_provider == oauth_provider,
                MemberRow.oauth_subject == pending_subject,
                MemberRow.email == email,
                MemberRow.is_platform_admin.is_(True),
                MemberRow.status == "active",
                MemberRow.withdrawn_at.is_(None),
            )
            .order_by(MemberRow.created_at.asc())
            .limit(1)
            .scalar_subquery()
        )
        # begin(): update가 트랜잭션으로 커밋되어야 하므로 connect가 아닌 begin 사용.
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    update(MemberRow)
                    .where(MemberRow.id == target_id)
                    .values(oauth_subject=oauth_subject, updated_at=func.now())
                    .returning(
                        cast(MemberRow.id, Text).label("member_id"),
                        MemberRow.email,
                    )
                )
                .mappings()
                .first()
            )

        return self._session_or_none(row)

    @staticmethod
    def _session_or_none(row) -> DashboardAdminSession | None:
        # DB row → 도메인 값객체 매핑 단일 지점. 세 조회 메서드가 공유하는
        # None 처리 규약(매칭 없음 = None)을 여기 한 곳에 모아둔다.
        if row is None:
            return None
        return DashboardAdminSession(
            member_id=row["member_id"],
            email=row["email"],
        )

    def find_any_active_dashboard_admin(self) -> DashboardAdminSession | None:
        """dev 모드용 — seed된 활성 platform admin 1명."""
        # OAuth 검증을 건너뛰는 개발 편의용. subject 조건 없이 활성 admin 중
        # 가장 먼저 만든 1명을 그냥 반환하므로 프로덕션 인증 경로와 혼용 금지.
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    select(
                        cast(MemberRow.id, Text).label("member_id"),
                        MemberRow.email,
                    )
                    .where(
                        MemberRow.is_platform_admin.is_(True),
                        MemberRow.status == "active",
                        MemberRow.withdrawn_at.is_(None),
                    )
                    .order_by(MemberRow.created_at.asc())
                    .limit(1)
                )
                .mappings()
                .first()
            )
        return self._session_or_none(row)
