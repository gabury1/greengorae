"""`announce` 게이트 실 DB 통합 테스트 — 모르는 기기가 조용히 들어오지 않는다.

단위 그물(`tests/test_device_assignment_service.py::TestAnnounceGate`)은 fake 저장소라
"거부했다"만 잰다. 여기서 재는 것은 그 거부가 **실제 테이블에 무엇을 남기지 않았나**다 —
`hubs`/`nodes` 에 줄이 안 생겼는지를 되읽어 확인한다. 이 판의 목적 ② 가 거기 걸린다:
게이트가 저장 뒤에 던지면 유일한 호출부(`ReportService`)가 예외를 삼키므로 프로덕션에서
줄은 그대로 생기고 아무도 모른다.

NOTE **FK 도 같은 것을 막는다** — 대장에 없는 MAC 은 `fk_hubs_mac_address_devices` 에도
걸린다. 갈리는 것은 *무엇으로 막느냐*다: FK 는 번역 없는 `IntegrityError`(500)라 사유가
안 남고, 게이트는 조회 단계에서 도메인 에러로 말한다. 그래서 아래 단언은 "줄이 없다" 만이
아니라 **에러코드**까지 본다.

로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip. 가드 계약은
`tests/integration/conftest.py` 한 곳에 있다.
NOTE `required_tables` 를 반드시 넘긴다 — 마이그레이션이 안 붙은 DB 에서 조용히 skip 되면
게이트가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.domain.services.device.device_assignment_service import DeviceAssignmentService
from app.core.domain.services.device.registry_gate_service import RegistryGateService

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices


# 이 파일 전용 MAC 블록 — 형제 파일의 행을 안 건드리게 `_cleanup` 을 이 접두로 좁힌다.
MAC_PREFIX = "D0:6A:7E:00:00:"
HUB_OK = f"{MAC_PREFIX}01"  # 대장에 있는 허브
NODE_OK = f"{MAC_PREFIX}02"  # 대장에 있는 센서 노드
HUB_UNKNOWN = f"{MAC_PREFIX}03"  # 대장에 없는 허브
NODE_UNKNOWN = f"{MAC_PREFIX}04"  # 대장에 없는 노드
HUB_RETIRED = f"{MAC_PREFIX}05"  # 폐기된 허브
SENSOR_IN_LEDGER = f"{MAC_PREFIX}06"  # 대장엔 SENSOR_NODE — 다른 종류로 보고해 오는 실험용

ALL_MACS = (HUB_OK, NODE_OK, HUB_UNKNOWN, NODE_UNKNOWN, HUB_RETIRED, SENSOR_IN_LEDGER)

NOW = datetime(2026, 8, 13, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def service():
    engine = make_integration_engine(DB_URL, required_tables={"devices": "20260813_0001_add_devices"})
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(
            conn,
            (HUB_OK, "HUB"),
            (NODE_OK, "SENSOR_NODE"),
            (HUB_RETIRED, "HUB"),
            (SENSOR_IN_LEDGER, "SENSOR_NODE"),
        )
        # 폐기 표시. 대장에 **줄은 있고** 표식만 찍힌 상태를 만든다 — 그게 존재만 보는
        # 게이트가 통과시키는 갈래다.
        conn.execute(
            text("update devices set retired_at = :now where mac_address = :mac"),
            {"now": NOW, "mac": HUB_RETIRED},
        )
    session_factory = sessionmaker(engine)
    yield (
        DeviceAssignmentService(
            PostgresHubRepository(session_factory),
            PostgresNodeRepository(session_factory),
            RegistryGateService(PostgresDeviceRepository(session_factory)),
        ),
        engine,
    )
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from nodes where mac_address = any(:macs)"), {"macs": list(ALL_MACS)})
        conn.execute(text("delete from hubs where mac_address = any(:macs)"), {"macs": list(ALL_MACS)})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(conn, *ALL_MACS)


def _count(engine, table: str, mac: str) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text(f"select count(*) from {table} where mac_address = :mac"), {"mac": mac}
        ).scalar_one()


def test_registered_mac_still_gets_its_rows(service):
    """등록된 MAC 은 지금과 똑같이 돈다 — **회귀 0** 이 이 판의 수용 기준이다."""
    assignment, engine = service

    hub = assignment.upsert_hub(HUB_OK, now=NOW)
    node = assignment.upsert_node(HUB_OK, NODE_OK, "SENSOR_NODE", now=NOW)

    assert hub.mac_address == HUB_OK
    assert node.hub_id == hub.id
    assert _count(engine, "hubs", HUB_OK) == 1
    assert _count(engine, "nodes", NODE_OK) == 1


def test_unregistered_hub_leaves_no_row(service):
    assignment, engine = service

    with pytest.raises(AppException) as exc:
        assignment.upsert_hub(HUB_UNKNOWN, now=NOW)

    assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED
    assert _count(engine, "hubs", HUB_UNKNOWN) == 0


def test_unregistered_node_leaves_no_row(service):
    """상위 허브가 멀쩡히 서 있어도 노드가 대장에 없으면 줄이 안 생긴다."""
    assignment, engine = service
    assignment.upsert_hub(HUB_OK, now=NOW)

    with pytest.raises(AppException) as exc:
        assignment.upsert_node(HUB_OK, NODE_UNKNOWN, "SENSOR_NODE", now=NOW)

    assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED
    assert _count(engine, "nodes", NODE_UNKNOWN) == 0


def test_retired_device_cannot_come_back_by_being_plugged_in(service):
    """폐기한 기기를 다시 꽂아도 배치 줄이 안 산다(설계 결정 Q3).

    NOTE **FK 는 이것을 못 막는다** — 대장에 줄이 있으므로 참조는 성립한다. 존재만 보는
    게이트였다면 여기서 허브가 조용히 되살아난다. 이 파일에서 FK 와 게이트가 갈리는
    유일한 갈래다.
    """
    assignment, engine = service

    with pytest.raises(AppException) as exc:
        assignment.upsert_hub(HUB_RETIRED, now=NOW)

    assert exc.value.error_code is DeviceErrorCode.DEVICE_RETIRED
    assert _count(engine, "hubs", HUB_RETIRED) == 0


# ── 종류 축 — FK 가 막는 두 축 중 게이트가 안 보던 쪽 ─────────────────────────


def test_ledger_type_mismatch_is_rejected_as_a_domain_failure(service):
    """대장이 센서라고 적은 MAC 이 IR 로 보고해 오면 배치 줄이 안 생긴다.

    **이것이 없으면 복합 FK 가 대신 막는데, 그 실패는 번역이 없다.** `IntegrityError` 가
    그대로 올라가고 유일한 호출부(`ReportService`)가 그것을 삼키므로 `device_announce_rejected`
    보안 로그조차 안 남는다 — *"기기를 꽂았는데 대시보드에 안 뜬다"* 의 사유를 밖에서 못 가린다.
    게이트가 존재·폐기만 보고 종류를 안 보던 자리다.

    현실 경로: 창고 센서를 IR 펌웨어로 다시 굽고 대장 전환을 깜빡한 채 배치하는 것.
    """
    assignment, engine = service

    with pytest.raises(AppException) as exc:
        assignment.upsert_node(HUB_OK, SENSOR_IN_LEDGER, "IR_NODE", now=NOW)

    assert exc.value.error_code is DeviceErrorCode.DEVICE_TYPE_MISMATCH
    assert _count(engine, "nodes", SENSOR_IN_LEDGER) == 0


def test_a_node_mac_reporting_as_a_hub_is_rejected(service):
    """노드로 등록된 MAC 이 허브 자리로 오면 거부한다 — `hubs.device_kind` 복합 FK 와 같은 축."""
    assignment, engine = service

    with pytest.raises(AppException) as exc:
        assignment.upsert_hub(SENSOR_IN_LEDGER, now=NOW)

    assert exc.value.error_code is DeviceErrorCode.DEVICE_TYPE_MISMATCH
    assert _count(engine, "hubs", SENSOR_IN_LEDGER) == 0


def test_matching_type_still_passes(service):
    """종류가 맞으면 지금과 똑같이 돈다 — 새 판정이 정상 경로를 안 막는다."""
    assignment, engine = service
    assignment.upsert_hub(HUB_OK, now=NOW)

    node = assignment.upsert_node(HUB_OK, SENSOR_IN_LEDGER, "SENSOR_NODE", now=NOW)

    assert node.mac_address == SENSOR_IN_LEDGER
    assert _count(engine, "nodes", SENSOR_IN_LEDGER) == 1
