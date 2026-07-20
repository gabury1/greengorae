import hmac
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    and_,
    bindparam,
    column,
    delete,
    exists,
    false,
    func,
    literal,
    select,
    table,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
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
# 둔다(이 어댑터가 읽는/쓰는 물리 컬럼만). 새 테이블 정의가 아니라 기존 `stores`를
# 가리키는 Core 핸들 — `Base.metadata`에 등록되지 않으므로 O3/O5 엔티티들과
# `__tablename__` 중복 충돌도 없다.
_stores = table(
    "stores",
    column("id"),
    column("status"),
    column("name"),
    column("address"),
    column("region"),
    column("store_type"),
    column("aircon_count"),
    column("business_hours"),
    column("updated_at"),
)

# dev seed 전용(ensure_dev_membership_context / _ensure_dev_mobile_test_data)으로만
# 쓰이는 미매핑 런타임 테이블들의 경량 Core 핸들. `_stores`와 동일한 이유 —
# 아직 O6/런타임 ORM 매핑 전이라 declarative 엔티티가 없어 `table()`로 참조한다.
# ON CONFLICT upsert 타깃이라 pg_insert(...).excluded로 각 컬럼을 가리킨다.
_aircons = table(
    "aircons",
    column("id"),
    column("store_id"),
    column("name"),
    column("brand"),
    column("protocol"),
    column("model"),
    column("rated_kw"),
    column("install_location"),
    column("status"),
    column("updated_at"),
)
_hubs = table(
    "hubs",
    column("id"),
    column("store_id"),
    column("name"),
    column("mac_address"),
    column("firmware_version"),
    column("ip_address"),
    column("status"),
    column("last_seen_at"),
    column("updated_at"),
)
_nodes = table(
    "nodes",
    column("id"),
    column("aircon_id"),
    column("hub_id"),
    column("name"),
    column("mac_address"),
    column("node_type"),
    column("firmware_version"),
    column("install_location"),
    column("install_note"),
    column("status"),
    column("last_seen_at"),
    column("updated_at"),
)
_control_policies = table(
    "control_policies",
    column("id"),
    column("store_id"),
    column("aircon_id"),
    column("name"),
    column("mode"),
    column("status"),
    column("min_target_temp"),
    column("max_target_temp"),
    column("default_target_temp"),
    column("temperature_deadband_c"),
    column("min_command_interval_seconds"),
    column("business_hours_only"),
    column("parameters"),
    column("updated_at"),
)
_sensor_readings = table(
    "sensor_readings",
    column("id"),
    column("node_id"),
    column("temperature"),
    column("humidity"),
    column("extra"),
    column("measured_at"),
)
_comfort_feedback = table(
    "comfort_feedback",
    column("id"),
    column("store_id"),
    column("member_id"),
    column("feedback_type"),
    column("created_at"),
)
_control_decisions = table(
    "control_decisions",
    column("id"),
    column("store_id"),
    column("aircon_id"),
    column("policy_id"),
    column("cycle_at"),
    column("input_indoor_temp"),
    column("input_outdoor_temp"),
    column("input_humidity"),
    column("target_temp"),
    column("decided_action"),
    column("decided_temp"),
    column("reasoning"),
    column("command_issued"),
)
_device_commands = table(
    "device_commands",
    column("id"),
    column("decision_id"),
    column("aircon_id"),
    column("node_id"),
    column("hub_id"),
    column("member_id"),
    column("command_type"),
    column("payload"),
    column("source"),
    column("status"),
    column("sent_at"),
    column("acked_at"),
    column("expires_at"),
    column("error_message"),
    column("created_at"),
)


def _membership_context_select(member_id: UUID, store_id: UUID | None = None):
    """활성 멤버십 컨텍스트 조인 read(members+stores+memberships)를 Core select로.

    `find_active_membership_context_by_member_id(_and_store_id)`와
    `ensure_dev_membership_context`의 컨텍스트 확인 SELECT가 공유한다 —
    구 raw SQL(`from memberships mship join members m ... join stores s ...`)과
    동일한 조인/필터/컬럼 라벨을 표현식으로 낸다. `_context()` 매퍼가 읽는
    키(`member_id`/`store_id`/`membership_id` 등)에 정확히 대응하도록 라벨링한다.
    `store_id`가 주어지면 특정 매장으로 좁힌다(구 `_and_store_id` 변형).
    """
    stmt = (
        select(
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
            _MembershipEntity.id.label("membership_id"),
            _MembershipEntity.member_id.label("membership_member_id"),
            _MembershipEntity.store_id.label("membership_store_id"),
            _MembershipEntity.store_role.label("membership_store_role"),
            _MembershipEntity.status.label("membership_status"),
        )
        .select_from(
            _MembershipEntity.__table__.join(
                _MemberEntity.__table__, _MemberEntity.id == _MembershipEntity.member_id
            ).join(_stores, _stores.c.id == _MembershipEntity.store_id)
        )
        .where(
            _MembershipEntity.member_id == member_id,
            _MembershipEntity.status == "active",
            _MemberEntity.status == "active",
            _MemberEntity.withdrawn_at.is_(None),
        )
        .limit(1)
    )
    if store_id is not None:
        stmt = stmt.where(_MembershipEntity.store_id == store_id)
    return stmt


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

    이제 raw `text()` SQL은 이 어댑터에 하나도 없다 — 아래 세 부류까지 전량
    SQLAlchemy Core 표현식으로 이식됐다(원자성/결과 동일성은 라이브 DB parity로
    검증):
    - `find_or_create_member_by_oauth`의 claim-or-upsert — 조건부 claim
      (`update(...).returning(...).cte("claimed")`) + `pg_insert(...).from_select
      (...).on_conflict_do_update(...)` upsert를 `union_all(...).limit(1)`로 묶은
      단일 CTE 문. `session.add()`로 쪼개지 않아 원자성을 유지한다(O1 INSERT…
      SELECT/O4 `upsert_hub`와 같은 클래스). `:can_claim_pending`/`:pending_subject`
      /`:email_normalized`/`:insert_name`은 이름 있는 `bindparam`으로 실린다.
    - `find_active_membership_context_by_member_id(_and_store_id)` — members+
      stores+memberships 조인 합성 dataclass read를 모듈 레벨
      `_membership_context_select()` Core select로 공유 표현한다.
    - `ensure_dev_membership_context`/`_ensure_dev_mobile_test_data` — dev
      전용 시드 경로. 미매핑 런타임 테이블(경량 `table()` 핸들) 대상
      `pg_insert(...).on_conflict_do_update(...)`(부분 유니크 인덱스 타깃은
      `index_where=`로) upsert + `func.jsonb_build_object/array` jsonb 시드 +
      `now() - literal(timedelta)` interval로 표현. 개발 전용 경로도 정책상
      동일하게 표현식화한다.

    `stores`(O6까지 ORM 미매핑)는 모듈 상단의 경량 `_stores = table("stores",
    …)` Core 절로 참조한다 — 잠금·가드·조인 read가 `select(_stores.c.…)`/
    `.with_for_update()`로 원자성을 그대로 유지하고, dev seed upsert도 `_stores`
    등 경량 `table()` 핸들에 `pg_insert`한다. advisory 락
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
        new_id = uuid7()
        pending_subject = f"pending:{email_normalized}" if email_normalized else None
        can_claim_pending = bool(email_verified and email_normalized)
        insert_name = name or "사용자"

        members_t = _MemberEntity.__table__
        return_cols = (
            members_t.c.id,
            members_t.c.email,
            members_t.c.name,
            members_t.c.oauth_provider,
            members_t.c.status,
            members_t.c.withdrawn_at,
        )

        # claimed: 검증된 이메일이 pending 계정을 이 oauth identity로 넘겨받는(claim)
        # 조건부 UPDATE...RETURNING을 CTE로. 구 raw의 서브셀렉트/정렬/락 프리 조건을
        # 그대로 이식한다 — `:can_claim_pending`(bool 바인드)이 false면 매칭 0행.
        pending = members_t.alias("pending")
        existing = members_t.alias("existing")
        pending_id = (
            select(pending.c.id)
            .where(
                bindparam("can_claim_pending", can_claim_pending),
                pending.c.oauth_subject == bindparam("pending_subject", pending_subject),
                # None이어도 `IS NULL`이 아니라 `lower(email) = :param`으로 나가도록
                # bindparam으로 고정 — 구 raw `lower(pending.email) = :email_normalized`와
                # 동일(can_claim_pending=false면 상단 바인드로 어차피 매칭 0).
                func.lower(pending.c.email)
                == bindparam("email_normalized", email_normalized),
                pending.c.is_platform_admin == false(),
                pending.c.status == "active",
                pending.c.withdrawn_at.is_(None),
                ~exists(
                    select(literal(1))
                    .select_from(existing)
                    .where(
                        existing.c.oauth_provider == oauth_provider,
                        existing.c.oauth_subject == oauth_subject,
                    )
                ),
            )
            .order_by(pending.c.created_at.asc(), pending.c.id.asc())
            .limit(1)
            .scalar_subquery()
        )
        claimed = (
            update(members_t)
            .where(members_t.c.id == pending_id)
            .values(
                oauth_provider=oauth_provider,
                oauth_subject=oauth_subject,
                email=func.coalesce(
                    bindparam("claim_email", email_normalized), members_t.c.email
                ),
                name=func.coalesce(bindparam("claim_name", name), members_t.c.name),
                updated_at=func.now(),
            )
            .returning(*return_cols)
            .cte("claimed")
        )

        # upserted: claim이 없을 때만(WHERE NOT EXISTS claimed) 새 oauth identity를
        # INSERT하되 (oauth_provider, oauth_subject) 충돌 시 기존 행을 갱신하는
        # ON CONFLICT DO UPDATE. INSERT...SELECT + 조건부 claim 참조 + upsert를
        # 단일 문으로 유지(원자성).
        insert_source = select(
            literal(new_id),
            literal(oauth_provider),
            literal(oauth_subject),
            bindparam("insert_email", email_normalized),
            bindparam("insert_name", insert_name),
        ).where(~exists(select(literal(1)).select_from(claimed)))
        upsert_stmt = pg_insert(members_t).from_select(
            ["id", "oauth_provider", "oauth_subject", "email", "name"],
            insert_source,
        )
        upserted = (
            upsert_stmt.on_conflict_do_update(
                index_elements=["oauth_provider", "oauth_subject"],
                set_={
                    "email": func.coalesce(upsert_stmt.excluded.email, members_t.c.email),
                    "name": func.coalesce(
                        bindparam("upsert_name", name), members_t.c.name
                    ),
                },
            )
            .returning(*return_cols)
            .cte("upserted")
        )

        final = (
            select(
                claimed.c.id,
                claimed.c.email,
                claimed.c.name,
                claimed.c.oauth_provider,
                claimed.c.status,
                claimed.c.withdrawn_at,
            )
            .union_all(
                select(
                    upserted.c.id,
                    upserted.c.email,
                    upserted.c.name,
                    upserted.c.oauth_provider,
                    upserted.c.status,
                    upserted.c.withdrawn_at,
                )
            )
            .limit(1)
        )

        with self.session_factory() as session:
            if email_normalized:
                session.execute(
                    select(func.pg_advisory_xact_lock(func.hashtext(func.lower(email_normalized))))
                )
            row = session.execute(final).mappings().first()
            session.commit()
        return self._member(row)

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(
                _membership_context_select(member_id)
            ).mappings().first()
        return self._context(row) if row else None

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(
                _membership_context_select(member_id, store_id)
            ).mappings().first()
        return self._context(row) if row else None

    def ensure_dev_membership_context(self) -> AuthMembershipContext:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment."""
        membership_id = uuid7()
        members_t = _MemberEntity.__table__
        memberships_t = _MembershipEntity.__table__
        with self.session_factory() as session:
            member_stmt = pg_insert(members_t).values(
                id=DEV_MEMBER_ID,
                oauth_provider="google",
                oauth_subject="tempio-dev-member",
                email="dev@tempio.local",
                name="Tempio Dev User",
                status="active",
                withdrawn_at=None,
            )
            member_stmt = member_stmt.on_conflict_do_update(
                index_elements=["oauth_provider", "oauth_subject"],
                set_={
                    "email": member_stmt.excluded.email,
                    "name": member_stmt.excluded.name,
                    "status": "active",
                    "withdrawn_at": None,
                    "updated_at": func.now(),
                },
            )
            session.execute(member_stmt)

            store_stmt = pg_insert(_stores).values(
                id=DEV_STORE_ID,
                name="Tempio Dev Store",
                address="Local Dev Address",
                region="local",
                store_type="pc_room",
                status="ACTIVE",
                aircon_count=1,
                business_hours=func.jsonb_build_object(
                    "weekly",
                    func.jsonb_build_object(
                        "mon", func.jsonb_build_object("open", "09:00", "close", "22:00"),
                        "tue", func.jsonb_build_object("open", "09:00", "close", "22:00"),
                        "wed", func.jsonb_build_object("open", "09:00", "close", "22:00"),
                        "thu", func.jsonb_build_object("open", "09:00", "close", "22:00"),
                        "fri", func.jsonb_build_object("open", "09:00", "close", "23:00"),
                        "sat", func.jsonb_build_object("open", "10:00", "close", "24:00"),
                        "sun", None,
                    ),
                    "overrides",
                    func.jsonb_build_array(
                        func.jsonb_build_object(
                            "date", "2026-09-24", "closed", true(), "reason", "holiday"
                        )
                    ),
                ),
            )
            store_stmt = store_stmt.on_conflict_do_update(
                index_elements=["id"],
                set_={
                    "name": store_stmt.excluded.name,
                    "address": store_stmt.excluded.address,
                    "region": store_stmt.excluded.region,
                    "store_type": store_stmt.excluded.store_type,
                    "status": "ACTIVE",
                    "aircon_count": store_stmt.excluded.aircon_count,
                    "business_hours": store_stmt.excluded.business_hours,
                    "updated_at": func.now(),
                },
            )
            session.execute(store_stmt)

            membership_stmt = pg_insert(memberships_t).values(
                id=membership_id,
                member_id=DEV_MEMBER_ID,
                store_id=DEV_STORE_ID,
                store_role="owner",
                status="active",
            )
            membership_stmt = membership_stmt.on_conflict_do_update(
                index_elements=["member_id", "store_id"],
                set_={
                    "store_role": "owner",
                    "status": "active",
                    "updated_at": func.now(),
                },
            )
            session.execute(membership_stmt)

            self._ensure_dev_mobile_test_data(session)
            row = session.execute(
                _membership_context_select(DEV_MEMBER_ID, DEV_STORE_ID)
            ).mappings().first()
            session.commit()
        return self._context(row)

    def _ensure_dev_mobile_test_data(self, session: Session) -> None:
        """DEVELOPMENT TEST ONLY. Seed enough data for mobile app integration checks.

        구 raw `text()` dev seed를 SQLAlchemy Core 표현식으로 이식한다 —
        ON CONFLICT DO UPDATE upsert는 `pg_insert(...).on_conflict_do_update(...)`,
        jsonb 시드는 `func.jsonb_build_object/array`, `now() - interval '…'`는
        DB now()에서 바인드 `timedelta`를 빼는 식(psycopg가 interval로 송신)으로
        원본과 등가. 미매핑 런타임 테이블은 모듈 상단 경량 `table()` 핸들 참조.
        """
        aircon_stmt = pg_insert(_aircons).values(
            id=DEV_AIRCON_ID,
            store_id=DEV_STORE_ID,
            name="Dev Aircon 1",
            brand="samsung",
            protocol="SAMSUNG_AC",
            model="DEV-WALL-1",
            rated_kw=3.20,
            install_location="창가 좌석",
            status="ACTIVE",
        )
        aircon_stmt = aircon_stmt.on_conflict_do_update(
            index_elements=["store_id", "name"],
            set_={
                "brand": aircon_stmt.excluded.brand,
                "protocol": aircon_stmt.excluded.protocol,
                "model": aircon_stmt.excluded.model,
                "rated_kw": aircon_stmt.excluded.rated_kw,
                "install_location": aircon_stmt.excluded.install_location,
                "status": "ACTIVE",
                "updated_at": func.now(),
            },
        )
        session.execute(aircon_stmt)

        hub_stmt = pg_insert(_hubs).values(
            id=DEV_HUB_ID,
            store_id=DEV_STORE_ID,
            name="Dev Hub 1",
            mac_address="02:00:00:00:00:04",
            firmware_version="dev-1.0.0",
            ip_address="192.168.45.200",
            status="ONLINE",
            last_seen_at=func.now() - literal(timedelta(minutes=1)),
        )
        hub_stmt = hub_stmt.on_conflict_do_update(
            index_elements=["mac_address"],
            set_={
                "store_id": hub_stmt.excluded.store_id,
                "name": hub_stmt.excluded.name,
                "firmware_version": hub_stmt.excluded.firmware_version,
                "ip_address": hub_stmt.excluded.ip_address,
                "status": "ONLINE",
                "last_seen_at": hub_stmt.excluded.last_seen_at,
                "updated_at": func.now(),
            },
        )
        session.execute(hub_stmt)

        node_stmt = pg_insert(_nodes).values(
            [
                {
                    "id": DEV_SENSOR_NODE_ID,
                    "aircon_id": DEV_AIRCON_ID,
                    "hub_id": DEV_HUB_ID,
                    "name": "Dev Sensor Node",
                    "mac_address": "02:00:00:00:00:05",
                    "node_type": "SENSOR_NODE",
                    "firmware_version": "dev-1.0.0",
                    "install_location": "창가 좌석",
                    "install_note": "mobile integration seed",
                    "status": "ONLINE",
                    "last_seen_at": func.now() - literal(timedelta(minutes=1)),
                },
                {
                    "id": DEV_IR_NODE_ID,
                    "aircon_id": DEV_AIRCON_ID,
                    "hub_id": DEV_HUB_ID,
                    "name": "Dev IR Node",
                    "mac_address": "02:00:00:00:00:06",
                    "node_type": "IR_NODE",
                    "firmware_version": "dev-1.0.0",
                    "install_location": "창가 좌석",
                    "install_note": "mobile integration seed",
                    "status": "ONLINE",
                    "last_seen_at": func.now() - literal(timedelta(minutes=1)),
                },
            ]
        )
        node_stmt = node_stmt.on_conflict_do_update(
            index_elements=["mac_address"],
            set_={
                "aircon_id": node_stmt.excluded.aircon_id,
                "hub_id": node_stmt.excluded.hub_id,
                "name": node_stmt.excluded.name,
                "node_type": node_stmt.excluded.node_type,
                "firmware_version": node_stmt.excluded.firmware_version,
                "install_location": node_stmt.excluded.install_location,
                "install_note": node_stmt.excluded.install_note,
                "status": "ONLINE",
                "last_seen_at": node_stmt.excluded.last_seen_at,
                "updated_at": func.now(),
            },
        )
        session.execute(node_stmt)

        policy_stmt = pg_insert(_control_policies).values(
            id=DEV_POLICY_ID,
            store_id=DEV_STORE_ID,
            aircon_id=None,
            name="Dev Default Policy",
            mode="AUTO_CONTROL",
            status="ACTIVE",
            min_target_temp=24.00,
            max_target_temp=27.00,
            default_target_temp=25.00,
            temperature_deadband_c=0.50,
            min_command_interval_seconds=300,
            business_hours_only=true(),
            parameters=func.jsonb_build_object("seed", "dev-token"),
        )
        policy_stmt = policy_stmt.on_conflict_do_update(
            index_elements=["store_id"],
            index_where=and_(
                _control_policies.c.aircon_id.is_(None),
                _control_policies.c.status == "ACTIVE",
            ),
            set_={
                "name": policy_stmt.excluded.name,
                "mode": policy_stmt.excluded.mode,
                "min_target_temp": policy_stmt.excluded.min_target_temp,
                "max_target_temp": policy_stmt.excluded.max_target_temp,
                "default_target_temp": policy_stmt.excluded.default_target_temp,
                "temperature_deadband_c": policy_stmt.excluded.temperature_deadband_c,
                "min_command_interval_seconds": policy_stmt.excluded.min_command_interval_seconds,
                "business_hours_only": policy_stmt.excluded.business_hours_only,
                "parameters": policy_stmt.excluded.parameters,
                "updated_at": func.now(),
            },
        )
        session.execute(policy_stmt)

        session.execute(
            delete(_sensor_readings).where(_sensor_readings.c.id == DEV_SENSOR_READING_ID)
        )
        session.execute(
            pg_insert(_sensor_readings).values(
                id=DEV_SENSOR_READING_ID,
                node_id=DEV_SENSOR_NODE_ID,
                temperature=25.40,
                humidity=48.00,
                extra=func.jsonb_build_object("seed", "dev-token"),
                measured_at=func.now() - literal(timedelta(minutes=2)),
            )
        )

        for feedback_id, feedback_type, offset in (
            (DEV_FEEDBACK_HOT_ID, "TOO_HOT", timedelta(minutes=12)),
            (DEV_FEEDBACK_COLD_ID, "TOO_COLD", timedelta(minutes=8)),
            (DEV_FEEDBACK_PAUSE_ID, "PAUSE_AUTOMATION", timedelta(minutes=4)),
        ):
            feedback_stmt = pg_insert(_comfort_feedback).values(
                id=feedback_id,
                store_id=DEV_STORE_ID,
                member_id=DEV_MEMBER_ID,
                feedback_type=feedback_type,
                created_at=func.now() - literal(offset),
            )
            feedback_stmt = feedback_stmt.on_conflict_do_update(
                index_elements=["id"],
                set_={
                    "feedback_type": feedback_stmt.excluded.feedback_type,
                    "created_at": feedback_stmt.excluded.created_at,
                },
            )
            session.execute(feedback_stmt)

        decision_stmt = pg_insert(_control_decisions).values(
            id=DEV_CONTROL_DECISION_ID,
            store_id=DEV_STORE_ID,
            aircon_id=DEV_AIRCON_ID,
            policy_id=DEV_POLICY_ID,
            cycle_at=func.now() - literal(timedelta(minutes=6)),
            input_indoor_temp=28.20,
            input_outdoor_temp=30.10,
            input_humidity=52.00,
            target_temp=25.00,
            decided_action="COOL_OFF",
            decided_temp=None,
            reasoning=func.jsonb_build_object(
                "avoided_runtime_min", 12, "seed", "dev-token"
            ),
            command_issued=true(),
        )
        decision_stmt = decision_stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={
                "cycle_at": decision_stmt.excluded.cycle_at,
                "input_indoor_temp": decision_stmt.excluded.input_indoor_temp,
                "input_outdoor_temp": decision_stmt.excluded.input_outdoor_temp,
                "input_humidity": decision_stmt.excluded.input_humidity,
                "target_temp": decision_stmt.excluded.target_temp,
                "decided_action": decision_stmt.excluded.decided_action,
                "decided_temp": decision_stmt.excluded.decided_temp,
                "reasoning": decision_stmt.excluded.reasoning,
                "command_issued": decision_stmt.excluded.command_issued,
            },
        )
        session.execute(decision_stmt)

        command_stmt = pg_insert(_device_commands).values(
            id=DEV_DEVICE_COMMAND_ID,
            decision_id=DEV_CONTROL_DECISION_ID,
            aircon_id=DEV_AIRCON_ID,
            node_id=None,
            hub_id=DEV_HUB_ID,
            member_id=None,
            command_type="IR_SEND",
            payload=func.jsonb_build_object(
                "mode", "cool", "temp", 25, "seed", "dev-token"
            ),
            source="AUTO",
            status="ACKED",
            sent_at=func.now() - literal(timedelta(minutes=5)),
            acked_at=func.now() - literal(timedelta(minutes=4)),
            expires_at=func.now() + literal(timedelta(minutes=1)),
            error_message=None,
            created_at=func.now() - literal(timedelta(minutes=5)),
        )
        command_stmt = command_stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={
                "decision_id": command_stmt.excluded.decision_id,
                "aircon_id": command_stmt.excluded.aircon_id,
                "hub_id": command_stmt.excluded.hub_id,
                "payload": command_stmt.excluded.payload,
                "source": command_stmt.excluded.source,
                "status": command_stmt.excluded.status,
                "sent_at": command_stmt.excluded.sent_at,
                "acked_at": command_stmt.excluded.acked_at,
                "expires_at": command_stmt.excluded.expires_at,
                "error_message": command_stmt.excluded.error_message,
                "created_at": command_stmt.excluded.created_at,
            },
        )
        session.execute(command_stmt)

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
