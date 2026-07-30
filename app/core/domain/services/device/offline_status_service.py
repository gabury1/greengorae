"""장비 오프라인 lazy 판정 — **얇은 위임 껍데기**.

🔴 **정본은 여기가 아니다.** 판정은 `models.device.values.offline_policy` 가, 임계는
`Hub`·`Node` 엔티티가 소유한다. 엔티티가 `effective_status(now)` 로 스스로 답할 수 있어야
하는데, 판정이 도메인 서비스에 있으면 엔티티가 그것을 부를 수 없다(models → services 는
역방향). 그래서 판정을 엔티티 아래로 내리고 이 타입은 껍데기만 남겼다.

⚠️ 지우지 않는 이유: 저장소 두 곳(`postgres_device_repository`·`postgres_store_repository`)이
아직 엔티티 없이 raw 값으로 이것을 부른다. 배선이 엔티티를 거치게 되면 그 호출부와 함께
걷는다(격자 G-3).
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.values import offline_policy


class OfflineStatusService:
    """오프라인 lazy 판정 위임 + 장비 종류별 기본 임계(정본은 엔티티)."""

    NODE_OFFLINE_THRESHOLD_SECONDS: int = Node.OFFLINE_THRESHOLD_SECONDS
    HUB_OFFLINE_THRESHOLD_SECONDS: int = Hub.OFFLINE_THRESHOLD_SECONDS

    @staticmethod
    def effective_status(
        status: str,
        last_seen_at: Optional[datetime],
        created_at: Optional[datetime],
        now: datetime,
        threshold_seconds: int,
    ) -> str:
        """`offline_policy.effective_status` 로 그대로 넘긴다.

        위치 인자 시그니처를 유지하는 것은 기존 호출부를 건드리지 않기 위해서다.
        """
        return offline_policy.effective_status(
            status=status,
            last_seen_at=last_seen_at,
            created_at=created_at,
            now=now,
            threshold_seconds=threshold_seconds,
        )
