"""device 어댑터 두 갈래가 함께 쓰는 행→엔티티 변환기.

정본 저장소(`postgres_aircon_repository.py`·`postgres_hub_repository.py`·
`postgres_node_repository.py`)와 조회 구현(`postgres_device_queries.py`)이
파일 단위로 갈라지면서 서로를 import 할 수 없게 됐다 — import-linter 독립성 계약이
파일 단위라, 한쪽이 다른 쪽의 private 헬퍼를 부르면 그 계약이 무의미해진다. 두 파일이
같은 행 모양(`hubs`/`nodes`/`aircons`)을 같은 엔티티로 세우므로 그 변환만 여기로
끌어올린다 — `row_converters.py`·`membership_helpers.py`와 같은 선례다.
`postgres_` 접두사가 없는 파일이라 래칫·독립성 계약 어디에도 걸리지 않는다.

**오프라인 임계는 인자로 받는다.** 원래는 저장소 인스턴스 속성(`self.offline_threshold_seconds`
·`self.hub_offline_threshold_seconds`)이었는데, 모듈 함수는 그 상태를 못 보므로 호출자가
넘긴다. 어댑터들이 같은 주입값을 받으므로 결과는 같다(정본은 갈린 뒤 각자 자기 엔티티
임계 하나만 쥔다 — 허브 갈래는 hub 임계, 노드 갈래는 node 임계, 에어컨은 임계가 없다). 판정 규칙 자체는 여전히 도메인
`OfflineStatusService` 소유다 — 여기서는 부르기만 한다.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.engine import RowMapping

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.offline_status_service import OfflineStatusService


def to_hub(row: RowMapping, hub_offline_threshold_seconds: int) -> Hub:
    return Hub(
        id=row["id"],
        store_id=row["store_id"],
        name=row["name"],
        mac_address=row["mac_address"],
        firmware_version=row["firmware_version"],
        ip_address=row["ip_address"],
        status=OfflineStatusService.effective_status(
            row["status"],
            row["last_seen_at"],
            row["created_at"],
            datetime.now(timezone.utc),
            hub_offline_threshold_seconds,
        ),
        node_count=row.get("node_count", 0) or 0,  # 목록·단건·미등록·upsert에서 채워진다
        last_seen_at=row["last_seen_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_node(row: RowMapping, offline_threshold_seconds: int) -> Node:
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
        status=OfflineStatusService.effective_status(
            row["status"],
            row["last_seen_at"],
            row["created_at"],
            datetime.now(timezone.utc),
            offline_threshold_seconds,
        ),
        last_seen_at=row["last_seen_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def to_aircon(row: RowMapping) -> Aircon:
    return Aircon(
        id=row["id"],
        store_id=row["store_id"],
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
