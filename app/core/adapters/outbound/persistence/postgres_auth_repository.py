#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/persistence]
# 왜 이 레이어인가: auth_repository 포트(AuthMember/AuthMembershipContext/AuthRefreshToken 등
#   계약)를 실제 Postgres로 '구현'한다. create_engine·text SQL·advisory lock·IntegrityError
#   처리 등 인프라 디테일이 여기 다 산다. 즉 애플리케이션이 정의한 저장소 계약을 바깥 DB로
#   내보내는 driven 어댑터 — 안(도메인/애플리케이션)이 요구한 걸 바깥 세계에 이행하는 문.
# 의존 규칙: 안쪽(ports·common)만 import. 애플리케이션/인바운드 어댑터를 절대 역참조하지 않는다.
# 경계 점검: ✅ import는 app.common.error(크로스커팅)와 app.core.ports.auth_repository(계약)뿐.
#   sqlalchemy/uuid6 같은 인프라 라이브러리는 '구현'하는 이 레이어에서 정상. 반환 타입도 포트가
#   정의한 값객체(AuthMember 등)로만 매핑해 계약을 그대로 지킨다 — 화살표가 바깥→안으로만 흐름.
#═══════════════════════════════════════════════════════
"""Postgres 기반 인증/멤버십 저장소 어댑터.

app.core.ports.auth_repository가 정의한 AuthRepository 계약을 SQLAlchemy Core(text SQL)로
구현한다. 핵심 책임: OAuth 회원 upsert·pending 계정 claim, 활성 멤버십 컨텍스트 조회,
초대코드 소비/발급/폐기(HMAC 해시 + owner 쿨다운), refresh token 회전·폐기, 그리고
개발용 시드(ensure_dev_*). 주요 협력자: 포트의 값객체(AuthMember/AuthStore/AuthMembership/
AuthMembershipContext/AuthRefreshToken)로 결과를 매핑하고, app.common.error의 AppException/
에러코드로 실패를 도메인 언어로 번역한다. 실제 저장소는 Postgres(members/stores/memberships/
store_invitations/refresh_tokens 등).
"""

import hmac
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from uuid6 import uuid7

from app.common.error import AppException, AuthErrorCode, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.refresh_token_orm import RefreshTokenOrm
from app.core.ports.auth_repository import (
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthRefreshToken,
    AuthStore,
)


DEV_MEMBER_ID = UUID("00000000-0000-7000-8000-000000000001")
DEV_STORE_ID = UUID("00000000-0000-7000-8000-000000000002")
DEV_AIRCON_ID = UUID("00000000-0000-7000-8000-000000000003")
DEV_HUB_ID = UUID("00000000-0000-7000-8000-000000000004")
DEV_SENSOR_NODE_ID = UUID("00000000-0000-7000-8000-000000000005")
DEV_IR_NODE_ID = UUID("00000000-0000-7000-8000-000000000006")
DEV_POLICY_ID = UUID("00000000-0000-7000-8000-000000000007")
DEV_SENSOR_READING_ID = UUID("00000000-0000-7000-8000-000000000008")
DEV_FEEDBACK_HOT_ID = UUID("00000000-0000-7000-8000-000000000009")
DEV_FEEDBACK_COLD_ID = UUID("00000000-0000-7000-8000-000000000010")
DEV_FEEDBACK_PAUSE_ID = UUID("00000000-0000-7000-8000-000000000011")
DEV_CONTROL_DECISION_ID = UUID("00000000-0000-7000-8000-000000000012")
DEV_DEVICE_COMMAND_ID = UUID("00000000-0000-7000-8000-000000000013")

# 같은 매장 owner 연결 키를 연타 발급하지 못하게 하는 최소 간격.
_OWNER_INVITATION_COOLDOWN = timedelta(seconds=30)
_MEMBERSHIP_UNIQUENESS_CONSTRAINTS = frozenset(
    {
        "uq_memberships_active_member_one_store",
        "uq_memberships_member_id_store_id",
    }
)


def _is_membership_uniqueness_integrity_error(exc: IntegrityError) -> bool:
    # 우선 psycopg diag.constraint_name으로 정확 판별. 드라이버/버전이 그걸 안 채우면(None)
    # 메시지 문자열 fallback으로라도 유니크 위반을 잡아, "이미 매장 있음"을 500 대신 도메인 에러로.
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name is not None:
        return constraint_name in _MEMBERSHIP_UNIQUENESS_CONSTRAINTS

    error_text = f"{exc} {orig}"
    return any(constraint in error_text for constraint in _MEMBERSHIP_UNIQUENESS_CONSTRAINTS)


class PostgresAuthRepository:
    def __init__(self, database_url: str, invite_code_hash_secret: str):
        # 초대코드 해시 비밀키가 없으면 초대 검증 자체가 불가 — 조용히 뜨는 대신 즉시 설정 에러.
        if not invite_code_hash_secret:
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        self.engine = create_engine(database_url, pool_pre_ping=True)
        self._invite_code_hash_secret = invite_code_hash_secret

    def find_or_create_member_by_oauth(
        self,
        oauth_provider: str,
        oauth_subject: str,
        email: str | None,
        name: str | None,
        email_verified: bool = False,
    ) -> AuthMember:
        email_normalized = email.strip().lower() if email else None
        with self.engine.begin() as conn:
            if email_normalized:
                # 같은 이메일로 동시 로그인이 들어와도 pending-claim/insert가 겹치지 않게
                # 이메일 단위 advisory 트랜잭션 락으로 직렬화(중복 회원 생성 방지).
                conn.execute(
                    text("select pg_advisory_xact_lock(hashtext(lower(:email)))"),
                    {"email": email_normalized},
                )
            # 단일 왕복으로 두 경로를 시도한다:
            #  claimed  = 미리 만들어 둔 pending 계정(초대로 선생성)을 이 OAuth 신원으로 흡수,
            #  upserted = claim 대상이 없을 때 신규 insert 또는 (provider,subject) 충돌 시 갱신.
            # union all + limit 1 은 둘 중 실제 발생한 행 하나만 집어낸다.
            row = conn.execute(
                text(
                    """
                    with claimed as (
                        update members
                        set oauth_provider = :oauth_provider,
                            oauth_subject = :oauth_subject,
                            email = coalesce(:email, members.email),
                            name = coalesce(:name, members.name),
                            updated_at = now()
                        where id = (
                            select pending.id
                            from members pending
                            where :can_claim_pending
                              and pending.oauth_subject = :pending_subject
                              and lower(pending.email) = :email_normalized
                              and pending.is_platform_admin = false
                              and pending.status = 'active'
                              and pending.withdrawn_at is null
                              and not exists (
                                  select 1
                                  from members existing
                                  where existing.oauth_provider = :oauth_provider
                                    and existing.oauth_subject = :oauth_subject
                              )
                            order by pending.created_at asc, pending.id asc
                            limit 1
                          )
                        returning id, email, name, oauth_provider, status, withdrawn_at
                    ),
                    upserted as (
                        insert into members (
                            id, oauth_provider, oauth_subject, email, name
                        )
                        select
                            :id, :oauth_provider, :oauth_subject, :email, :insert_name
                        where not exists (select 1 from claimed)
                        on conflict (oauth_provider, oauth_subject)
                        do update set
                            email = coalesce(excluded.email, members.email),
                            name = coalesce(:name, members.name)
                        returning id, email, name, oauth_provider, status, withdrawn_at
                    )
                    select id, email, name, oauth_provider, status, withdrawn_at from claimed
                    union all
                    select id, email, name, oauth_provider, status, withdrawn_at from upserted
                    limit 1
                    """
                ),
                {
                    "id": uuid7(),
                    "oauth_provider": oauth_provider,
                    "oauth_subject": oauth_subject,
                    "email": email_normalized,
                    "email_normalized": email_normalized,
                    # pending 계정은 'pending:<email>' subject로 심어둠 — 검증된 이메일일 때만 claim 허용.
                    "pending_subject": f"pending:{email_normalized}" if email_normalized else None,
                    "can_claim_pending": bool(email_verified and email_normalized),
                    "name": name,
                    # 이름 미제공 신규 회원의 NOT NULL 기본값.
                    "insert_name": name or "사용자",
                },
            ).mappings().first()
        return self._member(row)

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select
                        m.id as member_id,
                        m.email as member_email,
                        m.name as member_name,
                        m.oauth_provider as member_oauth_provider,
                        m.status as member_status,
                        m.withdrawn_at as member_withdrawn_at,
                        s.id as store_id,
                        s.name as store_name,
                        s.address as store_address,
                        s.status as store_status,
                        mship.id as membership_id,
                        mship.member_id as membership_member_id,
                        mship.store_id as membership_store_id,
                        mship.store_role as membership_store_role,
                        mship.status as membership_status
                    from memberships mship
                    join members m on m.id = mship.member_id
                    join stores s on s.id = mship.store_id
                    where mship.member_id = :member_id
                      and mship.status = 'active'
                      and m.status = 'active'
                      and m.withdrawn_at is null
                    limit 1
                    """
                ),
                {"member_id": member_id},
            ).mappings().first()
        return self._context(row) if row else None

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select
                        m.id as member_id,
                        m.email as member_email,
                        m.name as member_name,
                        m.oauth_provider as member_oauth_provider,
                        m.status as member_status,
                        m.withdrawn_at as member_withdrawn_at,
                        s.id as store_id,
                        s.name as store_name,
                        s.address as store_address,
                        s.status as store_status,
                        mship.id as membership_id,
                        mship.member_id as membership_member_id,
                        mship.store_id as membership_store_id,
                        mship.store_role as membership_store_role,
                        mship.status as membership_status
                    from memberships mship
                    join members m on m.id = mship.member_id
                    join stores s on s.id = mship.store_id
                    where mship.member_id = :member_id
                      and mship.store_id = :store_id
                      and mship.status = 'active'
                      and m.status = 'active'
                      and m.withdrawn_at is null
                    limit 1
                    """
                ),
                {"member_id": member_id, "store_id": store_id},
            ).mappings().first()
        return self._context(row) if row else None

    def ensure_dev_membership_context(self) -> AuthMembershipContext:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment."""
        membership_id = uuid7()
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into members (
                        id, oauth_provider, oauth_subject, email, name, status, withdrawn_at
                    )
                    values (
                        :member_id,
                        'google',
                        'tempio-dev-member',
                        'dev@tempio.local',
                        'Tempio Dev User',
                        'active',
                        null
                    )
                    on conflict (oauth_provider, oauth_subject)
                    do update set
                        email = excluded.email,
                        name = excluded.name,
                        status = 'active',
                        withdrawn_at = null,
                        updated_at = now()
                    """
                ),
                {"member_id": DEV_MEMBER_ID},
            )
            conn.execute(
                text(
                    """
                    insert into stores (
                        id, name, address, region, store_type, status, aircon_count, business_hours
                    )
                    values (
                        :store_id,
                        'Tempio Dev Store',
                        'Local Dev Address',
                        'local',
                        'pc_room',
                        'ACTIVE',
                        1,
                        jsonb_build_object(
                            'weekly',
                            jsonb_build_object(
                                'mon', jsonb_build_object('open', '09:00', 'close', '22:00'),
                                'tue', jsonb_build_object('open', '09:00', 'close', '22:00'),
                                'wed', jsonb_build_object('open', '09:00', 'close', '22:00'),
                                'thu', jsonb_build_object('open', '09:00', 'close', '22:00'),
                                'fri', jsonb_build_object('open', '09:00', 'close', '23:00'),
                                'sat', jsonb_build_object('open', '10:00', 'close', '24:00'),
                                'sun', null
                            ),
                            'overrides',
                            jsonb_build_array(
                                jsonb_build_object('date', '2026-09-24', 'closed', true, 'reason', 'holiday')
                            )
                        )
                    )
                    on conflict (id)
                    do update set
                        name = excluded.name,
                        address = excluded.address,
                        region = excluded.region,
                        store_type = excluded.store_type,
                        status = 'ACTIVE',
                        aircon_count = excluded.aircon_count,
                        business_hours = excluded.business_hours,
                        updated_at = now()
                    """
                ),
                {"store_id": DEV_STORE_ID},
            )
            conn.execute(
                text(
                    """
                    insert into memberships (
                        id, member_id, store_id, store_role, status
                    )
                    values (
                        :membership_id,
                        :member_id,
                        :store_id,
                        'owner',
                        'active'
                    )
                    on conflict (member_id, store_id)
                    do update set
                        store_role = 'owner',
                        status = 'active',
                        updated_at = now()
                    """
                ),
                {
                    "membership_id": membership_id,
                    "member_id": DEV_MEMBER_ID,
                    "store_id": DEV_STORE_ID,
                },
            )
            self._ensure_dev_mobile_test_data(conn)
            row = conn.execute(
                text(
                    """
                    select
                        m.id as member_id,
                        m.email as member_email,
                        m.name as member_name,
                        m.oauth_provider as member_oauth_provider,
                        m.status as member_status,
                        m.withdrawn_at as member_withdrawn_at,
                        s.id as store_id,
                        s.name as store_name,
                        s.address as store_address,
                        s.status as store_status,
                        mship.id as membership_id,
                        mship.member_id as membership_member_id,
                        mship.store_id as membership_store_id,
                        mship.store_role as membership_store_role,
                        mship.status as membership_status
                    from memberships mship
                    join members m on m.id = mship.member_id
                    join stores s on s.id = mship.store_id
                    where mship.member_id = :member_id
                      and mship.store_id = :store_id
                      and mship.status = 'active'
                      and m.status = 'active'
                      and m.withdrawn_at is null
                    limit 1
                    """
                ),
                {
                    "member_id": DEV_MEMBER_ID,
                    "store_id": DEV_STORE_ID,
                },
            ).mappings().first()
        return self._context(row)

    def _ensure_dev_mobile_test_data(self, conn) -> None:
        """DEVELOPMENT TEST ONLY. Seed enough data for mobile app integration checks."""
        conn.execute(
            text(
                """
                insert into aircons (
                    id, store_id, name, brand, protocol, model, rated_kw, install_location, status
                )
                values (
                    :aircon_id,
                    :store_id,
                    'Dev Aircon 1',
                    'samsung',
                    'SAMSUNG_AC',
                    'DEV-WALL-1',
                    3.20,
                    '창가 좌석',
                    'ACTIVE'
                )
                on conflict (store_id, name)
                do update set
                    brand = excluded.brand,
                    protocol = excluded.protocol,
                    model = excluded.model,
                    rated_kw = excluded.rated_kw,
                    install_location = excluded.install_location,
                    status = 'ACTIVE',
                    updated_at = now()
                """
            ),
            {"aircon_id": DEV_AIRCON_ID, "store_id": DEV_STORE_ID},
        )
        conn.execute(
            text(
                """
                insert into hubs (
                    id, store_id, name, mac_address, firmware_version, ip_address, status, last_seen_at
                )
                values (
                    :hub_id,
                    :store_id,
                    'Dev Hub 1',
                    '02:00:00:00:00:04',
                    'dev-1.0.0',
                    '192.168.45.200',
                    'ONLINE',
                    now() - interval '1 minute'
                )
                on conflict (mac_address)
                do update set
                    store_id = excluded.store_id,
                    name = excluded.name,
                    firmware_version = excluded.firmware_version,
                    ip_address = excluded.ip_address,
                    status = 'ONLINE',
                    last_seen_at = excluded.last_seen_at,
                    updated_at = now()
                """
            ),
            {"hub_id": DEV_HUB_ID, "store_id": DEV_STORE_ID},
        )
        conn.execute(
            text(
                """
                insert into nodes (
                    id, aircon_id, hub_id, name, mac_address, node_type, firmware_version,
                    install_location, install_note, status, last_seen_at
                )
                values
                    (
                        :sensor_node_id,
                        :aircon_id,
                        :hub_id,
                        'Dev Sensor Node',
                        '02:00:00:00:00:05',
                        'SENSOR_NODE',
                        'dev-1.0.0',
                        '창가 좌석',
                        'mobile integration seed',
                        'ONLINE',
                        now() - interval '1 minute'
                    ),
                    (
                        :ir_node_id,
                        :aircon_id,
                        :hub_id,
                        'Dev IR Node',
                        '02:00:00:00:00:06',
                        'IR_NODE',
                        'dev-1.0.0',
                        '창가 좌석',
                        'mobile integration seed',
                        'ONLINE',
                        now() - interval '1 minute'
                    )
                on conflict (mac_address)
                do update set
                    aircon_id = excluded.aircon_id,
                    hub_id = excluded.hub_id,
                    name = excluded.name,
                    node_type = excluded.node_type,
                    firmware_version = excluded.firmware_version,
                    install_location = excluded.install_location,
                    install_note = excluded.install_note,
                    status = 'ONLINE',
                    last_seen_at = excluded.last_seen_at,
                    updated_at = now()
                """
            ),
            {
                "sensor_node_id": DEV_SENSOR_NODE_ID,
                "ir_node_id": DEV_IR_NODE_ID,
                "aircon_id": DEV_AIRCON_ID,
                "hub_id": DEV_HUB_ID,
            },
        )
        conn.execute(
            text(
                """
                insert into control_policies (
                    id, store_id, aircon_id, name, mode, status, min_target_temp, max_target_temp,
                    default_target_temp, temperature_deadband_c, min_command_interval_seconds,
                    business_hours_only, parameters
                )
                values (
                    :policy_id,
                    :store_id,
                    null,
                    'Dev Default Policy',
                    'AUTO_CONTROL',
                    'ACTIVE',
                    24.00,
                    27.00,
                    25.00,
                    0.50,
                    300,
                    true,
                    jsonb_build_object('seed', 'dev-token')
                )
                on conflict (store_id) where aircon_id is null and status = 'ACTIVE'
                do update set
                    name = excluded.name,
                    mode = excluded.mode,
                    min_target_temp = excluded.min_target_temp,
                    max_target_temp = excluded.max_target_temp,
                    default_target_temp = excluded.default_target_temp,
                    temperature_deadband_c = excluded.temperature_deadband_c,
                    min_command_interval_seconds = excluded.min_command_interval_seconds,
                    business_hours_only = excluded.business_hours_only,
                    parameters = excluded.parameters,
                    updated_at = now()
                """
            ),
            {"policy_id": DEV_POLICY_ID, "store_id": DEV_STORE_ID},
        )
        # 시드 센서값은 고정 id라 재실행 시 delete 후 insert — measured_at을 매번 '방금'으로 갱신.
        conn.execute(
            text("delete from sensor_readings where id = :sensor_reading_id"),
            {"sensor_reading_id": DEV_SENSOR_READING_ID},
        )
        conn.execute(
            text(
                """
                insert into sensor_readings (
                    id, node_id, temperature, humidity, extra, measured_at
                )
                values (
                    :sensor_reading_id,
                    :sensor_node_id,
                    25.40,
                    48.00,
                    jsonb_build_object('seed', 'dev-token'),
                    now() - interval '2 minutes'
                )
                """
            ),
            {
                "sensor_reading_id": DEV_SENSOR_READING_ID,
                "sensor_node_id": DEV_SENSOR_NODE_ID,
            },
        )
        for feedback_id, feedback_type, offset in (
            (DEV_FEEDBACK_HOT_ID, "TOO_HOT", "12 minutes"),
            (DEV_FEEDBACK_COLD_ID, "TOO_COLD", "8 minutes"),
            (DEV_FEEDBACK_PAUSE_ID, "PAUSE_AUTOMATION", "4 minutes"),
        ):
            conn.execute(
                text(
                    """
                    insert into comfort_feedback (
                        id, store_id, member_id, feedback_type, created_at
                    )
                    values (
                        :feedback_id,
                        :store_id,
                        :member_id,
                        :feedback_type,
                        now() - cast(:offset as interval)
                    )
                    on conflict (id)
                    do update set
                        feedback_type = excluded.feedback_type,
                        created_at = excluded.created_at
                    """
                ),
                {
                    "feedback_id": feedback_id,
                    "store_id": DEV_STORE_ID,
                    "member_id": DEV_MEMBER_ID,
                    "feedback_type": feedback_type,
                    "offset": offset,
                },
            )
        conn.execute(
            text(
                """
                insert into control_decisions (
                    id, store_id, aircon_id, policy_id, cycle_at, input_indoor_temp,
                    input_outdoor_temp, input_humidity, target_temp, decided_action,
                    decided_temp, reasoning, command_issued
                )
                values (
                    :decision_id,
                    :store_id,
                    :aircon_id,
                    :policy_id,
                    now() - interval '6 minutes',
                    28.20,
                    30.10,
                    52.00,
                    25.00,
                    'COOL_OFF',
                    null,
                    jsonb_build_object('avoided_runtime_min', 12, 'seed', 'dev-token'),
                    true
                )
                on conflict (id)
                do update set
                    cycle_at = excluded.cycle_at,
                    input_indoor_temp = excluded.input_indoor_temp,
                    input_outdoor_temp = excluded.input_outdoor_temp,
                    input_humidity = excluded.input_humidity,
                    target_temp = excluded.target_temp,
                    decided_action = excluded.decided_action,
                    decided_temp = excluded.decided_temp,
                    reasoning = excluded.reasoning,
                    command_issued = excluded.command_issued
                """
            ),
            {
                "decision_id": DEV_CONTROL_DECISION_ID,
                "store_id": DEV_STORE_ID,
                "aircon_id": DEV_AIRCON_ID,
                "policy_id": DEV_POLICY_ID,
            },
        )
        conn.execute(
            text(
                """
                insert into device_commands (
                    id, decision_id, aircon_id, node_id, hub_id, member_id, command_type,
                    payload, source, status, sent_at, acked_at, expires_at, error_message, created_at
                )
                values (
                    :command_id,
                    :decision_id,
                    :aircon_id,
                    null,
                    :hub_id,
                    null,
                    'IR_SEND',
                    jsonb_build_object('mode', 'cool', 'temp', 25, 'seed', 'dev-token'),
                    'AUTO',
                    'ACKED',
                    now() - interval '5 minutes',
                    now() - interval '4 minutes',
                    now() + interval '1 minute',
                    null,
                    now() - interval '5 minutes'
                )
                on conflict (id)
                do update set
                    decision_id = excluded.decision_id,
                    aircon_id = excluded.aircon_id,
                    hub_id = excluded.hub_id,
                    payload = excluded.payload,
                    source = excluded.source,
                    status = excluded.status,
                    sent_at = excluded.sent_at,
                    acked_at = excluded.acked_at,
                    expires_at = excluded.expires_at,
                    error_message = excluded.error_message,
                    created_at = excluded.created_at
                """
            ),
            {
                "command_id": DEV_DEVICE_COMMAND_ID,
                "decision_id": DEV_CONTROL_DECISION_ID,
                "aircon_id": DEV_AIRCON_ID,
                "hub_id": DEV_HUB_ID,
            },
        )
    def use_invitation_to_create_membership(
        self,
        member_id: UUID,
        invite_code: str,
    ) -> AuthMembershipContext:
        code_hash = self._hash_invite_code(invite_code)
        membership_id = uuid7()
        with self.engine.begin() as conn:
            # 초대·매장·회원을 한 쿼리로 검증하고 초대행을 for update로 잠근다 —
            # 같은 코드로 동시에 두 명이 소비하려는 레이스를 직렬화(더블 소비 방지).
            invitation = conn.execute(
                text(
                    """
                    select
                        si.id as invitation_id,
                        si.invite_role as invite_role,
                        m.id as member_id,
                        m.email as member_email,
                        m.name as member_name,
                        m.oauth_provider as member_oauth_provider,
                        m.status as member_status,
                        m.withdrawn_at as member_withdrawn_at,
                        s.id as store_id,
                        s.name as store_name,
                        s.address as store_address,
                        s.status as store_status
                    from store_invitations si
                    join stores s on s.id = si.store_id
                    join members m on m.id = :member_id
                    where si.code_hash = :code_hash
                      and si.revoked_at is null
                      and si.used_at is null
                      and si.expires_at >= now()
                      and s.status in ('ACTIVE', 'ONBOARDING')
                      and m.status = 'active'
                      and m.withdrawn_at is null
                      and not exists (
                          select 1
                          from memberships existing
                          where existing.member_id = :member_id
                            and existing.status = 'active'
                      )
                    for update of si
                    """
                ),
                {
                    "code_hash": code_hash,
                    "member_id": member_id,
                },
            ).mappings().first()
            # 위 쿼리는 유효할 때만 행을 낸다. None이면 '왜' 실패인지 재조회해 정확한 에러코드로.
            if invitation is None:
                self._raise_invitation_error(conn, code_hash, member_id)

            try:
                membership = conn.execute(
                    text(
                        """
                        insert into memberships (
                            id, member_id, store_id, store_role, status
                        )
                        values (
                            :membership_id, :member_id, :store_id, :store_role, 'active'
                        )
                        returning id, member_id, store_id, store_role, status
                        """
                    ),
                    {
                        "membership_id": membership_id,
                        "member_id": member_id,
                        "store_id": invitation["store_id"],
                        "store_role": invitation["invite_role"],
                    },
                ).mappings().first()
            except IntegrityError as exc:
                # 위 not exists 게이트를 통과한 뒤에도 동시 삽입이 유니크 제약에 걸릴 수 있음 —
                # DB 제약이 최종 심판. 유니크 위반이면 '이미 매장 있음' 도메인 에러로 번역.
                if _is_membership_uniqueness_integrity_error(exc):
                    raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE) from exc
                raise

            # 같은 트랜잭션 안에서 초대를 소비 처리 — 멤버십 생성과 원자적으로 묶여야 함.
            conn.execute(
                text(
                    """
                    update store_invitations
                    set used_at = now()
                    where id = :invitation_id
                    """
                ),
                {"invitation_id": invitation["invitation_id"]},
            )

            # _context가 기대하는 membership_* 키를 초대 조회 결과에 덧대 하나의 행으로 합친다.
            row = dict(invitation)
            row.update(
                {
                    "membership_id": membership["id"],
                    "membership_member_id": membership["member_id"],
                    "membership_store_id": membership["store_id"],
                    "membership_store_role": membership["store_role"],
                    "membership_status": membership["status"],
                }
            )
        return self._context(row)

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
        with self.engine.begin() as conn:
            store = conn.execute(
                text("select status from stores where id = :store_id for update"),
                {"store_id": store_id},
            ).mappings().first()
            if store is None:
                raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
            # 소비 게이트(ACTIVE/ONBOARDING)에서 영원히 거부될 죽은 키는 발급 자체를 막는다.
            if store["status"] not in ("ACTIVE", "ONBOARDING"):
                raise AppException(DashboardErrorCode.STORE_NOT_CONNECTABLE)

            # 쿨다운 비교는 created_at(server_default now() = DB 시계)과 같은 시계로 —
            # 앱 호스트 시계와 섞으면 clock skew로 rate limit이 죽거나 계속 걸린다.
            # revoked/used 행도 윈도우 안이면 카운트한다(폐기-재발급 스팸도 스로틀).
            recent = conn.execute(
                text(
                    """
                    select 1
                    from store_invitations
                    where store_id = :store_id
                      and invite_role = 'owner'
                      and created_at > now() - make_interval(secs => :cooldown_seconds)
                    limit 1
                    """
                ),
                {
                    "store_id": store_id,
                    "cooldown_seconds": _OWNER_INVITATION_COOLDOWN.total_seconds(),
                },
            ).first()
            if recent is not None:
                raise AppException(DashboardErrorCode.INVITATION_RATE_LIMITED)

            # attribution은 있으면 좋은 값 — 세션의 member가 members에 없으면(삭제/dev 엣지)
            # FK 위반으로 500 나는 대신 null로 낮춘다. 발급 자체는 막지 않는다.
            if created_by_member_id is not None:
                member_exists = conn.execute(
                    text("select 1 from members where id = :m limit 1"),
                    {"m": created_by_member_id},
                ).first()
                if member_exists is None:
                    created_by_member_id = None

            # 아직 안 쓴 미만료 owner 초대는 폐기 — owner 초대코드는 최신 키 하나만 유효.
            conn.execute(
                text(
                    """
                    update store_invitations
                    set revoked_at = now()
                    where store_id = :store_id
                      and invite_role = 'owner'
                      and used_at is null
                      and revoked_at is null
                    """
                ),
                {"store_id": store_id},
            )

            conn.execute(
                text(
                    """
                    insert into store_invitations (
                        id, store_id, code_hash, invite_role, expires_at, created_by_member_id
                    )
                    values (
                        :id, :store_id, :code_hash, :invite_role, :expires_at, :created_by_member_id
                    )
                    """
                ),
                {
                    "id": invitation_id,
                    "store_id": store_id,
                    "code_hash": code_hash,
                    "invite_role": invite_role,
                    "expires_at": expires_at,
                    "created_by_member_id": created_by_member_id,
                },
            )

    def revoke_active_store_invitation(
        self,
        store_id: UUID,
        invite_role: str,
    ) -> int:
        with self.engine.begin() as conn:
            store = conn.execute(
                text("select 1 from stores where id = :store_id for update"),
                {"store_id": store_id},
            ).first()
            if store is None:
                raise AppException(DashboardErrorCode.STORE_NOT_FOUND)

            result = conn.execute(
                text(
                    """
                    update store_invitations
                    set revoked_at = now()
                    where store_id = :store_id
                      and invite_role = :invite_role
                      and used_at is null
                      and revoked_at is null
                      and expires_at >= now()
                    """
                ),
                {"store_id": store_id, "invite_role": invite_role},
            )
        # 실제로 폐기된 행 수를 호출측에 돌려줌(0이면 폐기할 활성 초대가 없었다는 뜻).
        return int(result.rowcount or 0)

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.engine.begin() as conn:
            # 새 토큰 발급 전 이 회원의 기존 유효 토큰을 모두 폐기 — 단일 활성 세션 보장.
            conn.execute(
                text(
                    """
                    update refresh_tokens
                    set revoked_at = now()
                    where member_id = :member_id
                      and revoked_at is null
                    """
                ),
                {"member_id": member_id},
            )
            row = conn.execute(
                text(
                    """
                    insert into refresh_tokens (id, member_id, expires_at)
                    values (:id, :member_id, :expires_at)
                    returning id, member_id, expires_at, revoked_at
                    """
                ),
                {"id": token_id, "member_id": member_id, "expires_at": expires_at},
            ).mappings().first()
        return self._refresh_token(row)

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None:
        # [ORM 전환 슬라이스] raw text() 대신 ORM 조회.
        # RefreshTokenOrm(DB 표현)으로 읽고, 포트 반환 타입(AuthRefreshToken)으로 변환한다.
        # ORM 엔티티는 이 어댑터 밖으로 나가지 않는다(_orm_to_refresh_token 이 경계 문지기).
        with Session(self.engine) as session:
            orm = session.get(RefreshTokenOrm, token_id)
            return self._orm_to_refresh_token(orm) if orm else None

    @staticmethod
    def _orm_to_refresh_token(orm: RefreshTokenOrm) -> AuthRefreshToken:
        # ORM 엔티티(DB) → 포트 값객체 변환. 어댑터가 지는 ORM↔경계 변환 책임.
        return AuthRefreshToken(
            id=orm.id,
            member_id=orm.member_id,
            expires_at=orm.expires_at,
            revoked_at=orm.revoked_at,
        )

    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    """
                    update refresh_tokens
                    set revoked_at = now()
                    where id = :current_token_id
                      and revoked_at is null
                    """
                ),
                {"current_token_id": current_token_id},
            )
            # rowcount != 1 이면 현재 토큰이 이미 폐기됨(재사용 탐지) — 회전 거부.
            # 조건부 update 자체가 원자적 CAS라 동시 회전 레이스도 하나만 통과한다.
            if result.rowcount != 1:
                raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
            row = conn.execute(
                text(
                    """
                    insert into refresh_tokens (id, member_id, expires_at)
                    values (:id, :member_id, :expires_at)
                    returning id, member_id, expires_at, revoked_at
                    """
                ),
                {"id": next_token_id, "member_id": member_id, "expires_at": expires_at},
            ).mappings().first()
        return self._refresh_token(row)

    def revoke_refresh_token(self, token_id: UUID) -> None:
        with self.engine.begin() as conn:
            # coalesce로 이미 폐기된 토큰의 원래 revoked_at을 보존(멱등 — 재호출해도 시각 안 밀림).
            conn.execute(
                text(
                    """
                    update refresh_tokens
                    set revoked_at = coalesce(revoked_at, now())
                    where id = :id
                    """
                ),
                {"id": token_id},
            )

    def _hash_invite_code(self, invite_code: str) -> str:
        # 초대코드는 평문 저장 금지 — 정규화 후 HMAC-SHA256으로 해시해 code_hash로만 비교/저장.
        normalized = invite_code.strip().lower()
        return hmac.digest(
            self._invite_code_hash_secret.encode("utf-8"),
            normalized.encode("utf-8"),
            "sha256",
        ).hex()

    def _raise_invitation_error(self, conn, code_hash: str, member_id: UUID) -> None:
        # 소비 쿼리가 실패했을 때 '무엇이 원인인지'를 게이트를 하나씩 되짚어 구체 에러코드로 매핑.
        # 순서가 곧 우선순위(폐기 > 사용됨 > 만료 > 매장 비활성 > 회원 불가 > 이미 매장 보유).
        row = conn.execute(
            text(
                """
                select
                    si.expires_at,
                    si.revoked_at,
                    si.used_at,
                    s.status as store_status,
                    m.status as member_status,
                    m.withdrawn_at as member_withdrawn_at
                from store_invitations si
                join stores s on s.id = si.store_id
                join members m on m.id = :member_id
                where si.code_hash = :code_hash
                limit 1
                """
            ),
            {"code_hash": code_hash, "member_id": member_id},
        ).mappings().first()
        if row is None:
            raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)
        if row["revoked_at"] is not None:
            raise AppException(AuthErrorCode.AUTH_INVITE_REVOKED)
        if row["used_at"] is not None:
            raise AppException(AuthErrorCode.AUTH_INVITE_ALREADY_USED)
        # DB now()가 아닌 앱 시계지만 만료는 tz-aware 비교라 안전 — 초대의 tzinfo에 맞춰 비교.
        if row["expires_at"] < datetime.now(tz=row["expires_at"].tzinfo):
            raise AppException(AuthErrorCode.AUTH_INVITE_EXPIRED)
        if row["store_status"] not in ("ACTIVE", "ONBOARDING"):
            raise AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)
        if row["member_status"] != "active" or row["member_withdrawn_at"] is not None:
            raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)
        active_membership = conn.execute(
            text(
                """
                select true as active_membership_exists
                from memberships existing
                where existing.member_id = :member_id
                  and existing.status = 'active'
                limit 1
                """
            ),
            {"member_id": member_id},
        ).mappings().first()
        if active_membership is not None:
            raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE)
        # 모든 개별 게이트를 통과했는데도 소비가 실패했다면 원인 불명 — 안전하게 무효 처리.
        raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)

    # ── 아래 매퍼들: DB row(dict-like)를 포트가 정의한 값객체로 변환하는 경계 번역기.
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

    @staticmethod
    def _context(row) -> AuthMembershipContext:
        return AuthMembershipContext(
            member=AuthMember(
                id=row["member_id"],
                email=row["member_email"],
                name=row["member_name"],
                oauth_provider=row["member_oauth_provider"],
                status=row["member_status"],
                withdrawn_at=row["member_withdrawn_at"],
            ),
            store=AuthStore(
                id=row["store_id"],
                name=row["store_name"],
                address=row["store_address"],
                status=row["store_status"],
            ),
            membership=AuthMembership(
                id=row["membership_id"],
                member_id=row["membership_member_id"],
                store_id=row["membership_store_id"],
                store_role=row["membership_store_role"],
                status=row["membership_status"],
            ),
        )

    @staticmethod
    def _refresh_token(row) -> AuthRefreshToken:
        return AuthRefreshToken(
            id=row["id"],
            member_id=row["member_id"],
            expires_at=row["expires_at"],
            revoked_at=row["revoked_at"],
        )
