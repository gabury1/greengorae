"""DEVELOPMENT TEST ONLY. Dev/QA seed 경로 — 프로덕션 배포 전 제거 대상.

`postgres_auth_repository.py`에 박혀 있던 개발 전용 seed 두 메서드
(`ensure_dev_membership_context` / `_ensure_dev_mobile_test_data`)의 실제
구현을 이 모듈로 분리했다. 인증/매장연결 저장소는 이제 얇은 위임만 남기고,
기능·동작·seed 데이터 값은 100% 그대로 유지한다(위치만 이동).

매핑된 런타임 엔티티(`orm/` 패키지) 대상
`pg_insert(...).on_conflict_do_update(...)`(부분 유니크 인덱스 타깃은
`index_where=`로) upsert + `func.jsonb_build_object/array` jsonb 시드 +
`now() - literal(timedelta)` interval로 표현한다. 컨텍스트 확인 SELECT는
저장소의 모듈 레벨 `_membership_context_select()`를, row→값객체 매핑은
`PostgresAuthRepository._context()`를 재사용한다.

방향은 한쪽뿐이다: 이 모듈이 `postgres_auth_repository`를 top-level import해 그 SELECT/매퍼를
재사용한다. 저장소는 이 모듈을 (심지어 지연으로도) import하지 않는다 — dev 시드 실행 함수는
container가 `PostgresAuthRepository` 생성자에 `dev_seed_fn`으로 주입하고, 저장소는 그 콜러블을
호출만 한다. dev 전용 모듈이 프로덕션 코드를 아는 방향은 맞지만 그 반대는 아니므로, 두 모듈은
서로를 부르는 고리 없이 한 방향으로만 의존한다.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import and_, delete, func, literal, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.adapters.outbound.persistence.orm.device import (
    AirconRow,
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.orm.member import (
    MemberRow,
    MembershipRow,
)
from app.core.adapters.outbound.persistence.orm.control import (
    ControlDecisionRow,
    ControlPolicyRow,
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.feedback import (
    ComfortFeedbackRow,
)
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.telemetry import (
    SensorReadingRow,
)
from app.core.adapters.outbound.persistence.postgres_auth_repository import (
    PostgresAuthRepository,
    _membership_context_select,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.auth_repository import AuthMembershipContext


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


def ensure_dev_membership_context(
    session_factory: sessionmaker[Session],
) -> AuthMembershipContext:
    """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment."""
    membership_id = uuid7()
    members_t = MemberRow.__table__
    memberships_t = MembershipRow.__table__
    with write_tx(session_factory) as session:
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

        store_stmt = pg_insert(StoreRow).values(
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
                    "mon",
                    func.jsonb_build_object("open", "09:00", "close", "22:00"),
                    "tue",
                    func.jsonb_build_object("open", "09:00", "close", "22:00"),
                    "wed",
                    func.jsonb_build_object("open", "09:00", "close", "22:00"),
                    "thu",
                    func.jsonb_build_object("open", "09:00", "close", "22:00"),
                    "fri",
                    func.jsonb_build_object("open", "09:00", "close", "23:00"),
                    "sat",
                    func.jsonb_build_object("open", "10:00", "close", "24:00"),
                    "sun",
                    None,
                ),
                "overrides",
                func.jsonb_build_array(
                    func.jsonb_build_object(
                        "date",
                        "2026-09-24",
                        "closed",
                        true(),
                        "reason",
                        "holiday",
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

        ensure_dev_mobile_test_data(session)
        row = session.execute(_membership_context_select(DEV_MEMBER_ID, DEV_STORE_ID)).first()
    return PostgresAuthRepository._context(row)


def ensure_dev_mobile_test_data(session: Session) -> None:
    """DEVELOPMENT TEST ONLY. Seed enough data for mobile app integration checks.

    구 raw `text()` dev seed를 SQLAlchemy Core 표현식으로 이식한다 —
    ON CONFLICT DO UPDATE upsert는 `pg_insert(...).on_conflict_do_update(...)`,
    jsonb 시드는 `func.jsonb_build_object/array`, `now() - interval '…'`는
    DB now()에서 바인드 `timedelta`를 빼는 식(psycopg가 interval로 송신)으로
    원본과 등가. 런타임 테이블은 declarative 엔티티(`orm/` 패키지)로 매핑돼
    각 엔티티에 `pg_insert`한다.
    """
    aircon_stmt = pg_insert(AirconRow).values(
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

    hub_stmt = pg_insert(HubRow).values(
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

    node_stmt = pg_insert(NodeRow).values(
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

    policy_stmt = pg_insert(ControlPolicyRow).values(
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
            ControlPolicyRow.aircon_id.is_(None),
            ControlPolicyRow.status == "ACTIVE",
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

    session.execute(delete(SensorReadingRow).where(SensorReadingRow.id == DEV_SENSOR_READING_ID))
    session.execute(
        pg_insert(SensorReadingRow).values(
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
        feedback_stmt = pg_insert(ComfortFeedbackRow).values(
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

    decision_stmt = pg_insert(ControlDecisionRow).values(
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
        reasoning=func.jsonb_build_object("avoided_runtime_min", 12, "seed", "dev-token"),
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

    command_stmt = pg_insert(DeviceCommandRow).values(
        id=DEV_DEVICE_COMMAND_ID,
        decision_id=DEV_CONTROL_DECISION_ID,
        aircon_id=DEV_AIRCON_ID,
        node_id=None,
        hub_id=DEV_HUB_ID,
        member_id=None,
        command_type="IR_SEND",
        payload=func.jsonb_build_object("mode", "cool", "temp", 25, "seed", "dev-token"),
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
