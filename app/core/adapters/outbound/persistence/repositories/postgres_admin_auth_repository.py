"""플랫폼 대시보드 관리자(platform admin) 조회·바인딩용 Postgres 아웃바운드 어댑터.

핵심 책임:
- OAuth (provider, subject)로 활성 platform admin 세션을 조회한다.
- dev 모드용으로 seed된 활성 admin 아무나 1명을 반환한다.

주요 협력자:
- 포트: `app.core.ports.external.dashboard_auth.DashboardSession` (반환 값객체 계약)
- 외부: container 소유의 단일 `sessionmaker`(DI로 주입받는 Postgres 세션 소스)
"""

from sqlalchemy import Text, cast, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.support.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.ports.external.dashboard_auth import DashboardSession


class PostgresAdminAuthRepository:
    """메서드 하나 = `Session` 하나. 쓰기 메서드는 `write_tx()`로 열어 정상 종료 시
    커밋하고, 읽기 메서드는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def find_active_dashboard_admin_by_subject(
        self,
        oauth_provider: str,
        oauth_subject: str,
    ) -> DashboardSession | None:
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(
                        cast(MemberRow.id, Text).label("member_id"),
                        MemberRow.email,
                        MemberRow.is_platform_admin,
                    )
                    .where(
                        MemberRow.oauth_provider == oauth_provider,
                        MemberRow.oauth_subject == oauth_subject,
                        MemberRow.is_platform_admin.is_(True),
                        usable_member(MemberRow),
                    )
                    .limit(1)
                )
                .mappings()
                .first()
            )

        return self._session_or_none(row)

    @staticmethod
    def _session_or_none(row) -> DashboardSession | None:
        # DB row → 도메인 값객체 매핑 단일 지점. 두 조회 메서드가 공유하는
        # None 처리 규약(매칭 없음 = None)을 여기 한 곳에 모아둔다.
        if row is None:
            return None
        return DashboardSession(
            member_id=row["member_id"],
            email=row["email"],
            # 조회 조건이 이미 is_platform_admin is True 라 항상 참이지만, 값을 버리지 않고
            # 실어 보낸다 — 쓰는 쪽이 "내가 관리자인가"를 묻겠다고 회원을 다시 읽지 않게.
            is_platform_admin=bool(row["is_platform_admin"]),
        )

    def find_any_active_dashboard_admin(self) -> DashboardSession | None:
        """dev 모드용 — seed된 활성 platform admin 1명."""
        # OAuth 검증을 건너뛰는 개발 편의용. subject 조건 없이 활성 admin 중
        # 가장 먼저 만든 1명을 그냥 반환하므로 프로덕션 인증 경로와 혼용 금지.
        #
        # D-auth 판정(잔류·질의조건): 여기는 oauth_subject 필터가 아예 없으므로
        # find_active_dashboard_admin_by_subject의 uq_members_oauth_identity 같은
        # UNIQUE 스코핑이 걸리지 않는다 — 활성 필터를 빼면 order_by(created_at)만으로
        # seed 데이터 중 탈퇴·비활성·비관리자 row가 실제로 여러 개 후보에 걸릴 수
        # 있다(이 함수 자체의 근거이지, 위 함수의 근거를 그대로 가져온 것이 아니다).
        # 반환 타입 DashboardAdminSession이 status/is_platform_admin을 안 실어 나른다는
        # 점(위 함수와 공유하는 이유)도 함께 적용된다 — 도메인으로 옮기면 재검증 불가.
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(
                        cast(MemberRow.id, Text).label("member_id"),
                        MemberRow.email,
                        MemberRow.is_platform_admin,
                    )
                    .where(
                        MemberRow.is_platform_admin.is_(True),
                        usable_member(MemberRow),
                    )
                    .order_by(MemberRow.created_at.asc())
                    .limit(1)
                )
                .mappings()
                .first()
            )
        return self._session_or_none(row)
