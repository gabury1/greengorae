"""매장의 명령을 읽는 조회 셋이 고르는 행 — 실 DB 통합 테스트.

앱 홈의 마지막 적용 시각 · 최근 이벤트의 명령 쪽 · 명령 로그는 명령을 「매장 → 에어컨 → 명령」
으로 찾는다. 결과 행 · 정렬 · 동률 처리는 다음과 같다.

- 다른 매장 에어컨의 명령은 안 나온다.
- 앱 홈은 ACKED 명령 중 `coalesce(acked_at, created_at)` 이 가장 늦은 것.
- 최근 이벤트는 `coalesce(acked_at, created_at)` 내림차순, 같으면 원천 · id 오름차순.
- 명령 로그는 `created_at` 내림차순, 같으면 id 내림차순 — keyset 도 같은 순서다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_feedback_queries import PostgresFeedbackQueries
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_ID = UUID("019701ce-0000-7000-8000-0000033c0a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000033c0a02")
HUB_ID = UUID("019701ce-0000-7000-8000-0000033c0b01")
OTHER_HUB_ID = UUID("019701ce-0000-7000-8000-0000033c0b02")
AIRCON_HALL_ID = UUID("019701ce-0000-7000-8000-0000033c0d01")
AIRCON_WINDOW_ID = UUID("019701ce-0000-7000-8000-0000033c0d02")
OTHER_AIRCON_ID = UUID("019701ce-0000-7000-8000-0000033c0d03")
HUB_MAC = "33:C0:00:00:0B:01"
OTHER_HUB_MAC = "33:C0:00:00:0B:02"

T0 = datetime(2026, 10, 19, 3, 0, tzinfo=timezone.utc)


def _command_id(n: int) -> UUID:
    return UUID(f"019701ce-0000-7000-8000-0000033c{n:04x}")


C_OLD = _command_id(0xF001)  # 홀 · ACKED · 생성 T0, ACK T0+20분 — 적용 시각이 가장 늦은 ACKED
C_TIE_LOW = _command_id(0xF002)  # 홀 · ACKED · 생성 T0+10분 (아래와 생성 시각 동률, id 가 작다)
C_TIE_HIGH = _command_id(0xF003)  # 창가 · ACKED · 생성 T0+10분 (id 가 크다)
C_SENT = _command_id(0xF004)  # 홀 · SENT · 생성 T0+30분 — 로그엔 나오고 앱 홈 · 이벤트엔 안 나온다
C_OTHER = _command_id(0xF005)  # 다른 매장 · ACKED · 가장 늦다 — 어디에도 안 나온다

# (id, 에어컨, 허브, 상태, 생성, ACK)
COMMANDS = (
    (C_OLD, AIRCON_HALL_ID, HUB_ID, "ACKED", T0, T0 + timedelta(minutes=20)),
    (C_TIE_LOW, AIRCON_HALL_ID, HUB_ID, "ACKED", T0 + timedelta(minutes=10), T0 + timedelta(minutes=15)),
    (C_TIE_HIGH, AIRCON_WINDOW_ID, HUB_ID, "ACKED", T0 + timedelta(minutes=10), T0 + timedelta(minutes=15)),
    (C_SENT, AIRCON_HALL_ID, HUB_ID, "SENT", T0 + timedelta(minutes=30), None),
    (C_OTHER, OTHER_AIRCON_ID, OTHER_HUB_ID, "ACKED", T0 + timedelta(hours=1), T0 + timedelta(hours=1)),
)


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from device_commands where id = any(:ids)"),
            {"ids": [str(command[0]) for command in COMMANDS]},
        )
        conn.execute(
            text("delete from aircons where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(text("delete from hubs where id = any(:ids)"), {"ids": [str(HUB_ID), str(OTHER_HUB_ID)]})
        conn.execute(
            text("delete from stores where id = any(:ids)"), {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]}
        )
        purge_devices(conn, HUB_MAC, OTHER_HUB_MAC)


def _seed(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "명령 매장"), (OTHER_STORE_ID, "옆 매장")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        seed_devices(conn, (HUB_MAC, "HUB"), (OTHER_HUB_MAC, "HUB"))
        for hub_id, store_id, mac in (
            (HUB_ID, STORE_ID, HUB_MAC),
            (OTHER_HUB_ID, OTHER_STORE_ID, OTHER_HUB_MAC),
        ):
            conn.execute(
                text(
                    """
                    insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                    values (:id, :store_id, '허브', :mac, '1.0.0', 'ONLINE')
                    """
                ),
                {"id": str(hub_id), "store_id": str(store_id), "mac": mac},
            )
        for aircon_id, store_id, name, location in (
            (AIRCON_HALL_ID, STORE_ID, "홀 에어컨", "홀"),
            (AIRCON_WINDOW_ID, STORE_ID, "창가 에어컨", None),
            (OTHER_AIRCON_ID, OTHER_STORE_ID, "옆집 에어컨", "옆집"),
        ):
            conn.execute(
                text(
                    """
                    insert into aircons (id, store_id, name, brand, protocol, install_location, status)
                    values (:id, :store_id, :name, 'LG', 'IR', :location, 'ACTIVE')
                    """
                ),
                {"id": str(aircon_id), "store_id": str(store_id), "name": name, "location": location},
            )
        for command_id, aircon_id, hub_id, status, created_at, acked_at in COMMANDS:
            conn.execute(
                text(
                    """
                    insert into device_commands (
                        id, aircon_id, hub_id, command_type, payload, source, status,
                        sent_at, acked_at, created_at
                    )
                    values (
                        :id, :aircon_id, :hub_id, 'IR_SEND', '{}'::jsonb, 'AUTO', :status,
                        :created_at, :acked_at, :created_at
                    )
                    """
                ),
                {
                    "id": str(command_id),
                    "aircon_id": str(aircon_id),
                    "hub_id": str(hub_id),
                    "status": status,
                    "created_at": created_at,
                    "acked_at": acked_at,
                },
            )


@pytest.fixture()
def factory():
    engine = make_integration_engine(DB_URL, required_tables={"device_commands": ""})
    _cleanup(engine)
    _seed(engine)
    yield sessionmaker(engine)
    _cleanup(engine)
    engine.dispose()


def test_home_snapshot_takes_latest_applied_acked_command_of_this_store(factory):
    """앱 홈의 마지막 적용 시각 — 이 매장 ACKED 중 ACK 시각이 가장 늦은 것. SENT · 옆 매장은 빠진다."""
    snapshot = PostgresStoreQueries(factory).get_store_status_snapshot(str(STORE_ID))

    assert snapshot is not None
    assert snapshot.last_applied_at == T0 + timedelta(minutes=20)


def test_recent_events_order_commands_by_applied_time_then_id_ascending(factory):
    """최근 이벤트의 명령 — 적용 시각 내림차순, 동률이면 id 오름차순. 위치는 설치 위치 → 이름."""
    sources = PostgresFeedbackQueries(factory).list_recent_event_sources(
        store_id=str(STORE_ID),
        command_statuses=("ACKED",),
        command_types=("IR_SEND",),
        feedback_types=(),
        limit=10,
        after=None,
    )

    assert [(s.source_id, s.created_at, s.location) for s in sources] == [
        (str(C_OLD), T0 + timedelta(minutes=20), "홀"),
        (str(C_TIE_LOW), T0 + timedelta(minutes=15), "홀"),
        (str(C_TIE_HIGH), T0 + timedelta(minutes=15), "창가 에어컨"),
    ]


def test_command_log_orders_by_created_then_id_descending_across_pages(factory):
    """명령 로그 — 생성 시각 내림차순, 동률이면 id 내림차순. keyset 으로 넘겨도 같은 순서다."""
    repo = PostgresDeviceCommandRepository(factory)

    first = repo.find_all(store_id=str(STORE_ID), limit=2)
    last = first[-1]
    rest = repo.find_all(store_id=str(STORE_ID), limit=10, after=(last.created_at, str(last.id)))

    assert [c.id for c in first] == [C_SENT, C_TIE_HIGH]
    assert [c.id for c in rest] == [C_TIE_LOW, C_OLD]
