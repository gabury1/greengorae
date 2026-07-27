"""플랫폼 대시보드 관리자(platform admin) 조회·바인딩용 Postgres 아웃바운드 어댑터.

핵심 책임:
- OAuth (provider, subject)로 활성 platform admin 세션을 조회한다.
- 최초 로그인 시 `pending:<email>` 자리표시 계정을 실제 oauth_subject로 승격(바인딩)한다.
- dev 모드용으로 seed된 활성 admin 아무나 1명을 반환한다.

주요 협력자:
- 포트: `app.core.ports.external.dashboard_auth.DashboardAdminSession` (반환 값객체 계약)
- 외부: container 소유의 단일 `sessionmaker`(DI로 주입받는 Postgres 세션 소스)
"""

from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.external.dashboard_auth import DashboardAdminSession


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
    ) -> DashboardAdminSession | None:
        with self.session_factory() as session:
            row = (
                session.execute(
                    # 활성 조건 3중: platform admin + status active + 미탈퇴.
                    # 탈퇴/비활성 계정이 로그인 세션을 얻지 못하도록 SQL에서 걸러낸다.
                    # id는 원본 raw SQL의 `id::text`와 동일하게 CAST(... AS TEXT)로
                    # 포트 계약(`DashboardAdminSession.member_id: str`)을 맞춘다.
                    #
                    # D-auth 판정(잔류 — 인가 게이트, 이전 근거 정정):
                    # (oauth_provider, oauth_subject)에는 orm/member.py:39의
                    # `uq_members_oauth_identity` UNIQUE 제약이 있어 이 두 컬럼만으로
                    # 걸러도 매칭 row는 애초에 최대 1개다 — "order_by 없는 limit(1)이
                    # 다른 row를 대신 뽑는다"는 예전 근거는 틀렸다(실측: 동일 subject로
                    # status=suspended row 하나를 넣고 위 필터를 뺀 조회를 해봐도
                    # count=1, 다른 row가 섞여 들어올 여지 자체가 없다).
                    # 그래도 이 필터를 SQL에 남기는 진짜 이유: 그 유일한 1행 자체가
                    # 비활성·탈퇴·비관리자일 수 있고, 반환 타입
                    # `DashboardAdminSession`(member_id, email만 보유 —
                    # app/core/ports/external/dashboard_auth.py의 정의)이 status나
                    # is_platform_admin을 실어 나르지 않는다. 필터를 빼서 도메인으로
                    # 옮기면 도메인은 재검증에 필요한 필드 자체를 받지 못한다 — 이
                    # SQL 필터가 이 인가 판정의 유일한 게이트이므로, 빼면 정지·탈퇴·
                    # 비관리자 계정이 무조건 유효 admin 세션으로 통과한다(보안 회귀,
                    # 응답 code가 바뀌는 수준이 아니라 인가 자체가 사라진다).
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
        #
        # D-auth 판정(잔류·원자성): "가장 먼저 만든 pending 하나를 골라 그 자리에서
        # 승격"이 SELECT와 UPDATE 두 문장이 아니라 서브쿼리 하나로 된 UPDATE 한
        # 문장이다. 이걸 "먼저 조회 → 그 id로 별도 UPDATE" 두 왕복으로 도메인에
        # 옮기면 조회와 갱신 사이에 그 row가 다른 요청에 의해 바뀌거나 없어질 수
        # 있는 창이 열린다(TOCTOU) — 지금 형태는 그 창이 없다.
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
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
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
