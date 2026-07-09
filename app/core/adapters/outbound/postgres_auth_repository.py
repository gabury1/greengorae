import hmac
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from uuid6 import uuid7

from app.common.error import AppException, AuthErrorCode, DashboardErrorCode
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
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name is not None:
        return constraint_name in _MEMBERSHIP_UNIQUENESS_CONSTRAINTS

    error_text = f"{exc} {orig}"
    return any(constraint in error_text for constraint in _MEMBERSHIP_UNIQUENESS_CONSTRAINTS)


class PostgresAuthRepository:
    def __init__(self, database_url: str, invite_code_hash_secret: str):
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
                conn.execute(
                    text("select pg_advisory_xact_lock(hashtext(lower(:email)))"),
                    {"email": email_normalized},
                )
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
                    "pending_subject": f"pending:{email_normalized}" if email_normalized else None,
                    "can_claim_pending": bool(email_verified and email_normalized),
                    "name": name,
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
                if _is_membership_uniqueness_integrity_error(exc):
                    raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE) from exc
                raise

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
        return int(result.rowcount or 0)

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.engine.begin() as conn:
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
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select id, member_id, expires_at, revoked_at
                    from refresh_tokens
                    where id = :id
                    """
                ),
                {"id": token_id},
            ).mappings().first()
        return self._refresh_token(row) if row else None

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
        normalized = invite_code.strip().lower()
        return hmac.digest(
            self._invite_code_hash_secret.encode("utf-8"),
            normalized.encode("utf-8"),
            "sha256",
        ).hex()

    def _raise_invitation_error(self, conn, code_hash: str, member_id: UUID) -> None:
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
        raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)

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
