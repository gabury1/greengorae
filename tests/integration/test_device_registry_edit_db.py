"""기기 대장 수정·삭제·폐기 창구의 실 DB 통합 테스트.

**이 슬라이스는 fake 로 못 잰다.** 잴 것 셋이 전부 DB 안에 있다:

1. **용도 전환이 두 테이블을 한 트랜잭션에서 바꾼다.** 복합 FK
   `(mac_address, node_type) → devices (mac_address, device_type)` 가 양방향으로 묶여
   있어 어느 쪽을 먼저 UPDATE 해도 그 순간 위반이다(설계 제약 C6). 인메모리 대역은 그
   위반 자체를 모른다.
2. **`SET CONSTRAINTS ALL DEFERRED` 가 실제로 load-bearing 인가.** 아래
   `test_...without_deferral...` 이 그 미룸을 빼면 정말 터지는지를 같은 DB 로 재서,
   `UnitOfWork.defer_constraints` 가 장식이 아님을 못박는다.
3. **배치 판정이 두 갈래를 다 본다.** 물건이 허브면 자기 배치 줄이, 노드면 상위 허브를
   타고 매장이 나온다 — 조인 한쪽이 빠져도 파이썬은 안 터지고 조용히 `None` 이 된다.

가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.queries.postgres_device_queries import PostgresDeviceQueries
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.application.device.device.delete_device_usecase import DeleteDeviceUsecase
from app.core.application.device.device.retire_device_usecase import (
    RestoreDeviceUsecase,
    RetireDeviceUsecase,
)
from app.core.application.device.device.update_device_usecase import UpdateDeviceUsecase
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.domain.services.device.device_registration_service import DeviceRegistrationService

from tests.integration.conftest import DB_URL, make_integration_engine, seed_devices

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000e1")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000e2")
NODE_ID = UUID("019700ff-0000-7000-8000-0000000000e3")
AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000000e4")
DETACHED_NO_HISTORY_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000e6")
DETACHED_WITH_HISTORY_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000e7")
DETACHED_WITH_COMMANDS_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000e9")

# canonical 표기만 쓴다 — 대장의 PK 는 값객체를 지나므로 다른 표기는 복원이 거절된다.
HUB_MAC = "FD:00:00:00:00:E2"
NODE_MAC = "FD:00:00:00:00:E3"
SPARE_MAC = "FD:00:00:00:00:E4"  # 창고 — 배치 줄이 없는 대장 줄
OTHER_MAC = "FD:00:00:00:00:E5"  # 일련번호 충돌 상대
DETACHED_NO_HISTORY_MAC = "FD:00:00:00:00:E6"  # 뗀 노드 — 이력 없음
DETACHED_WITH_HISTORY_MAC = "FD:00:00:00:00:E7"  # 뗀 노드 — sensor_readings 이력 있음
DETACHED_WITH_COMMANDS_MAC = "FD:00:00:00:00:E9"  # 뗀 노드 — device_commands 이력 있음
ALL_MACS = (
    HUB_MAC,
    NODE_MAC,
    SPARE_MAC,
    OTHER_MAC,
    DETACHED_NO_HISTORY_MAC,
    DETACHED_WITH_HISTORY_MAC,
    DETACHED_WITH_COMMANDS_MAC,
)

ADMIN = DashboardSession(member_id="admin-it", email="it@test.local", is_platform_admin=True)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"devices": "20260813_0001_add_devices"},
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '수정 통합테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        # 물건이 먼저다 — 배치 줄은 대장에 있는 MAC 으로만 선다.
        seed_devices(
            conn,
            (HUB_MAC, "HUB"),
            (NODE_MAC, "SENSOR_NODE"),
            (SPARE_MAC, "IR_NODE"),
            (OTHER_MAC, "IR_NODE"),
            (DETACHED_NO_HISTORY_MAC, "SENSOR_NODE"),
            (DETACHED_WITH_HISTORY_MAC, "SENSOR_NODE"),
            (DETACHED_WITH_COMMANDS_MAC, "SENSOR_NODE"),
        )
        conn.execute(
            text("update devices set serial_no = :serial where mac_address = :mac"),
            {"serial": "SN-TAKEN-E5", "mac": OTHER_MAC},
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, '수정 IT 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text(
                """
                insert into aircons (id, store_id, name, brand, protocol, rated_kw, status)
                values (:id, :store_id, '수정 IT 에어컨', 'LG', 'lg', 3.5, 'ACTIVE')
                """
            ),
            {"id": str(AIRCON_ID), "store_id": str(STORE_ID)},
        )
        # 노드는 에어컨에 **붙은 채로** 심는다 — 전환이 그 페어링을 끊는지가 이 파일의 핵심이다.
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {
                "id": str(NODE_ID),
                "aircon_id": str(AIRCON_ID),
                "hub_id": str(HUB_ID),
                "mac": NODE_MAC,
            },
        )
        # 뗀 노드 둘 — 행은 남고 hub_id 만 NULL(관리자가 허브에서 뗐다). 하나는 이력이
        # 없고, 하나는 sensor_readings 이력이 있다 — 삭제 창구가 그 둘을 갈라야 한다.
        conn.execute(
            text(
                """
                insert into nodes (id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(DETACHED_NO_HISTORY_NODE_ID), "mac": DETACHED_NO_HISTORY_MAC},
        )
        conn.execute(
            text(
                """
                insert into nodes (id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(DETACHED_WITH_HISTORY_NODE_ID), "mac": DETACHED_WITH_HISTORY_MAC},
        )
        conn.execute(
            text(
                """
                insert into sensor_readings (id, measured_at, node_id, temperature)
                values (:id, :measured_at, :node_id, 21.5)
                """
            ),
            {
                "id": str(uuid4()),
                "measured_at": datetime.now(timezone.utc),
                "node_id": str(DETACHED_WITH_HISTORY_NODE_ID),
            },
        )
        # 뗀 노드 셋째 — sensor_readings 이 아니라 device_commands 이력이다. 삭제 창구가
        # 이력 판정에서 두 이력 테이블 중 한쪽만 보는 회귀를 이 갈래가 잡는다.
        conn.execute(
            text(
                """
                insert into nodes (id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(DETACHED_WITH_COMMANDS_NODE_ID), "mac": DETACHED_WITH_COMMANDS_MAC},
        )
        conn.execute(
            text(
                """
                insert into device_commands (id, node_id, command_type, payload, source, status)
                values (:id, :node_id, 'NODE_RESET', '{}'::jsonb, 'SYSTEM', 'PENDING')
                """
            ),
            {"id": str(uuid4()), "node_id": str(DETACHED_WITH_COMMANDS_NODE_ID)},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from sensor_readings where node_id in (:a, :b)"),
            {"a": str(DETACHED_NO_HISTORY_NODE_ID), "b": str(DETACHED_WITH_HISTORY_NODE_ID)},
        )
        conn.execute(
            text("delete from device_commands where node_id = :id"),
            {"id": str(DETACHED_WITH_COMMANDS_NODE_ID)},
        )
        conn.execute(
            text("delete from nodes where id in (:a, :b, :c)"),
            {
                "a": str(DETACHED_NO_HISTORY_NODE_ID),
                "b": str(DETACHED_WITH_HISTORY_NODE_ID),
                "c": str(DETACHED_WITH_COMMANDS_NODE_ID),
            },
        )
        conn.execute(text("delete from nodes where id = :id"), {"id": str(NODE_ID)})
        conn.execute(text("delete from aircons where id = :id"), {"id": str(AIRCON_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        conn.execute(text("delete from devices where mac_address = any(:macs)"), {"macs": list(ALL_MACS)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _update_usecase(engine) -> UpdateDeviceUsecase:
    factory = sessionmaker(engine)
    device_repository = PostgresDeviceRepository(factory)
    return UpdateDeviceUsecase(
        device_repository,
        PostgresNodeRepository(factory),
        PostgresDeviceQueries(factory),
        SqlAlchemyUnitOfWork(factory),
        # `serial_no` 충돌 판정은 등록 창구와 같은 서비스가 진다.
        DeviceRegistrationService(device_repository),
    )


def _row(engine, table: str, column: str, mac: str):
    with engine.begin() as conn:
        return conn.execute(
            text(f"select {column} from {table} where mac_address = :mac"), {"mac": mac}
        ).scalar_one()


def test_deployed_device_cannot_be_converted(engine):
    """배치된 기기는 전환이 막힌다 — **그 기기의 리포트가 죽기 때문이다**(2026-08-13 정정).

    막지 않으면 이렇게 된다: 대장·배치 줄을 IR 로 바꿔도 현장의 펌웨어는 아직 SENSOR 라,
    다음 `announce` 가 `node_type` 을 펌웨어 값으로 **덮어쓰면서**(그 어댑터의
    `on_conflict_do_update` 에 그 컬럼이 있다) 복합 FK 를 위반해 리포트가 통째로 끊긴다.

    전환하려면 다시 구워야 하고 구우려면 떼어와야 한다(OTA 없음) — 즉 **배치된 채 전환하는
    상황 자체가 성립하지 않는다.** 삭제·폐기와 같은 규칙으로 접는다.
    """
    with pytest.raises(AppException) as raised:
        _update_usecase(engine).execute(admin=ADMIN, mac_address=NODE_MAC, device_type=DeviceType.IR_NODE)

    assert raised.value.error_code is DeviceErrorCode.DEVICE_DEPLOYED
    # 다음 행동을 안내한다 — 어느 허브에서 떼야 하는지가 없으면 사람이 찾으러 다닌다.
    assert "배치 줄이 남아" in (raised.value.detail or "")
    assert _row(engine, "devices", "device_type", NODE_MAC) == "SENSOR_NODE", "거절했는데 저장이 나갔다"
    assert _row(engine, "nodes", "aircon_id", NODE_MAC) is not None, "거절했는데 페어링이 끊겼다"


def test_warehouse_device_converts(engine):
    """창고 물건은 전환된다 — 배치 줄이 없어 announce 가 되돌릴 일도 없다.

    `unpaired_from` 은 `None` 이다. 배치 줄이 없으면 끊을 페어링도 없다 — 그 필드가 항상
    비는 것이 아니라 **이 갈래에서만** 비는 것이고, 배치 줄이 생기는 경합(게이트와 트랜잭션
    사이)에서는 채워질 수 있다.
    """
    result = _update_usecase(engine).execute(
        admin=ADMIN, mac_address=SPARE_MAC, device_type=DeviceType.SENSOR_NODE
    )

    assert result.device.device_type is DeviceType.SENSOR_NODE
    assert result.unpaired_from is None
    assert _row(engine, "devices", "device_type", SPARE_MAC) == "SENSOR_NODE"


def test_conversion_without_deferral_is_rejected_by_the_composite_fk(engine):
    """미룸을 빼면 **정말로 터진다** — `defer_constraints` 가 장식이 아님을 못박는다.

    이 테스트가 없으면 `SET CONSTRAINTS ALL DEFERRED` 를 지워도 스위트가 초록으로 남는지
    아무도 모른다. 위 테스트만으로는 "미뤄서 통과한 것"과 "원래 통과하는 것"이 구별되지
    않는다.

    같은 두 UPDATE 를 한 트랜잭션 안에서 **미루지 않고** 발행한다. `INITIALLY IMMEDIATE`
    라 첫 문장 끝에서 바로 검사가 돌고, 그 순간 노드 행의 `(mac, SENSOR_NODE)` 가 참조
    대상을 잃는다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text("update devices set device_type = 'IR_NODE' where mac_address = :mac"),
                {"mac": NODE_MAC},
            )
            conn.execute(
                text("update nodes set node_type = 'IR_NODE', aircon_id = null where mac_address = :mac"),
                {"mac": NODE_MAC},
            )


def test_conversion_of_a_warehouse_thing_has_no_pairing_to_break(engine):
    """배치 줄이 없는 물건도 전환된다 — 끊을 페어링이 없어 `unpaired_from` 이 빈다."""
    result = _update_usecase(engine).execute(
        admin=ADMIN, mac_address=SPARE_MAC, device_type=DeviceType.SENSOR_NODE
    )

    assert result.device.device_type is DeviceType.SENSOR_NODE
    assert result.unpaired_from is None
    assert _row(engine, "devices", "device_type", SPARE_MAC) == "SENSOR_NODE"


def test_hub_cannot_be_converted(engine):
    """허브는 전환 자체가 막힌다 — `hubs`/`nodes` 는 테이블이 다르다(C6).

    막지 않으면 `devices` 만 바뀌고 `hubs.device_kind`('HUB' 상수 생성 컬럼)가 못 따라와
    복합 FK 위반이 **커밋 시점의 무번역 500** 이 된다.
    """
    with pytest.raises(AppException) as raised:
        _update_usecase(engine).execute(admin=ADMIN, mac_address=HUB_MAC, device_type=DeviceType.IR_NODE)

    assert raised.value.error_code is DeviceErrorCode.DEVICE_TYPE_CHANGE_FORBIDDEN
    assert _row(engine, "devices", "device_type", HUB_MAC) == "HUB", "거절했는데 저장이 나갔다"


def test_serial_no_collision_is_translated_before_the_unique_constraint(engine):
    """다른 물건이 쓰는 일련번호는 409 로 막힌다 — `uq_devices_serial_no` 가 500 이 되기 전에."""
    with pytest.raises(AppException) as raised:
        _update_usecase(engine).execute(admin=ADMIN, mac_address=SPARE_MAC, serial_no="SN-TAKEN-E5")

    assert raised.value.error_code is DeviceErrorCode.DEVICE_SERIAL_NO_TAKEN
    # 어느 물건이 쓰고 있는지가 메시지에 실린다 — 사람이 다음에 할 일을 안다.
    assert OTHER_MAC in raised.value.message


def test_memo_update_touches_only_the_keys_that_were_sent(engine):
    """안 보낸 칸은 안 건드린다 — 부분 수정의 계약이다."""
    usecase = _update_usecase(engine)
    usecase.execute(admin=ADMIN, mac_address=SPARE_MAC, note="창고 3번 선반", model="TEMPIO-N1")
    usecase.execute(admin=ADMIN, mac_address=SPARE_MAC, note=None)

    assert _row(engine, "devices", "note", SPARE_MAC) is None, "`null` 은 비우기다"
    assert _row(engine, "devices", "model", SPARE_MAC) == "TEMPIO-N1", "안 보낸 칸이 지워졌다"


def test_placement_is_found_through_both_paths(engine):
    """허브는 자기 행이, 노드는 상위 허브가 매장을 안다 — 두 갈래를 다 본다."""
    queries = PostgresDeviceQueries(sessionmaker(engine))

    as_hub = queries.find_device_placement(mac_address=MacAddress.model_validate(HUB_MAC))
    as_node = queries.find_device_placement(mac_address=MacAddress.model_validate(NODE_MAC))
    warehouse = queries.find_device_placement(mac_address=MacAddress.model_validate(SPARE_MAC))

    assert as_hub is not None and (as_hub.hub_id, as_hub.store_id) == (HUB_ID, STORE_ID)
    # 노드도 같은 허브·같은 매장으로 닿는다(`nodes.hub_id → hubs.store_id`).
    assert as_node is not None and (as_node.hub_id, as_node.store_id) == (HUB_ID, STORE_ID)
    assert as_node.store_name == "수정 통합테스트 매장"
    # 창고 물건은 배치 줄이 아예 없다 — 부재가 정상 판정 결과다.
    assert warehouse is None


def test_deployed_things_can_be_neither_deleted_nor_retired(engine):
    """배치 줄이 있으면 삭제도 폐기도 409 고, 메시지가 어느 매장·허브인지를 댄다(Q3)."""
    factory = sessionmaker(engine)
    repository = PostgresDeviceRepository(factory)
    queries = PostgresDeviceQueries(factory)

    with pytest.raises(AppException) as deleting:
        DeleteDeviceUsecase(repository, queries).execute(admin=ADMIN, mac_address=NODE_MAC)
    with pytest.raises(AppException) as retiring:
        RetireDeviceUsecase(repository, queries).execute(admin=ADMIN, mac_address=NODE_MAC)

    assert deleting.value.error_code is DeviceErrorCode.DEVICE_DEPLOYED
    assert retiring.value.error_code is DeviceErrorCode.DEVICE_DEPLOYED
    for raised in (deleting, retiring):
        assert "수정 통합테스트 매장" in raised.value.message
        assert "수정 IT 허브" in raised.value.message
    # 막았으면 아무것도 안 바뀌어야 한다.
    assert _row(engine, "devices", "retired_at", NODE_MAC) is None


def test_warehouse_thing_retires_and_comes_back(engine):
    """폐기는 `retired_at` 을 찍고, 되살림은 그것만 지운다 — 대칭이다."""
    factory = sessionmaker(engine)
    repository = PostgresDeviceRepository(factory)
    queries = PostgresDeviceQueries(factory)

    retired = RetireDeviceUsecase(repository, queries).execute(admin=ADMIN, mac_address=SPARE_MAC)
    assert retired.retired_at is not None
    assert _row(engine, "devices", "retired_at", SPARE_MAC) is not None

    restored = RestoreDeviceUsecase(repository).execute(admin=ADMIN, mac_address=SPARE_MAC)
    assert restored.retired_at is None
    assert _row(engine, "devices", "retired_at", SPARE_MAC) is None


def test_warehouse_thing_can_be_deleted(engine):
    """배치 줄이 없으면 지워진다 — MAC 오타 등록을 회수하는 유일한 길이다."""
    factory = sessionmaker(engine)
    DeleteDeviceUsecase(PostgresDeviceRepository(factory), PostgresDeviceQueries(factory)).execute(
        admin=ADMIN, mac_address=SPARE_MAC
    )

    with engine.begin() as conn:
        remaining = conn.execute(
            text("select count(*) from devices where mac_address = :mac"), {"mac": SPARE_MAC}
        ).scalar_one()
    assert remaining == 0


def test_a_detached_node_with_no_history_is_deleted_together_with_the_device(engine):
    """뗀 노드(hub_id NULL)에 이력이 없으면 노드 행과 대장을 한 트랜잭션에서 함께 지운다."""
    factory = sessionmaker(engine)
    DeleteDeviceUsecase(PostgresDeviceRepository(factory), PostgresDeviceQueries(factory)).execute(
        admin=ADMIN, mac_address=DETACHED_NO_HISTORY_MAC
    )

    with engine.begin() as conn:
        remaining_devices = conn.execute(
            text("select count(*) from devices where mac_address = :mac"),
            {"mac": DETACHED_NO_HISTORY_MAC},
        ).scalar_one()
        remaining_nodes = conn.execute(
            text("select count(*) from nodes where id = :id"), {"id": str(DETACHED_NO_HISTORY_NODE_ID)}
        ).scalar_one()
    assert remaining_devices == 0
    assert remaining_nodes == 0


def test_a_detached_node_with_history_is_rejected_with_409(engine):
    """뗀 노드에 sensor_readings 이력이 있으면 지우지 않고 DEVICE_HAS_HISTORY(409)."""
    factory = sessionmaker(engine)

    with pytest.raises(AppException) as exc:
        DeleteDeviceUsecase(PostgresDeviceRepository(factory), PostgresDeviceQueries(factory)).execute(
            admin=ADMIN, mac_address=DETACHED_WITH_HISTORY_MAC
        )

    assert exc.value.error_code is DeviceErrorCode.DEVICE_HAS_HISTORY
    # 거절했으면 아무것도 안 지워져야 한다 — 대장·노드·이력 셋 다.
    with engine.begin() as conn:
        remaining_devices = conn.execute(
            text("select count(*) from devices where mac_address = :mac"),
            {"mac": DETACHED_WITH_HISTORY_MAC},
        ).scalar_one()
        remaining_nodes = conn.execute(
            text("select count(*) from nodes where id = :id"), {"id": str(DETACHED_WITH_HISTORY_NODE_ID)}
        ).scalar_one()
        remaining_readings = conn.execute(
            text("select count(*) from sensor_readings where node_id = :id"),
            {"id": str(DETACHED_WITH_HISTORY_NODE_ID)},
        ).scalar_one()
    assert remaining_devices == 1
    assert remaining_nodes == 1
    assert remaining_readings == 1


def test_a_detached_node_with_command_history_is_rejected_with_409(engine):
    """뗀 노드에 device_commands 이력이 있으면 지우지 않고 DEVICE_HAS_HISTORY(409).

    형제 테스트(`test_a_detached_node_with_history_is_rejected_with_409`)는
    sensor_readings 갈래만 잰다 — 이 테스트가 device_commands 갈래를 잇는다.
    """
    factory = sessionmaker(engine)

    with pytest.raises(AppException) as exc:
        DeleteDeviceUsecase(PostgresDeviceRepository(factory), PostgresDeviceQueries(factory)).execute(
            admin=ADMIN, mac_address=DETACHED_WITH_COMMANDS_MAC
        )

    assert exc.value.error_code is DeviceErrorCode.DEVICE_HAS_HISTORY
    with engine.begin() as conn:
        remaining_devices = conn.execute(
            text("select count(*) from devices where mac_address = :mac"),
            {"mac": DETACHED_WITH_COMMANDS_MAC},
        ).scalar_one()
        remaining_nodes = conn.execute(
            text("select count(*) from nodes where id = :id"), {"id": str(DETACHED_WITH_COMMANDS_NODE_ID)}
        ).scalar_one()
        remaining_commands = conn.execute(
            text("select count(*) from device_commands where node_id = :id"),
            {"id": str(DETACHED_WITH_COMMANDS_NODE_ID)},
        ).scalar_one()
    assert remaining_devices == 1
    assert remaining_nodes == 1
    assert remaining_commands == 1


class TestDeleteVsAttachRace:
    """대장 삭제와 재배치(attach)가 같은 물건을 두고 겹칠 때의 결말 — 실 DB 회귀.

    옛 코드는 nodes(`hub_id IS NULL` 술어) → devices 순으로 잠갔는데, `attach` 는
    devices(`FOR SHARE`) → nodes(`FOR UPDATE`) 순이라 반대였다 — AB-BA 로 실 DB
    교착이 재현됐다(attach 쪽이 `DeadlockDetected` 로 죽어 500). 또 attach 가 먼저
    커밋해 hub_id 를 채우면 옛 코드의 `hub_id IS NULL` 술어가 그 행을 못 보고(0행
    락) 뗀 노드인 줄 알고 지나쳤다 — 그 뒤 devices DELETE 가 새로 생긴 FK 로
    막혔다(재현 30/30, IntegrityError).

    지금은 delete 도 devices 를 먼저 잠가 attach 와 순서가 같다 — 겹치면 delete 가
    attach 뒤에서 **줄을 서고**(교착이 아니라 대기), attach 가 먼저 커밋하면 delete 가
    다시 읽은 nodes 행에서 hub_id 가 찬 것을 보고 `DEVICE_DEPLOYED`(409)로 물러난다
    (조용한 삭제도, FK 500 도 아니다).
    """

    def test_delete_waits_behind_attach_then_sees_the_new_placement_and_backs_off(self, engine):
        mac = "FD:00:00:00:00:EA"
        with engine.begin() as conn:
            conn.execute(
                text("insert into devices (mac_address, device_type) values (:m, 'SENSOR_NODE')"), {"m": mac}
            )

        attach_holds_devices_lock = threading.Event()
        release_attach = threading.Event()
        attach_result: dict[str, object] = {}

        def _decide_and_hold(facts):
            # 이 콜백이 불렸다는 것 자체가 attach 의 실제 코드가 devices 행을
            # `FOR SHARE` 로 이미 잡았다는 증거다 — 그 순간을 신호로 delete 를 시작시킨다.
            attach_holds_devices_lock.set()
            release_attach.wait(timeout=15)
            return Node.place(
                hub_id=HUB_ID, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc)
            )

        def _attach():
            try:
                repo = PostgresNodeRepository(sessionmaker(engine))
                node = repo.attach(store_id=STORE_ID, hub_id=HUB_ID, mac_address=mac, decide=_decide_and_hold)
                attach_result["node"] = node
            except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
                attach_result["error"] = exc
            finally:
                attach_holds_devices_lock.set()

        delete_done = threading.Event()
        delete_result: dict[str, object] = {}

        def _delete():
            try:
                PostgresDeviceRepository(sessionmaker(engine)).delete(mac_address=MacAddress(value=mac))
            except BaseException as exc:  # noqa: BLE001
                delete_result["error"] = exc
            finally:
                delete_done.set()

        attacher = threading.Thread(target=_attach)
        deleter = threading.Thread(target=_delete)
        try:
            attacher.start()
            assert attach_holds_devices_lock.wait(timeout=10), "attach 가 devices 락을 못 잡았다"

            deleter.start()
            # attach 가 devices 를 쥔 동안 delete 는 그 뒤에서 기다린다. 이 테스트가 가르는
            # 것은 결말(아래 DEVICE_DEPLOYED)이다 — 잠금 순서가 틀리면 FK 오류로 끝난다.
            assert not delete_done.wait(timeout=1.5), "delete 가 attach 의 devices 락을 안 기다렸다"
        finally:
            release_attach.set()
            attacher.join(timeout=15)
            deleter.join(timeout=15)

        assert "error" not in attach_result, f"attach 가 실패했다: {attach_result.get('error')!r}"
        assert "error" in delete_result, "delete 가 새로 생긴 배치를 못 보고 성공해 버렸다"
        assert delete_result["error"].error_code is DeviceErrorCode.DEVICE_DEPLOYED

        with engine.begin() as conn:
            remaining = conn.execute(
                text("select count(*) from devices where mac_address = :m"), {"m": mac}
            ).scalar_one()
            conn.execute(text("delete from nodes where mac_address = :m"), {"m": mac})
            conn.execute(text("delete from devices where mac_address = :m"), {"m": mac})
        assert remaining == 1, "delete 가 물러났는데도 대장 줄이 사라졌다"

    def test_delete_does_not_deadlock_when_attach_gap_falls_between_devices_and_nodes_locks(self, engine):
        """attach 가 devices `FOR SHARE` 를 쥔 채 nodes `FOR UPDATE` 전에서 멈추는 틈에
        뗀 노드(hub_id NULL) delete 가 끼어드는 AB-BA 순서 — 위 형제 테스트와 갈리는 지점.

        위 테스트는 attach 가 devices 를 쥔 뒤 delete 를 들여보내지만, attach 는 그
        직후 곧장 nodes `FOR UPDATE` 로 넘어가 delete 뒤에서 줄을 선다 — 두 잠금 요청이
        겹치지 않는다. 여기서는 그 사이에 **틈**을 둬서 delete 가 자신의 nodes 잠금을
        마저 잡게 한 뒤에야 attach 쪽이 nodes 를 요구하게 만든다 — delete 는
        devices(attach 보유) 를 기다리고 attach 는 nodes(delete 보유) 를 기다리는
        상호 대기, 즉 AB-BA 순환이 열리는 유일한 순서다.

        devices 를 nodes 보다 먼저 잠그는 지금 코드는 delete 의 devices 잠금 요청이
        이 틈보다 먼저 걸려 nodes 요청까지 못 가고 대기만 하므로 순환이 안 열린다 —
        attach 가 nodes 를 잡고 hub_id 를 채워 커밋하면 delete 는 그제서야 devices 를
        잡고 다시 읽은 nodes 행에서 배치를 보고 `DEVICE_DEPLOYED`(409)로 물러난다.
        """
        mac = "FD:00:00:00:00:EB"
        node_id = uuid4()
        with engine.begin() as conn:
            conn.execute(
                text("insert into devices (mac_address, device_type) values (:m, 'SENSOR_NODE')"), {"m": mac}
            )
            conn.execute(
                text(
                    """
                    insert into nodes (id, hub_id, mac_address, node_type, firmware_version, status,
                                        created_at, updated_at)
                    values (:id, null, :mac, 'SENSOR_NODE', '1.0.0', 'OFFLINE', now(), now())
                    """
                ),
                {"id": str(node_id), "mac": mac},
            )

        delete_done = threading.Event()
        delete_result: dict[str, object] = {}

        def _delete():
            try:
                PostgresDeviceRepository(sessionmaker(engine)).delete(mac_address=MacAddress(value=mac))
            except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
                delete_result["error"] = exc
            finally:
                delete_done.set()

        attach_conn = engine.connect()
        attach_tx = attach_conn.begin()
        try:
            attach_conn.execute(text("select 1 from devices where mac_address = :m for share"), {"m": mac})

            deleter = threading.Thread(target=_delete)
            deleter.start()
            # delete 가 devices 뒤에서 기다리는 동안 nodes 잠금까지 먼저 요구하지는
            # 않는다는 것이 이 틈의 전제다 — attach 가 nodes 를 잡기 전에 delete 가
            # 끝나 버리면 순서가 안 갈리므로, 아직 안 끝났는지를 여기서 확인한다.
            assert not delete_done.wait(timeout=1.5), "delete 가 devices 락을 안 기다렸다"

            attach_conn.execute(text("select id from nodes where mac_address = :m for update"), {"m": mac})
            attach_conn.execute(
                text("update nodes set hub_id = :h where mac_address = :m"), {"h": str(HUB_ID), "m": mac}
            )
            attach_tx.commit()
        except BaseException:
            attach_tx.rollback()
            raise
        finally:
            attach_conn.close()

        deleter.join(timeout=15)
        assert delete_done.is_set(), "delete 스레드가 끝나지 않았다"
        error = delete_result.get("error")
        assert isinstance(error, AppException), f"delete 가 DeadlockDetected 로 죽었다: {error!r}"
        assert error.error_code is DeviceErrorCode.DEVICE_DEPLOYED

        with engine.begin() as conn:
            remaining_devices = conn.execute(
                text("select count(*) from devices where mac_address = :m"), {"m": mac}
            ).scalar_one()
            remaining_nodes = conn.execute(
                text("select count(*) from nodes where id = :id"), {"id": str(node_id)}
            ).scalar_one()
            conn.execute(text("delete from nodes where mac_address = :m"), {"m": mac})
            conn.execute(text("delete from devices where mac_address = :m"), {"m": mac})
        assert remaining_devices == 1, "delete 가 물러났는데도 대장 줄이 사라졌다"
        assert remaining_nodes == 1, "delete 가 물러났는데도 배치된 노드 줄이 사라졌다"
