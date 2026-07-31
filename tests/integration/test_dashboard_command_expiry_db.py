"""BE3 — 수동 제어 명령 expires_at 기록 + lazy EXPIRED 표시 통합 테스트.

PENDING/SENT 명령이 ACK 없이 영원히 그 상태로 남는 문제:
- INSERT 시 expires_at = now() + TTL을 기록하고,
- 조회 시 status in (PENDING, SENT) and expires_at < now() → EXPIRED로 '표시만' 한다.
  (DB UPDATE 없음 — 늦은 ACK가 도착하면 ACKED로 자연 복귀하는 게 의도)

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_type import CommandType

from tests.integration.conftest import make_integration_engine


from tests.integration.conftest import DB_URL

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a3")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b3")
IR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c3")
AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000000e3")
MEMBER_ID = UUID("019700ff-0000-7000-8000-0000000000d3")

ACK_TTL_SECONDS = 30


def _make_engine():
    return make_integration_engine(DB_URL)


@pytest.fixture()
def engine():
    engine = _make_engine()
    _cleanup(engine)
    _seed_base(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed_base(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, 'BE3 통합테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into members (id, email, name, oauth_provider, oauth_subject, is_platform_admin)
                values (:id, 'be3@test.local', '테스트', 'google', :subject, true)
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"be3-{MEMBER_ID}"},
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, 'BE3 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": f"B3:{str(HUB_ID)[-8:]}"},
        )
        conn.execute(
            text(
                """
                insert into aircons (id, store_id, name, brand, protocol, rated_kw, status)
                values (:id, :store_id, 'BE3 에어컨', 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')
                """
            ),
            {"id": str(AIRCON_ID), "store_id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, last_seen_at)
                values (:id, :aircon_id, :hub_id, :mac, 'IR_NODE', '1.0.0', 'ONLINE', now())
                """
            ),
            {
                "id": str(IR_NODE_ID),
                "aircon_id": str(AIRCON_ID),
                "hub_id": str(HUB_ID),
                "mac": f"B3:{str(IR_NODE_ID)[-8:]}",
            },
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from device_commands where aircon_id = :aircon_id or hub_id = :hub_id"),
            {"aircon_id": str(AIRCON_ID), "hub_id": str(HUB_ID)},
        )
        conn.execute(text("delete from nodes where id = :id"), {"id": str(IR_NODE_ID)})
        conn.execute(text("delete from aircons where id = :id"), {"id": str(AIRCON_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _insert_command(
    engine,
    *,
    status: str,
    expires_offset_seconds: int | None,
    acked: bool = False,
) -> UUID:
    command_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into device_commands (
                    id, aircon_id, node_id, hub_id, member_id,
                    command_type, payload, source, status, sent_at, acked_at, expires_at
                )
                values (
                    :id, :aircon_id, :node_id, :hub_id, :member_id,
                    'IR_SEND', '{"power": "ON"}', 'MANUAL', :status,
                    case when :status in ('SENT', 'ACKED') then now() end,
                    case when :acked then now() end,
                    case when :offset_s is not null then now() + make_interval(secs => :offset_s) end
                )
                """
            ),
            {
                "id": str(command_id),
                "aircon_id": str(AIRCON_ID),
                "node_id": str(IR_NODE_ID),
                "hub_id": str(HUB_ID),
                "member_id": str(MEMBER_ID),
                "status": status,
                "acked": acked,
                "offset_s": expires_offset_seconds,
            },
        )
    return command_id


def _status_by_id(logs, command_id: UUID) -> str:
    return next(log.status for log in logs if log.id == str(command_id))


def _issue_manual_command(*, now: datetime | None = None, ttl: timedelta | None = None) -> DeviceCommand:
    """포트 입력 엔티티 — 생성 정본은 이 팩토리 하나다.

    `ttl` 은 기본으로 **주지 않는다**: `expires_at` 은 DB 시계 기준 TTL 이라 저장소가
    `now() + command_ack_ttl_seconds` 로 찍고 엔티티 값을 안 쓴다(clock 규약 §6).
    아래 회귀 그물만 일부러 값을 실어 그 비대칭을 잰다.
    """
    return DeviceCommand.issue(
        command_type=CommandType.IR_SEND,
        payload={"power": "ON"},
        source=CommandSource.MANUAL,
        now=now or datetime.now(timezone.utc),
        ttl=ttl,
        aircon_id=AIRCON_ID,
        node_id=IR_NODE_ID,
        hub_id=HUB_ID,
        member_id=MEMBER_ID,
    )


def test_manual_control_insert_records_expires_at_as_created_at_plus_ttl(engine):
    repo = PostgresDeviceCommandRepository(sessionmaker(engine), command_ack_ttl_seconds=ACK_TTL_SECONDS)

    command = _issue_manual_command()
    records = repo.create_dashboard_manual_control_records(str(STORE_ID), command)

    assert records.command_id == str(command.id)  # 식별자는 엔티티가 들고 온다

    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select created_at, expires_at from device_commands where id = :id"),
                {"id": records.command_id},
            )
            .mappings()
            .one()
        )

    assert row["expires_at"] is not None
    delta = row["expires_at"] - (row["created_at"] + timedelta(seconds=ACK_TTL_SECONDS))
    assert abs(delta.total_seconds()) < 2


def test_manual_control_insert_stores_the_entity_and_ignores_its_clock(engine):
    """엔티티 값이 그대로 저장되는가 + **시각 두 컬럼만 DB 시계인가**(clock 규약 §6).

    회귀 그물이다. 두 방향으로 빨개진다:
      · `.values()` 에서 엔티티가 채우는 키를 빼면 → 그 컬럼 단언이 깨진다.
      · `.values()` 에 `created_at=command.created_at` / `expires_at=command.expires_at` 을
        더하면(= "통일 누락"으로 보고 앱 시계로 옮기면) → 아래 두 단언이 깨진다.
    `expires_at` 은 조회의 lazy EXPIRED 표시가 DB `now()` 와 직접 비교하고,
    `created_at` 은 `comfort_feedback` 과의 union_all 커서에 섞인다.
    """
    repo = PostgresDeviceCommandRepository(sessionmaker(engine), command_ack_ttl_seconds=ACK_TTL_SECONDS)

    stale = datetime(2020, 1, 1, tzinfo=timezone.utc)  # 앱 시계라고 우기는 값
    command = _issue_manual_command(now=stale, ttl=timedelta(days=3650))
    repo.create_dashboard_manual_control_records(str(STORE_ID), command)

    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select *, now() as db_now from device_commands where id = :id"),
                {"id": str(command.id)},
            )
            .mappings()
            .one()
        )

    # 엔티티가 들고 온 것 — 그대로 저장된다
    assert row["aircon_id"] == command.aircon_id
    assert row["node_id"] == command.node_id
    assert row["hub_id"] == command.hub_id
    assert row["member_id"] == command.member_id
    assert row["command_type"] == command.command_type
    assert row["source"] == command.source
    assert row["status"] == command.status
    assert row["payload"] == command.payload
    # 태어난 명령은 아직 아무 데도 안 갔다 — 저장 제약 셋이 그것을 요구한다
    assert row["sent_at"] is None
    assert row["acked_at"] is None
    assert row["error_message"] is None
    # 엔티티가 들고 왔지만 저장소가 **쓰지 않는 것** — 둘 다 DB 시계다
    assert row["created_at"] != stale
    assert abs((row["db_now"] - row["created_at"]).total_seconds()) < 60
    assert row["expires_at"] != command.expires_at
    assert abs((row["expires_at"] - row["created_at"]).total_seconds() - ACK_TTL_SECONDS) < 2


def test_manual_control_insert_routes_by_the_refetched_target_not_the_entity(engine):
    """라우팅 두 컬럼(`node_id`·`hub_id`)은 **INSERT 직전 재조회한 대상**이 정본이다.

    엔티티가 들고 온 값은 usecase 가 앞선 조회에서 세운 것이라, 그 사이 노드가 지워지면
    낡는다. 여기서는 그 상황을 존재하지 않는 노드 id 로 흉내낸다 — 저장소가 엔티티 값을
    쓰면 FK 위반(500)이 나고, 재조회 값을 쓰면 통과한다. `node_id=command.node_id` 로
    바꾸는 순간 이 테스트가 빨개진다.

    ⚠️ 이 재조회는 INSERT 와 **다른 세션**이라 창을 좁혔을 뿐 닫지 않았다 — 재조회와
    INSERT 사이에 노드가 지워지면 여전히 FK 500 이다.
    """
    repo = PostgresDeviceCommandRepository(sessionmaker(engine), command_ack_ttl_seconds=ACK_TTL_SECONDS)

    command = _issue_manual_command()
    stale = command.model_copy(update={"node_id": uuid4(), "hub_id": uuid4()})

    repo.create_dashboard_manual_control_records(str(STORE_ID), stale)

    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select node_id, hub_id from device_commands where id = :id"),
                {"id": str(stale.id)},
            )
            .mappings()
            .one()
        )
    assert row["node_id"] == IR_NODE_ID
    assert row["hub_id"] == HUB_ID


def test_command_list_displays_expired_for_stale_pending_and_sent(engine):
    repo = PostgresDeviceCommandRepository(sessionmaker(engine), command_ack_ttl_seconds=ACK_TTL_SECONDS)
    stale_pending = _insert_command(engine, status="PENDING", expires_offset_seconds=-60)
    stale_sent = _insert_command(engine, status="SENT", expires_offset_seconds=-60)
    fresh_sent = _insert_command(engine, status="SENT", expires_offset_seconds=60)

    logs = repo.list_dashboard_command_logs(str(STORE_ID))

    assert _status_by_id(logs, stale_pending) == "EXPIRED"
    assert _status_by_id(logs, stale_sent) == "EXPIRED"
    assert _status_by_id(logs, fresh_sent) == "SENT"

    # 표시만 한다 — DB status는 그대로여야 늦은 ACK가 ACKED로 복귀할 수 있다
    with engine.connect() as conn:
        db_status = conn.execute(
            text("select status from device_commands where id = :id"), {"id": str(stale_sent)}
        ).scalar_one()
    assert db_status == "SENT"


def test_command_list_keeps_acked_even_after_expires_at(engine):
    """늦은 ACK 도착으로 ACKED가 된 행은 expires_at이 지나도 ACKED 유지."""
    repo = PostgresDeviceCommandRepository(sessionmaker(engine), command_ack_ttl_seconds=ACK_TTL_SECONDS)
    late_acked = _insert_command(
        engine,
        status="ACKED",
        expires_offset_seconds=-60,
        acked=True,
    )

    logs = repo.list_dashboard_command_logs(str(STORE_ID))

    assert _status_by_id(logs, late_acked) == "ACKED"
