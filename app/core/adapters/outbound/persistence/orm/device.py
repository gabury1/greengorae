"""`devices`/`aircons`/`hubs`/`nodes` declarative 모델.

- FK: `NodeRow.aircon_id → aircons.id`, `NodeRow.hub_id → hubs.id` 유지(AirconRow/HubRow 둘 다
  이 파일 안에서 함께 매핑돼 같은 Base.metadata에서 즉시 해소). `AirconRow.store_id →
  stores.id`·`HubRow.store_id → stores.id`도 D25로 ORM에 선언한다(orm/store.py가 StoreRow를
  매핑한 뒤에야 해소되는 크로스파일 FK — 문자열 대상이라 import 순서 무관, sorted_tables
  정렬 시점엔 배럴이 전 엔티티 등록을 보장).
  `HubRow.mac_address`·`NodeRow.mac_address → devices.mac_address`(20260813_0001)도 같은
  이유로 여기 산다 — **대장 `DeviceRow` 가 같은 파일에 있어 그 자리에서 해소된다.**
- DB CHECK/부분 UNIQUE/UNIQUE 제약을 `__table_args__`에 미러링한다(D25 — ORM이
  스키마 진실원).
- `relationship()` 없음 — device graph read는 raw 유지.

TODO(분리) 한 파일에 네 테이블은 많다. 쪼갠다면 경계는 **물건(`devices`) ↔ 배치(`hubs`/
`nodes`) ↔ 에어컨(`aircons`)** 이고, 옮기는 쪽이 지는 대가는 위 FK 들이 크로스파일이 되는
것뿐이다(문자열 대상이라 import 순서는 여전히 무관하고 배럴이 전량 등록을 보장한다).
지금 한 파일에 두는 이유는 FK 해소가 한 자리에서 끝나서다 — 쪼개는 판은 따로 잡는다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION
from sqlalchemy.orm import Mapped, mapped_column

from app.core.domain.models.device.enums.device_type import DeviceType

from app.core.adapters.outbound.persistence.orm.base import Base


def _sql_values(enum_type) -> str:
    """도메인 enum의 값 목록을 CHECK 제약에 넣을 SQL 리터럴로 만든다.

    값 목록을 손으로 베끼면 도메인과 스키마가 갈린다 — enum에 값이 하나 늘 때 한쪽만
    고치는 사고가 난다. `orm/member.py` 가 같은 이유로 같은 helper 를 든다(어댑터가
    도메인을 참조하는 방향이라 헥사고날 레이어 계약 `adapters → domain.models` 에
    어긋나지 않는다). 실제 DB 반영은 마이그레이션이 별도로 진다.
    """
    return ", ".join(f"'{member.value}'" for member in enum_type)


class DeviceRow(Base):
    """`devices` 테이블 — 기기 대장 한 줄(물건 그 자체).

    도메인 `Device` 와 두 벌인 것이 정상이다 — 저쪽은 폐기·되살림 같은 업무가 바뀔 때,
    이쪽은 스키마가 바뀔 때 바뀐다(`device_type` 이 저쪽은 `DeviceType`, 여기서는 `Text`).

    NOTE **이 레포에서 첫 text PK 다.** 다른 테이블의 PK 는 전부 서버가 채번한 uuid 인데 이
    한 줄만 자연키(MAC)를 쓴다. 근거는 **식별자를 정하는 주체**다 — 물건은 서버가 만들지
    않고 하드웨어가 이미 각인해서 온다. 서버가 따로 채번하면 같은 물건에 이름이 둘이 되고,
    그 둘을 잇는 것이 결국 MAC 이라 uuid 는 한 겹 더 얹은 것에 지나지 않는다. MAC 을
    식별자로 쓰는 자리는 이미 있다 — `announce` 가 MAC 으로 오고 MQTT 토픽이 MAC 이며
    `runtime.command_logs.hub_id` 가 MAC TEXT 다.
    NOTE 자연키의 대가는 **표기가 흔들리면 곧 깨진다**는 것이다(토픽 `aabbccddee01` / DB
    `AA:BB:CC:DD:EE:01`). 그래서 쓰기 경로가 `MacAddress` 값객체(canonical 강제)를 지난다.

    - `hubs`/`nodes` 는 이 대장을 참조하는 **배치**다. 한 MAC 에 배치 줄은 0(창고) 또는 1.
    - `serial_no` 는 nullable UNIQUE — 지금 값이 하나도 없다(Postgres 의 UNIQUE 는 NULL 을
      여러 줄 허용하므로 미기재 여러 대가 공존한다).
    - `firmware_version` 은 **사람이 적는다.** 펌웨어에 버전 체계가 아직 없어 데이터 0이
      정상이고, `hubs`/`nodes` 의 같은 이름 컬럼과 달리 기기 보고로 채워지지 않는다.
      이 칸이 대장의 정본이다.
    - `retired_at` NULL = 보유 중. 폐기는 값 갱신이 아니라 사건이라 PATCH 로 안 만진다.
    """

    __tablename__ = "devices"
    __table_args__ = (
        # 제약 이름은 **완성형 하드코딩**이다. `NAMING_CONVENTION` 에 `ck` 키가 일부러
        # 없어서(base.py 참조) 조합이 아니라 이 이름 그대로 나간다.
        CheckConstraint(f"device_type IN ({_sql_values(DeviceType)})", name="ck_devices_device_type"),
        UniqueConstraint("serial_no", name="uq_devices_serial_no"),
        # 복합 UNIQUE 는 조회용이 아니라 **참조 대상**이다 — `nodes (mac_address, node_type)`
        # 와 `hubs (mac_address, device_kind)` 의 복합 FK 가 이 쌍을 가리켜, "devices 엔 IR
        # 인데 nodes 엔 SENSOR" 와 "한 MAC 이 hubs·nodes 양쪽에 있음" 을 둘 다 불가능하게
        # 만든다. mac_address 가 이미 PK 라 이 제약이 새로 막는 행은 없다.
        UniqueConstraint("mac_address", "device_type", name="uq_devices_mac_address_device_type"),
    )

    mac_address: Mapped[str] = mapped_column(Text, primary_key=True)
    device_type: Mapped[str] = mapped_column(Text)
    serial_no: Mapped[Optional[str]] = mapped_column(Text, default=None)
    model: Mapped[Optional[str]] = mapped_column(Text, default=None)
    firmware_version: Mapped[Optional[str]] = mapped_column(Text, default=None)
    note: Mapped[Optional[str]] = mapped_column(Text, default=None)
    retired_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AirconRow(Base):
    """`aircons` 테이블 — 에어컨 장치."""

    __tablename__ = "aircons"
    __table_args__ = (
        UniqueConstraint("store_id", "name", name="uq_aircons_store_id_name"),
        CheckConstraint("rated_kw is null or rated_kw > 0", name="ck_aircons_rated_kw"),
        CheckConstraint("status IN ('ACTIVE', 'INACTIVE', 'MAINTENANCE')", name="ck_aircons_status"),
        # 존 하나를 소속 에어컨으로 펼치는 경로가 탄다(존 1 → 에어컨 N → IR 노드 N).
        Index("ix_aircons_zone", "zone_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    # zone_id: 배정 전에도 에어컨은 존재한다(존은 나중에 열린다) — nullable.
    # 방향이 반대인 자리다: 존이 에어컨 목록을 품지 않고 에어컨이 자기 존을 가리킨다.
    # 한 에어컨은 두 존에 걸치지 않으므로 관계 테이블이 아니라 컬럼 하나다(20260814_0001).
    zone_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("zones.id"), default=None)
    name: Mapped[str] = mapped_column(Text)
    brand: Mapped[str] = mapped_column(Text)
    protocol: Mapped[str] = mapped_column(Text)
    model: Mapped[Optional[str]] = mapped_column(Text, default=None)
    rated_kw: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), default=None)
    install_location: Mapped[Optional[str]] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(Text, server_default=text("'ACTIVE'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HubRow(Base):
    """`hubs` 테이블 — 매장 게이트웨이(ESP32) 장치.

    NOTE **`hubs` 에는 이 ORM 이 안 지는 컬럼·제약이 셋 있다**(20260813_0001·20260921_0003):
    `device_kind text NOT NULL GENERATED ALWAYS AS ('HUB') STORED` 와 그것을 쓰는 복합 FK
    `(mac_address, device_kind) → devices (mac_address, device_type)`. 생성 컬럼은 DB 가
    값을 정해 INSERT/UPDATE 대상이 될 수 없고, 여기 선언하면 `HubRow` 컬럼 집합이 도메인
    `Hub` 필드 집합과 어긋나 통짜 UPDATE 전제(`test_orm_conventions.py::
    test_stored_columns_and_entity_fields_are_one_to_one`)가 깨진다. 그 한 쌍의 정본은
    마이그레이션이고, 여기 적힌 이 NOTE 가 그 사실의 표지다.

    NOTE **`whitelist_report`(jsonb)·`whitelist_reported_at`(timestamptz)도 같은 이유로
    빠졌다**(허브 화이트리스트 설계 §3 D3, 2026-09-21). `Hub` 엔티티가 이 값을 필드로 안
    갖는다 — 서버가 참조하는 정본이 아니라 허브가 마지막으로 뭐라 했는지를 담는 관측
    스냅샷이라서다. 쓰는 슬롯(`PostgresHubRepository.record_whitelist_report`)·읽는 슬롯
    (`get_whitelist_report`)이 이 두 칼럼을 `sqlalchemy.table()`/`column()` 으로 만든
    전용 가벼운 Core 표현(그 파일 `_hubs_whitelist_columns`)으로 직접 쓰고 읽는 이유가
    이 NOTE 다 — raw `text()` 는 이 레포에서 금지돼 있어(C-1e 래칫) 안 쓴다.
    """

    __tablename__ = "hubs"
    __table_args__ = (
        UniqueConstraint("mac_address", name="uq_hubs_mac_address"),
        CheckConstraint("status IN ('ONLINE', 'OFFLINE', 'PROVISIONING')", name="ck_hubs_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # store_id: 매장 배정 전 MQTT 연결이 먼저 온다(20260608_0001) — nullable.
    store_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("stores.id"), default=None)
    name: Mapped[str] = mapped_column(Text)
    # 배치 줄은 대장에 있는 MAC 만 가리킨다 — 이름은 규약대로 fk_hubs_mac_address_devices.
    mac_address: Mapped[str] = mapped_column(Text, ForeignKey("devices.mac_address"))
    firmware_version: Mapped[str] = mapped_column(Text)
    ip_address: Mapped[Optional[str]] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(Text, server_default=text("'PROVISIONING'"))
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NodeRow(Base):
    """`nodes` 테이블 — 허브에 붙는 센서/IR 노드."""

    __tablename__ = "nodes"
    __table_args__ = (
        UniqueConstraint("mac_address", name="uq_nodes_mac_address"),
        Index(
            "uq_nodes_active_aircon_type",
            "aircon_id",
            "node_type",
            unique=True,
            postgresql_where=text("aircon_id is not null and status in ('ONLINE', 'PROVISIONING')"),
        ),
        CheckConstraint("node_type IN ('SENSOR_NODE', 'IR_NODE')", name="ck_nodes_node_type"),
        CheckConstraint("status IN ('ONLINE', 'OFFLINE', 'PROVISIONING')", name="ck_nodes_status"),
        # 종류 일치를 DB 가 강제한다(20260813_0001) — `nodes.node_type` 은 `devices.device_type`
        # 의 **사본**이고 이 복합 FK 가 사본임을 보장한다("devices 엔 IR 인데 nodes 엔 SENSOR"
        # 가 불가능해진다). 이름은 손으로 적는다 — 규약 템플릿은 첫 컬럼만 보므로 위
        # 단일 FK 와 `fk_nodes_mac_address_devices` 로 이름이 겹친다.
        #
        # NOTE `DEFERRABLE INITIALLY IMMEDIATE` — 이 레포의 첫 DEFERRABLE 이다. 용도 전환
        # (SENSOR_NODE ↔ IR_NODE)은 `devices` 와 `nodes` 를 한 트랜잭션에서 바꿔야 하는데,
        # 복합 FK 는 양방향으로 묶여 **어느 쪽을 먼저 UPDATE 해도 그 순간 위반**이다.
        # INITIALLY IMMEDIATE 라 평소 엄격함은 그대로고, 전환 트랜잭션만
        # `SET CONSTRAINTS ... DEFERRED` 로 검사를 커밋 시점까지 미룬다.
        ForeignKeyConstraint(
            ["mac_address", "node_type"],
            ["devices.mac_address", "devices.device_type"],
            name="fk_nodes_mac_address_node_type_devices",
            deferrable=True,
            initially="IMMEDIATE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # aircon_id: 노드가 허브에 먼저 붙고 에어컨 페어링은 나중(20260608_0001) — nullable.
    aircon_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("aircons.id"), default=None)
    hub_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("hubs.id"))
    name: Mapped[Optional[str]] = mapped_column(Text, default=None)
    # 단일 FK 는 "대장에 있는 MAC 인가", 위 `__table_args__` 의 복합 FK 는 "종류까지 같은가".
    mac_address: Mapped[str] = mapped_column(Text, ForeignKey("devices.mac_address"))
    node_type: Mapped[str] = mapped_column(Text)
    firmware_version: Mapped[str] = mapped_column(Text)
    install_location: Mapped[Optional[str]] = mapped_column(Text, default=None)
    install_note: Mapped[Optional[str]] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(Text, server_default=text("'PROVISIONING'"))
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # TG-159(20260705_0002): 존(센서)별 목표온도 오프셋(℃). DOUBLE PRECISION,
    # NOT NULL server_default 0 — 기존 행은 무회귀(base 그대로).
    setpoint_offset: Mapped[float] = mapped_column(DOUBLE_PRECISION(), server_default=text("0"))
