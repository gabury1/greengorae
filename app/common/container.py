"""애플리케이션 Composition Root — 의존성 주입 배선.

목적: 프로세스 기동 시 인프라 어댑터·도메인 서비스·유스케이스를 한 번 조립해
    AppContainer(불변 dataclass)로 넘겨준다. 라우터/구독자는 이 컨테이너에서
    이미 배선된 유스케이스만 꺼내 쓴다.

핵심 책임:
    - 구체 어댑터 생성(PostgresSchemaReadiness, MqttPublisher/Subscriber, JWT/OAuth 등)
    - 도메인 서비스 조립 후 유스케이스 생성자에 포트/서비스 주입
    - MQTT 인바운드 콜백을 도메인 서비스 핸들러에 연결(subscriber.on_*)

조립 규약:
    - "구체는 여기서만 안다" — 구체 어댑터 타입 지식은 이 파일에 격리하고, 유스케이스·도메인은
      포트 타입만 받는다(예: store_repo는 StoreRepository 포트로 선언 후
      PostgresStoreRepository 주입). 그래서 이 파일만이 모든 레이어를 import 해도 되는
      예외 지점이다.
    - DB 엔진은 프로세스당 하나 — 이 파일이 만들어 소유하고, PostgresSchemaReadiness를
      비롯한 모든 저장소는 엔진(또는 그 위의 sessionmaker)을 주입받아 재사용한다.
      소유물은 AppContainer.engine 필드로 노출해, lifespan 종료 시 dispose()로
      회수할 수 있게 한다(소유는 만들 뿐 아니라 들고 있어야 성립한다).

주요 협력자: app.core.adapters(구체 구현), app.core.application(유스케이스),
    app.core.domain.services(도메인 서비스), app.core.ports(계약 타입), Settings.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from app.common.clock import utc_now

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.outbound.auth.jwt_auth_token_service import JwtAuthTokenService
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.auth.oauth_social_provider_verifier import OAuthSocialProviderVerifier
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import (
    SqlAlchemyUnitOfWork,
)
from app.core.adapters.outbound.persistence.postgres_aircon_repository import PostgresAirconRepository
from app.core.adapters.outbound.persistence.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.postgres_node_repository import PostgresNodeRepository
from app.core.adapters.outbound.persistence.postgres_membership_repository import (
    PostgresMembershipRepository,
)
from app.core.adapters.outbound.persistence.postgres_store_invitation_repository import (
    PostgresStoreInvitationRepository,
)
from app.core.adapters.outbound.persistence.postgres_work_order_repository import PostgresWorkOrderRepository
from app.core.adapters.outbound.persistence.postgres_refresh_token_repository import (
    PostgresRefreshTokenRepository,
)
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService
from app.core.domain.services.membership.store_invitation_issue_service import (
    StoreInvitationIssueService,
)
from app.core.adapters.outbound.persistence import dev_seed
from app.core.adapters.outbound.persistence.postgres_member_repository import PostgresMemberRepository
from app.core.adapters.outbound.persistence.postgres_admin_auth_repository import (
    PostgresAdminAuthRepository,
)
from app.core.adapters.outbound.persistence.postgres_control_zone_queries import (
    PostgresControlZoneQueries,
)
from app.core.adapters.outbound.persistence.postgres_feedback_repository import PostgresFeedbackRepository
from app.core.adapters.outbound.persistence.postgres_insights_queries import PostgresInsightsQueries
from app.core.adapters.outbound.persistence.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.persistence.postgres_control_policy_repository import (
    PostgresControlPolicyRepository,
)
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness
from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository
from app.core.adapters.outbound.persistence.postgres_member_queries import PostgresMemberQueries
from app.core.adapters.outbound.persistence.postgres_membership_queries import PostgresMembershipQueries
from app.core.adapters.outbound.persistence.postgres_session_queries import PostgresSessionQueries
from app.core.adapters.outbound.persistence.postgres_device_command_queries import (
    PostgresDeviceCommandQueries,
)
from app.core.adapters.outbound.persistence.postgres_device_queries import PostgresDeviceQueries
from app.core.adapters.outbound.persistence.postgres_feedback_queries import PostgresFeedbackQueries
from app.core.adapters.outbound.persistence.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.postgres_work_order_queries import PostgresWorkOrderQueries
from app.core.adapters.outbound.persistence.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from app.core.adapters.outbound.auth.not_configured_dashboard_token_verifier import (
    NotConfiguredAdminTokenVerifier,
)
from app.core.adapters.outbound.auth.supabase_dashboard_token_verifier import SupabaseAdminTokenVerifier
from app.core.application import (
    ArchiveMembershipUsecase,
    CreateMembershipUsecase,
    CreateFeedbackUsecase,
    CancelWorkOrderUsecase,
    CompleteWorkOrderUsecase,
    CreateWorkOrderUsecase,
    DevAuthTokenUsecase,
    CreateAirconUsecase,
    CreateStoreInvitationUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetCommandsLogsUsecase,
    GetControlStatusUsecase,
    ResolveMobileSessionUsecase,
    GetMemberUsecase,
    GetHubDetailUsecase,
    GetSensorReadingLogsUsecase,
    GetRecentEventsUsecase,
    HubStatusUsecase,
    JoinStoreUsecase,
    ListAirconsWithNodesUsecase,
    ListMembershipsUsecase,
    ListMembersUsecase,
    ListHubsUsecase,
    ListUnassignedNodesUsecase,
    ListUnregisteredHubsUsecase,
    ListWorkOrdersUsecase,
    GetWorkOrderDetailUsecase,
    LogoutUsecase,
    ManualControlUsecase,
    PairNodesWithAirconUsecase,
    RedeemStoreInvitationUsecase,
    RefreshTokenUsecase,
    RegisterHubUsecase,
    RevokeStoreInvitationUsecase,
    SocialLoginUsecase,
    SuspendMemberUsecase,
    TestUsecase,
    TransferStoreOwnerUsecase,
    UnpairNodeFromAirconUsecase,
    UnregisterHubUsecase,
    UpdateAirconUsecase,
    UpdateMembershipUsecase,
    UpdateMemberUsecase,
    ResolveDashboardSessionUsecase,
)
from app.core.application.store import (
    CreateStoreUsecase,
    GetMobileHomeUsecase,
    GetStoreSettingsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    SaveStoreScheduleUsecase,
    UpdateStoreBusinessHoursUsecase,
    UpdateStoreTemperatureRangeUsecase,
)
from app.core.application.device import (
    ResetHubUsecase,
    ResetNodeUsecase,
    SetIntervalUsecase,
    SetProtocolUsecase,
)
from app.core.domain.services import (
    AirconService,
    CommandService,
    DeviceRegistrationService,
    HubService,
    NodeConfigService,
    NodeService,
    ReportService,
    SavingsEstimateService,
)


_container_logger = logging.getLogger(__name__)


@dataclass
class AppContainer:
    # 조립 완료물의 정적 목록. 여기 선언 타입은 되도록 포트/서비스 추상을 향하고
    # (예: store_repo는 StoreRepository 포트 타입), 구체 주입은 build 함수가 담당한다.
    settings: Settings
    # 프로세스 단일 엔진 그 자체 — schema_readiness·session_factory가 재사용하는 것과 같은 객체.
    # lifespan이 종료 시 이 필드로 dispose()해 커넥션 풀을 회수한다.
    engine: Engine
    schema_readiness: PostgresSchemaReadiness
    # 트랜잭션 경계 포트의 구현체. 여러 저장소 호출을 한 덩어리로 묶고 싶은 자리가
    # 주입받는다 — 블록 안의 저장소는 `write_tx` 를 거쳐 이 세션에 합류한다.
    # ⚠️ `PostgresTelemetryRepository` 는 `engine.begin()`(Core) 이라 합류하지 않는다.
    unit_of_work: SqlAlchemyUnitOfWork
    publisher: MqttPublisher
    subscriber: MqttSubscriber
    report_service: ReportService
    command_service: CommandService
    hub_status_usecase: HubStatusUsecase
    social_login_usecase: SocialLoginUsecase
    dev_auth_token_usecase: DevAuthTokenUsecase
    join_store_usecase: JoinStoreUsecase
    refresh_token_usecase: RefreshTokenUsecase
    logout_usecase: LogoutUsecase
    resolve_mobile_session_usecase: ResolveMobileSessionUsecase
    get_mobile_home_usecase: GetMobileHomeUsecase
    create_feedback_usecase: CreateFeedbackUsecase
    get_recent_events_usecase: GetRecentEventsUsecase
    get_mobile_settings_usecase: GetStoreSettingsUsecase
    update_mobile_business_hours_usecase: UpdateStoreBusinessHoursUsecase
    update_mobile_temperature_range_usecase: UpdateStoreTemperatureRangeUsecase
    list_dashboard_stores_usecase: ListStoresUsecase
    get_dashboard_store_detail_usecase: GetStoreDetailUsecase
    get_dashboard_sensor_reading_logs_usecase: GetSensorReadingLogsUsecase
    get_dashboard_commands_logs_usecase: GetCommandsLogsUsecase
    manual_control_usecase: ManualControlUsecase
    resolve_dashboard_session_usecase: ResolveDashboardSessionUsecase
    list_dashboard_users_usecase: ListMembersUsecase
    get_dashboard_user_usecase: GetMemberUsecase
    update_dashboard_user_usecase: UpdateMemberUsecase
    suspend_dashboard_user_usecase: SuspendMemberUsecase
    list_dashboard_memberships_usecase: ListMembershipsUsecase
    create_dashboard_membership_usecase: CreateMembershipUsecase
    update_dashboard_membership_usecase: UpdateMembershipUsecase
    archive_dashboard_membership_usecase: ArchiveMembershipUsecase
    transfer_store_owner_usecase: TransferStoreOwnerUsecase
    create_aircon_usecase: CreateAirconUsecase
    create_store_invitation_usecase: CreateStoreInvitationUsecase
    revoke_store_invitation_usecase: RevokeStoreInvitationUsecase
    list_aircons_with_nodes_usecase: ListAirconsWithNodesUsecase
    get_aircon_detail_usecase: GetAirconDetailUsecase
    delete_aircon_usecase: DeleteAirconUsecase
    pair_nodes_with_aircon_usecase: PairNodesWithAirconUsecase
    unpair_node_from_aircon_usecase: UnpairNodeFromAirconUsecase
    update_aircon_usecase: UpdateAirconUsecase
    list_hubs_usecase: ListHubsUsecase
    register_hub_usecase: RegisterHubUsecase
    get_hub_detail_usecase: GetHubDetailUsecase
    unregister_hub_usecase: UnregisterHubUsecase
    list_unassigned_nodes_usecase: ListUnassignedNodesUsecase
    list_unregistered_hubs_usecase: ListUnregisteredHubsUsecase
    create_work_order_usecase: CreateWorkOrderUsecase
    list_work_orders_usecase: ListWorkOrdersUsecase
    get_work_order_detail_usecase: GetWorkOrderDetailUsecase
    complete_work_order_usecase: CompleteWorkOrderUsecase
    cancel_work_order_usecase: CancelWorkOrderUsecase
    set_protocol_usecase: SetProtocolUsecase
    set_interval_usecase: SetIntervalUsecase
    reset_node_usecase: ResetNodeUsecase
    reset_hub_usecase: ResetHubUsecase
    test_usecase: TestUsecase
    api_key: str | None
    get_store_schedule_usecase: GetStoreScheduleUsecase
    save_store_schedule_usecase: SaveStoreScheduleUsecase
    get_control_status_usecase: GetControlStatusUsecase
    create_store_usecase: CreateStoreUsecase


def build_app_container(settings: Settings) -> AppContainer:
    # 엔진은 프로세스당 하나 — 컨테이너가 만들어 소유하고, 저장소들은 받는다
    # (부품 공통 규칙 §② 조립하기 전에 — Container: "자원은 컨테이너가 소유한다").
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    schema_readiness = PostgresSchemaReadiness(engine)
    try:
        # DB 연결/스키마를 배선 초기에 강제 검증 — 기동 시 실패를 크래시로 드러내
        # 반쪽짜리 컨테이너로 요청을 받다 뒤늦게 터지는 상황을 막는다(fail-fast).
        schema_readiness.verify_ready()
    except Exception:
        _container_logger.exception(
            "app container build failed",
            extra={
                "_obs": {
                    "event": "app_container_build_failed",
                    "log_group": "system",
                    "payload": {"component": "schema_readiness.verify_ready"},
                }
            },
        )
        raise
    # telemetry(public.sensor_readings·runtime.command_logs) 전용 저장소 —
    # 같은 프로세스 단일 엔진을 재사용한다(위 schema_readiness와 별개 자원 아님). ABBA
    # 교차 측정(engine/session 순서를 번갈아 arm당 12표본, 순서 편향 상쇄)한 결과
    # engine.begin 1.913ms/op(min 1.767/max 2.024) vs session+commit 2.110ms/op
    # (min 1.949/max 3.986) — 세션 경유가 +10.3%(+197µs/op) 느리다. 원래 벤치(engine이
    # 항상 먼저, session이 항상 나중, 총 500회×2회 반복)는 A/B를 교차하지 않아 그 사이
    # sensor_readings가 늘며 커진 인덱스 유지비가 전부 session 쪽에 귀속됐다 — 같은
    # 데이터를 원 방식으로 잘라도 -0.7%~+15.3%가 나와 "10%냐 33%냐"를 구별할 능력이
    # 없는 방법론이었다. 이 MQTT 리포트는 이미 upsert_hub·upsert_node(device/report_service.py의
    # process_report → PostgresHubRepository.announce/PostgresNodeRepository.announce)에서 write_tx를
    # 2회 태운다 — 리포트 1건당 쓰기 4개 중 2개가 이미 세션 비용을 내고 있어 "빈도가
    # 가장 높아서"는 이 저장소만의 근거가 아니다. 실제 부하 비중: 리포트 주기 30초
    # (device_offline_threshold_seconds=90=30×3, Settings 참조) 기준 노드당 0.0333건/s
    # → 197µs 델타는 노드당 6.6µs/s(≈0.0007% CPU, 100노드에서도 0.07%)에 불과해 트래픽
    # 규모에서는 무시할 수준이다. 그럼에도 엔진을 유지하는 건 속도 우위 때문이 아니라,
    # 이 저장소가 배치나 요청 스코프 없이 메시지마다 단건 INSERT를 실행하는 유일한
    # 경로라 세션 도입의 실익이 없기 때문이다.
    telemetry_repo = PostgresTelemetryRepository(engine)
    # ORM(Session) 기반 저장소는 sessionmaker 를 주입받는다. 별도 엔진을 또 만들지
    # 않고 위에서 만든 프로세스 단일 엔진을 재사용해 sessionmaker 하나를 만든다 —
    # 아래 모든 session_factory 기반 저장소가 이 팩토리를 공유한다.
    session_factory = sessionmaker(engine)
    # 같은 sessionmaker 를 쓴다 — UnitOfWork 가 여는 세션과 저장소가 여는 세션이
    # 같은 종류여야 합류가 성립한다.
    unit_of_work = SqlAlchemyUnitOfWork(session_factory)
    # device_commands(수동 제어 기록·ACK 갱신·명령 로그 조회) 전용 저장소 — 원자적
    # 트랜잭션 경계가 필요한 CRUD라 다른 session_factory 저장소와 동형이다.
    device_command_repo = PostgresDeviceCommandRepository(
        session_factory,
        command_ack_ttl_seconds=settings.dashboard_command_ack_ttl_seconds,
    )
    publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
    subscriber = MqttSubscriber(settings.mqtt_broker_host, settings.mqtt_broker_port)
    # 구 PostgresDeviceRepository 를 엔티티 단위로 가른 셋. 오프라인 임계는 실제로
    # 그 엔티티를 세우는 저장소에만 넘긴다 — 허브는 허브 임계, 노드는 노드 임계,
    # 에어컨은 둘 다 안 쓴다(to_aircon 에 임계 인자가 없다). 안 쓰는 인자를 넘기면
    # 여기서 TypeError 로 터진다(PostgresStoreRepository 때 실제로 겪은 사고).
    aircon_repo = PostgresAirconRepository(session_factory)
    hub_repo = PostgresHubRepository(
        session_factory,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    node_repo = PostgresNodeRepository(
        session_factory,
        offline_threshold_seconds=settings.device_offline_threshold_seconds,
    )
    # 정본은 session_factory 하나만 받는다 — 오프라인 임계·중지 창은 전부 조회 쪽
    # 판정에만 쓰여서 PostgresStoreQueries 로 함께 갔다(아래 store_queries 참조).
    store_repo = PostgresStoreRepository(session_factory)
    # 매장 대표 제어정책(control_policies)의 쓰기는 별도 포트다 — 한 저장소가 엔티티
    # 둘을 이고 있으면 CRUD 슬롯이 두 벌 충돌한다(포트 docstring 참조). 그 정책 행의
    # **생성**만 곁다리 쓰기로 store_repo.create 에 남아 있다.
    control_policy_repo = PostgresControlPolicyRepository(session_factory)
    device_queries = PostgresDeviceQueries(
        session_factory,
        offline_threshold_seconds=settings.device_offline_threshold_seconds,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
    )
    store_queries = PostgresStoreQueries(
        session_factory,
        device_offline_threshold_seconds=settings.device_offline_threshold_seconds,
        hub_offline_threshold_seconds=settings.hub_offline_threshold_seconds,
        pause_automation_window_minutes=settings.store_pause_automation_window_minutes,
    )
    device_command_queries = PostgresDeviceCommandQueries(session_factory)
    work_order_queries = PostgresWorkOrderQueries(session_factory)
    member_queries = PostgresMemberQueries(session_factory)
    membership_queries = PostgresMembershipQueries(session_factory)
    session_queries = PostgresSessionQueries(session_factory)
    feedback_queries = PostgresFeedbackQueries(session_factory)
    control_zone_queries = PostgresControlZoneQueries(session_factory)
    insights_queries = PostgresInsightsQueries(session_factory)
    feedback_repository = PostgresFeedbackRepository(session_factory)
    device_registration = DeviceRegistrationService(hub_repo, node_repo)
    report_service = ReportService(repo=telemetry_repo, device_registration=device_registration)
    aircon_service = AirconService(aircon_repo, device_queries, store_queries)
    node_service = NodeService(node_repo, aircon_repo, hub_repo)
    # hub_service를 먼저 만든다 — CommandService가 발행 전 허브 식별자 해석에 쓴다.
    # `node_repo`·`unit_of_work` 는 해제(unregister)가 쓴다 — 소속 해제(hubs 1행)와
    # 자식 노드 해제(nodes N행)를 한 트랜잭션으로 묶는다. 한때 그 묶음은 원자
    # `HubRepository.release` 안이었고, 묶여 있던 이유가 트랜잭션 경계가 어댑터에만
    # 있어서였다(2026-08-02 에 UnitOfWork 가 그것을 진다).
    hub_service = HubService(
        hub_repository=hub_repo,
        node_repository=node_repo,
        device_queries=device_queries,
        store_queries=store_queries,
        unit_of_work=unit_of_work,
    )
    command_service = CommandService(
        repo=device_command_repo,
        telemetry_repo=telemetry_repo,
        publisher=publisher,
        hub_service=hub_service,
    )
    node_config_service = NodeConfigService()
    # 무상태 도메인 서비스 — 인스턴스 하나를 홈 화면·대시보드 절감 유스케이스가 공유한다.
    savings_estimate_service = SavingsEstimateService()
    # 엔티티 기준 분리: 회원 한 사람은 member 저장소, 회원↔매장 소속은 membership 저장소,
    # 매장 연결 키는 초대 저장소(초대코드 해싱 시크릿 소유), 세션검증·컨텍스트조회·
    # 리프레시토큰은 auth 저장소가 담당한다. 전에는 앞 셋이 채널(모바일/대시보드) 기준으로
    # 넷으로 갈려 같은 `members`·`memberships` 행을 서로 다른 어휘로 읽고 썼다.
    member_repository = PostgresMemberRepository(session_factory)
    # dev_seed_fn 주입: PostgresRefreshTokenRepository는 dev_seed 모듈을 모른다(어댑터가 다른
    # 어댑터를 직접 부르지 않는다) — dev 전용 시드 실행 함수를 여기(조립기)에서만 배선한다.
    refresh_token_repository = PostgresRefreshTokenRepository(
        session_factory, dev_seed_fn=dev_seed.ensure_dev_membership_context
    )
    auth_token_service = JwtAuthTokenService(
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    social_provider_verifier = OAuthSocialProviderVerifier(settings=settings)
    access_token_ttl = timedelta(minutes=settings.access_token_ttl_minutes)
    refresh_token_ttl = timedelta(days=settings.refresh_token_ttl_days)
    join_store_token_ttl = timedelta(minutes=settings.join_store_token_ttl_minutes)
    # TTL 정책은 여기 한 번만 배선된다 — 전에는 유스케이스 넷이 각자 받아 도메인으로
    # 흘려보냈다(2026-08-05 에 발급 서비스가 흡수).
    session_token_service = SessionTokenService(
        refresh_token_repository,
        auth_token_service,
        access_token_ttl=access_token_ttl,
        refresh_token_ttl=refresh_token_ttl,
        join_store_token_ttl=join_store_token_ttl,
    )
    # 대시보드 인증 검증기 선택: Supabase 설정이 있으면 실검증기, 없으면
    # NotConfigured 스텁을 주입 — 유스케이스는 포트만 보므로 구현 교체가 여기 국한된다.
    dashboard_token_verifier = (
        SupabaseAdminTokenVerifier(settings=settings)
        if settings.is_dashboard_supabase_auth_configured
        else NotConfiguredAdminTokenVerifier()
    )
    work_order_repo = PostgresWorkOrderRepository(session_factory)
    dashboard_admin_repository = PostgresAdminAuthRepository(session_factory)
    # 세 어댑터(회원·소속·초대) 전부 소속 조회/생성·마지막 owner 방어 로직을
    # `membership_helpers` 공유 모듈에서 가져다 쓴다(멤버십 SQL 단일 소유) — 서로를
    # 주입받을 필요가 없다(저장소 독립성 계약). 유스케이스는 엔티티별로 알맞은 어댑터를 받는다.
    membership_repository = PostgresMembershipRepository(session_factory)
    # 초대코드 해싱 시크릿은 더 이상 어댑터가 쥐지 않는다 — 포트가 `code_hash` 를 받으므로
    # 원본 → 해시 변환은 발급·소비 두 usecase 몫이고, 둘이 같은 값을 받게 하는 것이 여기다.
    store_invitation_repository = PostgresStoreInvitationRepository(session_factory)
    # 부여 규칙(신규·멱등·재활성·승격)은 도메인 서비스가 진다. 부여 경로 셋(대시보드 부여·
    # owner 이전·초대 소비)이 같은 인스턴스를 나눠 쓴다 — 규칙이 한 벌이어야 하기 때문이다.
    # 경계는 안 연다(그 서비스 docstring) — 부르는 셋이 각자 UoW 를 쥔다.
    membership_grant_service = MembershipGrantService(membership_repository)
    # 소비 트랜잭션(초대 소진 + 소속 부여). 순서·조회·판정과 UoW 경계는 유즈케이스가 쥔다.
    # 소속 부여의 신규·멱등·재활성 갈래만 `MembershipGrantService.grant` 로 위임한다.
    redeem_store_invitation_usecase = RedeemStoreInvitationUsecase(
        store_invitation_repository,
        store_repo,
        member_repository,
        membership_grant_service,
        unit_of_work,
        invite_code_hash_secret=settings.invite_code_hash_secret,
    )

    subscriber.on_report(report_service.process_report)
    subscriber.on_ack(command_service.process_ack)
    # 허브 heartbeat(hub_status) → 허브 last_seen_at 갱신.
    # upsert 재사용: ON CONFLICT는 last_seen/status/updated_at만 갱신하므로
    # 기존 name·firmware를 덮지 않고, 미등록 허브는 자동 등록되어 안 터진다.
    # 시각은 조립부에서 주입한다 — 도메인 서비스는 벽시계를 직접 읽지 않는다(clock 규약 §3).
    # 이 경로는 usecase 를 거치지 않는 유일한 자동등록 진입점이라 여기가 주입 지점이다.
    subscriber.on_hub_status(lambda mac: device_registration.upsert_hub(mac, now=utc_now()))

    list_dashboard_stores_usecase = ListStoresUsecase(store_queries)

    # 재발급 규칙은 도메인 서비스가 진다. 발급 경로 둘(단독·매장 생성에 딸림)이 같은
    # 인스턴스를 나눠 쓴다 — 규칙이 한 벌이어야 하기 때문이다.
    invitation_issue_service = StoreInvitationIssueService(store_invitation_repository)

    return AppContainer(
        settings=settings,
        engine=engine,
        schema_readiness=schema_readiness,
        unit_of_work=unit_of_work,
        publisher=publisher,
        subscriber=subscriber,
        report_service=report_service,
        command_service=command_service,
        hub_status_usecase=HubStatusUsecase(command_service),
        social_login_usecase=SocialLoginUsecase(
            member_repository,
            session_queries,
            social_provider_verifier,
            session_token_service,
        ),
        dev_auth_token_usecase=DevAuthTokenUsecase(
            refresh_token_repository,
            session_queries,
            session_token_service,
            enabled=settings.enable_dev_auth_token,
        ),
        join_store_usecase=JoinStoreUsecase(
            redeem_store_invitation_usecase,
            auth_token_service,
            session_token_service,
        ),
        refresh_token_usecase=RefreshTokenUsecase(
            refresh_token_repository,
            session_queries,
            auth_token_service,
            session_token_service,
        ),
        logout_usecase=LogoutUsecase(refresh_token_repository, auth_token_service),
        resolve_mobile_session_usecase=ResolveMobileSessionUsecase(session_queries, auth_token_service),
        get_mobile_home_usecase=GetMobileHomeUsecase(
            store_queries,
            insights_queries,
            savings_estimate_service,
        ),
        create_feedback_usecase=CreateFeedbackUsecase(feedback_repository),
        get_recent_events_usecase=GetRecentEventsUsecase(feedback_queries),
        get_mobile_settings_usecase=GetStoreSettingsUsecase(store_queries),
        update_mobile_business_hours_usecase=UpdateStoreBusinessHoursUsecase(store_repo),
        update_mobile_temperature_range_usecase=UpdateStoreTemperatureRangeUsecase(control_policy_repo),
        list_dashboard_stores_usecase=list_dashboard_stores_usecase,
        get_dashboard_store_detail_usecase=GetStoreDetailUsecase(store_queries),
        get_dashboard_sensor_reading_logs_usecase=GetSensorReadingLogsUsecase(telemetry_repo),
        get_dashboard_commands_logs_usecase=GetCommandsLogsUsecase(device_command_repo),
        manual_control_usecase=ManualControlUsecase(
            device_command_repo, device_command_queries, command_service
        ),
        resolve_dashboard_session_usecase=ResolveDashboardSessionUsecase(
            dashboard_token_verifier,
            dashboard_admin_repository,
            dev_mode=settings.enable_dev_dashboard_auth,
            allow_dev_mode=settings.allows_dev_dashboard_auth,
        ),
        list_dashboard_users_usecase=ListMembersUsecase(member_queries),
        get_dashboard_user_usecase=GetMemberUsecase(member_repository, membership_queries),
        update_dashboard_user_usecase=UpdateMemberUsecase(member_repository, membership_queries),
        suspend_dashboard_user_usecase=SuspendMemberUsecase(member_repository, membership_queries),
        list_dashboard_memberships_usecase=ListMembershipsUsecase(member_repository, membership_queries),
        # 부여·owner 이전 둘만 UoW 를 받는다 — 부여 규칙이 `find_by` 뒤에 `create`/`update`
        # 를 붙이는 자리라 그 둘이 한 트랜잭션이어야 한다. 수정·보관은 U 슬롯 한 번이라
        # 저장소 자신의 `write_tx` 가 이미 경계다(중첩은 UoW 가 거절한다).
        create_dashboard_membership_usecase=CreateMembershipUsecase(
            membership_grant_service, membership_queries, unit_of_work=unit_of_work
        ),
        update_dashboard_membership_usecase=UpdateMembershipUsecase(
            membership_repository, membership_queries
        ),
        archive_dashboard_membership_usecase=ArchiveMembershipUsecase(
            membership_repository, membership_queries
        ),
        transfer_store_owner_usecase=TransferStoreOwnerUsecase(
            membership_grant_service, membership_queries, unit_of_work=unit_of_work
        ),
        create_aircon_usecase=CreateAirconUsecase(aircon_service),
        update_aircon_usecase=UpdateAirconUsecase(aircon_service),
        create_store_invitation_usecase=CreateStoreInvitationUsecase(
            invitation_issue_service,
            store_repo,
            unit_of_work,
            # 시크릿 소유자는 설정이고, 발급(usecase)과 소비(usecase)가 **같은 값**을 받아야
            # 한다 — 갈리면 발급한 키로 합류가 안 된다(무증상). 배선이 한 곳인 이유다.
            invite_code_hash_secret=settings.invite_code_hash_secret,
        ),
        revoke_store_invitation_usecase=RevokeStoreInvitationUsecase(
            store_invitation_repository,
            store_queries,
            unit_of_work,
        ),
        list_aircons_with_nodes_usecase=ListAirconsWithNodesUsecase(aircon_service),
        get_aircon_detail_usecase=GetAirconDetailUsecase(aircon_service),
        delete_aircon_usecase=DeleteAirconUsecase(aircon_service),
        pair_nodes_with_aircon_usecase=PairNodesWithAirconUsecase(node_service),
        unpair_node_from_aircon_usecase=UnpairNodeFromAirconUsecase(node_service),
        list_hubs_usecase=ListHubsUsecase(hub_service),
        register_hub_usecase=RegisterHubUsecase(hub_service),
        get_hub_detail_usecase=GetHubDetailUsecase(hub_service),
        unregister_hub_usecase=UnregisterHubUsecase(hub_service),
        list_unassigned_nodes_usecase=ListUnassignedNodesUsecase(node_service),
        list_unregistered_hubs_usecase=ListUnregisteredHubsUsecase(hub_service),
        set_protocol_usecase=SetProtocolUsecase(
            node_config_service,
            command_service,
            node_service,
        ),
        set_interval_usecase=SetIntervalUsecase(
            node_config_service,
            command_service,
            node_service,
        ),
        reset_node_usecase=ResetNodeUsecase(
            node_config_service,
            command_service,
        ),
        reset_hub_usecase=ResetHubUsecase(
            node_config_service,
            command_service,
            hub_service,
        ),
        test_usecase=TestUsecase(command_service),
        api_key=settings.api_key or None,
        get_store_schedule_usecase=GetStoreScheduleUsecase(store_queries),
        save_store_schedule_usecase=SaveStoreScheduleUsecase(store_repo),
        get_control_status_usecase=GetControlStatusUsecase(
            zone_queries=control_zone_queries,
        ),
        # 매장 생성과 소유자 초대 발급이 한 트랜잭션이라 초대 저장소·UoW·시크릿을 함께
        # 받는다(08 문서 7판). 시크릿은 단독 발급·소비 경로와 **같은 값**이어야 한다.
        create_store_usecase=CreateStoreUsecase(
            store_repo,
            invitation_issue_service,
            unit_of_work,
            invite_code_hash_secret=settings.invite_code_hash_secret,
        ),
        create_work_order_usecase=CreateWorkOrderUsecase(work_order_repo, hub_repo, node_repo, store_queries),
        list_work_orders_usecase=ListWorkOrdersUsecase(work_order_queries),
        get_work_order_detail_usecase=GetWorkOrderDetailUsecase(work_order_queries),
        # 완료는 매장을 승격시키므로 `store_repo` 와 `unit_of_work` 를 함께 받는다.
        # 취소는 **일부러 안 받는다** — 취소가 매장을 올리는 회귀를 배선에서 막는다.
        complete_work_order_usecase=CompleteWorkOrderUsecase(
            work_order_repo, store_repo, work_order_queries, unit_of_work
        ),
        cancel_work_order_usecase=CancelWorkOrderUsecase(work_order_repo, work_order_queries, unit_of_work),
    )
