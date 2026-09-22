"""device 행 모양을 엔티티로 세우는 변환기 — 여러 어댑터가 함께 쓴다."""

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
