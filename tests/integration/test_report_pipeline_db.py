"""MQTT 리포트 → 자동등록 + public 시계열 파이프라인 통합 테스트 (실 DB).

펌웨어 모커/실허브가 보낼 리포트와 동일한 모양으로 ReportService를 통과시켜
자동등록(upsert) + public.sensor_readings 적재를 검증한다.
2026-08-03 에 `runtime.sensor_reports` 를 걷었다 — 수신 원본이 남는지는 이제 DB 가 아니라
구조화 로그가 지고, 그 그물은 `tests/unit/test_report_service.py` 에 있다(백로그 I).
로컬 Postgres가 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

여기가 `PostgresTelemetryRepository` 의 실 DB 그물 집이다 — 파이프라인 적재(위)뿐
아니라 배치표 §8 이 옮긴 세 슬롯(C `create` · 원자 `issue`/`settle`)의 계약도 잰다.
NOTE 이 저장소는 MQTT 고빈도 경로이고 유일한 쓰기 호출부(`ReportService.process_report`)가
예외를 **삼킨다** — 실패가 곧 센서 리딩 유실인데 아무도 안 본다. 그래서 unit 만으로는
"저장됐다"를 주장할 수 없고, 여기서 행을 되읽는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import logging
from contextlib import contextmanager

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.domain.models import CommandLog, SensorReading
from app.core.domain.services.device.device_assignment_service import DeviceAssignmentService
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from app.core.domain.services.device.report_service import ReportService
from app.core.ports.contracts.sensor_report import SensorReport

from tests.integration.conftest import make_integration_engine, purge_devices, seed_devices


from tests.integration.conftest import DB_URL

# NOTE **canonical 표기여야 한다.** 이 파일은 `announce` 게이트를 지나는 유일한 통합
# 픽스처이고, 게이트는 MAC 을 `MacAddress` 값객체로 접어 대장을 조회한다 — `IT:PIPE:…`
# 같은 임의 식별자는 그 값객체가 거부하므로 게이트에서 통째로 막힌다. 다른 통합 파일이
# 쓰는 비-MAC 표기는 배치 줄을 raw SQL 로 직접 심어 게이트를 안 타는 자리들이다.
HUB_MAC = "9E:1F:00:00:01:01"
SENSOR_MAC = "9E:1F:00:00:01:02"
# `runtime.command_logs.hub_id` 는 FK 가 없는 Text 라 위 허브와 별개로 둔다 —
# 명령 로그 그물이 센서 픽스처의 생사에 묶이지 않게 한다.
CMD_HUB_MAC = "IT:PIPE:HUB:CMD"
# 존 귀속 케이스 전용 매장·존·에어컨. 위 허브·노드를 이 매장에 붙여 쓴다.
STORE_ID = UUID("019701ce-0000-7000-8000-000002981a01")
ZONE_ID = UUID("019701ce-0000-7000-8000-000002981b01")
AIRCON_ID = UUID("019701ce-0000-7000-8000-000002981c01")


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    # 물건이 먼저다 — 20260813_0001 이후 대장(`devices`)에 없는 MAC 은 배치 줄이 안 생긴다.
    # 이 파일은 `announce`(리포트 자동등록) 경로를 타므로, 그 경로가 만드는 두 MAC 을
    # 대장에 미리 올려 둔다. 이제 그 거부는 FK 가 아니라 **게이트**가 앞에서 낸다
    # (`RegistryGateService.require_in_registry`) — 그 거부 갈래를 재는 곳은
    # `test_announce_gate_db.py` 고, 여기는 **통과 갈래**(회귀 0)를 진다.
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (SENSOR_MAC, "SENSOR_NODE"))
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                delete from sensor_readings
                where node_id in (select id from nodes where mac_address = :mac)
                """
            ),
            {"mac": SENSOR_MAC},
        )
        conn.execute(text("delete from runtime.command_logs where hub_id = :mac"), {"mac": CMD_HUB_MAC})
        conn.execute(text("delete from nodes where mac_address = :mac"), {"mac": SENSOR_MAC})
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        # 노드·허브가 가리키던 것들 — 에어컨이 존을, 존·에어컨이 매장을 가리킨다.
        conn.execute(text("delete from aircons where id = :id"), {"id": str(AIRCON_ID)})
        conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(conn, HUB_MAC, SENSOR_MAC)


def _report_service(engine) -> ReportService:
    """운영 조립과 같은 모양 — 저장소 넷과 경계 하나가 sessionmaker 하나를 나눠 쓴다."""
    session_factory = sessionmaker(engine)
    return ReportService(
        telemetry_repository=PostgresTelemetryRepository(engine),
        device_assignment=DeviceAssignmentService(
            PostgresHubRepository(session_factory),
            PostgresNodeRepository(session_factory),
            RegistryGateService(PostgresDeviceRepository(session_factory)),
        ),
        aircon_repository=PostgresAirconRepository(session_factory),
        unit_of_work=SqlAlchemyUnitOfWork(session_factory),
    )


def _sensor_report(*, temperature: float = 22.0) -> SensorReport:
    return SensorReport(
        hub_id=HUB_MAC,
        node_id=SENSOR_MAC,
        node_type="SENSOR_NODE",
        temperature=temperature,
        humidity=44.0,
        timestamp=datetime.now(timezone.utc),
    )


@contextmanager
def _transactions(engine):
    """블록 안에서 DB 트랜잭션이 몇 번 열리고 몇 번 커밋됐는지 센다.

    세션이든 `engine.begin()` 이든 커넥션에 트랜잭션을 열면 `begin` 이 한 번 울린다 —
    세션을 몇 개 열었는지가 곧 이 수다.
    """
    counts = {"begin": 0, "commit": 0}

    def _on_begin(conn):
        counts["begin"] += 1

    def _on_commit(conn):
        counts["commit"] += 1

    event.listen(engine, "begin", _on_begin)
    event.listen(engine, "commit", _on_commit)
    try:
        yield counts
    finally:
        event.remove(engine, "begin", _on_begin)
        event.remove(engine, "commit", _on_commit)


def _pair_to_zone(engine, node_id) -> None:
    """사람이 하는 배정(매장 · 존 · 에어컨 · 허브 매장 · 노드 페어링)을 SQL 로 흉내 낸다."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '파이프라인 IT 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text("insert into zones (id, store_id, name) values (:id, :store_id, '라운지')"),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into aircons (id, store_id, zone_id, name, brand, protocol, rated_kw, status)
                values (:id, :store_id, :zone_id, 'I1 라운지', 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')
                """
            ),
            {"id": str(AIRCON_ID), "store_id": str(STORE_ID), "zone_id": str(ZONE_ID)},
        )
        conn.execute(
            text("update hubs set store_id = :store_id where mac_address = :mac"),
            {"store_id": str(STORE_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id = :node_id"),
            {"aircon_id": str(AIRCON_ID), "node_id": str(node_id)},
        )


def _device_rows(engine) -> dict:
    with engine.connect() as conn:
        hub = (
            conn.execute(text("select id, last_seen_at from hubs where mac_address = :mac"), {"mac": HUB_MAC})
            .mappings()
            .first()
        )
        node = (
            conn.execute(
                text("select id, last_seen_at from nodes where mac_address = :mac"), {"mac": SENSOR_MAC}
            )
            .mappings()
            .first()
        )
        readings = conn.execute(
            text(
                """
                select count(*) from sensor_readings
                where node_id in (select id from nodes where mac_address = :mac)
                """
            ),
            {"mac": SENSOR_MAC},
        ).scalar_one()
    return {"hub": hub, "node": node, "readings": readings}


def test_report_flows_into_registration_and_public(engine):
    service = _report_service(engine)

    report = SensorReport(
        hub_id=HUB_MAC,
        node_id=SENSOR_MAC,
        node_type="SENSOR_NODE",
        temperature=24.8,
        humidity=51.0,
        lux=287.0,
        timestamp=datetime.now(timezone.utc),
    )

    service.process_report(report)

    with engine.connect() as conn:
        # 자동등록: 허브/노드 생성
        node_row = (
            conn.execute(
                text("select id, hub_id, status from nodes where mac_address = :mac"), {"mac": SENSOR_MAC}
            )
            .mappings()
            .first()
        )
        assert node_row is not None
        assert node_row["status"] == "ONLINE"

        # public 도메인 시계열 (대시보드가 읽는 곳)
        reading = (
            conn.execute(
                text(
                    """
                select temperature, humidity, extra from sensor_readings
                where node_id = :node_id
                """
                ),
                {"node_id": node_row["id"]},
            )
            .mappings()
            .first()
        )
        assert reading is not None
        assert float(reading["temperature"]) == 24.8
        assert float(reading["humidity"]) == 51.0
        assert reading["extra"] == {"illuminance_lux": 287.0}


def test_the_same_report_twice_through_the_old_path_leaves_one_row_and_no_error(engine, caplog):
    """허브가 측정 시각을 실어 보내면 MQTT 재전달이 같은 (노드, 측정 시각)을 만든다.

    두 번째 리딩은 조용히 넘어가고, 그 보고의 허브 · 노드 갱신은 되감기지 않는다.
    """
    service = _report_service(engine)
    report = SensorReport(
        hub_id=HUB_MAC,
        node_id=SENSOR_MAC,
        node_type="SENSOR_NODE",
        temperature=24.8,
        humidity=51.0,
        timestamp=datetime.now(timezone.utc),
    )

    service.process_report(report)
    first = _device_rows(engine)
    with caplog.at_level(logging.WARNING):
        service.process_report(report)
    second = _device_rows(engine)

    assert second["readings"] == 1
    events = [getattr(record, "_obs", {}).get("event") for record in caplog.records]
    assert "sensor_readings_save_failed" not in events
    assert second["hub"]["last_seen_at"] > first["hub"]["last_seen_at"]


def test_report_from_a_paired_node_records_the_zone_of_its_aircon(engine):
    """매장에 붙은 허브 밑, 존에 배정된 에어컨에 물린 노드의 리딩은 그 존을 적는다.

    존은 저장 순간의 매핑이다 — 리딩 행에 박혀 나중에 노드를 옮겨도 따라가지 않는다.
    """
    # 리포트 한 건으로 허브·노드 배치 줄을 먼저 세운 뒤, 사람이 하는 배정을 SQL 로 흉내 낸다.
    node_id = _register_sensor_node(engine)
    _pair_to_zone(engine, node_id)
    with engine.begin() as conn:
        conn.execute(text("delete from sensor_readings where node_id = :node_id"), {"node_id": str(node_id)})

    service = _report_service(engine)
    service.process_report(
        SensorReport(
            hub_id=HUB_MAC,
            node_id=SENSOR_MAC,
            node_type="SENSOR_NODE",
            temperature=23.1,
            humidity=45.0,
            timestamp=datetime.now(timezone.utc),
        )
    )

    with engine.connect() as conn:
        zone_ids = (
            conn.execute(
                text("select zone_id from sensor_readings where node_id = :node_id"),
                {"node_id": str(node_id)},
            )
            .scalars()
            .all()
        )
    assert zone_ids == [ZONE_ID]


# ────────────────────────────────────────────────────────────────────────────
# 보고 1건 = 트랜잭션 1개
# ────────────────────────────────────────────────────────────────────────────


def test_a_report_from_a_first_seen_hub_and_node_is_one_transaction(engine):
    """처음 보는 허브 · 처음 보는 노드의 보고도 트랜잭션 하나 · 커밋 한 번으로 끝난다."""
    service = _report_service(engine)

    with _transactions(engine) as counts:
        service.process_report(_sensor_report())

    assert counts == {"begin": 1, "commit": 1}
    rows = _device_rows(engine)
    assert rows["hub"] is not None
    assert rows["node"] is not None
    assert rows["readings"] == 1


def test_a_report_from_a_known_unpaired_node_is_one_transaction(engine):
    service = _report_service(engine)
    service.process_report(_sensor_report())

    with _transactions(engine) as counts:
        service.process_report(_sensor_report())

    assert counts == {"begin": 1, "commit": 1}
    assert _device_rows(engine)["readings"] == 2


def test_a_report_from_a_paired_node_is_one_transaction_and_keeps_its_zone(engine):
    """에어컨 조회까지 도는 보고도 같은 트랜잭션 안에서 읽는다."""
    service = _report_service(engine)
    service.process_report(_sensor_report())
    _pair_to_zone(engine, _device_rows(engine)["node"]["id"])

    with _transactions(engine) as counts:
        service.process_report(_sensor_report())

    assert counts == {"begin": 1, "commit": 1}
    with engine.connect() as conn:
        zone_ids = (
            conn.execute(
                text(
                    """
                select zone_id from sensor_readings
                where node_id in (select id from nodes where mac_address = :mac)
                order by created_at
                """
                ),
                {"mac": SENSOR_MAC},
            )
            .scalars()
            .all()
        )
    assert zone_ids == [None, ZONE_ID]


def test_a_failed_reading_write_rolls_back_the_hub_and_node_writes(engine, caplog):
    """센서값 저장이 DB 에서 실패하면 같은 보고의 허브 · 노드 갱신도 남지 않는다.

    `numeric(5,2)` 를 넘는 온도로 INSERT 를 실제로 실패시킨다. 처음 보는 기기면 줄이 안
    생기고, 아는 기기면 `last_seen_at` 이 그대로다. 실패는 지금처럼 삼키고 로그로 남긴다.
    """
    service = _report_service(engine)

    with caplog.at_level(logging.WARNING):
        service.process_report(_sensor_report(temperature=12345.0))

    rows = _device_rows(engine)
    assert rows["hub"] is None
    assert rows["node"] is None
    assert any(getattr(r, "_obs", {}).get("event") == "sensor_readings_save_failed" for r in caplog.records)

    service.process_report(_sensor_report())
    before = _device_rows(engine)

    service.process_report(_sensor_report(temperature=12345.0))

    after = _device_rows(engine)
    assert after["hub"]["last_seen_at"] == before["hub"]["last_seen_at"]
    assert after["node"]["last_seen_at"] == before["node"]["last_seen_at"]
    assert after["readings"] == before["readings"] == 1


# ────────────────────────────────────────────────────────────────────────────
# C 슬롯 `create` (배치표 §8 · 구 `save_sensor_reading`)
# ────────────────────────────────────────────────────────────────────────────


def _register_sensor_node(engine):
    """리포트 한 건을 흘려 hub/node 를 만들고 노드 id 를 돌려준다(FK 충족용)."""
    _report_service(engine).process_report(
        SensorReport(
            hub_id=HUB_MAC,
            node_id=SENSOR_MAC,
            node_type="SENSOR_NODE",
            temperature=20.0,
            humidity=40.0,
            timestamp=datetime.now(timezone.utc),
        )
    )
    with engine.connect() as conn:
        return conn.execute(
            text("select id from nodes where mac_address = :mac"), {"mac": SENSOR_MAC}
        ).scalar_one()


def test_create_persists_the_entity_identity_and_the_app_clock_created_at(engine):
    """C 슬롯이 저장하는 `id`·`created_at` 은 **엔티티 것**이다 — DB 가 정하지 않는다.

    WHY 이 그물이 있는가. 전 계약(`save_sensor_reading`, 스칼라 5개 `-> None`)에서는
    어댑터가 `uuid7()` 을 **한 번 더** 불렀다. 엔티티도 이미 자기 id 를 만들어 뒀으니
    저장된 id 와 엔티티의 id 가 같다는 보장이 계약 어디에도 없었고, 아무도 안 빨개졌다.

    `created_at` 은 이 판에서 앱 시계로 옮긴 자리다 — `comfort_feedback.created_at` ·
    `work_orders.created_at`(둘 다 DB 시계 유지)과 **반대**라 여기가 그 비대칭을 잰다.
    판정 근거(clock 규약 §4 (a)(b)(c))는 포트 `create` docstring 에 있다.

    NOTE 뮤테이션으로 확인했다: `.values()` 에서 `created_at` 을 빼면 `server_default now()`
    가 채워 아래 두 단언이 빨개진다. `id` 를 빼면 그 컬럼에 DB 기본값이 없어 INSERT 가
    NotNullViolation 으로 터진다.
    """
    node_id = _register_sensor_node(engine)
    stamped = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)  # 앱 시계가 정한 값
    reading = SensorReading.record(
        node_id=node_id,
        temperature=21.5,
        humidity=48.5,
        extra={"illuminance_lux": 12.0},
        measured_at=datetime(2021, 3, 4, 5, 6, 6, tzinfo=timezone.utc),
        now=stamped,
    )

    stored = PostgresTelemetryRepository(engine).create(reading)

    # ① 반환은 **저장된 행**에서 다시 세운 엔티티다(RETURNING) — 입력을 되돌려주는 게 아니다.
    assert stored is not reading
    assert stored.id == reading.id
    assert stored.created_at == stamped
    assert stored.measured_at == reading.measured_at
    assert stored.temperature == Decimal("21.5")
    assert stored.humidity == Decimal("48.5")
    assert stored.extra == {"illuminance_lux": 12.0}

    # ② 그리고 그 값이 실제로 행에 있다 — 되읽기만이 커밋과 컬럼 누락을 함께 본다.
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select id, created_at, node_id from sensor_readings where id = :id"),
                {"id": str(reading.id)},
            )
            .mappings()
            .one()
        )
    assert row["id"] == reading.id
    assert row["created_at"] == stamped
    assert row["node_id"] == node_id


# ────────────────────────────────────────────────────────────────────────────
# 원자 `issue` / `settle` (배치표 §8 · 구 `save_command_log` / `update_command_ack`)
# ────────────────────────────────────────────────────────────────────────────


def _log(cmd_id: int, *, created_at: datetime) -> CommandLog:
    return CommandLog(
        cmd_id=cmd_id,
        hub_id=CMD_HUB_MAC,
        target="AIRCON",
        type="power",
        payload='{"on": true}',
        created_at=created_at.isoformat(),
    )


def _command_rows(engine, cmd_id: int):
    with engine.connect() as conn:
        return (
            conn.execute(
                text(
                    """
                    select id, status, acked_at, created_at
                    from runtime.command_logs
                    where hub_id = :hub and cmd_id = :cmd
                    order by id
                    """
                ),
                {"hub": CMD_HUB_MAC, "cmd": cmd_id},
            )
            .mappings()
            .all()
        )


def test_issue_sweeps_the_dead_pending_and_inserts_in_one_transaction(engine):
    """같은 `(hub_id, cmd_id)` 재사용이 발행 전멸로 이어지지 않는다 — 2026-07-04 회귀 그물.

    `cmd_id` 는 1~65535 순환이라 한 바퀴 돌면 같은 번호가 재사용된다. 그때 ack 를 영영
    못 받은 옛 pending 이 부분 UNIQUE(`uq_runtime_command_logs_pending_ack_key`)를 쥐고
    있으면 재사용 번호 INSERT 가 충돌해 **발행이 전멸한다**(라이브 실증: 6/10부터 155건
    잔존). 그래서 `issue` 는 스윕 UPDATE + INSERT 를 한 트랜잭션으로 묶는다.

    NOTE 이 테스트는 "두 문장이 같은 트랜잭션인가"를 직접 못 잰다 — 재는 것은 **결과**다
    (충돌 없이 옛 행이 timeout 으로 밀려나고 새 pending 이 선다). 두 문장을 나눠도 단일
    스레드에서는 여기가 초록일 수 있다. 남은 창은 그 동시성이고, 이 그물은 스윕 자체를
    지운 경우를 잡는다(그때는 IntegrityError 로 빨개진다).
    """
    repo = PostgresTelemetryRepository(engine)
    first_at = datetime(2026, 7, 4, 6, 10, tzinfo=timezone.utc)

    repo.issue(_log(4242, created_at=first_at))
    repo.issue(_log(4242, created_at=first_at + timedelta(minutes=1)))  # 번호 재사용

    rows = _command_rows(engine, 4242)
    assert [r["status"] for r in rows] == ["timeout", "pending"]
    # 부분 UNIQUE 가 지키는 불변식: 같은 (hub_id, cmd_id) 의 pending 은 최대 하나.
    assert sum(1 for r in rows if r["status"] == "pending") == 1


def test_issue_stores_the_created_at_the_entity_carried(engine):
    """`created_at` 은 호출부(`CommandService.send_command`)가 채운 앱 시계 값이다."""
    stamped = datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)

    PostgresTelemetryRepository(engine).issue(_log(4243, created_at=stamped))

    assert _command_rows(engine, 4243)[0]["created_at"] == stamped


@pytest.mark.parametrize("outcome", ["success", "fail"])
def test_settle_stamps_the_outcome_and_the_app_clock_acked_at(engine, outcome):
    """`acked_at` 이 이 판에서 DB 시계(`func.now()`)에서 인자 `now` 로 옮겼다.

    같은 행의 `created_at` 이 이미 앱 시계라 이 변경이 한 행 안에서 갈려 있던 두 시각을
    합친다. 앱 시계로 찍는 판정은 포트 `settle` docstring 에 있다.
    NOTE 뮤테이션으로 확인했다: `.values(acked_at=func.now())` 로 되돌리면 아래 동등 단언이
    빨개진다(2020년 값이 절대 안 나온다).
    """
    repo = PostgresTelemetryRepository(engine)
    repo.issue(_log(4244, created_at=datetime(2026, 2, 3, tzinfo=timezone.utc)))
    acked = datetime(2020, 9, 9, 9, 9, 9, tzinfo=timezone.utc)  # DB 시계면 절대 못 나올 값

    assert repo.settle(hub_id=CMD_HUB_MAC, cmd_id=4244, outcome=outcome, now=acked) == 1

    row = _command_rows(engine, 4244)[0]
    assert row["status"] == outcome
    assert row["acked_at"] == acked


def test_settle_is_silent_on_zero_rows_and_says_so_in_the_return(engine):
    """대상 pending 이 없는 ACK(중복 ACK · 이미 timeout)는 **정상 흐름**이다.

    예외가 아니라 `0` 이다 — 그래서 이 슬롯은 U 가 아니라 원자다(U 는 부재를 404 로
    만든다). 반환 `int` 는 그 무음이 몇 행이었는지 보이게 하는 값이고, 오늘 이것을 읽는
    프로덕션 호출자는 0이다(세는 명령: `grep -rn "\\.settle(" app`).
    """
    repo = PostgresTelemetryRepository(engine)
    repo.issue(_log(4245, created_at=datetime(2026, 2, 3, tzinfo=timezone.utc)))
    now = datetime(2026, 2, 3, 1, tzinfo=timezone.utc)

    assert repo.settle(hub_id=CMD_HUB_MAC, cmd_id=4245, outcome="success", now=now) == 1
    # 두 번째 ACK — 남은 pending 이 없다.
    assert repo.settle(hub_id=CMD_HUB_MAC, cmd_id=4245, outcome="fail", now=now) == 0
    # 아예 없는 명령 번호도 마찬가지다.
    assert repo.settle(hub_id=CMD_HUB_MAC, cmd_id=4246, outcome="success", now=now) == 0

    # 무음이 앞선 정착을 덮어쓰지 않았다.
    assert _command_rows(engine, 4245)[0]["status"] == "success"
