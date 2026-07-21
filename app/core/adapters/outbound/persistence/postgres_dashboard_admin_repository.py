# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/persistence]
# 왜 이 레이어인가: DashboardAdmin 조회/바인딩 포트를 실제 Postgres로 '구현'한다.
#   원시 SQL을 SQLAlchemy Engine으로 발행하고 그 row를 도메인 값객체
#   (DashboardAdminSession)로 매핑해 돌려준다 — 안(애플리케이션)→바깥(DB)으로
#   나가는 문. 자기 비즈니스 규칙은 없고 영속성 세부만 담는다.
# 의존 규칙: 어댑터는 안쪽(ports·domain)을 향해 의존해도 되고, 인프라(sqlalchemy)를
#   직접 붙잡아도 되는 유일한 바깥층. 단 애플리케이션/도메인이 이 파일을 역으로
#   import하면 안 된다(반드시 포트를 통해 주입받아야).
# 경계 점검: ✅ import는 sqlalchemy(인프라)와 ports.dashboard_auth(계약)뿐 —
#   포트가 정의한 DashboardAdminSession으로만 결과를 표현하고, application 내부를
#   역참조하지 않는다. 화살표가 바깥→안으로만 흐른다.
# ═══════════════════════════════════════════════════════
"""플랫폼 대시보드 관리자(platform admin) 조회·바인딩용 Postgres 아웃바운드 어댑터.

핵심 책임:
- OAuth (provider, subject)로 활성 platform admin 세션을 조회한다.
- 최초 로그인 시 `pending:<email>` 자리표시 계정을 실제 oauth_subject로 승격(바인딩)한다.
- dev 모드용으로 seed된 활성 admin 아무나 1명을 반환한다.

주요 협력자:
- 포트: `app.core.ports.dashboard_auth.DashboardAdminSession` (반환 값객체 계약)
- 외부: SQLAlchemy `Engine` (DI로 주입받는 Postgres 커넥션 소스)
"""

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.ports.dashboard_auth import DashboardAdminSession


class PostgresDashboardAdminRepository:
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
                    text(
                        # 활성 조건 3중: platform admin + status active + 미탈퇴.
                        # 탈퇴/비활성 계정이 로그인 세션을 얻지 못하도록 SQL에서 걸러낸다.
                        """
                    select id::text as member_id, email
                    from members
                    where oauth_provider = :oauth_provider
                      and oauth_subject = :oauth_subject
                      and is_platform_admin = true
                      and status = 'active'
                      and withdrawn_at is null
                    limit 1
                    """
                    ),
                    {
                        "oauth_provider": oauth_provider,
                        "oauth_subject": oauth_subject,
                    },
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
        # begin(): update가 트랜잭션으로 커밋되어야 하므로 connect가 아닌 begin 사용.
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        # 서브쿼리로 대상 1행을 확정(order by created_at, limit 1)한 뒤
                        # 그 id만 update — 동명 pending 다수 시 가장 먼저 만든 하나만 바인딩.
                        """
                    update members
                    set oauth_subject = :oauth_subject,
                        updated_at = now()
                    where id = (
                        select id
                        from members
                        where oauth_provider = :oauth_provider
                          and oauth_subject = :pending_subject
                          and email = :email
                          and is_platform_admin = true
                          and status = 'active'
                          and withdrawn_at is null
                        order by created_at asc
                        limit 1
                    )
                    returning id::text as member_id, email
                    """
                    ),
                    {
                        "oauth_provider": oauth_provider,
                        "pending_subject": pending_subject,
                        "email": email,
                        "oauth_subject": oauth_subject,
                    },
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
                    text(
                        """
                    select id::text as member_id, email
                    from members
                    where is_platform_admin = true
                      and status = 'active'
                      and withdrawn_at is null
                    order by created_at asc
                    limit 1
                    """
                    )
                )
                .mappings()
                .first()
            )
        return self._session_or_none(row)
