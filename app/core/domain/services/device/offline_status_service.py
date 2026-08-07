"""domain · Service — 규칙을 소유하지 않는 **얇은 위임 껍데기**. 정본은 여기가 아니다.

오프라인 lazy 판정은 `models.device.ReportingDevice` 가, 장비별 임계는 `Hub`·`Node` 엔티티가
소유한다. 엔티티가 `effective_status(now)` 로 스스로 답하려면 판정이 엔티티 아래에 있어야
한다 — 도메인 서비스에 두면 models → services 가 역방향이라 엔티티가 그것을 못 부른다.

- 소유한 판정 0. 주입받는 포트 0. 인스턴스 상태 0. **부품 규약상 이미 Service 가 아니다**
  (Service.md 의 판정 *"이 코드가 사라지면 업무 규칙이 사라지나?"* 에 아니라고 답한다).
  같은 문서 §1·§7 이 *"상태가 없으면 클래스가 아니라 모듈 함수로 둔다"* 고 못박으므로
  남기더라도 클래스일 이유는 없다.
- 남아 있는 이유는 호출부다. `postgres_store_queries`(존 스냅샷 조립)가 엔티티 없이 raw
  값으로 이것을 부른다 — 그쪽은 `HubView`/`NodeView` 를 세우므로 물어볼 엔티티가 없다.
  저장소 구현들은 이 타입에서 **임계 상수만** 생성자 기본값으로 읽는다(판정은 안 부른다).
- 함수로 내리는 것조차 호출부 4곳을 바꾸므로, "호출부 무변경"이라는 이 껍데기의 존재
  이유와 어긋난다. 호출부를 엔티티로 돌릴 때 클래스째 걷는다(격자 G-3).
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.reporting_device import ReportingDevice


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
        """`ReportingDevice.judge_status` 로 그대로 넘긴다.

        위치 인자 시그니처를 유지하는 것은 기존 호출부를 건드리지 않기 위해서다.
        """
        return ReportingDevice.judge_status(
            status=status,
            last_seen_at=last_seen_at,
            created_at=created_at,
            now=now,
            threshold_seconds=threshold_seconds,
        )
