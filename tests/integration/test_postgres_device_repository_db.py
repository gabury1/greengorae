"""기기 대장(`devices`) 저장소 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_device_repository_contract.py`)는 세션 대역이라 SQL
문자열과 시그니처만 본다 — 컬럼 타입·제약·FK·락처럼 **DB 를 만나야 드러나는 것**이 그
그물 밖이다. 이 파일이 그 자리를 맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 테이블에서만 재야 하는 것이 넷이다.

- **PK 가 자연키(text)다.** 값객체 → 저장 표기 → 값객체 왕복이 실제로 닫히는지.
- **시각 둘이 앱 시계다.** 컬럼에 `server_default now()` 가 붙어 있어서, C·U 가 엔티티
  값을 안 실으면 **DB 가 조용히 지금 시각으로 메운다** — 단위 테스트로는 안 보인다.
- **배치 줄이 대장을 참조한다.** 배치가 남은 물건의 D 는 FK 가 막는다(설계 결정 Q3 의
  "409" 가 저장소 아래에서 실제로 무엇으로 나타나는가).
- **R 이 주변 트랜잭션에 합류한다.** 그래서 `for_update=True` 가 실제로 잠근다 —
  이 어댑터만의 성질이라 시간으로 잰다(맨 아래).

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 저장소가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.mac_address import MacAddress

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 MAC 블록. `_cleanup` 의 DELETE 를 이 접두로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
MAC_PREFIX = "D0:CE:00:00:00:"
MAC_SENSOR = MacAddress(value=f"{MAC_PREFIX}01")
MAC_IR = MacAddress(value=f"{MAC_PREFIX}02")
MAC_HUB = MacAddress(value=f"{MAC_PREFIX}03")
MAC_LOCK = MacAddress(value=f"{MAC_PREFIX}04")
MAC_ABSENT = MacAddress(value=f"{MAC_PREFIX}FF")

HUB_ID = UUID("019700ff-0000-7000-8000-0000000000f1")
SERIAL_PREFIX = "D0CE-"

# 앱 시계가 실제로 저장되는지 보려면 **DB 시계와 확실히 다른 값**이어야 한다.
# `server_default now()` 가 메운 값과 우연히 같아 보이는 일이 없게 과거로 못박는다.
_CREATED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
_RETIRED = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc)


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL, required_tables={"devices": "마이그레이션 미적용"})
    _cleanup(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 배치 줄 → 대장 순서다(FK 방향이 그렇다). 앞선 실패가 남긴 잔재 위에서도 픽스처가
        # 서야 하므로 존재 여부를 안 묻고 지운다.
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        conn.execute(
            text("delete from devices where mac_address like :prefix"),
            {"prefix": f"{MAC_PREFIX}%"},
        )


def _repo(engine) -> PostgresDeviceRepository:
    return PostgresDeviceRepository(sessionmaker(engine))


def _device(mac: MacAddress, **overrides) -> Device:
    fields = {
        "mac_address": mac,
        "device_type": DeviceType.SENSOR_NODE,
        "created_at": _CREATED,
        "updated_at": _CREATED,
    }
    return Device(**{**fields, **overrides})


def _stored_row(engine, mac: MacAddress) -> dict:
    """`devices` 한 행을 어댑터를 안 거치고 통째로 읽는다.

    `select *` 라 컬럼을 손으로 나열하지 않는다 — 마이그레이션이 컬럼을 더하면 그 컬럼도
    자동으로 비교 대상에 들어온다(손으로 적은 목록은 새 컬럼을 영원히 못 본다).
    """
    with engine.connect() as conn:
        row = (
            conn.execute(text("select * from devices where mac_address = :mac"), {"mac": mac.value})
            .mappings()
            .one()
        )
    return dict(row)


# ---------------------------------------------------------------------------- #
# C · R                                                                          #
# ---------------------------------------------------------------------------- #


def test_create_then_find_round_trips_every_field(engine):
    """C 가 넣은 아홉 컬럼이 R 로 그대로 돌아온다 — 자연키·값객체 왕복이 닫히는가."""
    repo = _repo(engine)
    created = repo.create(
        _device(
            MAC_SENSOR,
            serial_no=f"{SERIAL_PREFIX}0001",
            model="TEMPIO-NODE-A",
            firmware_version="0.9.0",
            note="창고 3번 선반",
        )
    )

    found = repo.find(mac_address=MAC_SENSOR)
    assert found == created
    assert found.mac_address == MAC_SENSOR
    assert found.device_type is DeviceType.SENSOR_NODE
    assert found.serial_no == f"{SERIAL_PREFIX}0001"
    assert found.model == "TEMPIO-NODE-A"
    assert found.firmware_version == "0.9.0"
    assert found.note == "창고 3번 선반"
    assert found.retired_at is None


def test_create_stores_the_entity_clock_not_the_database_clock(engine):
    """시각 둘은 **엔티티 값**으로 저장된다 — `server_default now()` 가 안 이긴다.

    컬럼에 기본값이 붙어 있어 `.values()` 에서 시각을 빠뜨려도 INSERT 는 성공한다. 그때
    실패는 예외가 아니라 **조용히 지금 시각으로 채워진 행**이고, 그러면 clock 규약 §4 의
    판정 (c)("한 컬럼이 두 시계로 갈리지 않는다")가 무너진다. 여기서 재는 이유가 그것이다.
    """
    repo = _repo(engine)
    repo.create(_device(MAC_SENSOR))

    row = _stored_row(engine, MAC_SENSOR)
    assert row["created_at"] == _CREATED
    assert row["updated_at"] == _CREATED


def test_the_key_is_stored_canonically_even_when_the_caller_typed_it_loosely(engine):
    """토픽 표기(`d0ce...`)로 세워도 저장되는 것은 canonical 한 벌뿐이다.

    자연키라 표기가 갈리면 같은 물건이 두 줄이 된다 — 그 방어는 저장소가 아니라
    `MacAddress` 가 지고, 여기서는 그 방어가 저장까지 도달하는지를 잰다.
    """
    repo = _repo(engine)
    repo.create(_device(MacAddress.model_validate(MAC_SENSOR.value.replace(":", "").lower())))

    row = _stored_row(engine, MAC_SENSOR)
    assert row["mac_address"] == MAC_SENSOR.value


def test_creating_the_same_mac_twice_hits_the_primary_key(engine):
    """같은 물건을 두 번 등록하면 PK 가 막는다 — 번역은 등록 유즈케이스의 몫이다.

    저장소가 여기서 도메인 예외로 접으면 기존 에러코드를 재활용하게 되는데, 설계 결정 Q1
    이 그것을 금지했다(중복 MAC 은 **새 코드**). 그래서 이 판에서는 원본이 그대로 올라오는
    것이 계약이고, 그 사실을 못박아 둔다.
    """
    repo = _repo(engine)
    repo.create(_device(MAC_SENSOR))
    with pytest.raises(IntegrityError) as exc:
        repo.create(_device(MAC_SENSOR, device_type=DeviceType.IR_NODE))
    assert "pk_devices" in str(exc.value.orig)


def test_serial_number_uniqueness_is_enforced_but_blank_ones_coexist(engine):
    """`uq_devices_serial_no` 는 값이 있는 것만 막는다 — nullable UNIQUE 의 실물 성질.

    포트 `find_by` docstring 이 그 단서를 지는데, 그 단서가 참인지는 DB 만 안다.
    미기재가 여러 대 공존하지 못하면 대장에 물건을 넣는 것 자체가 막힌다(오늘 실 데이터의
    `serial_no` 는 전부 비어 있다).
    """
    repo = _repo(engine)
    repo.create(_device(MAC_SENSOR, serial_no=None))
    repo.create(_device(MAC_IR, device_type=DeviceType.IR_NODE, serial_no=None))

    repo.create(_device(MAC_HUB, device_type=DeviceType.HUB, serial_no=f"{SERIAL_PREFIX}0001"))
    with pytest.raises(IntegrityError) as exc:
        repo.update(
            mac_address=MAC_SENSOR,
            mutate=lambda device: setattr(device, "serial_no", f"{SERIAL_PREFIX}0001"),
        )
    assert "uq_devices_serial_no" in str(exc.value.orig)


def test_find_by_serial_number_returns_the_single_row(engine):
    repo = _repo(engine)
    repo.create(_device(MAC_SENSOR, serial_no=f"{SERIAL_PREFIX}0007"))

    found = repo.find_by(serial_no=f"{SERIAL_PREFIX}0007")
    assert found is not None
    assert found.mac_address == MAC_SENSOR
    assert repo.find_by(serial_no=f"{SERIAL_PREFIX}없는번호") is None


def test_find_returns_none_when_the_thing_was_never_registered(engine):
    """부재는 예외가 아니라 `None` 이다(설계 결정 D10) — `announce` 게이트가 이 갈래를 탄다."""
    assert _repo(engine).find(mac_address=MAC_ABSENT) is None


def test_find_all_lists_the_whole_register_oldest_first(engine):
    repo = _repo(engine)
    repo.create(_device(MAC_IR, device_type=DeviceType.IR_NODE, created_at=_CREATED + timedelta(days=1)))
    repo.create(_device(MAC_SENSOR))

    listed = [d.mac_address for d in repo.find_all() if d.mac_address.value.startswith(MAC_PREFIX)]
    assert listed == [MAC_SENSOR, MAC_IR]


# ---------------------------------------------------------------------------- #
# U                                                                              #
# ---------------------------------------------------------------------------- #


def test_update_writes_the_retirement_stamp_the_entity_decided(engine):
    """U 의 통짜 UPDATE 가 `Device.retire(now=…)` 가 정한 시각을 실제로 저장한다.

    `updated_at` 을 `func.now()` 로 되돌리면 이 단언이 빨개진다 — 허브 쪽과 갈리는 자리라
    관례를 보고 베끼는 실수가 실제로 가능하다(그쪽은 DB 시계 유지가 §6 판정이다).
    """
    repo = _repo(engine)
    repo.create(_device(MAC_SENSOR))

    updated = repo.update(mac_address=MAC_SENSOR, mutate=lambda device: device.retire(now=_RETIRED))

    assert updated.retired_at == _RETIRED
    row = _stored_row(engine, MAC_SENSOR)
    assert row["retired_at"] == _RETIRED
    assert row["updated_at"] == _RETIRED
    assert row["created_at"] == _CREATED, "C 가 찍은 생성 시각을 U 가 되감았다"


def test_update_leaves_nothing_behind_when_the_callback_raises(engine):
    """콜백이 터지면 UPDATE 가 발행되지 않고 트랜잭션이 되감긴다."""
    repo = _repo(engine)
    repo.create(_device(MAC_SENSOR, note="원래 메모"))

    def _boom(device: Device) -> None:
        device.note = "바뀐 메모"
        raise RuntimeError("콜백 중간 실패")

    with pytest.raises(RuntimeError):
        repo.update(mac_address=MAC_SENSOR, mutate=_boom)

    assert _stored_row(engine, MAC_SENSOR)["note"] == "원래 메모"


def test_update_on_a_missing_row_is_a_typed_404_not_a_silent_success(engine):
    with pytest.raises(AppException) as exc:
        _repo(engine).update(mac_address=MAC_ABSENT, mutate=lambda device: None)
    assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_FOUND


# ---------------------------------------------------------------------------- #
# D                                                                              #
# ---------------------------------------------------------------------------- #


def test_delete_removes_the_row(engine):
    repo = _repo(engine)
    repo.create(_device(MAC_SENSOR))

    repo.delete(mac_address=MAC_SENSOR)

    assert repo.find(mac_address=MAC_SENSOR) is None


def test_delete_on_a_missing_row_is_a_typed_404(engine):
    with pytest.raises(AppException) as exc:
        _repo(engine).delete(mac_address=MAC_ABSENT)
    assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_FOUND


def test_delete_is_blocked_while_a_placement_row_points_at_the_thing(engine):
    """배치 줄이 남은 물건은 지워지지 않는다 — 저장소가 자식을 안 치우는 근거의 실물.

    위층이 배치 유무를 먼저 보고 409 를 내는 것이 정상 경로이고(설계 결정 Q3), 여기 도달
    하는 것은 그 판정과 삭제 사이의 창뿐이다. 그때 조용히 배치가 사라지는 대신 FK 가 막는다.
    """
    repo = _repo(engine)
    repo.create(_device(MAC_HUB, device_type=DeviceType.HUB))
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, null, '대장삭제 방어용 허브', :mac, '1.0.0', 'PROVISIONING')
                """
            ),
            {"id": str(HUB_ID), "mac": MAC_HUB.value},
        )

    with pytest.raises(IntegrityError) as exc:
        repo.delete(mac_address=MAC_HUB)
    assert "fk_hubs_mac_address" in str(exc.value.orig)

    assert repo.find(mac_address=MAC_HUB) is not None, "막혔는데 대장 줄이 사라졌다"


# ---------------------------------------------------------------------------- #
# 락 — 이 어댑터만의 성질                                                          #
# ---------------------------------------------------------------------------- #


def test_for_update_actually_holds_the_row_until_the_boundary_commits(engine):
    """`find(for_update=True)` 의 락이 슬롯 밖까지 이어진다 — **막힌다**를 실물로 잰다.

    허브·노드·에어컨 어댑터는 읽기에 자기 세션을 열어서 그 세션이 닫히는 순간 락이 풀린다
    (그 포트들의 NOTE: *"오늘 이 인자를 켜도 아무것도 안 잠긴다"*). 이 어댑터만 `read_tx()`
    로 주변 경계에 합류해 락이 유지되고, 용도 전환이 그 성질 위에 선다.

    재는 방식(SQL 문자열이 아니라 **시간**):
      스레드 A  `write_tx` 안에서 `for_update=True` 로 읽고 `_HOLD` 만큼 커밋을 늦춘다.
      스레드 B  A 가 읽은 것을 확인한 뒤 같은 행을 UPDATE 한다.
        막힌다  → B 의 소요가 `_HOLD` 에 가깝다
        안 막힌다 → B 가 즉시 끝난다(= 그 인자가 문서에만 사는 상태)
    """
    _HOLD = 0.5

    repo = _repo(engine)
    repo.create(_device(MAC_LOCK))

    held = threading.Event()
    failures: list[BaseException] = []
    elapsed: dict[str, float] = {}

    def _hold_the_device_row():
        try:
            with write_tx(repo.session_factory):
                assert repo.find(mac_address=MAC_LOCK, for_update=True) is not None
                held.set()
                time.sleep(_HOLD)
        except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
            failures.append(exc)
            held.set()

    holder = threading.Thread(target=_hold_the_device_row)
    holder.start()
    try:
        assert held.wait(timeout=10), "A 가 devices 행을 못 잡았다"
        started = time.monotonic()
        with engine.begin() as conn:
            conn.execute(
                text("update devices set note = '경쟁' where mac_address = :mac"),
                {"mac": MAC_LOCK.value},
            )
        elapsed["update"] = time.monotonic() - started
    finally:
        holder.join(timeout=10)

    assert failures == [], f"락을 쥔 스레드가 터졌다: {failures}"
    assert elapsed["update"] >= _HOLD * 0.6, (
        "남의 UPDATE 가 `FOR UPDATE` 로 잡힌 대장 행을 기다리지 않았다 — R 이 주변 경계에 "
        f"합류하지 않는다는 뜻이고, 그러면 `for_update` 가 문서에만 산다(소요 {elapsed['update']:.3f}s)"
    )
