"""틱의 묶음 읽기 다섯 — 실 DB 통합 테스트.

5분 틱은 매장을 묶어 읽는다. 묶음판이 내는 값은 매장(존 · 에어컨)마다 단건판을 부른 값과
같아야 한다 — 틱이 단건판에서 묶음판으로 옮겨도 판정 재료가 한 톨도 안 바뀐다는 뜻이다.
묶음에 안 든 매장의 행은 안 나온다(매장 경계).

- 존 + 배정 에어컨 — `find_zones_with_aircons` 와 같다. 존 · 에어컨 차례도 같다.
- 시간표 — 그 요일의 전환점 전부. 존마다 `find_all` 에서 그 요일만 고른 것과 같다.
  `ZoneScheduleService.runs_of` 는 존마다 `run_of` 와 같다(지금 구간이 없는 존은 키가 없다).
- 운영 모드 — 존마다 `find_effective` 와 같다(지시가 없는 존은 키가 없다).
- 에어컨 스냅숏 — 매장마다 `list_store_aircon_snapshots` 와 같다.
- 발사 대상 — 에어컨마다 `get_manual_control_target` 과 같다. IR 노드가 둘이면 같은 것을 고른다.
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_device_command_queries import (
    PostgresDeviceCommandQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.queries.postgres_zone_queries import PostgresZoneQueries
from app.core.adapters.outbound.persistence.repositories.postgres_zone_operation_mode_repository import (
    PostgresZoneOperationModeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices


def _id(n: int) -> UUID:
    return UUID(f"019701ce-0000-7000-8000-0000044c{n:04x}")


# 묶음에 드는 매장 둘과 안 드는 매장 하나.
STORE_A = _id(0x0A01)
STORE_B = _id(0x0A02)
STORE_OUT = _id(0x0A03)
STORES = (STORE_A, STORE_B, STORE_OUT)

HUBS = {STORE_A: _id(0x0B01), STORE_B: _id(0x0B02), STORE_OUT: _id(0x0B03)}
HUB_MACS = {STORE_A: "44:C0:00:00:0B:01", STORE_B: "44:C0:00:00:0B:02", STORE_OUT: "44:C0:00:00:0B:03"}

# (존, 매장, 이름, 상태). 접힌 존도 존 읽기에는 나온다.
ZONES = (
    (_id(0x1A01), STORE_A, "홀", "ACTIVE"),
    (_id(0x1A02), STORE_A, "주방", "ACTIVE"),
    (_id(0x1A03), STORE_A, "창고", "INACTIVE"),
    (_id(0x1B01), STORE_B, "홀", "ACTIVE"),
    (_id(0x1C01), STORE_OUT, "홀", "ACTIVE"),
)
ZONE_IDS = [zone_id for zone_id, *_ in ZONES]

# (에어컨, 매장, 존, 이름, 상태). 미배정 에어컨과 철거된 에어컨도 섞는다.
AIRCONS = (
    (_id(0x2A01), STORE_A, _id(0x1A01), "가 홀1", "ACTIVE"),
    (_id(0x2A02), STORE_A, _id(0x1A01), "나 홀2", "ACTIVE"),
    (_id(0x2A03), STORE_A, _id(0x1A02), "다 주방", "ACTIVE"),
    (_id(0x2A04), STORE_A, None, "라 미배정", "ACTIVE"),
    (_id(0x2A05), STORE_A, _id(0x1A02), "마 철거", "INACTIVE"),
    (_id(0x2B01), STORE_B, _id(0x1B01), "가 홀", "ACTIVE"),
    (_id(0x2C01), STORE_OUT, _id(0x1C01), "가 홀", "ACTIVE"),
)
AIRCON_IDS = [aircon_id for aircon_id, *_ in AIRCONS]

T0 = datetime(2026, 10, 19, 3, 0, tzinfo=timezone.utc)

# (노드, 매장, 에어컨, 종류, 상태, 생성 시각). 홀1 에는 IR 노드가 둘이다 — 먼저 생긴 것이
# OFFLINE 이고 뒤에 생긴 것이 ONLINE 이라, 고르는 차례(ONLINE 먼저)가 드러난다.
NODES = (
    (_id(0x3A01), STORE_A, _id(0x2A01), "IR_NODE", "OFFLINE", T0),
    (_id(0x3A02), STORE_A, _id(0x2A01), "IR_NODE", "ONLINE", T0 + timedelta(minutes=1)),
    (_id(0x3A03), STORE_A, _id(0x2A03), "IR_NODE", "OFFLINE", T0),
    (_id(0x3A04), STORE_A, _id(0x2A01), "SENSOR_NODE", "ONLINE", T0),
    (_id(0x3A05), STORE_A, _id(0x2A03), "SENSOR_NODE", "ONLINE", T0),
    (_id(0x3B01), STORE_B, _id(0x2B01), "IR_NODE", "ONLINE", T0),
    (_id(0x3B02), STORE_B, _id(0x2B01), "SENSOR_NODE", "ONLINE", T0),
    (_id(0x3C01), STORE_OUT, _id(0x2C01), "IR_NODE", "ONLINE", T0),
    (_id(0x3C02), STORE_OUT, _id(0x2C01), "SENSOR_NODE", "ONLINE", T0),
)
NODE_MACS = {
    node_id: f"44:C0:00:00:{node_id.int >> 8 & 0xFF:02X}:{node_id.int & 0xFF:02X}" for node_id, *_ in NODES
}

# (노드, 온도, 측정 시각)
READINGS = (
    (_id(0x4A01), _id(0x3A04), "24.50", T0 + timedelta(minutes=5)),
    (_id(0x4A02), _id(0x3A04), "25.50", T0 + timedelta(minutes=10)),
    (_id(0x4A03), _id(0x3A05), "21.00", T0 + timedelta(minutes=7)),
    (_id(0x4B01), _id(0x3B02), "26.00", T0 + timedelta(minutes=3)),
    (_id(0x4C01), _id(0x3C02), "30.00", T0 + timedelta(minutes=9)),
)

MONDAY = 1
TUESDAY = 2
RULE = {
    "rules": [
        {
            "id": "high-temp",
            "comparison": "AT_LEAST",
            "threshold_c": 25,
            "action": "SETPOINT",
            "setpoint_c": 23,
        }
    ]
}

# (존, 요일, 시각, 종류, 설정 온도, 규칙)
SCHEDULES = (
    (_id(0x1A01), TUESDAY, time(0, 0), "OFF", None, None),
    (_id(0x1A01), TUESDAY, time(7, 0), "SETPOINT", 24, None),
    (_id(0x1A01), TUESDAY, time(18, 0), "OFF", None, None),
    (_id(0x1A01), MONDAY, time(7, 0), "SETPOINT", 20, None),
    (_id(0x1A02), TUESDAY, time(6, 0), "RULE", None, RULE),
    (_id(0x1A02), TUESDAY, time(9, 0), "MANUAL", None, None),
    # 홀(B)은 화요일 뒤늦게 켜진다 — 07:05 에는 지금 구간이 없다.
    (_id(0x1B01), TUESDAY, time(8, 0), "SETPOINT", 22, None),
    (_id(0x1C01), TUESDAY, time(0, 0), "SETPOINT", 26, None),
)

NOW = datetime(2026, 10, 19, 12, 0, tzinfo=timezone.utc)

# (지시, 존, 모드, 효력 시각, 취소 시각)
MODES = (
    (_id(0x5A01), _id(0x1A01), "MANUAL", NOW - timedelta(hours=3), None),
    (_id(0x5A02), _id(0x1A01), "AUTO", NOW - timedelta(hours=1), None),
    (_id(0x5A03), _id(0x1A01), "MANUAL", NOW + timedelta(hours=1), None),  # 미래 — 아직 답이 아니다
    (_id(0x5A04), _id(0x1A02), "MANUAL", NOW - timedelta(minutes=30), NOW - timedelta(minutes=10)),  # 취소
    (_id(0x5A05), _id(0x1A02), "MANUAL", NOW - timedelta(hours=2), None),
    (_id(0x5B01), _id(0x1B01), "MANUAL", NOW, None),  # 같은 순간은 효력이 있다
    (_id(0x5C01), _id(0x1C01), "MANUAL", NOW - timedelta(hours=1), None),
)


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from sensor_readings where node_id = any(:ids)"),
            {"ids": [str(node_id) for node_id in NODE_MACS]},
        )
        conn.execute(
            text("delete from nodes where id = any(:ids)"), {"ids": [str(node_id) for node_id in NODE_MACS]}
        )
        conn.execute(
            text("delete from zone_operation_modes where zone_id = any(:ids)"),
            {"ids": [str(zone_id) for zone_id in ZONE_IDS]},
        )
        conn.execute(
            text("delete from zone_schedules where zone_id = any(:ids)"),
            {"ids": [str(zone_id) for zone_id in ZONE_IDS]},
        )
        conn.execute(
            text("delete from aircons where id = any(:ids)"),
            {"ids": [str(aircon_id) for aircon_id in AIRCON_IDS]},
        )
        conn.execute(
            text("delete from zones where id = any(:ids)"), {"ids": [str(zone_id) for zone_id in ZONE_IDS]}
        )
        conn.execute(
            text("delete from hubs where id = any(:ids)"), {"ids": [str(hub_id) for hub_id in HUBS.values()]}
        )
        conn.execute(
            text("delete from stores where id = any(:ids)"), {"ids": [str(store_id) for store_id in STORES]}
        )
        purge_devices(conn, *HUB_MACS.values(), *NODE_MACS.values())


def _seed(engine) -> None:
    with engine.begin() as conn:
        for store_id in STORES:
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, '묶음 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id)},
            )
        seed_devices(
            conn,
            *[(mac, "HUB") for mac in HUB_MACS.values()],
            *[(NODE_MACS[node_id], node_type) for node_id, _, _, node_type, _, _ in NODES],
        )
        for store_id, hub_id in HUBS.items():
            conn.execute(
                text(
                    """
                    insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                    values (:id, :store_id, '묶음 허브', :mac, '1.0.0', 'ONLINE')
                    """
                ),
                {"id": str(hub_id), "store_id": str(store_id), "mac": HUB_MACS[store_id]},
            )
        for zone_id, store_id, name, status in ZONES:
            conn.execute(
                text(
                    "insert into zones (id, store_id, name, status) values (:id, :store_id, :name, :status)"
                ),
                {"id": str(zone_id), "store_id": str(store_id), "name": name, "status": status},
            )
        for aircon_id, store_id, zone_id, name, status in AIRCONS:
            conn.execute(
                text(
                    """
                    insert into aircons (id, store_id, zone_id, name, brand, protocol, status)
                    values (:id, :store_id, :zone_id, :name, 'LG', 'IR', :status)
                    """
                ),
                {
                    "id": str(aircon_id),
                    "store_id": str(store_id),
                    "zone_id": str(zone_id) if zone_id else None,
                    "name": name,
                    "status": status,
                },
            )
        for node_id, store_id, aircon_id, node_type, status, created_at in NODES:
            conn.execute(
                text(
                    """
                    insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status,
                                       created_at)
                    values (:id, :aircon_id, :hub_id, :mac, :node_type, '1.0.0', :status, :created_at)
                    """
                ),
                {
                    "id": str(node_id),
                    "aircon_id": str(aircon_id),
                    "hub_id": str(HUBS[store_id]),
                    "mac": NODE_MACS[node_id],
                    "node_type": node_type,
                    "status": status,
                    "created_at": created_at,
                },
            )
        for reading_id, node_id, temperature, measured_at in READINGS:
            conn.execute(
                text(
                    """
                    insert into sensor_readings (id, node_id, temperature, measured_at)
                    values (:id, :node_id, :temperature, :measured_at)
                    """
                ),
                {
                    "id": str(reading_id),
                    "node_id": str(node_id),
                    "temperature": temperature,
                    "measured_at": measured_at,
                },
            )
        for zone_id, iso_weekday, at, kind, setpoint_c, rule in SCHEDULES:
            conn.execute(
                text(
                    """
                    insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind, rule)
                    values (:zone_id, :iso_weekday, :at, :setpoint_c, :kind, CAST(:rule AS jsonb))
                    """
                ),
                {
                    "zone_id": str(zone_id),
                    "iso_weekday": iso_weekday,
                    "at": at,
                    "setpoint_c": setpoint_c,
                    "kind": kind,
                    "rule": json.dumps(rule) if rule is not None else None,
                },
            )
        for mode_id, zone_id, mode, effective_at, cancelled_at in MODES:
            conn.execute(
                text(
                    """
                    insert into zone_operation_modes (id, zone_id, mode, effective_at, cancelled_at)
                    values (:id, :zone_id, :mode, :effective_at, :cancelled_at)
                    """
                ),
                {
                    "id": str(mode_id),
                    "zone_id": str(zone_id),
                    "mode": mode,
                    "effective_at": effective_at,
                    "cancelled_at": cancelled_at,
                },
            )


@pytest.fixture()
def factory():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"zone_schedules": "", "zone_operation_modes": "", "sensor_readings": ""},
    )
    _cleanup(engine)
    _seed(engine)
    yield sessionmaker(engine)
    _cleanup(engine)
    engine.dispose()


BATCH = [STORE_A, STORE_B]


def test_zones_with_aircons_for_stores_match_the_single_store_read(factory):
    queries = PostgresZoneQueries(factory)

    batched = queries.find_zones_with_aircons_for_stores(BATCH)

    assert batched == {store_id: queries.find_zones_with_aircons(store_id) for store_id in BATCH}
    assert [view.zone.name for view in batched[STORE_A]] == ["홀", "주방", "창고"]


def test_zones_with_aircons_for_stores_answers_empty_for_no_stores(factory):
    assert PostgresZoneQueries(factory).find_zones_with_aircons_for_stores([]) == {}


def test_schedules_on_weekday_for_stores_match_each_zone_read(factory):
    repository = PostgresZoneScheduleRepository(factory)

    batched = repository.find_on_weekday_for_stores(store_ids=BATCH, iso_weekday=TUESDAY)

    expected = [
        schedule
        for zone_id, store_id, _, _ in ZONES
        if store_id in BATCH
        for schedule in repository.find_all(store_id=store_id, zone_id=zone_id)
        if schedule.iso_weekday == TUESDAY
    ]
    key = lambda schedule: (str(schedule.zone_id), schedule.at)  # noqa: E731
    assert sorted(batched, key=key) == sorted(expected, key=key)
    assert {schedule.zone_id for schedule in batched} == {_id(0x1A01), _id(0x1A02), _id(0x1B01)}


@pytest.mark.parametrize("at", [time(0, 0), time(6, 59), time(7, 5), time(9, 0), time(23, 59)])
def test_runs_of_match_run_of_for_every_zone(factory, at):
    service = ZoneScheduleService(PostgresZoneScheduleRepository(factory))

    runs = service.runs_of(store_ids=BATCH, iso_weekday=TUESDAY, at=at)

    for zone_id, store_id, _, _ in ZONES:
        if store_id not in BATCH:
            assert zone_id not in runs
            continue
        assert runs.get(zone_id) == service.run_of(
            store_id=store_id, zone_id=zone_id, iso_weekday=TUESDAY, at=at
        )


def test_effective_modes_for_zones_match_each_zone_read(factory):
    repository = PostgresZoneOperationModeRepository(factory)
    asked = [zone_id for zone_id, store_id, _, _ in ZONES if store_id in BATCH]

    batched = repository.find_effective_for_zones(zone_ids=asked, now=NOW)

    expected = {
        zone_id: effective
        for zone_id in asked
        if (effective := repository.find_effective(zone_id=zone_id, now=NOW)) is not None
    }
    assert batched == expected
    assert {zone_id: mode.id for zone_id, mode in batched.items()} == {
        _id(0x1A01): _id(0x5A02),
        _id(0x1A02): _id(0x5A05),
        _id(0x1B01): _id(0x5B01),
    }


def test_effective_modes_for_zones_answers_empty_for_no_zones(factory):
    assert PostgresZoneOperationModeRepository(factory).find_effective_for_zones(zone_ids=[], now=NOW) == {}


def test_aircon_snapshots_for_stores_match_the_single_store_read(factory):
    queries = PostgresStoreQueries(factory)
    asked = [str(store_id) for store_id in BATCH]

    batched = queries.list_store_aircon_snapshots_for_stores(asked)

    assert batched == {store_id: queries.list_store_aircon_snapshots(store_id) for store_id in asked}
    assert [snapshot.aircon_name for snapshot in batched[str(STORE_A)]] == [
        "가 홀1",
        "나 홀2",
        "다 주방",
        "라 미배정",
    ]


def test_manual_control_targets_match_the_single_aircon_read(factory):
    queries = PostgresDeviceCommandQueries(factory)
    asked = [str(aircon_id) for aircon_id in AIRCON_IDS]

    batched = queries.get_manual_control_targets([str(store_id) for store_id in BATCH], asked)

    expected = {
        str(aircon_id): target
        for aircon_id, store_id, *_ in AIRCONS
        if store_id in BATCH
        and (target := queries.get_manual_control_target(str(store_id), str(aircon_id))) is not None
    }
    assert batched == expected
    # 묶음 밖 매장의 에어컨은 물어도 안 나온다.
    assert str(_id(0x2C01)) not in batched
    # IR 노드가 둘인 에어컨은 ONLINE 인 쪽이다.
    assert batched[str(_id(0x2A01))].ir_node_id == str(_id(0x3A02))
    # IR 노드가 없는 에어컨도 대상 행은 나온다 — 노드 칸이 빈다.
    assert batched[str(_id(0x2A02))].ir_node_id is None


def test_manual_control_targets_answers_empty_for_no_aircons(factory):
    assert PostgresDeviceCommandQueries(factory).get_manual_control_targets([str(STORE_A)], []) == {}
