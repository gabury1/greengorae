"""정본 device 저장소(aircon·hub·node) 실 DB 통합 테스트.

FakeEngine 단위 테스트는 SQL 문자열을 기록만 하므로 실제 SQL 문법/FK 오류를
잡지 못한다 (스모크에서 500 두 건이 그렇게 새어나갔다). 이 테스트는 로컬
Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.queries.postgres_device_queries import PostgresDeviceQueries
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.domain.services.device.hub_service import HubService
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.aircon_status import AirconStatus
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType

from tests.integration.conftest import make_integration_engine, seed_devices


from tests.integration.conftest import DB_URL

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a1")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b1")
SENSOR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c1")
MEMBER_ID = UUID("019700ff-0000-7000-8000-0000000000d1")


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
                values (:id, '통합테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into members (id, email, name, oauth_provider, oauth_subject, is_platform_admin)
                values (:id, 'it@test.local', '테스트', 'google', :subject, true)
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"it-{MEMBER_ID}"},
        )
        # 물건이 먼저다 — 20260813_0001 이후 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다.
        seed_devices(
            conn,
            (f"IT:{str(HUB_ID)[-8:]}", "HUB"),
            (f"IT:{str(SENSOR_NODE_ID)[-8:]}", "SENSOR_NODE"),
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, 'IT 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": f"IT:{str(HUB_ID)[-8:]}"},
        )
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(SENSOR_NODE_ID), "hub_id": str(HUB_ID), "mac": f"IT:{str(SENSOR_NODE_ID)[-8:]}"},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                delete from device_commands
                where aircon_id in (select id from aircons where store_id = :store_id)
                   or node_id = :node_id or hub_id = :hub_id
                """
            ),
            {"store_id": str(STORE_ID), "node_id": str(SENSOR_NODE_ID), "hub_id": str(HUB_ID)},
        )
        conn.execute(text("delete from control_policies where store_id = :id"), {"id": str(STORE_ID)})
        # 이 파일은 SENSOR_NODE 말고 IR_NODE도 페어링한다 — 매장 에어컨에 물린 노드를
        # 전부 unpair 해야 aircons 삭제가 fk_nodes_aircon_id_aircons에 걸리지 않는다.
        conn.execute(
            text(
                """
                update nodes set aircon_id = null
                where aircon_id in (select id from aircons where store_id = :id)
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(text("delete from aircons where store_id = :id"), {"id": str(STORE_ID)})
        # 허브 소속 노드도 전부 제거 — 앞선 실패가 남긴 잔재 노드가 있으면
        # hubs 삭제가 fk_nodes_hub_id_hubs에 걸린다.
        conn.execute(
            text("delete from nodes where hub_id = :hub_id or id = :node_id"),
            {"hub_id": str(HUB_ID), "node_id": str(SENSOR_NODE_ID)},
        )
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        # 대장 잔재 — 이 파일이 심는 MAC 은 전부 `IT:` 로 시작한다. 배치 줄을 지운 뒤
        # **참조가 끊긴 것만** 지운다(물건은 배치보다 오래 살지만, 테스트 DB 에서 그
        # '오래 삶' 은 곧 다음 실행의 오염이다).
        conn.execute(
            text(
                """
                delete from devices d
                where d.mac_address like 'IT:%'
                  and not exists (select 1 from hubs h where h.mac_address = d.mac_address)
                  and not exists (select 1 from nodes n where n.mac_address = d.mac_address)
                """
            )
        )
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _aircon(store_id=STORE_ID, name=None, rated_kw=Decimal("2.5")) -> Aircon:
    """C 슬롯은 만들어진 엔티티를 받는다 — 식별자·시각을 엔티티가 들고 온다."""
    return Aircon.register(
        store_id=store_id,
        name=name or f"IT 에어컨 {uuid4().hex[:6]}",
        brand="WINIA",
        protocol="TCL112AC",
        rated_kw=rated_kw,
        model=None,
        install_location=None,
        now=datetime.now(timezone.utc),
    )


def _create_aircon(repo) -> UUID:
    return repo.create(_aircon()).id


def _stored_row(engine, aircon_id: UUID) -> dict:
    """`aircons` 한 행을 어댑터를 안 거치고 통째로 읽는다.

    `select *` 라 컬럼을 손으로 나열하지 않는다 — 마이그레이션이 컬럼을 더하면 그 컬럼도
    자동으로 비교 대상에 들어온다(손으로 적은 목록은 새 컬럼을 영원히 못 본다).
    """
    with engine.connect() as conn:
        row = (
            conn.execute(text("select * from aircons where id = :id"), {"id": str(aircon_id)})
            .mappings()
            .one()
        )
    return dict(row)


def test_find_aircons_with_nodes_returns_paired_nodes(engine):
    """버그 #1: 에어컨 1개 이상 + 노드 페어링 상태에서 SQL 캐스트 오류로 500."""
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id = :id"),
            {"aircon_id": str(aircon_id), "id": str(SENSOR_NODE_ID)},
        )

    result = PostgresDeviceQueries(sessionmaker(engine)).find_aircons_with_nodes(STORE_ID)

    assert len(result) == 1
    assert result[0].aircon.id == aircon_id
    assert result[0].sensor_node is not None
    assert result[0].sensor_node.id == SENSOR_NODE_ID


def test_manual_control_target_carries_macs(engine):
    """타깃은 FK용 UUID와 MQTT용 MAC을 모두 가진다 — MAC 누락 시 발행 불가."""
    from app.core.adapters.outbound.persistence.queries.postgres_device_command_queries import (
        PostgresDeviceCommandQueries,
    )

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    ir_node_id = uuid4()
    ir_mac = f"IT:IR:{str(ir_node_id)[-6:]}"
    with engine.begin() as conn:
        seed_devices(conn, (ir_mac, "IR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, :aircon_id, :hub_id, :mac, 'IR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(ir_node_id), "aircon_id": str(aircon_id), "hub_id": str(HUB_ID), "mac": ir_mac},
        )

    target = PostgresDeviceCommandQueries(sessionmaker(engine)).get_manual_control_target(
        str(STORE_ID), str(aircon_id)
    )

    with engine.begin() as conn:  # cleanup용 IR 노드 제거
        conn.execute(text("delete from nodes where id = :id"), {"id": str(ir_node_id)})
    assert target is not None
    assert target.hub_mac == f"IT:{str(HUB_ID)[-8:]}"
    assert target.ir_node_mac == ir_mac
    assert target.hub_id != target.hub_mac  # UUID와 MAC은 별개 필드


def test_manual_control_target_does_not_cross_store_boundary(engine):
    """남의 매장 에어컨은 답하지 않는다.

    NOTE 조회가 거르는 것은 이제 **매장 경계 하나뿐**이다(상태 판정은 2026-08-04 에
    유즈케이스로 올라갔다). 그 하나마저 없으면 대시보드 관리자가 매장 경계를 넘어 남의
    에어컨에 명령을 쏠 수 있다 — 뮤테이션으로 재보니 그 자리에 그물이 없었다.
    """
    from app.core.adapters.outbound.persistence.queries.postgres_device_command_queries import (
        PostgresDeviceCommandQueries,
    )

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    other_store_id = uuid4()

    target = PostgresDeviceCommandQueries(sessionmaker(engine)).get_manual_control_target(
        str(other_store_id), str(aircon_id)
    )

    assert target is None


def test_manual_control_target_carries_status_instead_of_filtering_on_it(engine):
    """상태를 **걸러 주지 않고 실어 나른다** — 쏠 수 있는지는 부르는 쪽이 판정한다.

    IR 노드가 없는 에어컨도 행이 온다(전에는 안쪽조인이라 사라졌고, 그래서 "노드 미배정"이
    "에어컨 없음"과 구별되지 않았다). 2026-08-03 실측: 본죽&비빔밥 두 대가 이 상태다.
    """
    from app.core.adapters.outbound.persistence.queries.postgres_device_command_queries import (
        PostgresDeviceCommandQueries,
    )

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)

    target = PostgresDeviceCommandQueries(sessionmaker(engine)).get_manual_control_target(
        str(STORE_ID), str(aircon_id)
    )

    assert target is not None
    assert target.aircon_status == "ACTIVE"
    assert target.ir_node_id is None
    assert target.hub_id is None


def test_update_device_command_ack_matches_by_hub_mac(engine):
    """MQTT ACK는 허브 MAC으로 도착한다 — device_commands.hub_id(UUID)와
    직접 비교하면 영원히 매칭되지 않는다. MAC→UUID 변환 매칭 검증."""
    from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
        PostgresDeviceCommandRepository,
    )

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    command_id = uuid4()
    hub_mac = f"IT:{str(HUB_ID)[-8:]}"
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into device_commands
                    (id, aircon_id, hub_id, member_id, command_type, payload, source, status, sent_at, cmd_id)
                values (:id, :aircon_id, :hub_id, :member_id, 'IR_SEND',
                        '{"power": "ON"}', 'MANUAL', 'SENT', now(), 77)
                """
            ),
            {
                "id": str(command_id),
                "aircon_id": str(aircon_id),
                "hub_id": str(HUB_ID),
                "member_id": str(MEMBER_ID),
            },
        )

    pg_repo = PostgresDeviceCommandRepository(sessionmaker(engine))
    # 정본 R(`find_latest`) → U(`update`). 구 `update_device_command_ack` 은 이 둘을
    # 한 문장에 뭉쳐 놓고, 종착 방어(`status IN ('PENDING','SENT')`)까지 SQL 술어로 졌다.
    found = pg_repo.find_latest(hub_mac=hub_mac, cmd_id=77)
    assert found is not None, "MAC→UUID 변환이 안 되면 여기서 None 이다"
    assert found.id == command_id
    pg_repo.update(found.id, lambda command: command.mark_acked(now=datetime.now(timezone.utc)))

    with engine.connect() as conn:
        row = conn.execute(
            text("select status, acked_at, sent_at from device_commands where id = :id"),
            {"id": str(command_id)},
        ).one()
    assert row.status == "ACKED"
    # `mark_acked` 가 정한 값이 실제로 저장됐다 — 전에는 어댑터가 `func.now()` 로 찍었다.
    assert row.acked_at is not None
    assert row.sent_at is not None  # 저장 제약 ck_device_commands_sent_at


def test_create_aircon_duplicate_name_raises_409_via_real_unique_violation(engine):
    """BE4: 실 uq_aircons_store_id_name 위반 경유 — 같은 매장 같은 이름 2회 등록 시
    IntegrityError가 도메인 예외(DASHBOARD_AIRCON_NAME_TAKEN, 409)로 변환된다."""
    from app.common.error import AppException, DeviceErrorCode

    repo = PostgresAirconRepository(sessionmaker(engine))
    name = f"IT 중복이름 {uuid4().hex[:6]}"
    repo.create(_aircon(name=name))

    with pytest.raises(AppException) as exc_info:
        repo.create(_aircon(name=name))

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN
    assert exc_info.value.status == 409
    assert name in exc_info.value.message


def test_update_aircon_duplicate_name_raises_409_via_real_unique_violation(engine):
    """TG-197: update 경로도 실 uq_aircons_store_id_name 위반 경유 — 다른 에어컨의
    이름으로 rename 시 IntegrityError가 409(DASHBOARD_AIRCON_NAME_TAKEN)로 변환된다.
    (unit은 FakeEngine 문자열 매칭만 검증 — 실 DB constraint명 드리프트를 못 잡는다.)"""
    from app.common.error import AppException, DeviceErrorCode

    repo = PostgresAirconRepository(sessionmaker(engine))
    taken_name = f"IT 선점이름 {uuid4().hex[:6]}"
    repo.create(_aircon(name=taken_name))
    target = repo.create(_aircon(name=f"IT 대상 {uuid4().hex[:6]}"))

    with pytest.raises(AppException) as exc_info:
        repo.update(
            store_id=STORE_ID,
            aircon_id=target.id,
            mutate=lambda a: a.change_profile(name=taken_name, now=datetime.now(timezone.utc)),
        )

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN
    assert exc_info.value.status == 409


def test_update_aircon_real_db_roundtrip(engine):
    """TG-197: 실 DB에서 부분 수정 라운드트립 — 제공 필드만 갱신, None clear 동작,
    updated_at 갱신, 미제공 필드(brand) 보존."""
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    before = repo.find(store_id=STORE_ID, aircon_id=aircon_id)

    def _edit(a):
        now = datetime.now(timezone.utc)
        a.change_profile(name="IT 수정됨", now=now)
        a.change_model("AP-2024", now=now)
        a.change_install_location(None, now=now)

    updated = repo.update(store_id=STORE_ID, aircon_id=aircon_id, mutate=_edit)

    assert updated.name == "IT 수정됨"
    assert updated.model == "AP-2024"
    assert updated.install_location is None
    assert updated.brand == before.brand  # 미제공 필드 보존
    assert updated.updated_at >= before.updated_at
    persisted = repo.find(store_id=STORE_ID, aircon_id=aircon_id)
    assert persisted.name == "IT 수정됨"
    assert persisted.model == "AP-2024"


def test_update_aircon_wrong_store_scope_raises_404(engine):
    """TG-197 하드닝: UPDATE WHERE에 store_id까지 걸려 있어 타 매장 store_id로는
    실 DB에서도 한 행도 갱신되지 않고 404(DeviceErrorCode.AIRCON_NOT_FOUND)가 난다."""
    from app.common.error import AppException, DeviceErrorCode

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)

    with pytest.raises(AppException) as exc_info:
        repo.update(
            store_id=uuid4(),
            aircon_id=aircon_id,
            mutate=lambda a: a.change_profile(name="탈취 시도", now=datetime.now(timezone.utc)),
        )

    assert exc_info.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND
    persisted = repo.find(store_id=STORE_ID, aircon_id=aircon_id)
    assert persisted.name != "탈취 시도"  # 원본 무변경


def test_create_returns_the_stored_row_not_the_input_entity(engine):
    """C 는 입력 엔티티가 아니라 RETURNING 행으로 재구성해 돌려준다.

    `rated_kw` 가 numeric(10,2) 라 저장 시 반올림된 값이 **응답 계약**이다. 입력을
    그대로 돌려주면 `2.505` 가 `2.51` 이 아니라 `2.505` 로 나가 계약이 바뀐다.
    (Postgres 는 half-away-from-zero: 2.505 → 2.51, 2.504 → 2.50 — 실측 2026-07-31)

    오늘 이걸 재는 테스트가 0건이었다. 어댑터가 우연히 옳았을 뿐이라, 다음 사람이
    `return aircon` 으로 바꿔도 아무도 안 빨개졌다.
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    entity = _aircon(rated_kw=Decimal("2.505"))

    created = repo.create(entity)

    assert entity.rated_kw == Decimal("2.505")  # 입력은 그대로
    assert created.rated_kw == Decimal("2.51")  # 응답은 저장된 값
    assert repo.find(store_id=STORE_ID, aircon_id=created.id).rated_kw == Decimal("2.51")


def test_create_carries_the_entity_identifier_and_clock(engine):
    """식별자·시각을 엔티티가 들고 온다 — 어댑터가 gen_random_uuid()/now() 로 만들지 않는다."""
    repo = PostgresAirconRepository(sessionmaker(engine))
    entity = _aircon()

    created = repo.create(entity)

    assert created.id == entity.id
    assert created.created_at == entity.created_at
    assert created.updated_at == entity.updated_at


def test_find_two_arms_store_scoped_and_any_store(engine):
    """R 슬롯의 두 arm — 경계 있는 조회는 타 매장 것을 못 보고, ANY_STORE 는 본다."""
    from app.core.ports.repositories.store_scope import ANY_STORE

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)

    assert repo.find(store_id=STORE_ID, aircon_id=aircon_id) is not None
    # 타 매장 경계로는 안 보인다.
    assert repo.find(store_id=uuid4(), aircon_id=aircon_id) is None
    # 전역 조회는 본다 — node_service 의 노드→에어컨 역참조가 유일한 정당 호출자다.
    found = repo.find(store_id=ANY_STORE, aircon_id=aircon_id)
    assert found is not None and found.id == aircon_id


def test_update_with_no_actual_change_is_a_successful_no_op(engine):
    """무변경 PATCH 는 200 이고 행이 안 움직인다(은수 결정, 2026-07-31).

    라우터+Fake 가 재는 것을 실 DB 로 한 번 더 — `updated_at` 까지 그대로여야 한다.
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    before = repo.find(store_id=STORE_ID, aircon_id=aircon_id)

    updated = repo.update(
        store_id=STORE_ID,
        aircon_id=aircon_id,
        mutate=lambda a: a.change_profile(name=before.name, now=datetime.now(timezone.utc)),
    )

    assert updated.name == before.name
    assert updated.updated_at == before.updated_at
    persisted = repo.find(store_id=STORE_ID, aircon_id=aircon_id)
    assert persisted.updated_at == before.updated_at


def test_update_preserves_columns_the_callback_did_not_touch(engine):
    """통짜 UPDATE 의 안전성 — 락 SELECT 로 복원한 값을 그대로 되쓴다.

    aircons 컬럼 11개가 엔티티 필드 11개와 정확히 맞아떨어져서 성립한다.

    실패 모드 정정(2026-07-31): 전에 여기 "엔티티에 없는 컬럼이 하나라도 생기면 그 컬럼이
    조용히 지워진다"고 적혀 있었는데 틀렸다 — `.values()` 에서 빠진 컬럼은 UPDATE 가 아예
    건드리지 않으므로 저장값이 그대로 남는다. 진짜 드리프트 실패는 반대 방향(컬럼이 늘고
    엔티티 필드가 늘었는데 `.values()` 만 안 늘어 **저장이 조용히 유실**)이고, 그 집합
    비교는 손으로 나열하는 이 테스트가 아니라
    tests/unit/test_orm_conventions.py 의 드리프트 래칫이 진다.
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    created = repo.create(_aircon(rated_kw=Decimal("3.5")))

    updated = repo.update(
        store_id=STORE_ID,
        aircon_id=created.id,
        mutate=lambda a: a.change_model("AP-9999", now=datetime.now(timezone.utc)),
    )

    assert updated.model == "AP-9999"
    # 콜백이 안 건드린 컬럼 전부 보존
    assert updated.name == created.name
    assert updated.brand == created.brand
    assert updated.protocol == created.protocol
    assert updated.rated_kw == created.rated_kw
    assert updated.status == created.status
    assert updated.store_id == created.store_id
    assert updated.created_at == created.created_at


def test_update_restores_the_locked_row_verbatim(engine):
    """U 슬롯 (2)단계 — 복원이 **DB 저장값 그대로**인지 행동으로 잰다.

    U 는 통짜 UPDATE 라 **복원이 한 필드라도 강하하면 그 값이 그대로 DB 에 굳는다.**
    읽기 전용이라면 관용(표시 판정·깨진 값 → 기본값)이지만 U 밑에서는 쓰기 파괴다.
    설계문서 §H 가 Hub/Node 의 U 를 오늘까지 막아둔 이유가 정확히 이것이다 —
    `_node()`/`_hub()` 가 표시용 `effective_status` 를 status 자리에 굽고, 그게 굳으면
    `uq_nodes_active_aircon_type` 부분 유니크가 무력해져 한 슬롯에 노드 둘이 저장된다.
    Aircon 이 나머지 9개의 템플릿이므로 이 자리를 재는 테스트가 없으면 복사본이 그 사고를
    그대로 재현한다.

    잡는 방식: 기본값이 아닌 상태(`MAINTENANCE`)와 비어 있지 않은 선택 컬럼을 **어댑터를
    안 거치고** DB 에 직접 심어둔 뒤, 아무것도 바꾸지 않는 `mutate` 로 U 를 한 바퀴 돌린다.
    복원이 저장값 그대로면 통짜 UPDATE 는 같은 값을 되쓰므로 행이 한 컬럼도 안 움직인다.
    `_aircon()` 이 status 를 'ACTIVE' 로 강하시키는 식의 변경은 여기서 즉시 빨개진다.
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                update aircons
                   set status = 'MAINTENANCE', model = 'DB-MODEL', install_location = 'DB-LOC'
                 where id = :id
                """
            ),
            {"id": str(aircon_id)},
        )
    before = _stored_row(engine, aircon_id)
    assert before["status"] == "MAINTENANCE"  # 전제 확인 — 기본값이 아니어야 의미가 있다

    updated = repo.update(store_id=STORE_ID, aircon_id=aircon_id, mutate=lambda aircon: None)

    # 저장된 행이 한 컬럼도 안 움직였다 = 복원이 저장값 그대로였다.
    assert _stored_row(engine, aircon_id) == before
    # 반환 엔티티도 같은 값을 들고 나온다(관용 강하가 응답에서만 일어나는 경우 차단).
    assert updated.status is AirconStatus.MAINTENANCE
    assert updated.model == "DB-MODEL"
    assert updated.install_location == "DB-LOC"


def test_concurrent_updates_do_not_lose_each_others_writes(engine):
    """U 슬롯의 존재 이유 — read-modify-write 를 원자로 만든다(lost update 재현 방지).

    (1)의 `SELECT … FOR UPDATE` 를 SQL 문자열로 어서션하면 "왜 락을 거는지"가 기록되지
    않는다 — 구현을 다른 형태로 재구성하면 지켰는데 빨개지거나, 안 지켰는데 통과한다.
    그래서 락의 **결과**를 잰다.

    시나리오(실측으로 결정적임을 확인): 스레드 2개가 시작 배리어에서 동시에 출발해 같은
    에어컨에 서로 다른 필드를 PATCH 한다. 콜백 안에서 `_HOLD` 만큼 머물러 (1) 락 SELECT 와
    (4) 통짜 UPDATE 사이를 벌린다.
        FOR UPDATE 있음 → 뒤 스레드가 SELECT 에서 막혔다가 앞 스레드의 커밋 결과를 읽는다
                          → model·install_location 둘 다 보존
        FOR UPDATE 제거 → 둘 다 옛 행을 읽고 각자 통짜로 되쓴다
                          → 나중에 커밋한 쪽이 상대 필드를 옛 값(None)으로 덮는다 = LOST UPDATE
    어느 스레드가 먼저 커밋하든 락이 없으면 둘 중 하나는 반드시 유실되므로 판정은 결정적이다.

    배리어는 콜백 안이 아니라 `update()` **호출 직전**에 있다 — 콜백 안에 두면 락에 막힌
    스레드가 배리어에 영영 도달하지 못해 교착한다.

    소요 약 2*_HOLD(≈1초). 마커를 붙여 기본 실행에서 빼지 않는다 — CI 가 실 DB 를 쓰고,
    이 테스트가 빠지면 나머지 9개가 베낄 원본에 락의 근거가 남지 않는다.
    """
    _HOLD = 0.5

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    start = threading.Barrier(2)
    failures: list[BaseException] = []

    def _worker(apply):
        def _mutate(aircon):
            time.sleep(_HOLD)  # (2) 복원 ~ (4) UPDATE 사이를 벌려 경합 창을 연다
            apply(aircon)

        def _run():
            try:
                start.wait(timeout=10)
                repo.update(store_id=STORE_ID, aircon_id=aircon_id, mutate=_mutate)
            except BaseException as exc:  # noqa: BLE001 — 스레드에서 삼키면 초록으로 위장된다
                failures.append(exc)

        return threading.Thread(target=_run)

    threads = [
        _worker(lambda a: a.change_model("MODEL-X", now=datetime.now(timezone.utc))),
        _worker(lambda a: a.change_install_location("LOC-Y", now=datetime.now(timezone.utc))),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "PATCH 스레드가 안 끝났다 — 락 대기가 풀리지 않았을 수 있다"

    assert failures == []
    persisted = repo.find(store_id=STORE_ID, aircon_id=aircon_id)
    assert persisted.model == "MODEL-X", "동시 PATCH 가 model 을 유실했다(lost update)"
    assert persisted.install_location == "LOC-Y", "동시 PATCH 가 install_location 을 유실했다"


def test_find_all_by_store_counts_owned_nodes(engine):
    """BE6: 허브 목록의 node_count가 항상 0이던 문제 — 노드 2개 소유 허브는 2."""
    repo = PostgresHubRepository(sessionmaker(engine))
    second_node_id = uuid4()
    second_node_mac = f"IT:N2:{str(second_node_id)[-6:]}"
    with engine.begin() as conn:
        seed_devices(conn, (second_node_mac, "IR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'IR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(second_node_id), "hub_id": str(HUB_ID), "mac": second_node_mac},
        )

    try:
        hubs = repo.find_all(store_id=STORE_ID)
    finally:
        with engine.begin() as conn:
            conn.execute(text("delete from nodes where id = :id"), {"id": str(second_node_id)})

    hub = next(h for h in hubs if h.id == HUB_ID)
    assert hub.node_count == 2


def test_stale_node_displays_offline_without_db_mutation(engine):
    """BE7: last_seen 2분 전 ONLINE 노드 → 조회 시 OFFLINE 표시, DB status는 불변."""
    queries = PostgresDeviceQueries(sessionmaker(engine))
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set last_seen_at = now() - interval '2 minutes' where id = :id"),
            {"id": str(SENSOR_NODE_ID)},
        )

    detail = queries.find_hub_with_nodes(STORE_ID, HUB_ID)

    node = next(n for n in detail.nodes if n.id == SENSOR_NODE_ID)
    assert node.status == "OFFLINE"
    with engine.connect() as conn:
        db_status = conn.execute(
            text("select status from nodes where id = :id"), {"id": str(SENSOR_NODE_ID)}
        ).scalar_one()
    assert db_status == "ONLINE"


def test_recently_seen_node_displays_online(engine):
    queries = PostgresDeviceQueries(sessionmaker(engine))
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set last_seen_at = now() where id = :id"),
            {"id": str(SENSOR_NODE_ID)},
        )

    detail = queries.find_hub_with_nodes(STORE_ID, HUB_ID)

    node = next(n for n in detail.nodes if n.id == SENSOR_NODE_ID)
    assert node.status == "ONLINE"


def test_delete_aircon_with_command_history(engine):
    """버그 #2: 명령 이력이 있는 에어컨 hard delete 시 FK 위반으로 500.

    합의된 의미론(dashboard-api.md): 노드 해제 후 에어컨 레코드 hard delete.
    제어 흔적(명령/판단/정책/요청)도 함께 삭제되어야 한다.
    (구 `delete_aircon` → 원자 `decommission` → 정본 D `delete` 로 이름이 두 번 바뀌는 동안
     재는 것은 그대로 "자식 있는 에어컨이 FK 에 안 걸리고 지워지는가" 다.)
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into device_commands (id, aircon_id, member_id, command_type, payload, source, status)
                values (:id, :aircon_id, :member_id, 'IR_SEND', '{"power": "ON"}', 'MANUAL', 'PENDING')
                """
            ),
            {"id": str(uuid4()), "aircon_id": str(aircon_id), "member_id": str(MEMBER_ID)},
        )

    unpaired = repo.delete(store_id=STORE_ID, aircon_id=aircon_id)

    assert unpaired == 0  # 물린 노드가 없었다
    with engine.connect() as conn:
        remaining_aircon = conn.execute(
            text("select count(*) from aircons where id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
        remaining_commands = conn.execute(
            text("select count(*) from device_commands where aircon_id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
    assert remaining_aircon == 0
    assert remaining_commands == 0


def test_delete_aircon_with_a_control_policy(engine):
    """에어컨에 붙은 `control_policies` 행도 같은 트랜잭션에서 걷힌다.

    형제 테스트(`…with_command_history`)가 `device_commands` 를 재는 동안 이 자식은
    **아무도 안 재고 있었다** — 그 DELETE 를 지워도 전건이 초록이었다(2026-08-02 실측).
    `control_policies` 는 폐기 예정이지만, 그 테이블이 살아 있는 동안 이 문장이 사라지면
    정책 붙은 에어컨 삭제가 `fk_control_policies_aircon_id_aircons` 로 500 이 된다.
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into control_policies (
                    id, store_id, aircon_id, name,
                    min_target_temp, max_target_temp, default_target_temp,
                    temperature_deadband_c, min_command_interval_seconds
                )
                values (:id, :store_id, :aircon_id, 'IT 정책', 18, 30, 24, 1.0, 60)
                """
            ),
            {"id": str(uuid4()), "store_id": str(STORE_ID), "aircon_id": str(aircon_id)},
        )

    unpaired = repo.delete(store_id=STORE_ID, aircon_id=aircon_id)

    assert unpaired == 0
    with engine.connect() as conn:
        remaining_aircon = conn.execute(
            text("select count(*) from aircons where id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
        remaining_policies = conn.execute(
            text("select count(*) from control_policies where aircon_id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
    assert remaining_aircon == 0
    assert remaining_policies == 0


def test_delete_returns_the_number_of_unpaired_nodes(engine):
    """반환값은 해제된 노드 수 — 라우터가 `{"unpaired_nodes": n}` 으로 그대로 내보낸다.

    노드는 **해제**되는 것이지 삭제되는 게 아니다(미배정 풀로 돌아간다). 두 노드가
    실제로 살아 있는지까지 확인해야 "해제"와 "삭제"가 안 뒤바뀐다.
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    ir_node_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id = :id"),
            {"aircon_id": str(aircon_id), "id": str(SENSOR_NODE_ID)},
        )
        seed_devices(conn, (f"IT:IR:{str(ir_node_id)[-6:]}", "IR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, :aircon_id, :hub_id, :mac, 'IR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {
                "id": str(ir_node_id),
                "aircon_id": str(aircon_id),
                "hub_id": str(HUB_ID),
                "mac": f"IT:IR:{str(ir_node_id)[-6:]}",
            },
        )

    unpaired = repo.delete(store_id=STORE_ID, aircon_id=aircon_id)

    assert unpaired == 2
    with engine.connect() as conn:
        still_paired = conn.execute(
            text("select count(*) from nodes where aircon_id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
        surviving_nodes = conn.execute(
            text("select count(*) from nodes where id in (:a, :b)"),
            {"a": str(SENSOR_NODE_ID), "b": str(ir_node_id)},
        ).scalar_one()
        remaining_aircon = conn.execute(
            text("select count(*) from aircons where id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
    assert still_paired == 0
    assert surviving_nodes == 2, "노드는 해제되는 것이지 삭제되는 게 아니다"
    assert remaining_aircon == 0


def test_delete_of_another_store_is_not_found_and_touches_nothing(engine):
    """cross-tenant 404 — 그리고 **행이 하나도 안 움직인다**.

    남의 매장 에어컨을 지목하면 잠그는 SELECT 가 0행이라 거기서 끝난다. 에어컨도
    페어링도 그대로다.
    NOTE 뒤 두 어서션은 술어를 지운 구현에서 빨개진다(그때는 실제로 지워진다). 반대로
    "판정보다 노드 해제를 먼저 발행" 하는 구현에서는 write_tx 롤백이 대신 막아주므로
    안 빨개진다 — 그 순서를 재는 것은 Fake 쪽 짝 테스트다
    (tests/test_aircon_service.py::…::test_decommission_of_another_store_keeps_the_rows).
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id = :id"),
            {"aircon_id": str(aircon_id), "id": str(SENSOR_NODE_ID)},
        )

    with pytest.raises(AppException) as exc_info:
        repo.delete(store_id=uuid4(), aircon_id=aircon_id)

    assert exc_info.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND
    with engine.connect() as conn:
        surviving_aircon = conn.execute(
            text("select count(*) from aircons where id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
        still_paired = conn.execute(
            text("select aircon_id from nodes where id = :id"), {"id": str(SENSOR_NODE_ID)}
        ).scalar_one()
    assert surviving_aircon == 1, "매장 술어 없는 삭제가 남의 매장 에어컨을 지웠다"
    assert still_paired == aircon_id


def test_delete_wins_the_race_against_a_concurrent_pairing(engine):
    """이 슬롯이 한 덩어리인 이유 — 두 트랜잭션 사이에 페어링이 끼는 경쟁.

    옛 흐름은 `unpair_all`(트랜잭션 1) → `delete_aircon`(트랜잭션 2)이었다. 그 사이에
    페어링이 커밋되면 `nodes.aircon_id` FK(`ondelete=NO ACTION`)가 DELETE 를 막아
    **번역 없는 IntegrityError → 500** 이 된다. 노드는 붙은 채로 남고 에어컨은 안 지워진다.

    재현 방식(락의 SQL 문자열이 아니라 **결과**를 잰다):
      스레드 A  다른 세션을 열어 노드를 이 에어컨에 붙이고 커밋하지 않은 채 `_HOLD` 만큼
               머문다. 이 UPDATE 는 FK 때문에 부모 aircons 행에 `FOR KEY SHARE` 를 잡는다.
      스레드 B  A 가 락을 잡은 것을 확인한 뒤 `delete` 를 부른다.
               `SELECT … FOR UPDATE` 가 `FOR KEY SHARE` 와 충돌해 A 의 커밋까지 막힌다.
               풀린 다음 발행되는 노드 해제 UPDATE 는 **A 가 방금 붙인 행까지** 본다.

        락 있음 → 해제 1건 + 에어컨 삭제 성공(경쟁이 흡수됐다)
        락 없음 → 해제 UPDATE 가 페어링 전에 지나가고 DELETE 가 FK 로 터진다(IntegrityError)

    NOTE 배리어는 **락을 잡는 호출 직전**에 둔다 — 락 안(트랜잭션 안)에 두면 상대가 배리어에
       도달하지 못해 교착한다. A 가 실제로 락을 쥔 시점은 배리어가 아니라 `paired` 이벤트가
       말한다(배리어만으로는 B 가 먼저 지나갈 수 있어 판정이 비결정적이 된다).
    """
    _HOLD = 0.5

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    start = threading.Barrier(2)
    paired = threading.Event()
    failures: list[BaseException] = []
    result: dict[str, int] = {}

    def _pair_and_hold():
        try:
            with engine.connect() as conn:
                with conn.begin():
                    start.wait(timeout=10)  # 락을 잡는 문장 바로 앞
                    conn.execute(
                        text("update nodes set aircon_id = :aircon_id where id = :id"),
                        {"aircon_id": str(aircon_id), "id": str(SENSOR_NODE_ID)},
                    )
                    paired.set()  # 부모 행에 FOR KEY SHARE 를 쥐었다
                    time.sleep(_HOLD)  # 커밋을 늦춰 경합 창을 연다
        except BaseException as exc:  # noqa: BLE001 — 스레드에서 삼키면 초록으로 위장된다
            failures.append(exc)
            paired.set()

    def _delete():
        try:
            start.wait(timeout=10)
            assert paired.wait(timeout=10), "페어링 스레드가 락을 못 잡았다"
            result["unpaired"] = repo.delete(store_id=STORE_ID, aircon_id=aircon_id)
        except BaseException as exc:  # noqa: BLE001
            failures.append(exc)

    threads = [threading.Thread(target=_pair_and_hold), threading.Thread(target=_delete)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "스레드가 안 끝났다 — 락 대기가 풀리지 않았을 수 있다"

    assert failures == [], f"경쟁이 예외로 샜다(옛 흐름의 FK 500 이 이것이다): {failures}"
    assert result["unpaired"] == 1, "락을 기다린 뒤 발행된 해제가 방금 낀 페어링을 못 봤다"
    with engine.connect() as conn:
        remaining_aircon = conn.execute(
            text("select count(*) from aircons where id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
        dangling = conn.execute(
            text("select count(*) from nodes where aircon_id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
    assert remaining_aircon == 0
    assert dangling == 0


_SECOND_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c2")


class _PausingNodeRepository(PostgresNodeRepository):
    """`claim_slot` 의 (3-1) 엔티티 복원 자리에서 **한 번만** 멈춘다.

    그 시점의 트랜잭션 상태가 이 테스트의 전부다: 노드 행 락은 이미 쥐었고
    (`(2)` 축출 UPDATE · `(3)` `FOR UPDATE`), aircons 를 만지는 `(3-2)` 는 아직이다.
    락 순서를 재려면 정확히 그 사이에서 상대를 들여보내야 하는데, 그 자리는 슬롯
    **안**이라 포트로는 못 잡는다 — 그래서 어댑터를 상속해 seam 을 연다.
    """

    def __init__(self, session_factory, *, pause):
        super().__init__(session_factory)
        self._pause = pause
        self._restores = 0

    def _node(self, row):
        node = super()._node(row)
        self._restores += 1
        if self._restores == 1:
            self._pause()
        return node


def _blocked_backends(engine) -> int:
    """이 데이터베이스에서 락을 기다리는 백엔드 수.

    `time.sleep` 대신 이걸 쓴다 — "상대가 정말 막혔나"를 재지 않고 자면 느린 기계에서
    순서가 뒤바뀌어 아무것도 안 재는 초록이 된다. `datname` 으로 좁히는 이유는 갈래마다
    테스트 DB 를 가르기 때문이다(형제 워크트리의 대기가 섞이면 안 된다).
    """
    with engine.connect() as conn:
        return conn.execute(
            text(
                """
                select count(*) from pg_locks l
                join pg_stat_activity a on a.pid = l.pid
                where not l.granted and a.datname = current_database()
                """
            )
        ).scalar_one()


def test_pairing_and_delete_do_not_deadlock_on_aircons_and_nodes(engine):
    """AB-BA 교착 — 두 경로의 aircons↔nodes 락 순서가 반대면 Postgres 가 한쪽을 죽인다.

    `AirconRepository.delete`   aircons(`FOR UPDATE`) → nodes(해제 UPDATE 행락)
    `NodeRepository.claim_slot` nodes(축출 UPDATE·`FOR UPDATE`) → aircons(페어링 UPDATE 의
                               FK `FOR KEY SHARE`)

    이 둘이 겹치면 `deadlock detected` 로 한쪽이 **번역 없는 500** 을 받았다(매장 하나에서
    에어컨 삭제와 노드 페어링은 설치 SOP 에서 흔히 겹친다). 지금은 `claim_slot` 이 (0)에서
    aircons 를 `FOR KEY SHARE` 로 먼저 잡아 순서가 `aircons → hubs → nodes` 로 통일돼 있다.

    NOTE **이 그물은 seam 이 있어야만 재진다.** 교착은 두 트랜잭션이 서로를 기다리는 찰나에만
    성립해서, 순서를 되돌려도 그냥 실행하면 대개 한쪽이 먼저 끝나고 초록이 된다. 그래서
    `_PausingNodeRepository` 로 (3-1)에서 멈춰 세우고, 상대가 **실제로 막힌 것을 확인한 뒤**
    (`_blocked_backends`) 풀어 준다. 두 판본에서 막히는 자리는 다르다(고치기 전에는 `delete`
    의 nodes UPDATE, 고친 뒤에는 `delete` 의 aircons `FOR UPDATE`) — 어느 쪽이든 "막혔다"는
    같은 신호라 이 그물이 둘 다에서 결정적으로 돈다.

    배치: 노드 M(선점자)이 에어컨 A 에 물려 있고, 같은 타입의 노드 N 을 A 에 새로 문다.
      · (2) 축출이 M 행을 잡는다  → `delete` 의 nodes 해제 UPDATE 가 그 행에서 막힌다
      · (3-2) 페어링이 aircons 를 잡는다 → `delete` 의 `FOR UPDATE` 와 맞선다
    둘이 서로를 기다리는 것이 곧 AB-BA 다.
    """
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(aircon_repo)
    with engine.begin() as conn:
        seed_devices(conn, (f"IT:{str(_SECOND_NODE_ID)[-8:]}", "SENSOR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type,
                                   firmware_version, status)
                values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {
                "id": str(_SECOND_NODE_ID),
                "aircon_id": str(aircon_id),
                "hub_id": str(HUB_ID),
                "mac": f"IT:{str(_SECOND_NODE_ID)[-8:]}",
            },
        )

    node_locked = threading.Event()
    release = threading.Event()
    failures: list[BaseException] = []
    outcome: dict[str, object] = {}

    def _pause():
        node_locked.set()
        assert release.wait(timeout=20), "상대가 막힌 것을 확인하지 못했다"

    node_repo = _PausingNodeRepository(sessionmaker(engine), pause=_pause)

    def _claim():
        try:
            outcome["claimed"] = node_repo.claim_slot(
                aircon_id=aircon_id, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc)
            ).aircon_id
        except BaseException as exc:  # noqa: BLE001 — 스레드에서 삼키면 초록으로 위장된다
            failures.append(exc)
            release.set()

    def _delete():
        try:
            assert node_locked.wait(timeout=20), "페어링이 노드 행을 못 잡았다"
            outcome["unpaired"] = aircon_repo.delete(store_id=STORE_ID, aircon_id=aircon_id)
        except BaseException as exc:  # noqa: BLE001
            failures.append(exc)

    threads = [threading.Thread(target=_claim), threading.Thread(target=_delete)]
    for thread in threads:
        thread.start()

    assert node_locked.wait(timeout=20), "페어링이 (3-1)까지 못 왔다"
    deadline = time.monotonic() + 20
    while _blocked_backends(engine) == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _blocked_backends(engine) > 0, "삭제가 락에서 막히지 않았다 — 창이 안 열렸다"
    release.set()

    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "스레드가 안 끝났다 — 락 대기가 풀리지 않았을 수 있다"

    assert failures == [], f"락 순서가 어긋나 교착이 났다(고치기 전의 500 이 이것이다): {failures}"
    # 페어링이 먼저 커밋되고 삭제가 그것까지 보고 푼다 — `delete` 의 (2) 주석이 적은 결말.
    assert outcome["claimed"] == aircon_id
    assert outcome["unpaired"] == 1
    with engine.connect() as conn:
        remaining = conn.execute(
            text("select count(*) from aircons where id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
        dangling = conn.execute(
            text("select count(*) from nodes where aircon_id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
    assert remaining == 0
    assert dangling == 0


def test_find_hub_counts_owned_nodes(engine):
    """B-c: 허브 단건 조회도 목록과 동일하게 node_count 실값 — '단건=0' 불일치 제거."""
    repo = PostgresHubRepository(sessionmaker(engine))

    hub = repo.find(store_id=STORE_ID, hub_id=HUB_ID)

    assert hub is not None
    assert hub.node_count == 1  # seed: SENSOR_NODE 1개 소유


def test_announce_is_one_statement_and_does_not_count_nodes(engine):
    """보고마다 도는 `announce` 는 upsert 한 문장뿐이다 — 소속 노드 수를 세지 않는다.

    그 수를 읽는 호출자가 없다. 노드가 하나 붙은 허브여도 반환의 `node_count` 는
    채우지 않은 기본값이다.
    """
    repo = PostgresHubRepository(sessionmaker(engine))
    hub_mac = f"IT:{str(HUB_ID)[-8:]}"
    statements: list[str] = []

    def _record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _record)
    try:
        hub = repo.announce(Hub.provision(mac_address=hub_mac, now=datetime.now(timezone.utc)))
    finally:
        event.remove(engine, "before_cursor_execute", _record)

    # 엔티티가 새 `uuid7()` 을 들고 왔지만 ON CONFLICT 라 **기존 행의 id 가 살아남는다** —
    # 하트비트가 허브를 새 행으로 만들지 않는다는 뜻이다.
    assert hub.id == HUB_ID
    assert len(statements) == 1, statements
    assert "count(" not in statements[0].lower()
    assert hub.node_count == 0


def test_heartbeat_does_not_detach_a_registered_hub(engine):
    """`announce` 가 엔티티를 받게 되면서 생긴 **유일한 치명 위험**을 못박는다.

    `Hub.provision` 이 만든 엔티티는 갓 태어난 허브라 `store_id` 가 없다(`None`).
    그 엔티티를 `ON CONFLICT DO UPDATE` 의 `set_` 에 통째로 넣으면 **이미 매장에 등록된
    허브가 하트비트 한 번에 매장에서 떨어지고**, 이름도 운영자가 지은 것에서 MAC 으로
    되돌아간다. 조회는 전부 `hubs.store_id` 로 좁히므로 그 허브와 자식 노드가 화면에서
    통째로 사라진다 — 그런데 행은 살아 있어서 아무 에러도 안 난다.

    갱신하는 것은 "살아 있음이 바꾸는 것"뿐이어야 한다.
    """
    hubs_repo = PostgresHubRepository(sessionmaker(engine))
    hub_mac = f"IT:{str(HUB_ID)[-8:]}"

    before = _stored_hub_row(engine, HUB_ID)
    assert before["store_id"] is not None, "전제: 이 허브는 매장에 등록돼 있다"

    hubs_repo.announce(Hub.provision(mac_address=hub_mac, now=datetime.now(timezone.utc)))

    after = _stored_hub_row(engine, HUB_ID)
    assert after["store_id"] == before["store_id"], "하트비트가 매장 소속을 지웠다"
    assert after["name"] == before["name"], "하트비트가 운영자가 지은 이름을 MAC 으로 되돌렸다"
    assert after["created_at"] == before["created_at"], "하트비트가 생성 시각을 덮었다"
    assert after["id"] == before["id"], "하트비트가 허브를 새 행으로 만들었다"


def test_heartbeat_does_not_unpair_a_node_or_erase_its_install_info(engine):
    """노드 쪽의 같은 위험 — 페어링과 설치 정보는 운영자가 정한 값이다.

    `Node.provision` 엔티티는 `aircon_id=None` 이고 `install_location`·`setpoint_offset`·
    `name` 도 안 들고 온다. 이것을 되쓰면 **리포트가 올 때마다 페어링이 풀린다** —
    자동제어가 조용히 멈추는데 로그에는 아무것도 안 남는다.
    """
    node_repo = _node_repo(engine)
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(aircon_repo)
    node_repo.claim_slot(aircon_id=aircon_id, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))

    before = _stored_node_row(engine, SENSOR_NODE_ID)
    assert before["aircon_id"] is not None, "전제: 이 노드는 에어컨에 물려 있다"

    node_repo.announce(
        Node.provision(
            hub_id=HUB_ID,
            mac_address=before["mac_address"],
            node_type=before["node_type"],
            now=datetime.now(timezone.utc),
        )
    )

    after = _stored_node_row(engine, SENSOR_NODE_ID)
    assert after["aircon_id"] == before["aircon_id"], "리포트가 페어링을 풀었다"
    assert after["install_location"] == before["install_location"], "리포트가 설치 위치를 지웠다"
    assert after["setpoint_offset"] == before["setpoint_offset"], "리포트가 오프셋을 지웠다"
    assert after["created_at"] == before["created_at"], "리포트가 생성 시각을 덮었다"


def test_announce_of_a_new_hub_carries_the_entitys_uuid7(engine):
    """새 허브는 **엔티티가 만든 id** 로 태어난다 — 전에는 DB `gen_random_uuid()`(uuid4)였다.

    다른 11개 엔티티가 `uuid7()` 을 쓰는데 이 INSERT 만 uuid4 라 PK 생성 규칙이 갈려 있었다.
    uuid7 은 시간 순서가 담겨 있어 인덱스 지역성과 정렬에 의미가 있다.
    """
    hubs_repo = PostgresHubRepository(sessionmaker(engine))
    mac = f"IT:NEW:{str(HUB_ID)[-4:]}"
    fresh = Hub.provision(mac_address=mac, now=datetime.now(timezone.utc))
    # `announce` 는 배치 줄을 만든다 — 물건이 대장에 먼저 있어야 한다(20260813_0001).
    with engine.begin() as conn:
        seed_devices(conn, (mac, "HUB"))

    # 이 MAC 은 `_seed_base` 가 심지 않아 `_cleanup` 의 id 목록에도 없다. 스스로 치운다 —
    # 안 치우면 다음 실행이 ON CONFLICT 를 타 "DB 가 id 를 만들었다"는 **거짓 빨간불**이 난다
    # (2026-07-31 에 device 통합 픽스처가 같은 이유로 14건을 통째로 error 로 만들었다).
    try:
        created = hubs_repo.announce(fresh)

        assert created.id == fresh.id, "엔티티가 만든 id 가 아니라 DB 가 만든 id 로 태어났다"
        assert _stored_hub_row(engine, fresh.id)["id"] == fresh.id
    finally:
        with engine.begin() as conn:
            conn.execute(text("delete from nodes where hub_id = :id"), {"id": str(fresh.id)})
            conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": mac})


def test_find_all_unassigned_counts_owned_nodes(engine):
    """B-c: 미등록 허브 목록에도 node_count 실값 (노드는 등록 전에도 리포트한다)."""
    from uuid import uuid4 as _uuid4

    repo = PostgresHubRepository(sessionmaker(engine))
    unreg_hub_id = _uuid4()
    unreg_node_id = _uuid4()
    with engine.begin() as conn:
        seed_devices(
            conn,
            (f"IT:U:{str(unreg_hub_id)[-6:]}", "HUB"),
            (f"IT:UN:{str(unreg_node_id)[-6:]}", "SENSOR_NODE"),
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, null, 'IT 미등록 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(unreg_hub_id), "mac": f"IT:U:{str(unreg_hub_id)[-6:]}"},
        )
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {
                "id": str(unreg_node_id),
                "hub_id": str(unreg_hub_id),
                "mac": f"IT:UN:{str(unreg_node_id)[-6:]}",
            },
        )

    try:
        hubs = repo.find_all(store_id=None)
    finally:
        with engine.begin() as conn:
            conn.execute(text("delete from nodes where id = :id"), {"id": str(unreg_node_id)})
            conn.execute(text("delete from hubs where id = :id"), {"id": str(unreg_hub_id)})

    hub = next(h for h in hubs if h.id == unreg_hub_id)
    assert hub.node_count == 1


# ---------------------------------------------------------------------------
# Hub — U 슬롯과 원자 `release` (그물 3종 중 복원 충실도·락 행동)
# ---------------------------------------------------------------------------


def _stored_hub_row(engine, hub_id: UUID) -> dict:
    """`hubs` 한 행을 어댑터를 안 거치고 통째로 읽는다.

    `select *` 라 컬럼을 손으로 나열하지 않는다 — 마이그레이션이 컬럼을 더하면 그 컬럼도
    자동으로 비교 대상에 들어온다(손으로 적은 목록은 새 컬럼을 영원히 못 본다).
    """
    with engine.connect() as conn:
        row = conn.execute(text("select * from hubs where id = :id"), {"id": str(hub_id)}).mappings().one()
    return dict(row)


def test_hub_update_restores_the_locked_row_verbatim(engine):
    """U 슬롯 (2)단계 — 복원이 **DB 저장값 그대로**인지 행동으로 잰다.

    허브는 이 함정의 원본이다. 어댑터의 행→엔티티 변환이 표시용 `effective_status` 를
    `status` 자리에 구우면, U 의 통짜 UPDATE 가 그 표시값을 **DB 에 굳힌다**. 설계문서
    §H 가 Hub/Node 의 U 를 오늘까지 막아둔 이유가 그것이고, P1-c 가 복원(`to_hub`)과
    표시(`to_displayed_hub`)를 가르면서 풀렸다.

    잡는 방식: `status='ONLINE'` 인데 마지막 수신이 임계(900초)를 한참 넘긴 행을 심는다.
    이 조합에서 표시 판정은 `OFFLINE` 이라 두 갈래의 답이 **갈린다**. 아무것도 안 바꾸는
    mutate 로 U 를 한 바퀴 돌렸을 때 행이 한 컬럼도 안 움직이면 복원이 저장값 그대로였다는
    뜻이다. 복원이 표시 갈래로 되돌아가면 `status` 가 `OFFLINE` 로 굳으며 즉시 빨개진다.

    `updated_at` 만 비교에서 뺀다 — 그 컬럼은 엔티티 값이 아니라 어댑터가 찍는 DB 시계라
    (`hubs.updated_at` 이 하트비트와 같은 시계여야 한다, 어댑터 (4) 주석) 무변경 mutate
    로도 앞으로 간다. 빼는 대신 **실제로 앞으로 갔는지**를 아래에서 따로 단언한다 —
    그냥 빼기만 하면 그 컬럼이 어느 시계인지가 다시 검사 밖으로 나간다.
    """
    repo = PostgresHubRepository(sessionmaker(engine))
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                update hubs
                   set status = 'ONLINE',
                       ip_address = '10.0.0.9',
                       last_seen_at = now() - interval '2000 seconds'
                 where id = :id
                """
            ),
            {"id": str(HUB_ID)},
        )
    before = _stored_hub_row(engine, HUB_ID)
    # 전제 확인 — 표시 갈래라면 여기서 OFFLINE 이 나온다(두 갈래의 답이 갈리는 행이다).
    assert before["status"] == "ONLINE"

    updated = repo.update(store_id=STORE_ID, hub_id=HUB_ID, mutate=lambda hub: None)

    after = _stored_hub_row(engine, HUB_ID)
    assert {k: v for k, v in after.items() if k != "updated_at"} == {
        k: v for k, v in before.items() if k != "updated_at"
    }
    # `updated_at` 은 DB 시계다 — 엔티티가 들고 온 값이 아니라 이 트랜잭션의 now() 다.
    assert after["updated_at"] > before["updated_at"]
    assert updated.updated_at == after["updated_at"]
    # 반환 엔티티도 저장값을 들고 나온다(표시 강하가 응답에서만 일어나는 경우 차단).
    assert updated.status is DeviceStatus.ONLINE
    assert updated.ip_address == "10.0.0.9"


def test_hub_update_wrong_store_scope_raises_404_and_touches_nothing(engine):
    """경계 술어가 잠그는 SELECT 안에 있다 — 타 매장 갱신은 404 이고 행은 안 움직인다."""
    repo = PostgresHubRepository(sessionmaker(engine))
    before = _stored_hub_row(engine, HUB_ID)

    with pytest.raises(AppException) as exc:
        repo.update(
            store_id=uuid4(),
            hub_id=HUB_ID,
            mutate=lambda hub: hub.rename("남의 매장이 바꾼 이름", now=datetime.now(timezone.utc)),
        )

    assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
    assert _stored_hub_row(engine, HUB_ID) == before


def test_hub_update_assignment_arm_locks_the_unassigned_row(engine):
    """U 의 `store_id=None` arm — "미등록인 것만 등록한다"가 락 술어로 들어갔다.

    등록 뒤 같은 호출을 반복하면 그 술어가 0행이 되어 404 다. 전에는 매장 술어가 없는
    `update_hub_store` 라 이미 등록된 허브도 조용히 덮어썼다(rowcount 미검사).
    """
    repo = PostgresHubRepository(sessionmaker(engine))
    unreg_hub_id = uuid4()
    with engine.begin() as conn:
        seed_devices(conn, (f"IT:R:{str(unreg_hub_id)[-6:]}", "HUB"))
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, null, :mac, :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(unreg_hub_id), "mac": f"IT:R:{str(unreg_hub_id)[-6:]}"},
        )

    try:
        now = datetime.now(timezone.utc)
        registered = repo.update(
            store_id=None,
            hub_id=unreg_hub_id,
            mutate=lambda hub: hub.assign_to_store(STORE_ID, name="등록된 허브", now=now),
        )
        assert registered.store_id == STORE_ID
        assert registered.name == "등록된 허브"
        # 소속과 이름이 **한 트랜잭션**으로 갔다 — 전에는 두 문장·두 트랜잭션이었다.
        stored = _stored_hub_row(engine, unreg_hub_id)
        assert stored["store_id"] == STORE_ID
        assert stored["name"] == "등록된 허브"

        with pytest.raises(AppException) as exc:
            repo.update(
                store_id=None,
                hub_id=unreg_hub_id,
                mutate=lambda hub: hub.assign_to_store(uuid4(), name="두 번째 매장", now=now),
            )
        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
    finally:
        with engine.begin() as conn:
            conn.execute(text("delete from hubs where id = :id"), {"id": str(unreg_hub_id)})


def test_find_by_mac_address_returns_the_hub(engine):
    """`find_by` — `uq_hubs_mac_address` 가 단건을 보장하는 자연키 조회."""
    repo = PostgresHubRepository(sessionmaker(engine))

    hub = repo.find_by(mac_address=f"IT:{str(HUB_ID)[-8:]}")

    assert hub is not None
    assert hub.id == HUB_ID
    assert repo.find_by(mac_address="없는:맥:주소") is None


def test_concurrent_hub_updates_do_not_lose_each_others_writes(engine):
    """U 슬롯의 존재 이유 — read-modify-write 를 원자로 만든다(lost update 재현 방지).

    (1)의 `SELECT … FOR UPDATE` 를 SQL 문자열로 어서션하면 "왜 락을 거는지"가 기록되지
    않는다 — 구현을 다른 형태로 재구성하면 지켰는데 빨개지거나, 안 지켰는데 통과한다.
    그래서 락의 **결과**를 잰다.

    두 스레드가 서로 **다른 필드 집합**을 만진다(이름 / 수신 표시). FOR UPDATE 가 있으면
    뒤 스레드가 앞 스레드의 커밋 결과를 읽고 그 위에 자기 것을 얹으므로 둘 다 남는다.
    없으면 둘 다 옛 행을 읽고 각자 통짜로 되쓰므로 나중 커밋이 상대 필드를 되돌린다.

    배리어는 콜백 안이 아니라 `update()` **호출 직전**에 있다 — 콜백 안에 두면 락에 막힌
    스레드가 배리어에 영영 도달하지 못해 교착한다.
    """
    _HOLD = 0.5

    repo = PostgresHubRepository(sessionmaker(engine))
    with engine.begin() as conn:
        conn.execute(
            text("update hubs set status = 'OFFLINE', last_seen_at = null where id = :id"),
            {"id": str(HUB_ID)},
        )
    start = threading.Barrier(2)
    failures: list[BaseException] = []

    def _worker(apply):
        def _mutate(hub):
            time.sleep(_HOLD)  # (2) 복원 ~ (4) UPDATE 사이를 벌려 경합 창을 연다
            apply(hub)

        def _run():
            try:
                start.wait(timeout=10)
                repo.update(store_id=STORE_ID, hub_id=HUB_ID, mutate=_mutate)
            except BaseException as exc:  # noqa: BLE001 — 스레드에서 삼키면 초록으로 위장된다
                failures.append(exc)

        return threading.Thread(target=_run)

    threads = [
        _worker(lambda h: h.rename("HUB-X", now=datetime.now(timezone.utc))),
        _worker(lambda h: h.mark_seen(now=datetime.now(timezone.utc))),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "PATCH 스레드가 안 끝났다 — 락 대기가 풀리지 않았을 수 있다"

    assert failures == []
    persisted = repo.find(store_id=STORE_ID, hub_id=HUB_ID)
    assert persisted.name == "HUB-X", "동시 갱신이 이름을 유실했다(lost update)"
    assert persisted.status is DeviceStatus.ONLINE, "동시 갱신이 수신 표시를 유실했다(lost update)"
    assert persisted.last_seen_at is not None


def _pair_nodes_to_a_new_aircon(engine, aircon_repo) -> tuple[UUID, UUID, UUID]:
    """허브 아래 노드 둘을 새 에어컨에 물리고, 안 물린 노드 하나를 더 만든다.

    Returns: (aircon_id, ir_node_id, unpaired_node_id)
    """
    aircon_id = _create_aircon(aircon_repo)
    ir_node_id, unpaired_node_id = uuid4(), uuid4()
    with engine.begin() as conn:
        for node_id, node_type in ((ir_node_id, "IR_NODE"), (unpaired_node_id, "SENSOR_NODE")):
            seed_devices(conn, (f"IT:RL:{str(node_id)[-6:]}", node_type))
            conn.execute(
                text(
                    """
                    insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                    values (:id, null, :hub_id, :mac, :node_type, '1.0.0', 'ONLINE')
                    """
                ),
                {
                    "id": str(node_id),
                    "hub_id": str(HUB_ID),
                    "mac": f"IT:RL:{str(node_id)[-6:]}",
                    "node_type": node_type,
                },
            )
        # 시드 SENSOR_NODE 와 새 IR_NODE 둘만 페어링한다 — 셋째는 안 물린 채로 둔다.
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id in (:a, :b)"),
            {"aircon_id": str(aircon_id), "a": str(SENSOR_NODE_ID), "b": str(ir_node_id)},
        )
    return aircon_id, ir_node_id, unpaired_node_id


def _paired_node_ids(engine) -> set[UUID]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("select id from nodes where hub_id = :hub_id and aircon_id is not null"),
            {"hub_id": str(HUB_ID)},
        ).scalars()
        return {UUID(str(r)) for r in rows}


def _unassigning_hub_service(engine) -> HubService:
    """해제 조율을 **실물 배선 그대로** 세운다 — 실 저장소 둘 + 실 UnitOfWork.

    한때 이 조율은 원자 `HubRepository.release` 안이었다. 지금은 `HubService.unassign`
    가 `UnitOfWork` 블록에서 U 와 `unpair_all` 을 부르므로, "한 트랜잭션인가"를 재려면
    저장소 하나가 아니라 그 조율을 태워야 한다. `device_queries`·`store_queries` 는
    해제 경로가 안 쓰므로 `None` 이다 — 쓰기 시작하면 여기서 AttributeError 로 터진다.
    """
    session_factory = sessionmaker(engine)
    return HubService(
        hub_repository=PostgresHubRepository(session_factory),
        node_repository=PostgresNodeRepository(session_factory),
        device_queries=None,
        store_queries=None,
        unit_of_work=SqlAlchemyUnitOfWork(session_factory),
    )


def test_unassign_returns_only_the_nodes_it_actually_unpaired(engine):
    """`unpair_all` 의 반환 rowcount 가 그대로 HTTP 본문의 `unpaired_nodes` 다.

    `aircon_id IS NOT NULL` 술어가 빠지면 이미 풀려 있던 노드까지 세어 응답 숫자가
    조용히 틀려진다(허브에 노드 3개, 물린 것은 2개인 배치가 그 차이를 낸다).
    """
    hub_repo = PostgresHubRepository(sessionmaker(engine))
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    _pair_nodes_to_a_new_aircon(engine, aircon_repo)
    assert len(_paired_node_ids(engine)) == 2

    unassigned = _unassigning_hub_service(engine).unassign(HUB_ID, STORE_ID, now=datetime.now(timezone.utc))

    assert unassigned.unpaired_nodes == 2, "허브의 전체 노드 수(3)가 아니라 실제로 푼 수(2)여야 한다"
    assert unassigned.hub_mac == _stored_hub_row(engine, HUB_ID)["mac_address"]
    assert _paired_node_ids(engine) == set()
    # 같은 트랜잭션에서 허브도 미등록 풀로 돌아갔다.
    assert _stored_hub_row(engine, HUB_ID)["store_id"] is None
    assert hub_repo.find(store_id=STORE_ID, hub_id=HUB_ID) is None
    assert [h.id for h in hub_repo.find_all(store_id=None) if h.id == HUB_ID] == [HUB_ID]


def test_unassign_of_another_store_is_not_found_and_touches_nothing(engine):
    """경계 술어가 U 의 잠그는 SELECT 안에 있다 — 타 매장 해제는 노드를 **한 개도** 안 푼다.

    U 가 먼저 터지므로 `unpair_all`(매장 경계가 없는 문장)은 아예 발행되지 않는다.
    순서가 뒤집히면 남의 매장 허브의 노드가 먼저 풀린 뒤 404 가 나간다 — 그 사고를
    재는 것이 아래 두 단언이다.
    """
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    _pair_nodes_to_a_new_aircon(engine, aircon_repo)
    before_paired = _paired_node_ids(engine)

    with pytest.raises(AppException) as exc:
        _unassigning_hub_service(engine).unassign(HUB_ID, uuid4(), now=datetime.now(timezone.utc))

    assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
    assert _paired_node_ids(engine) == before_paired
    assert _stored_hub_row(engine, HUB_ID)["store_id"] == STORE_ID


def test_unassign_rolls_back_the_hub_when_unpairing_fails(engine):
    """**한 트랜잭션인가**를 결과로 잰다 — 뒤 문장이 터지면 앞 문장도 남지 않는다.

    U 와 `unpair_all` 이 각자 커밋하면(= `UnitOfWork` 블록이 사라지면) 허브만 미등록으로
    떨어지고 자식 노드는 옛 매장 에어컨을 계속 가리킨다 — 조회가 hubs 를 조인하므로
    화면에는 안 보이는 바로 그 행이다. 여기서는 `unpair_all` 을 터뜨려 그 상태를 만든다.
    """
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    _pair_nodes_to_a_new_aircon(engine, aircon_repo)
    before_paired = _paired_node_ids(engine)
    service = _unassigning_hub_service(engine)

    def _boom(*, hub_id):
        raise RuntimeError("자식 해제가 실패했다")

    service.node_repository.unpair_all = _boom

    with pytest.raises(RuntimeError):
        service.unassign(HUB_ID, STORE_ID, now=datetime.now(timezone.utc))

    assert _stored_hub_row(engine, HUB_ID)["store_id"] == STORE_ID, (
        "자식 해제가 실패했는데 허브 소속 해제가 커밋됐다 — 두 문장이 다른 트랜잭션이다"
    )
    assert _paired_node_ids(engine) == before_paired


def test_announce_waits_for_the_hub_row_locked_by_unassign(engine):
    """통짜 UPDATE 가 하트비트를 되감지 않는 근거 — **막힌다**를 실물로 잰다.

    해제가 U 슬롯을 타면서 되쓰기가 두 컬럼에서 아홉 컬럼으로 넓어졌다. 그 사이
    하트비트(`announce`)가 `status`·`last_seen_at` 을 바꾸면 U 가 (2)에서 읽은 옛 값으로
    **되감는** 모양이다. 그것이 안 일어나는 이유는 U 의 `SELECT … FOR UPDATE` 가 그 행을
    잡고 있는 동안 `INSERT … ON CONFLICT DO UPDATE` 가 충돌 행의 락을 기다리기 때문이다.

    재는 방식(SQL 문자열이 아니라 **시간**):
      스레드 A  hubs 행을 `FOR UPDATE` 로 잡고 `_HOLD` 만큼 커밋을 늦춘다.
      스레드 B  A 가 락을 쥔 것을 확인한 뒤 `announce` 를 부른다.
        막힌다  → B 의 소요가 `_HOLD` 에 가깝다
        안 막힌다 → B 가 즉시 끝나고, 그 값은 A 의 통짜 UPDATE 에 덮인다
    """
    _HOLD = 0.5

    hub_repo = PostgresHubRepository(sessionmaker(engine))
    held = threading.Event()
    failures: list[BaseException] = []
    elapsed: dict[str, float] = {}

    def _hold_the_hub_row():
        try:
            with engine.connect() as conn:
                with conn.begin():
                    conn.execute(
                        text("select id from hubs where id = :id for update"),
                        {"id": str(HUB_ID)},
                    )
                    held.set()
                    time.sleep(_HOLD)
        except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
            failures.append(exc)
            held.set()

    holder = threading.Thread(target=_hold_the_hub_row)
    holder.start()
    try:
        assert held.wait(timeout=10), "A 가 hubs 행을 못 잡았다"
        stored = _stored_hub_row(engine, HUB_ID)
        started = time.monotonic()
        hub_repo.announce(
            Hub(
                id=stored["id"],
                name=stored["name"],
                mac_address=stored["mac_address"],
                firmware_version="1.0.1",
                status=DeviceStatus.ONLINE,
                last_seen_at=datetime.now(timezone.utc),
                created_at=stored["created_at"],
                updated_at=datetime.now(timezone.utc),
            )
        )
        elapsed["announce"] = time.monotonic() - started
    finally:
        holder.join(timeout=10)

    assert failures == [], f"락을 쥔 스레드가 터졌다: {failures}"
    assert elapsed["announce"] >= _HOLD * 0.6, (
        "하트비트가 `FOR UPDATE` 로 잡힌 허브 행을 기다리지 않았다 — 그러면 해제의 통짜 "
        f"UPDATE 가 그 값을 되감을 수 있다(소요 {elapsed['announce']:.3f}s)"
    )


# ---------------------------------------------------------------------------
# Node — U 슬롯과 원자 `claim_slot` (그물 3종 중 복원 충실도·락 행동)
# ---------------------------------------------------------------------------


def _stored_node_row(engine, node_id: UUID) -> dict:
    """`nodes` 한 행을 어댑터를 안 거치고 통째로 읽는다.

    `select *` 라 컬럼을 손으로 나열하지 않는다 — 마이그레이션이 컬럼을 더하면 그 컬럼도
    자동으로 비교 대상에 들어온다(손으로 적은 목록은 새 컬럼을 영원히 못 본다).
    """
    with engine.connect() as conn:
        row = conn.execute(text("select * from nodes where id = :id"), {"id": str(node_id)}).mappings().one()
    return dict(row)


def _node_repo(engine) -> "PostgresNodeRepository":
    return PostgresNodeRepository(sessionmaker(engine))


def test_node_update_restores_the_locked_row_verbatim(engine):
    """U 슬롯 (2)단계 — 복원이 **DB 저장값 그대로**인지 행동으로 잰다.

    노드는 이 함정이 가장 비싼 자리다. 어댑터의 행→엔티티 변환이 표시용
    `effective_status` 를 `status` 자리에 구우면 U 의 통짜 UPDATE 가 그 표시값을 DB 에
    굳히고, 굳은 `OFFLINE` 은 `uq_nodes_active_aircon_type`(술어 `status in
    ('ONLINE','PROVISIONING')`)에서 **빠져** 같은 슬롯에 노드 둘이 저장된다. 설계문서 §H 가
    Node 의 U 를 오늘까지 막아둔 이유가 그것이고, P1-c 가 복원(`to_node`)과 표시
    (`to_displayed_node`)를 가르면서 풀렸다.

    잡는 방식: `status='ONLINE'` 인데 마지막 수신이 임계(90초)를 한참 넘긴 행을 심는다.
    이 조합에서 표시 판정은 `OFFLINE` 이라 두 갈래의 답이 **갈린다**. 아무것도 안 바꾸는
    mutate 로 U 를 한 바퀴 돌렸을 때 행이 한 컬럼도 안 움직이면 복원이 저장값 그대로였다는
    뜻이다.

    `updated_at` 만 비교에서 뺀다 — 그 컬럼은 엔티티 값이 아니라 어댑터가 찍는 DB 시계라
    (리포트 경로 `announce` 와 같은 시계여야 한다) 무변경 mutate 로도 앞으로 간다. 빼는
    대신 **실제로 앞으로 갔는지**를 아래에서 따로 단언한다.
    """
    repo = _node_repo(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                update nodes
                   set status = 'ONLINE',
                       install_note = 'DB-NOTE',
                       setpoint_offset = -1.5,
                       last_seen_at = now() - interval '600 seconds'
                 where id = :id
                """
            ),
            {"id": str(SENSOR_NODE_ID)},
        )
    before = _stored_node_row(engine, SENSOR_NODE_ID)
    # 전제 확인 — 표시 갈래라면 여기서 OFFLINE 이 나온다(두 갈래의 답이 갈리는 행이다).
    assert before["status"] == "ONLINE"

    updated = repo.update(SENSOR_NODE_ID, lambda node: None)

    after = _stored_node_row(engine, SENSOR_NODE_ID)
    assert {k: v for k, v in after.items() if k != "updated_at"} == {
        k: v for k, v in before.items() if k != "updated_at"
    }
    assert after["updated_at"] > before["updated_at"]
    assert updated.updated_at == after["updated_at"]
    # 반환 엔티티도 저장값을 들고 나온다(표시 강하가 응답에서만 일어나는 경우 차단).
    assert updated.status is DeviceStatus.ONLINE
    assert updated.install_note == "DB-NOTE"
    assert updated.setpoint_offset == -1.5


def test_node_update_of_a_missing_row_raises_404(engine):
    """구 `update_node_aircon` 의 **0행 무음**이 여기서 끝났다 — 부재는 이제 404 다.

    전에는 rowcount 를 안 봐서 없는 노드를 해제해도 조용히 200 이었다. 그 계약을 지키던
    것은 호출자의 선조회(`find_node`)였고, 그 선조회와 UPDATE 사이가 창이었다.
    """
    repo = _node_repo(engine)

    with pytest.raises(AppException) as exc:
        repo.update(uuid4(), lambda node: node.unpair(now=datetime.now(timezone.utc)))

    assert exc.value.error_code is DeviceErrorCode.NODE_NOT_FOUND


def test_node_update_rolls_back_when_the_callback_raises(engine):
    """콜백이 도메인 예외를 내면 UPDATE 가 발행되지 않는다 — 해제의 소속 판정이 이 자리다."""
    repo = _node_repo(engine)
    before = _stored_node_row(engine, SENSOR_NODE_ID)

    def _boom(node):
        node.unpair(now=datetime.now(timezone.utc))
        raise AppException(DeviceErrorCode.NODE_NOT_FOUND)

    with pytest.raises(AppException):
        repo.update(SENSOR_NODE_ID, _boom)

    assert _stored_node_row(engine, SENSOR_NODE_ID) == before


def test_concurrent_node_updates_do_not_lose_each_others_writes(engine):
    """U 슬롯의 존재 이유 — read-modify-write 를 원자로 만든다(lost update 재현 방지).

    (1)의 `SELECT … FOR UPDATE` 를 SQL 문자열로 어서션하면 "왜 락을 거는지"가 기록되지
    않는다 — 구현을 다른 형태로 재구성하면 지켰는데 빨개지거나, 안 지켰는데 통과한다.
    그래서 락의 **결과**를 잰다.

    두 스레드가 서로 다른 필드 집합을 만진다(짝 해제 / 수신 표시). FOR UPDATE 가 있으면
    뒤 스레드가 앞 스레드의 커밋 결과를 읽고 그 위에 자기 것을 얹으므로 둘 다 남는다.
    없으면 둘 다 옛 행을 읽고 각자 통짜로 되쓰므로 나중 커밋이 상대 필드를 되돌린다.

    배리어는 콜백 안이 아니라 `update()` **호출 직전**에 있다 — 콜백 안에 두면 락에 막힌
    스레드가 배리어에 영영 도달하지 못해 교착한다.
    """
    _HOLD = 0.5

    repo = _node_repo(engine)
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(aircon_repo)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                update nodes set aircon_id = :aircon_id, status = 'OFFLINE', last_seen_at = null
                 where id = :id
                """
            ),
            {"aircon_id": str(aircon_id), "id": str(SENSOR_NODE_ID)},
        )
    start = threading.Barrier(2)
    failures: list[BaseException] = []

    def _worker(apply):
        def _mutate(node):
            time.sleep(_HOLD)  # (2) 복원 ~ (4) UPDATE 사이를 벌려 경합 창을 연다
            apply(node)

        def _run():
            try:
                start.wait(timeout=10)
                repo.update(SENSOR_NODE_ID, _mutate)
            except BaseException as exc:  # noqa: BLE001 — 스레드에서 삼키면 초록으로 위장된다
                failures.append(exc)

        return threading.Thread(target=_run)

    threads = [
        _worker(lambda n: n.unpair(now=datetime.now(timezone.utc))),
        _worker(lambda n: n.mark_seen(now=datetime.now(timezone.utc))),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "PATCH 스레드가 안 끝났다 — 락 대기가 풀리지 않았을 수 있다"

    assert failures == []
    persisted = repo.find(SENSOR_NODE_ID)
    assert persisted.aircon_id is None, "동시 갱신이 짝 해제를 유실했다(lost update)"
    assert persisted.status is DeviceStatus.ONLINE, "동시 갱신이 수신 표시를 유실했다(lost update)"
    assert persisted.last_seen_at is not None


def test_find_all_arms_and_find_by_mac(engine):
    """R 슬롯 셋 — 미배정 풀(`aircon_id=None`), 에어컨별(`aircon_id=UUID`), MAC 자연키.

    NOTE `aircon_id` 를 **생략하면 매장 전체**다(2026-08-01). 전에는 생략이 곧 `IS NULL`
    (미배정 풀)이었다 — 그래서 아래 미배정 단언은 `aircon_id=None` 을 명시한다.
    """
    repo = _node_repo(engine)
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(aircon_repo)
    mac = f"IT:{str(SENSOR_NODE_ID)[-8:]}"

    # 미배정 상태
    assert [n.id for n in repo.find_all(store_id=STORE_ID, aircon_id=None)] == [SENSOR_NODE_ID]
    assert repo.find_all(store_id=STORE_ID, aircon_id=aircon_id) == []
    # 타 매장 경계로는 안 보인다(hubs 조인 한 번이 그 경계다).
    assert repo.find_all(store_id=uuid4()) == []

    repo.claim_slot(aircon_id=aircon_id, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))

    assert repo.find_all(store_id=STORE_ID, aircon_id=None) == []
    assert [n.id for n in repo.find_all(store_id=STORE_ID, aircon_id=aircon_id)] == [SENSOR_NODE_ID]
    found = repo.find_by(mac_address=mac)
    assert found is not None and found.id == SENSOR_NODE_ID
    assert repo.find_by(mac_address="없는:맥:주소") is None


def test_find_all_unset_is_no_predicate_and_none_is_sql_null(engine):
    """실 SQL 로 두 어휘를 고정한다 — `UNSET`(생략) = 전체, `None` = `aircon_id IS NULL`.

    이 판(2026-08-01)의 **유일한 의미 변경**이 여기다. 파이썬 시그니처만 재는 래칫은
    "기본값이 UNSET 이다"까지만 말하고 그 UNSET 이 실제로 술어를 안 거는지는 못 본다 —
    어댑터가 `if aircon_id is not UNSET` 을 빠뜨려도 시그니처는 그대로다.
    """
    repo = _node_repo(engine)
    aircon_id = _create_aircon(PostgresAirconRepository(sessionmaker(engine)))
    paired_id = uuid4()
    paired_mac = f"IT:IR:{str(paired_id)[-6:]}"
    with engine.begin() as conn:
        seed_devices(conn, (paired_mac, "IR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, :aircon_id, :hub_id, :mac, 'IR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {
                "id": str(paired_id),
                "aircon_id": str(aircon_id),
                "hub_id": str(HUB_ID),
                "mac": paired_mac,
            },
        )

    # 생략(UNSET) — 술어가 없다. 미배정 노드와 물린 노드가 **둘 다** 나온다.
    assert {n.id for n in repo.find_all(store_id=STORE_ID)} == {SENSOR_NODE_ID, paired_id}
    # None — `aircon_id IS NULL`. 미배정만.
    assert [n.id for n in repo.find_all(store_id=STORE_ID, aircon_id=None)] == [SENSOR_NODE_ID]
    # UUID — 그 에어컨에 물린 것만.
    assert [n.id for n in repo.find_all(store_id=STORE_ID, aircon_id=aircon_id)] == [paired_id]


def test_find_all_opens_hub_and_node_type_axes(engine):
    """새로 연 두 축이 실제로 WHERE 에 들어가는지 — 근거 좌표는 포트 docstring 에 있다.

    경계(`store_id`)는 어느 축을 걸어도 함께 걸린다 — 필터는 경계를 넓히지 않는다.
    """
    repo = _node_repo(engine)
    ir_node_id = uuid4()
    with engine.begin() as conn:
        seed_devices(conn, (f"IT:IR:{str(ir_node_id)[-6:]}", "IR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'IR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(ir_node_id), "hub_id": str(HUB_ID), "mac": f"IT:IR:{str(ir_node_id)[-6:]}"},
        )

    assert {n.id for n in repo.find_all(store_id=STORE_ID, hub_id=HUB_ID)} == {SENSOR_NODE_ID, ir_node_id}
    assert repo.find_all(store_id=STORE_ID, hub_id=uuid4()) == []
    assert [n.id for n in repo.find_all(store_id=STORE_ID, node_type=NodeType.IR_NODE)] == [ir_node_id]
    assert [n.id for n in repo.find_all(store_id=STORE_ID, node_type=NodeType.SENSOR_NODE)] == [
        SENSOR_NODE_ID
    ]
    # 축을 겹쳐도 AND 다.
    assert repo.find_all(store_id=STORE_ID, hub_id=HUB_ID, node_type=NodeType.IR_NODE, aircon_id=None) == [
        n for n in repo.find_all(store_id=STORE_ID, node_type=NodeType.IR_NODE)
    ]
    # 경계는 필터가 못 넓힌다 — 타 매장 store_id 면 어떤 필터 조합도 0행이다.
    assert repo.find_all(store_id=uuid4(), hub_id=HUB_ID) == []


def test_claim_slot_evicts_the_previous_occupant(engine):
    """원자 `claim_slot` — 구 `unpair_slot`(조회 → 해제)과 점유가 한 트랜잭션이다.

    갈려 있으면 그 사이에 낀 요청이 같은 슬롯을 채워 `uq_nodes_active_aircon_type` 이
    걸린다(구 어댑터 주석이 인정한 TOCTOU). 재는 것은 결과다: 선점자는 풀리고 새 노드가
    저장된다. 슬롯 타입은 요청이 아니라 **잠근 노드 자신**이 정한다.
    """
    repo = _node_repo(engine)
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(aircon_repo)
    newcomer_id = uuid4()
    newcomer_mac = f"IT:CS:{str(newcomer_id)[-6:]}"
    with engine.begin() as conn:
        seed_devices(conn, (newcomer_mac, "SENSOR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(newcomer_id), "hub_id": str(HUB_ID), "mac": newcomer_mac},
        )

    repo.claim_slot(aircon_id=aircon_id, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))
    claimed = repo.claim_slot(aircon_id=aircon_id, node_id=newcomer_id, now=datetime.now(timezone.utc))

    assert claimed.id == newcomer_id
    assert claimed.aircon_id == aircon_id
    # 반환은 저장값 그대로다(표시 판정 없음).
    assert claimed.status is DeviceStatus.ONLINE
    assert _stored_node_row(engine, SENSOR_NODE_ID)["aircon_id"] is None
    assert _stored_node_row(engine, newcomer_id)["aircon_id"] == aircon_id
    # 같은 에어컨으로의 재페어링은 멱등이다 — 자기 자신을 풀었다 다시 물지 않는다.
    again = repo.claim_slot(aircon_id=aircon_id, node_id=newcomer_id, now=datetime.now(timezone.utc))
    assert again.aircon_id == aircon_id


def test_claim_slot_refuses_a_node_paired_elsewhere_after_validation(engine):
    """이 판이 닫은 결함 — 페어링 축의 TOCTOU.

    매장 축(`hubs.store_id`)은 2026-07-31 에 닫혔는데 같은 모양의 창이 페어링 축에
    그대로 남아 있었다. (1)의 락은 `of=hubs` 라 **노드 행을 안 잡고**, 점유는
    `UPDATE … SET aircon_id=:a` 한 문장이라 그 사이 바뀐 값을 안 보고 덮어썼다:

        ① 검증 통과 (`validate_for_pairing` — 노드 N 은 아직 미배정)
        ② 다른 요청이 N 을 에어컨 B 에 물린다
        ③ 뒤늦은 페어링 쓰기 → 전에는 **성공**했고 B 매핑이 조용히 A 로 바뀌었다
           (`Node.pair_with` 의 `NODE_ALREADY_PAIRED` 는 아무 데서도 안 걸렸다)

    지금은 ③ 이 그 행을 `FOR UPDATE` 로 잡고 엔티티에 물으므로 거절이다. 그리고 ②의
    매핑은 **그대로 남는다** — 거절이 아무것도 안 바꾼다는 것이 이 테스트의 두 번째 축이다.
    """
    node_repo = _node_repo(engine)
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_a = _create_aircon(aircon_repo)
    aircon_b = _create_aircon(aircon_repo)

    # ① 검증 시점에는 미배정이다.
    assert _stored_node_row(engine, SENSOR_NODE_ID)["aircon_id"] is None
    # ② 다른 요청이 먼저 물린다(같은 매장의 다른 에어컨).
    node_repo.claim_slot(aircon_id=aircon_b, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))

    # ③ 뒤늦은 페어링 쓰기.
    with pytest.raises(AppException) as exc:
        node_repo.claim_slot(aircon_id=aircon_a, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))

    assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_PAIRED
    assert _stored_node_row(engine, SENSOR_NODE_ID)["aircon_id"] == aircon_b, (
        "이미 다른 에어컨에 물린 노드를 뒤늦은 쓰기가 덮어썼다"
    )


def test_claim_slot_rolls_back_the_eviction_when_the_entity_refuses(engine):
    """거절이 **선점자 축출까지** 되돌린다 — 축출과 판정이 한 트랜잭션이라는 뜻이다.

    갈려 있으면 거절된 요청이 남의 슬롯만 비워 놓고 나간다(에어컨 A 의 센서 슬롯이
    아무 이유 없이 빈다). 그 상태는 응답이 4xx 라 아무도 안 본다.
    """
    node_repo = _node_repo(engine)
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_a = _create_aircon(aircon_repo)
    aircon_b = _create_aircon(aircon_repo)
    newcomer_id = uuid4()
    with engine.begin() as conn:
        seed_devices(conn, (f"IT:TO:{str(newcomer_id)[-6:]}", "SENSOR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type,
                                   firmware_version, status)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(newcomer_id), "hub_id": str(HUB_ID), "mac": f"IT:TO:{str(newcomer_id)[-6:]}"},
        )
    # 선점자: 시드 센서 노드가 A 를 잡는다. 신참은 B 에 물려 있다.
    node_repo.claim_slot(aircon_id=aircon_a, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))
    node_repo.claim_slot(aircon_id=aircon_b, node_id=newcomer_id, now=datetime.now(timezone.utc))

    # 신참이 A 를 노린다 → 축출은 발행되지만 판정이 거절한다.
    with pytest.raises(AppException) as exc:
        node_repo.claim_slot(aircon_id=aircon_a, node_id=newcomer_id, now=datetime.now(timezone.utc))

    assert exc.value.error_code is DeviceErrorCode.NODE_ALREADY_PAIRED
    assert _stored_node_row(engine, SENSOR_NODE_ID)["aircon_id"] == aircon_a, (
        "거절된 요청이 선점자를 풀어 놓고 나갔다 — 축출과 판정이 다른 트랜잭션이다"
    )
    assert _stored_node_row(engine, newcomer_id)["aircon_id"] == aircon_b


def test_claim_slot_refuses_when_the_aircon_is_gone(engine):
    """없는 에어컨은 경계 술어의 스칼라 서브쿼리가 NULL 이 되어 아무 행에도 안 맞는다."""
    repo = _node_repo(engine)

    with pytest.raises(AppException) as exc:
        repo.claim_slot(aircon_id=uuid4(), node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))

    assert exc.value.error_code is DeviceErrorCode.NODE_NOT_IN_STORE
    assert _stored_node_row(engine, SENSOR_NODE_ID)["aircon_id"] is None


def test_claim_slot_refuses_a_node_whose_hub_already_left_the_store(engine):
    """S4 적대검수가 넘긴 숙제 — 페어링 쓰기에 경계 술어가 없던 자리.

    설계문서·포트 docstring 이 적어 둔 사고 순서를 그대로 재현한다:

        ① 페어링 검증 통과 (노드 N · 허브 H · 에어컨 A, 모두 매장 S)
        ② 허브 해제(`HubService.unassign`) 커밋 → `hubs.store_id = NULL`
           (N 은 아직 안 물렸으니 `unpair_all` 의 `aircon_id IS NOT NULL` 술어에 안 걸려
            반환 수 0 이다 — 그 0 이 "아무 일도 안 일어났다"처럼 보이던 부분이다)
        ③ 뒤늦게 도착한 페어링 쓰기

    전에는 ③ 이 `UPDATE nodes SET aircon_id=:a WHERE nodes.id=:n` 뿐이라 **성공했고**,
    매장 없는 허브의 노드가 옛 매장 에어컨을 가리키는 행이 남았다(조회는 전부 hubs 를
    조인하므로 화면에는 안 보인다). 지금은 그 UPDATE 의 WHERE 에 hubs 조인 + 매장
    술어가 들어가 못 찾는 것이 곧 거절이다.
    """
    node_repo = _node_repo(engine)
    hub_repo = PostgresHubRepository(sessionmaker(engine))
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(aircon_repo)

    # ① 검증 시점에는 통과하는 배치다(허브가 그 에어컨의 매장 소속).
    assert hub_repo.find(store_id=STORE_ID, hub_id=HUB_ID) is not None
    # ② 해제가 먼저 커밋된다. 아직 안 물린 노드라 해제 수에 안 들어간다.
    unassign = _unassigning_hub_service(engine).unassign
    assert unassign(HUB_ID, STORE_ID, now=datetime.now(timezone.utc)).unpaired_nodes == 0

    # ③ 뒤늦은 페어링 쓰기.
    with pytest.raises(AppException) as exc:
        node_repo.claim_slot(aircon_id=aircon_id, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))

    assert exc.value.error_code is DeviceErrorCode.NODE_NOT_IN_STORE
    assert _stored_node_row(engine, SENSOR_NODE_ID)["aircon_id"] is None, (
        "매장에서 떨어진 허브의 노드가 옛 매장 에어컨을 가리키는 행이 생겼다"
    )


def test_claim_slot_that_wins_the_race_is_seen_by_the_following_unassign(engine):
    """반대 방향 — 페어링이 먼저 커밋되면 뒤이은 해제가 그 행까지 보고 푼다.

    술어만 있고 락이 없으면 이 방향은 맞는데 위 동시 실행 테스트가 깨진다. 두 방향을 다
    적어두는 이유는 "한 방향만 맞는 구현"이 조용히 통과하지 않게 하기 위해서다.
    """
    node_repo = _node_repo(engine)
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(aircon_repo)

    node_repo.claim_slot(aircon_id=aircon_id, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))

    unassign = _unassigning_hub_service(engine).unassign
    assert unassign(HUB_ID, STORE_ID, now=datetime.now(timezone.utc)).unpaired_nodes == 1
    assert _stored_node_row(engine, SENSOR_NODE_ID)["aircon_id"] is None


def test_claim_slot_waits_for_a_concurrent_release_and_then_refuses(engine):
    """술어만으로는 안 닫힌다 — hubs 행 락이 있어야 겹친 트랜잭션이 막힌다.

    위 순차 테스트는 **해제가 이미 커밋된 뒤**를 잰다. 진짜 창은 두 트랜잭션이 겹칠
    때다: 술어는 문장 시작 시점의 커밋된 값만 보므로, 락이 없으면 페어링이 옛 소속을
    읽고 통과한 뒤 해제 다음에 커밋된다 — 정확히 그 dangling 행이다.

    재현 방식(락의 SQL 문자열이 아니라 **결과**를 잰다):
      스레드 A  다른 세션에서 허브 해제의 hubs 쪽 문장을 손으로 편다 —
               hubs 행을 `FOR UPDATE` 로 잡고 `store_id=NULL` 로 바꾼 뒤 `_HOLD` 만큼
               커밋을 늦춘다. (`HubService.unassign` 는 안에서 멈출 훅이 없다.)
      스레드 B  A 가 락을 쥔 것을 확인한 뒤 `claim_slot` 을 부른다.

        락 있음 → B 가 `FOR SHARE` 에서 막혔다가 **갱신된 행**으로 술어를 재평가한다
                  (READ COMMITTED) → 0행 → NODE_NOT_IN_STORE
        락 없음 → B 가 옛 소속을 읽고 통과 → A 다음에 커밋 → dangling 행

    NOTE 배리어는 **락을 잡는 문장 바로 앞**에 둔다 — 트랜잭션 안에 두면 상대가 배리어에
       도달하지 못해 교착한다. A 가 실제로 락을 쥔 시점은 배리어가 아니라 `held`
       이벤트가 말한다.
    """
    _HOLD = 0.5

    node_repo = _node_repo(engine)
    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(aircon_repo)
    start = threading.Barrier(2)
    held = threading.Event()
    failures: list[BaseException] = []
    outcome: dict[str, object] = {}

    def _release_and_hold():
        try:
            with engine.connect() as conn:
                with conn.begin():
                    start.wait(timeout=10)  # 락을 잡는 문장 바로 앞
                    conn.execute(
                        text("select id from hubs where id = :id and store_id = :store_id for update"),
                        {"id": str(HUB_ID), "store_id": str(STORE_ID)},
                    )
                    conn.execute(
                        text("update hubs set store_id = null, updated_at = now() where id = :id"),
                        {"id": str(HUB_ID)},
                    )
                    held.set()  # hubs 행을 쥐었다
                    time.sleep(_HOLD)  # 커밋을 늦춰 경합 창을 연다
        except BaseException as exc:  # noqa: BLE001 — 스레드에서 삼키면 초록으로 위장된다
            failures.append(exc)
            held.set()

    def _claim():
        try:
            start.wait(timeout=10)
            assert held.wait(timeout=10), "해제 스레드가 락을 못 잡았다"
            node_repo.claim_slot(aircon_id=aircon_id, node_id=SENSOR_NODE_ID, now=datetime.now(timezone.utc))
            outcome["error"] = None
        except AppException as exc:
            outcome["error"] = exc.error_code
        except BaseException as exc:  # noqa: BLE001
            failures.append(exc)

    threads = [threading.Thread(target=_release_and_hold), threading.Thread(target=_claim)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "스레드가 안 끝났다 — 락 대기가 풀리지 않았을 수 있다"

    assert failures == [], f"경쟁이 예외로 샜다: {failures}"
    assert outcome["error"] is DeviceErrorCode.NODE_NOT_IN_STORE, (
        "겹친 해제를 못 보고 페어링이 통과했다 — hubs 행 락이 없으면 술어만으로는 안 닫힌다"
    )
    assert _stored_node_row(engine, SENSOR_NODE_ID)["aircon_id"] is None, (
        "매장에서 떨어진 허브의 노드가 옛 매장 에어컨을 가리키는 행이 생겼다"
    )
