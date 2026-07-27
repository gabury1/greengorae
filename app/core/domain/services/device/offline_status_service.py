"""장비 오프라인 lazy 판정 정책 (순수 도메인 서비스).

목적: DB에 저장된 status가 ONLINE이어도 마지막 수신(last_seen_at)이 임계보다
      오래됐으면 조회 시 OFFLINE으로 '표시만' 한다. DB status는 불변 —
      다음 리포트/heartbeat 도착 시 자연 복귀한다.
핵심 규칙:
  - 노드 임계(NODE_OFFLINE_THRESHOLD_SECONDS): 센서 리포트 주기 30s×3 = 90초.
  - 허브 임계(HUB_OFFLINE_THRESHOLD_SECONDS): heartbeat(hub_status) 주기 5분×3 = 900초.
    QoS0 heartbeat 1회 유실에 OFFLINE 깜빡임이 없도록 최소 2주기+여유.
  - ONLINE이 아닌 상태(PROVISIONING/OFFLINE)는 임계와 무관하게 그대로 둔다.
  - last_seen_at이 null인 갓 등록 장비는 created_at 기준으로 판정한다.
협력자: app.core.domain.models.device.enums.device_status.DeviceStatus (판정 어휘). 임계값은 설정으로
        주입 가능하되(운영 튜닝), 기본값·판정 로직 자체는 이 도메인이 소유한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.domain.models.device.enums.device_status import DeviceStatus


class OfflineStatusService:
    """오프라인 lazy 판정 규칙 + 장비 종류별 기본 임계."""

    # 노드 오프라인 판정 기본 임계 — 실펌웨어 센서 리포트 주기 30s×3.
    NODE_OFFLINE_THRESHOLD_SECONDS: int = 90
    # 허브 오프라인 판정 기본 임계 — heartbeat(hub_status) 주기 5분×3.
    # QoS0 heartbeat 1회 유실에 OFFLINE 깜빡임이 없도록 최소 2주기+여유.
    HUB_OFFLINE_THRESHOLD_SECONDS: int = 900

    @staticmethod
    def effective_status(
        status: str,
        last_seen_at: Optional[datetime],
        created_at: Optional[datetime],
        now: datetime,
        threshold_seconds: int,
    ) -> str:
        """저장된 status와 마지막 수신 시각으로 '표시용' 상태를 판정한다.

        ONLINE인데 기준 시각(last_seen_at, 없으면 created_at)이 임계보다 오래되면
        OFFLINE으로 본다. ONLINE이 아니거나 기준 시각을 모르면 그대로 반환한다.
        naive datetime은 UTC로 간주 — DB에서 tz 정보 없이 온 값을 aware와 비교 가능하게.

        now는 호출부가 넘기는 앱 서버 시각(datetime.now(timezone.utc)) — 판정을 도메인으로
        회수하며 DB 시각(func.now())을 대체했다. DB/앱 clock skew가 판정에 노출되지만
        표시용(display-only) 상태라 수용한다.
        """
        if status != DeviceStatus.ONLINE:
            return status
        reference = last_seen_at or created_at
        if reference is None:
            return status
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=timezone.utc)
        threshold = now - timedelta(seconds=threshold_seconds)
        if reference < threshold:
            return DeviceStatus.OFFLINE
        return status
