"""device 행 모양을 엔티티로 세우는 변환기 — 여러 어댑터가 함께 쓴다.

정본 저장소(`postgres_aircon_repository.py`·`postgres_hub_repository.py`·
`postgres_node_repository.py`·`postgres_device_repository.py`)와 조회 구현
(`postgres_device_queries.py`)이 파일 단위로 갈라지면서 서로를 import 할 수 없게 됐다 —
import-linter 독립성 계약이 파일 단위라, 한쪽이 다른 쪽의 private 헬퍼를 부르면 그 계약이
무의미해진다. 같은 행 모양(`hubs`/`nodes`/`aircons`/`devices`)을 같은 엔티티로 세우는 자리가
여럿이므로 그 변환만 여기로 끌어올린다 — `row_converters.py`·`membership_helpers.py`와 같은
선례다.

**소비자는 device 갈래 밖으로도 늘었다** — 존 조회 구현 `postgres_zone_queries.py` 가 배정
에어컨을 세우려고 `to_aircon` 을 쓴다. 그래서 이 파일의 계약은 "device 두 갈래가 공유한다"
가 아니라 **"저 넷의 행을 엔티티로 세우는 자리는 여기 하나"** 다. 새 갈래가 자기 사본을
세우면 컬럼이 하나 늘 때 한쪽만 안다.
`postgres_` 접두사가 없는 파일이라 래칫·독립성 계약 어디에도 걸리지 않는다.

**복원(`to_*`)과 표시(`to_displayed_*`)는 갈라져 있다.** 복원은 저장값 그대로다 —
`status` 에 표시 판정을 구우면 그 엔티티를 쓰기에 재사용하는 순간 판정값이 DB 에 굳는다
(`ReportingDevice.effective_status` docstring 의 "물어보되 담지 않는다", 격자 G-4).
U 슬롯은 통짜 UPDATE 라 한 필드만 강하해도 그 값이 그대로 저장되고, 굳은 `OFFLINE` 은
`uq_nodes_active_aircon_type`(술어 `status in ('ONLINE','PROVISIONING')`)에서 빠져
같은 슬롯에 노드 둘이 저장된다. 그래서 이 파일에서 `to_hub`/`to_node` 는 저장값만 세운다.

**오프라인 임계는 표시 변환기만 인자로 받는다.** 원래는 저장소 인스턴스 속성
(`self.offline_threshold_seconds`·`self.hub_offline_threshold_seconds`)이었는데, 모듈
함수는 그 상태를 못 보므로 호출자가 넘긴다. 어댑터들이 같은 주입값을 받으므로 결과는
같다(정본은 갈린 뒤 각자 자기 엔티티 임계 하나만 쥔다 — 허브 갈래는 hub 임계, 노드
갈래는 node 임계, 에어컨은 임계가 없다). 판정 규칙 자체는 엔티티(`ReportingDevice`)
소유다 — 여기서는 부르기만 한다.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.engine import RowMapping

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node


def to_hub(row: RowMapping) -> Hub:
    """행 → `Hub` **정본 복원**. `status` 는 DB 저장값 그대로다(표시 판정 없음)."""
    return Hub(
        id=row["id"],
        store_id=row["store_id"],
        name=row["name"],
        mac_address=row["mac_address"],
        firmware_version=row["firmware_version"],
        ip_address=row["ip_address"],
        status=row["status"],
        node_count=row.get("node_count", 0) or 0,  # 목록·단건·미할당·upsert에서 채워진다
        last_seen_at=row["last_seen_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_node(row: RowMapping) -> Node:
    """행 → `Node` **정본 복원**. `status` 는 DB 저장값 그대로다(표시 판정 없음)."""
    return Node(
        id=row["id"],
        aircon_id=row["aircon_id"],
        hub_id=row["hub_id"],
        name=row["name"],
        mac_address=row["mac_address"],
        node_type=row["node_type"],
        firmware_version=row["firmware_version"],
        install_location=row["install_location"],
        install_note=row["install_note"],
        # TG-159: 마이그 전 코드 경로(컬럼 부재)·NULL 방어 → 0.0 폴백
        setpoint_offset=float(row.get("setpoint_offset", 0.0) or 0.0),
        status=row["status"],
        last_seen_at=row["last_seen_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_displayed_hub(row: RowMapping, hub_offline_threshold_seconds: int) -> Hub:
    """행 → `Hub` **표시용 사본**. `status` 자리에 lazy 오프라인 판정이 들어간다.

    **읽기 전용이다.** 이 결과를 쓰기(통짜 UPDATE)에 재사용하면 판정값이 DB 에 굳는다.
    복원이 필요하면 `to_hub` 를 쓴다.
    """
    hub = to_hub(row)
    # 판정은 엔티티가 진다 — 저장값을 세운 뒤 물어보고, 그 답을 표시용 사본에만 담는다.
    hub.status = hub.effective_status(
        datetime.now(timezone.utc),
        threshold_seconds=hub_offline_threshold_seconds,
    )
    return hub


def to_displayed_node(row: RowMapping, offline_threshold_seconds: int) -> Node:
    """행 → `Node` **표시용 사본**. `to_displayed_hub` 와 같은 규칙(읽기 전용)."""
    node = to_node(row)
    node.status = node.effective_status(
        datetime.now(timezone.utc),
        threshold_seconds=offline_threshold_seconds,
    )
    return node


def to_device(row: RowMapping) -> Device:
    """행 → `Device` **정본 복원** — 저장값 그대로.

    `mac_address`(text) 와 `device_type`(text) 은 값객체·어휘로 되접힌다. 그 접기가
    복원 경로에서 터지는 것은 **저장된 값이 계약을 벗어났다**는 뜻이라 막지 않는다 —
    관용으로 강하시키면 U 의 통짜 UPDATE 가 그 강하값을 되쓴다(위 `to_hub`/`to_node` 가
    표시 판정을 안 태우는 것과 같은 근거).

    표시 짝(`to_displayed_device`)이 없는 것은 결정이다 — `devices` 에는 `last_seen_at` 도
    `status` 도 없어서 표시 판정으로 갈릴 값 자체가 없다.
    """
    return Device(
        mac_address=row["mac_address"],
        device_type=row["device_type"],
        serial_no=row["serial_no"],
        model=row["model"],
        firmware_version=row["firmware_version"],
        note=row["note"],
        retired_at=row["retired_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_aircon(row: RowMapping) -> Aircon:
    return Aircon(
        id=row["id"],
        store_id=row["store_id"],
        zone_id=row["zone_id"],
        name=row["name"],
        brand=row["brand"],
        protocol=row["protocol"],
        model=row["model"],
        rated_kw=row["rated_kw"],
        install_location=row["install_location"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
