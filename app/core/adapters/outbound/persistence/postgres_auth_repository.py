import hmac
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    column,
    exists,
    func,
    literal,
    select,
    table,
    text,
    true,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, AuthErrorCode, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshToken as _RefreshTokenEntity,
    StoreInvitation as _StoreInvitationEntity,
)
from app.core.adapters.outbound.persistence.orm.dashboard_user import (
    Member as _MemberEntity,
    Membership as _MembershipEntity,
)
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


# `stores`는 아직 ORM 미매핑(O6 몫)이라 declarative 엔티티가 없다. 잠금·가드·조인
# read에서 이 테이블을 SQLAlchemy Core 표현식으로 참조하려고 경량 `table()` 절을
# 둔다(이 어댑터가 읽는 물리 컬럼만). 새 테이블 정의가 아니라 기존 `stores`를
# 가리키는 Core 핸들 — `Base.metadata`에 등록되지 않으므로 O3/O5 엔티티들과
# `__tablename__` 중복 충돌도 없다.
_stores = table(
    "stores",
    column("id"),
    column("status"),
    column("name"),
    column("address"),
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
    """인증/매장연결 저장소 — O5 ORM화(07-ORM-전환-설계.md §5-1 확장, §8 O5).

    entity CRUD(초대 수락 시 멤버십 생성, 초대키 발급/폐기, refresh token
    생성/조회/회전/폐기)와 초대 lock+검증 read·발급/폐기 가드 read는 모두
    SQLAlchemy 표현식(`select()`/`update()`/`with_for_update()`/`exists()` 등,
    §4-1 select()-only 규약)으로 표현한다. 초대 lock+검증 SELECT
    (`use_invitation_to_create_membership`), `create_store_invitation`/
    `revoke_active_store_invitation`의 `stores` 락(`FOR UPDATE`)·rate-limit·
    존재확인 가드, `_raise_invitation_error`의 진단 read는 raw `text()`에서
    Core 표현식으로 이식됐다 — `FOR UPDATE OF si`는 `.with_for_update(of=
    _StoreInvitationEntity)`, `now() - make_interval(secs => N)` 쿨다운은
    bind되는 `timedelta`(psycopg가 interval로 송신)로 등가 이식한다.

    다음만 raw `text()`로 남긴다(§6 raw by necessity/policy):
    - `find_or_create_member_by_oauth`의 claim-or-upsert CTE — 원자적
      `ON CONFLICT DO UPDATE` + 조건부 claim을 단일 쿼리로 묶어 `session.add()`
      로 표현 불가(O1 INSERT…SELECT/O4 `upsert_hub`와 같은 클래스). 또한 유닛
      테스트(`test_postgres_auth_repository.py`)가 `params` 딕셔너리 키
      (`email_normalized`/`can_claim_pending`/`pending_subject`/`insert_name`)와
      `on conflict (oauth_provider, oauth_subject)`·`claimed as` SQL 문자열을
      직접 단언해, Core로 옮기면 execute에 params 딕셔너리가 사라져 단언이 깨진다.
    - `find_active_membership_context_by_member_id(_and_store_id)` — members+
      stores+memberships 조인 합성 dataclass read(§6 표 raw by policy — 순수
      read라 (c) write/identity-map 미충족). 유닛테스트가 `params == {...}`와
      `mship.store_id = :store_id`(리터럴 bindparam) SQL 문자열을 단언하므로
      Core 이식 시 단언이 깨진다(위와 동일 사유).
    - `ensure_dev_membership_context`/`_ensure_dev_mobile_test_data` — dev
      전용 시드 경로. `stores`(O6까지 미매핑)를 포함해 여러 미매핑 테이블에
      `ON CONFLICT DO UPDATE`(부분 유니크 인덱스 타깃 포함) upsert + jsonb/
      interval 시드를 쓰고, 유닛테스트가 `feedback_type` params 딕셔너리와
      `from memberships mship` 별칭 문자열을 단언하므로 전량 raw 유지(개발
      전용이라 잔존 무해).

    `stores`(O6까지 ORM 미매핑)는 모듈 상단의 경량 `_stores = table("stores",
    …)` Core 절로 참조한다 — 잠금·가드·조인 read가 `select(_stores.c.…)`/
    `.with_for_update()`로 원자성을 그대로 유지한다. advisory 락
    (`_email_normalized` 클레임)은 O3와 동형으로 `func.pg_advisory_xact_lock(
    func.hashtext(func.lower(...)))`로 이식한다(§7 R5). `members`/`memberships`
    엔티티는 O3(`orm/dashboard_user.py`)가 이미 매핑한 것을 재사용— 같은
    테이블을 이 어댑터에서 다시 매핑하지 않는다.

    메서드 하나 = `Session` 하나(open→flush→commit/rollback→close, §4-4) —
    구 "메서드=트랜잭션"(`engine.begin()`) 경계를 그대로 보존한다.

    O5는 auth의 독립 엔진(구 `postgres_auth_repository.py:58 create_engine`)을
    완전히 제거한다 — container가 소유한 프로세스 단일 `sessionmaker`를
    주입받는다(§4-3/§4-4, O0-1/O0-2에서 예고된 2엔진→1엔진 병합의 완결).
    """

    def __init__(self, session_factory: sessionmaker[Session], invite_code_hash_secret: str):
        if not invite_code_hash_secret:
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        self.session_factory = session_factory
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
        with self.session_factory() as session:
            if email_normalized:
                session.execute(
                    select(func.pg_advisory_xact_lock(func.hashtext(func.lower(email_normalized))))
                )
            row = session.execute(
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
            session.commit()
        return self._member(row)

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(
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
        with self.session_factory() as session:
            row = session.execute(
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
        with self.session_factory() as session:
            session.execute(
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
            session.execute(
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
            session.execute(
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
            self._ensure_dev_mobile_test_data(session)
            row = session.execute(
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
            session.commit()
        return self._context(row)

    def _ensure_dev_mobile_test_data(self, session: Session) -> None:
        """DEVELOPMENT TEST ONLY. Seed enough data for mobile app integration checks."""
        session.execute(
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
        session.execute(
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
        session.execute(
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
        session.execute(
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
        session.execute(
            text("delete from sensor_readings where id = :sensor_reading_id"),
            {"sensor_reading_id": DEV_SENSOR_READING_ID},
        )
        session.execute(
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
            session.execute(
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
        session.execute(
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
        session.execute(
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
        try:
            with self.session_factory() as session:
                invitation = session.execute(
                    select(
                        _StoreInvitationEntity.id.label("invitation_id"),
                        _StoreInvitationEntity.invite_role.label("invite_role"),
                        _MemberEntity.id.label("member_id"),
                        _MemberEntity.email.label("member_email"),
                        _MemberEntity.name.label("member_name"),
                        _MemberEntity.oauth_provider.label("member_oauth_provider"),
                        _MemberEntity.status.label("member_status"),
                        _MemberEntity.withdrawn_at.label("member_withdrawn_at"),
                        _stores.c.id.label("store_id"),
                        _stores.c.name.label("store_name"),
                        _stores.c.address.label("store_address"),
                        _stores.c.status.label("store_status"),
                    )
                    .select_from(
                        _StoreInvitationEntity.__table__.join(
                            _stores, _stores.c.id == _StoreInvitationEntity.store_id
                        ).join(_MemberEntity.__table__, _MemberEntity.id == member_id)
                    )
                    .where(
                        _StoreInvitationEntity.code_hash == code_hash,
                        _StoreInvitationEntity.revoked_at.is_(None),
                        _StoreInvitationEntity.used_at.is_(None),
                        _StoreInvitationEntity.expires_at >= func.now(),
                        _stores.c.status.in_(("ACTIVE", "ONBOARDING")),
                        _MemberEntity.status == "active",
                        _MemberEntity.withdrawn_at.is_(None),
                        ~exists(
                            select(literal(1))
                            .select_from(_MembershipEntity)
                            .where(
                                _MembershipEntity.member_id == member_id,
                                _MembershipEntity.status == "active",
                            )
                        ),
                    )
                    # `FOR UPDATE OF store_invitations` — 초대행만 잠근다(원본 `for update
                    # of si`와 동일 대상). stores/members 조인행은 잠그지 않는다.
                    .with_for_update(of=_StoreInvitationEntity)
                ).mappings().first()
                if invitation is None:
                    self._raise_invitation_error(session, code_hash, member_id)

                # entity CRUD(§5-1 확장): 잠금·유효성 판정은 위 raw read가 끝냈으니
                # 실제 쓰기(멤버십 생성, 초대 소진 표시)는 ORM으로 치환한다.
                membership_entity = _MembershipEntity(
                    id=membership_id,
                    member_id=member_id,
                    store_id=invitation["store_id"],
                    store_role=invitation["invite_role"],
                    status="active",
                )
                session.add(membership_entity)
                session.flush()

                session.execute(
                    update(_StoreInvitationEntity)
                    .where(_StoreInvitationEntity.id == invitation["invitation_id"])
                    .values(used_at=func.now())
                )

                row = dict(invitation)
                row.update(
                    {
                        "membership_id": membership_entity.id,
                        "membership_member_id": membership_entity.member_id,
                        "membership_store_id": membership_entity.store_id,
                        "membership_store_role": membership_entity.store_role,
                        "membership_status": membership_entity.status,
                    }
                )
                session.commit()
            return self._context(row)
        except IntegrityError as exc:
            if _is_membership_uniqueness_integrity_error(exc):
                raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE) from exc
            raise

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
        with self.session_factory() as session:
            # stores는 아직 ORM 미매핑 — 경량 `_stores` table() 절에 대한 Core
            # select + FOR UPDATE로 행을 잠근다(O6 엔티티 매핑 전까지의 핸들).
            store = session.execute(
                select(_stores.c.status).where(_stores.c.id == store_id).with_for_update()
            ).mappings().first()
            if store is None:
                raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
            # 소비 게이트(ACTIVE/ONBOARDING)에서 영원히 거부될 죽은 키는 발급 자체를 막는다.
            if store["status"] not in ("ACTIVE", "ONBOARDING"):
                raise AppException(DashboardErrorCode.STORE_NOT_CONNECTABLE)

            # 쿨다운 비교는 created_at(server_default now() = DB 시계)과 같은 시계로 —
            # 앱 호스트 시계와 섞으면 clock skew로 rate limit이 죽거나 계속 걸린다.
            # revoked/used 행도 윈도우 안이면 카운트한다(폐기-재발급 스팸도 스로틀).
            recent = session.execute(
                select(literal(1))
                .select_from(_StoreInvitationEntity)
                .where(
                    _StoreInvitationEntity.store_id == store_id,
                    _StoreInvitationEntity.invite_role == "owner",
                    # `now() - make_interval(secs => 30)`과 등가 — DB now()에서 쿨다운
                    # 만큼 뺀 임계시각. bind되는 timedelta를 psycopg가 interval로 보낸다.
                    _StoreInvitationEntity.created_at
                    > func.now() - literal(_OWNER_INVITATION_COOLDOWN),
                )
                .limit(1)
            ).first()
            if recent is not None:
                raise AppException(DashboardErrorCode.INVITATION_RATE_LIMITED)

            # attribution은 있으면 좋은 값 — 세션의 member가 members에 없으면(삭제/dev 엣지)
            # FK 위반으로 500 나는 대신 null로 낮춘다. 발급 자체는 막지 않는다.
            if created_by_member_id is not None:
                member_exists = session.execute(
                    select(literal(1)).where(_MemberEntity.id == created_by_member_id).limit(1)
                ).first()
                if member_exists is None:
                    created_by_member_id = None

            # 아직 안 쓴 미만료 owner 초대는 폐기 — owner 초대코드는 최신 키 하나만 유효.
            session.execute(
                update(_StoreInvitationEntity)
                .where(
                    _StoreInvitationEntity.store_id == store_id,
                    _StoreInvitationEntity.invite_role == "owner",
                    _StoreInvitationEntity.used_at.is_(None),
                    _StoreInvitationEntity.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
            )

            session.add(
                _StoreInvitationEntity(
                    id=invitation_id,
                    store_id=store_id,
                    code_hash=code_hash,
                    invite_role=invite_role,
                    expires_at=expires_at,
                    created_by_member_id=created_by_member_id,
                )
            )
            session.flush()
            session.commit()

    def revoke_active_store_invitation(
        self,
        store_id: UUID,
        invite_role: str,
    ) -> int:
        with self.session_factory() as session:
            store = session.execute(
                select(literal(1)).select_from(_stores).where(_stores.c.id == store_id).with_for_update()
            ).first()
            if store is None:
                raise AppException(DashboardErrorCode.STORE_NOT_FOUND)

            result = cast(
                CursorResult,
                session.execute(
                    update(_StoreInvitationEntity)
                    .where(
                        _StoreInvitationEntity.store_id == store_id,
                        _StoreInvitationEntity.invite_role == invite_role,
                        _StoreInvitationEntity.used_at.is_(None),
                        _StoreInvitationEntity.revoked_at.is_(None),
                        _StoreInvitationEntity.expires_at >= func.now(),
                    )
                    .values(revoked_at=func.now())
                ),
            )
            session.commit()
        return int(result.rowcount or 0)

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.session_factory() as session:
            session.execute(
                update(_RefreshTokenEntity)
                .where(
                    _RefreshTokenEntity.member_id == member_id,
                    _RefreshTokenEntity.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
            )
            entity = _RefreshTokenEntity(id=token_id, member_id=member_id, expires_at=expires_at)
            session.add(entity)
            session.flush()
            token = self._refresh_token_from_entity(entity)
            session.commit()
        return token

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None:
        with self.session_factory() as session:
            entity = session.execute(
                select(_RefreshTokenEntity).where(_RefreshTokenEntity.id == token_id)
            ).scalar_one_or_none()
        return self._refresh_token_from_entity(entity) if entity is not None else None

    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.session_factory() as session:
            result = cast(
                CursorResult,
                session.execute(
                    update(_RefreshTokenEntity)
                    .where(
                        _RefreshTokenEntity.id == current_token_id,
                        _RefreshTokenEntity.revoked_at.is_(None),
                    )
                    .values(revoked_at=func.now())
                ),
            )
            if result.rowcount != 1:
                raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
            entity = _RefreshTokenEntity(id=next_token_id, member_id=member_id, expires_at=expires_at)
            session.add(entity)
            session.flush()
            token = self._refresh_token_from_entity(entity)
            session.commit()
        return token

    def revoke_refresh_token(self, token_id: UUID) -> None:
        with self.session_factory() as session:
            session.execute(
                update(_RefreshTokenEntity)
                .where(_RefreshTokenEntity.id == token_id)
                .values(revoked_at=func.coalesce(_RefreshTokenEntity.revoked_at, func.now()))
            )
            session.commit()

    def _hash_invite_code(self, invite_code: str) -> str:
        normalized = invite_code.strip().lower()
        return hmac.digest(
            self._invite_code_hash_secret.encode("utf-8"),
            normalized.encode("utf-8"),
            "sha256",
        ).hex()

    def _raise_invitation_error(self, session: Session, code_hash: str, member_id: UUID) -> None:
        row = session.execute(
            select(
                _StoreInvitationEntity.expires_at,
                _StoreInvitationEntity.revoked_at,
                _StoreInvitationEntity.used_at,
                _stores.c.status.label("store_status"),
                _MemberEntity.status.label("member_status"),
                _MemberEntity.withdrawn_at.label("member_withdrawn_at"),
            )
            .select_from(
                _StoreInvitationEntity.__table__.join(
                    _stores, _stores.c.id == _StoreInvitationEntity.store_id
                ).join(_MemberEntity.__table__, _MemberEntity.id == member_id)
            )
            .where(_StoreInvitationEntity.code_hash == code_hash)
            .limit(1)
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
        active_membership = session.execute(
            select(true().label("active_membership_exists"))
            .select_from(_MembershipEntity)
            .where(
                _MembershipEntity.member_id == member_id,
                _MembershipEntity.status == "active",
            )
            .limit(1)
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
    def _refresh_token_from_entity(entity: _RefreshTokenEntity) -> AuthRefreshToken:
        return AuthRefreshToken(
            id=entity.id,
            member_id=entity.member_id,
            expires_at=entity.expires_at,
            revoked_at=entity.revoked_at,
        )
