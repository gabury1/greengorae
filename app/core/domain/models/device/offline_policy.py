"""장비가 살아 있는지 보는 판정의 단일 소유자.

**저장된 상태와 보이는 상태는 다르다.** 허브·노드는 스스로 "나 죽었다"를 알릴 수 없어서,
마지막 수신이 임계보다 오래됐으면 조회 시 오프라인으로 **본다**. 저장값은 건드리지 않는다.
허브와 노드가 임계만 달리 쓰므로 판정은 여기 한 곳에 둔다(격자 G-3 이 세던 사본들).

⚠️ **짝 — 한쪽을 고치면 다른 쪽도 따라가야 한다.**

    파이썬  Hub/Node.effective_status(now)   이미 세운 엔티티에게 묻는다
    SQL     소유자 없음 🔴                    `postgres_store_repository` 의 매장 목록
                                             집계가 같은 판정을 CASE 로 직접 적는다.
                                             임계·기준시각·coalesce 폴백까지 아래와
                                             대응하는데 **그쪽은 DB 시계를 쓴다.**
                                             `persistence/device_clauses` 로 뽑는 것이
                                             다음 자리다(`member_clauses` 가 그 모양).

⚠️ `values/`(Vo 자리)가 아닌 이유: 불변식을 지키는 값이 아니라 판정 하나다. 도메인 서비스에
둘 수도 없다 — 엔티티가 그것을 부를 수 없기 때문이다(`models → services` 는 역방향).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.domain.models.device.enums.device_status import DeviceStatus


def effective_status(
    *,
    status: DeviceStatus | str,
    last_seen_at: Optional[datetime],
    created_at: Optional[datetime],
    now: datetime,
    threshold_seconds: int,
) -> DeviceStatus | str:
    """저장된 상태와 마지막 수신 시각으로 '표시용' 상태를 낸다.

    임계는 "살아 있다고 적힌 것이 사실인가"만 묻는다 — 수신 중이 아니면 저장값 그대로다.
    기준 시각은 `last_seen_at`, 없으면 `created_at`(아직 한 번도 보고 안 한 장비에 주는
    유예). 시간대 없는 값은 UTC 로 본다 — 저장소에서 tz 없이 올라오는 값이 있다.
    """
    if status != DeviceStatus.ONLINE:
        return status
    reference = last_seen_at or created_at
    if reference is None:
        return status
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    if reference < now - timedelta(seconds=threshold_seconds):
        return DeviceStatus.OFFLINE
    return status
