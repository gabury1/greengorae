"""컨테이너 엔진 단일성(engine singularity) 계약 테스트.

WHY 이 파일이 있는가: C-0(엔진 소유권 이전) 적대검수 지적 — build_app_container()가
    pool_pre_ping=True로 엔진을 만들고 모든 repo/sessionmaker에 "같은 객체"를 넣는지
    확인하는 테스트가 없었다. 원래 test_postgres_repo_ready.py·test_postgres_repo_dashboard.py가
    create_engine을 monkeypatch해 "생성자가 create_engine 결과를 쓰는가"를 검증했지만,
    저장소들이 엔진을 주입받는 구조로 바뀌며 그 monkeypatch 검증은 의미를 잃고 사라졌다.
    이 파일이 그 빈자리를 "엔진 하나 · 전원이 그 하나를 공유 · pool_pre_ping이 실제로
    걸림"이라는 컨테이너 소유·수명 계약으로 대체한다(부품 공통 규칙 §② 조립하기
    전에 — Container: "자원은 컨테이너가 소유한다").

    C-2(자원 형태 수렴)가 admin_auth·admin_membership·admin_user·device_command 저장소를
    engine에서 session_factory로 전환했다 — schema_readiness·telemetry만 여전히 engine을
    직접 받는다(전자는 session_factory가 서지도 않은 기동 최초 시점의 fail-fast 프로브,
    후자는 실측한 쓰기 빈도·오버헤드 근거로 잔류). 아래 검증은 "엔진 하나"를 그 engine
    보유 2곳 + session_factory 하나(엔진에 bind)로 확인한다.

DB 없이 돈다: build_app_container()가 fail-fast로 부르는 repo.verify_ready()만 실제
    DB 커넥션을 여는 지점이라 no-op으로 바꾼다. 그 외 엔진 생성(create_engine)·주입·
    재사용 경로는 전부 진짜 객체로 검증한다 — 격리 대상과 검증 대상이 겹치면 안 된다.
"""

from __future__ import annotations

from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.common.container import build_app_container
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness


def test_build_app_container_shares_single_engine_across_repositories(monkeypatch):
    """build_app_container()가 만든 엔진 하나를 모든 repo/sessionmaker가 공유하는지 확인한다.

    verify_ready()만 no-op으로 막고(DB 없이 돌기 위함), 나머지 배선(create_engine 호출,
    각 저장소 생성자에 넘겨지는 인자, sessionmaker 바인딩)은 실제 build_app_container()
    실행 결과를 그대로 검사한다.
    """
    monkeypatch.setattr(PostgresSchemaReadiness, "verify_ready", lambda self: None)

    settings = Settings(
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        invite_code_hash_secret="test-invite-secret",
        jwt_secret_key="test-jwt-secret",
    )
    container = build_app_container(settings)

    engine = container.engine

    # PostgresSchemaReadiness(스키마 준비 상태 프로브) — 컨테이너 엔진과 동일 객체.
    assert container.schema_readiness.engine is engine

    # ORM(Session) 기반 저장소들의 sessionmaker — 별도 엔진을 만들지 않고 같은 엔진에 bind.
    session_factory = container.list_dashboard_stores_usecase.store_queries.session_factory
    assert isinstance(session_factory, sessionmaker)
    assert session_factory.kw["bind"] is engine

    # admin 저장소 3종 — session_factory로 전환됐다(C-2). 각자 물고 있는 usecase를 통해
    # 꺼낸 session_factory가 store 저장소와 "같은" sessionmaker 인스턴스인지 확인한다
    # (컨테이너가 sessionmaker를 하나만 만들어 공유 — 저장소마다 새로 만들면 그 자체가
    # 이 계약의 위반이다).
    assert (
        container.resolve_dashboard_session_usecase.admin_repository.session_factory is session_factory
    )  # PostgresAdminAuthRepository
    admin_user_repo = container.list_dashboard_users_usecase.member_queries
    assert admin_user_repo.session_factory is session_factory  # PostgresMemberQueries
    # 2026-08-01 Member/Membership 전환: 채널 기준 어댑터 둘(admin member·admin membership)이
    # 엔티티 기준 셋(member·membership·store_invitation)으로 갈렸다. 소속 목록은 조회 포트로
    # 옮겨가 `ListMembershipsUsecase` 가 더 이상 저장소를 안 물고 있으므로, 새 저장소 셋은
    # 각자 쓰는 유스케이스를 통해 꺼낸다.
    member_repo = container.get_dashboard_user_usecase.member_repository
    assert member_repo.session_factory is session_factory  # PostgresMemberRepository
    # 2026-08-06: 부여 조립이 `MembershipGrantService` 로 올라가면서 소속 저장소는 그 서비스
    # 안에 있다 — 유스케이스는 저장소를 직접 안 문다.
    membership_repo = (
        container.create_dashboard_membership_usecase.membership_grant_service._membership_repository
    )
    assert membership_repo.session_factory is session_factory  # PostgresMembershipRepository
    # 2026-08-02: `JoinStoreUsecase` 는 초대 저장소를 직접 안 문다 — 소비 트랜잭션이
    # `RedeemStoreInvitationUsecase` 로 갈렸고, 저장소는 그쪽이 쥔다.
    invitation_repo = (
        container.join_store_usecase.redeem_store_invitation_usecase._store_invitation_repository
    )
    assert invitation_repo.session_factory is session_factory  # PostgresStoreInvitationRepository

    # 조회 구현체 9종(정본과 파일 단위로 갈라진 read 어댑터)도 같은 계약 아래 있다 —
    # 컨테이너가 이들을 **새로** 만들면서 sessionmaker를 따로 세우면 엔진 단일성이
    # 깨진다. 컨테이너가 조회 구현을 필드로 노출하지 않으므로 각자 물고 있는
    # 유스케이스/도메인 서비스를 통해 꺼내 위 `session_factory`와 동일 인스턴스인지 본다.
    query_impls = {
        # PostgresStoreQueries — 위에서 session_factory를 뽑은 출처라 항등이지만,
        # 아래 목록에 함께 둬 "조회 9종 전원"이라는 검사 범위를 문서화한다.
        "store_queries": container.list_dashboard_stores_usecase.store_queries,
        # PostgresDeviceQueries — 도메인 서비스(AirconService) 경유.
        "device_queries": container.list_aircons_with_nodes_usecase._aircon_service.device_queries,
        # PostgresSessionQueries
        "session_queries": container.resolve_mobile_session_usecase.session_queries,
        # PostgresMemberQueries
        "member_queries": container.list_dashboard_users_usecase.member_queries,
        # PostgresWorkOrderQueries
        "work_order_queries": container.list_work_orders_usecase.work_order_queries,
        # PostgresDeviceCommandQueries
        "device_command_queries": container.manual_control_usecase.device_command_queries,
        # PostgresFeedbackQueries
        "feedback_queries": container.get_recent_events_usecase.feedback_repository,
        # PostgresInsightsQueries
        "insights_queries": container.get_mobile_home_usecase.insights_queries,
        # PostgresControlZoneQueries
        "control_zone_queries": container.get_control_status_usecase.zone_queries,
    }
    for name, impl in query_impls.items():
        assert impl.session_factory is session_factory, (
            f"{name}가 컨테이너 공유 sessionmaker를 안 쓴다 — 엔진 단일성 위반"
        )
        assert impl.session_factory.kw["bind"] is engine, f"{name}가 다른 엔진에 bind됐다"

    # pool_pre_ping=True가 실제로 걸렸는지. Engine 공개 API에 노출된 값이 없어
    # QueuePool 내부 플래그(_pre_ping)로 확인한다 — create_engine(..., pool_pre_ping=True)
    # 호출 결과를 직접 들여다보는 방법이 이것뿐이다.
    assert engine.pool._pre_ping is True
