# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Service   [폴더: domain/services]
# 왜 이 레이어인가: "ONLINE인데 last_seen이 임계보다 오래되면 OFFLINE으로 본다"는
#   lazy 오프라인 판정은 장비 liveness에 대한 순수 사업 규칙이다. DB status를
#   건드리지 않고(표시만) 임계 초과를 판정할 뿐 — I/O도, 저장소 접근도 없다.
#   노드=센서 리포트 주기, 허브=heartbeat 주기라는 서로 다른 임계 기본값이
#   곧 이 도메인의 규칙이라 저장소가 아니라 여기 한 곳에 못박는다.
# 의존 규칙: domain은 안쪽 끝 — application/adapters/프레임워크를 절대 import 안 함.
#   (순수 값객체와 stdlib만 참조)
# 경계 점검: ✅ import는 stdlib(datetime)와 app.core.domain.models.device.DeviceStatus
#   (순수 값객체)뿐. FastAPI·MQTT·DB·어댑터 참조 0, I/O 0.
# ═══════════════════════════════════════════════════════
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
협력자: app.core.domain.models.device.DeviceStatus (판정 어휘). 임계값은 설정으로
        주입 가능하되(운영 튜닝), 기본값·판정 로직 자체는 이 도메인이 소유한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.domain.models.device import DeviceStatus


class OfflineStatusPolicy:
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
