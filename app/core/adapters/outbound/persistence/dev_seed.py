"""DEVELOPMENT TEST ONLY. Dev/QA seed 경로 — 프로덕션 배포 전 제거 대상.

`postgres_refresh_token_repository.py`에 박혀 있던 개발 전용 seed 두 메서드
(`ensure_dev_membership_context` / `_ensure_dev_mobile_test_data`)의 실제
구현을 이 모듈로 분리했다. 인증/매장연결 저장소는 이제 얇은 위임만 남기고,
기능·동작·seed 데이터 값은 100% 그대로 유지한다(위치만 이동).

매핑된 런타임 엔티티(`orm/` 패키지) 대상
`pg_insert(...).on_conflict_do_update(...)`(부분 유니크 인덱스 타깃은
`index_where=`로) upsert + `func.jsonb_build_object/array` jsonb 시드 +
`now() - literal(timedelta)` interval로 표현한다. 컨텍스트 확인 SELECT는
`session_context_select`의 `_membership_context_select()`를, row→값객체 매핑은
같은 모듈의 `_context()`를 재사용한다(둘 다 원래 `postgres_refresh_token_repository`에 있었고,
조회 구현이 파일 단위로 갈라지면서 접두사 없는 공유 모듈로 올라갔다 — 쓰는 내용은 그대로다).

방향은 한쪽뿐이다: 이 모듈이 공유 모듈을 top-level import해 그 SELECT/매퍼를 재사용한다.
저장소는 이 모듈을 (심지어 지연으로도) import하지 않는다 — dev 시드 실행 함수는
container가 `PostgresRefreshTokenRepository` 생성자에 `dev_seed_fn`으로 주입하고, 저장소는 그 콜러블을
호출만 한다. dev 전용 모듈이 프로덕션 코드를 아는 방향은 맞지만 그 반대는 아니므로, 두 모듈은
서로를 부르는 고리 없이 한 방향으로만 의존한다.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import and_, delete, func, literal, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.adapters.outbound.persistence.support.session_context_select import (
    _context,
    _membership_context_select,
)
from app.core.adapters.outbound.persistence.orm.device import (
    AirconRow,
    DeviceRow,
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.orm.member import (
    MemberRow,
    MembershipRow,
)
from app.core.adapters.outbound.persistence.orm.control import (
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
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.contracts.session import SessionContextView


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
DEV_DEVICE_COMMAND_ID = UUID("00000000-0000-7000-8000-000000000013")


def ensure_dev_membership_context(
    session_factory: sessionmaker[Session],
) -> SessionContextView:
    """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment."""
    membership_id = uuid7()
    members_t = MemberRow.__table__
    memberships_t = MembershipRow.__table__
    with write_tx(session_factory) as session:
        # NOTE `created_at`/`updated_at` 을 안 준다 — `orm/member.py` 의
        # `server_default now()`(DB 시계)를 받는다. **`server_default` 를 잉여로 보고
        # 지우지 마라**: 지우면 이 INSERT 가 NotNullViolation 이 되어
        # `POST /auth/dev-token` 이 500 이 된다(dev 로그인 전 경로 사망).
        # 운영 쓰기만 보면 members 타임스탬프는 엔티티 값(앱 시계)이라 이 컬럼 기본값이
        # 안 쓰이는 것처럼 보인다 — members 쓰기 경로와 그 범주(운영 / dev 전용 /
        # 비-Python / dead)의 정본은 `tests/unit/test_clock_injection_convention.py` 의
        # `_TIMESTAMP_WRITERS` 다. 여기서 세지 말고 거기를 봐라.
        # 여기를 앱 시계로 맞추지도 마라 — dev 시드는 규약의 판정 제외 대상이고
        # (`app/common/clock.py` §5-2), 맞추면 dev 전용 코드가 규약을 흉내 내는 만큼
        # "운영에서 어느 경로가 진짜인가"가 흐려진다.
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
    return _context(row)


def ensure_dev_mobile_test_data(session: Session) -> None:
    """DEVELOPMENT TEST ONLY. Seed enough data for mobile app integration checks.

    구 raw `text()` dev seed를 SQLAlchemy Core 표현식으로 이식한다 —
    ON CONFLICT DO UPDATE upsert는 `pg_insert(...).on_conflict_do_update(...)`,
    jsonb 시드는 `func.jsonb_build_object/array`, `now() - interval '…'`는
    DB now()에서 바인드 `timedelta`를 빼는 식(psycopg가 interval로 송신)으로
    원본과 등가. 런타임 테이블은 declarative 엔티티(`orm/` 패키지)로 매핑돼
    각 엔티티에 `pg_insert`한다.
    """
    # NOTE `created_at`/`updated_at` 을 안 준다 — `orm/device.py` 의
    # `server_default now()`(DB 시계)를 받는다. 운영 쓰기
    # (`postgres_aircon_repository.create`·`.update`)는 엔티티 값(앱 시계)이라 그쪽만
    # 보고 `server_default` 를 지우면 이 INSERT 가 NotNullViolation 이 된다.
    # aircons 쓰기 경로와 범주의 정본은 `tests/unit/test_clock_injection_convention.py`
    # 의 `_TIMESTAMP_WRITERS` 다. 근거·제외 사유는 위 `ensure_dev_membership_context`
    # 와 같다(`app/common/clock.py` §5-1).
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

    # 배치(`hubs`·`nodes`)보다 **대장(`devices`)이 먼저다.** 복합 FK
    # (`fk_hubs_mac_address_device_kind_devices` · `fk_nodes_mac_address_node_type_devices`)가
    # 아래 두 INSERT 를 물고 있어서, 대장 줄 없이 배치를 넣으면 `ForeignKeyViolation` 이다.
    # 종류 값도 배치 쪽과 글자까지 같아야 한다 — 복합 FK 가 (MAC, 종류) 쌍을 가리킨다.
    device_stmt = pg_insert(DeviceRow).values(
        [
            {"mac_address": "02:00:00:00:00:04", "device_type": "HUB", "note": "dev seed"},
            {"mac_address": "02:00:00:00:00:05", "device_type": "SENSOR_NODE", "note": "dev seed"},
            {"mac_address": "02:00:00:00:00:06", "device_type": "IR_NODE", "note": "dev seed"},
        ]
    )
    # 종류는 갱신하지 않는다 — 그것을 밀면 아래 배치 줄의 복합 FK 가 같은 트랜잭션 안에서
    # 끊긴다. 대장에 이미 줄이 있으면 그대로 두는 것이 시드의 멱등이다.
    device_stmt = device_stmt.on_conflict_do_nothing(index_elements=["mac_address"])
    session.execute(device_stmt)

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

    command_stmt = pg_insert(DeviceCommandRow).values(
        id=DEV_DEVICE_COMMAND_ID,
        aircon_id=DEV_AIRCON_ID,
        node_id=None,
        hub_id=DEV_HUB_ID,
        member_id=None,
        command_type="IR_SEND",
        # NOTE **실 계약 모양이어야 한다.** `mode` 는 펌웨어 uint 다(protocol.h:96, 정본은
        # `Command._IR_MODE_MAP`) — 1 = COOL. 시드가 계약을 흉내 내면 어긋난 값이 코드로
        # 굳는다 — 여기 값을 바꿀 때는 실 생산자(`Command.build_ir_command`)가 만드는
        # payload 와 대조해라.
        payload=func.jsonb_build_object("mode", 1, "temp", 25, "seed", "dev-token"),
        source="SYSTEM",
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
