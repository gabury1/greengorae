"""장비가 살아 있는지 보는 판정의 단일 소유자.

**저장된 상태와 보이는 상태는 다르다.** 허브·노드는 스스로 "나 죽었다"를 알릴 수 없어서,
마지막 수신이 임계보다 오래됐으면 조회 시 오프라인으로 **본다**. 저장값은 건드리지 않는다 —
다음 리포트가 오면 자연히 돌아온다.

허브와 노드가 같은 판정을 임계만 달리 쓴다. 각 엔티티에 따로 적으면 그 순간 사본이
늘어나므로 여기 한 곳에 둔다(격자 G-3 이 세던 것이 바로 그 사본들이다).

⚠️ **짝 — 한쪽을 고치면 다른 쪽도 따라가야 한다.**
파이썬 판정과 SQL 조건을 한 벌로 합칠 수는 없다. 하나는 이미 세운 객체를 보고, 하나는
아직 읽지 않은 행을 거른다. 대신 각각의 소유자를 하나씩 두고, 둘이 같은 뜻이라는 걸 여기
적어 둔다(`persistence/member_clauses` 가 회원 쪽에서 같은 모양이다).

    파이썬  Hub.effective_status(now)   이미 세운 엔티티에게 묻는다
            Node.effective_status(now)
    SQL     아직 소유자가 없다          ← 🔴 부채
            `postgres_store_repository` 의 매장 목록 집계가 같은 판정을 SQL CASE 로
            직접 적는다(`status == "ONLINE"` + `coalesce(last_seen_at, created_at)` 를
            `make_interval` 임계와 비교). 임계·기준시각·coalesce 폴백까지 아래 함수와
            한 글자씩 대응하는데, **그 SQL 은 DB 시계를 쓰고 여기는 앱 시계를 쓴다.**
            `persistence/device_clauses.online_device()` 로 뽑아 회원 쪽과 같은 모양을
            만드는 것이 다음 자리다(격자 G-3).

⚠️ **`values/` 가 아니라 여기 둔 이유**: `values/` 는 Vo 의 자리인데 이건 모듈 함수다
(불변식을 지키는 값이 아니라 판정 하나). 도메인 서비스에 둘 수도 없다 — 엔티티가 그것을
부를 수 없기 때문이다(`models → services` 는 역방향). 엔티티가 `effective_status(now)` 로
스스로 답하려면 판정이 엔티티와 같거나 더 안쪽 층에 있어야 한다.
검토한 다른 자리 둘: ① 엔티티 파일 안 모듈 함수(`member.is_usable_state` 선례) — 허브·노드
**둘**이 쓰므로 어느 한 파일에 넣을 수 없다. ② 임계를 Vo 로 승격(`OfflineThreshold(90)`) —
판정 자체는 여전히 갈 곳이 없어 문제를 미룰 뿐이다.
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

    수신 중(ONLINE)인데 기준 시각이 임계보다 오래되면 끊긴 것으로 본다. 수신 중이 아니거나
    (연결 전·이미 끊김) 기준 시각을 모르면 저장값을 그대로 돌려준다 — 임계는 "살아 있다고
    적힌 것이 사실인가"만 묻는다.

    기준 시각은 `last_seen_at`, 없으면 `created_at` 이다. 갓 등록돼 아직 한 번도 보고하지
    않은 장비에 등록 시각을 유예로 주는 것이다.

    시간대 없는 값은 UTC 로 본다 — 저장소에서 tz 없이 올라온 값을 aware 와 비교하기 위해서다.

    Args:
        status: 저장된 상태.
        last_seen_at: 마지막 수신 시각. 아직 없으면 None.
        created_at: 등록 시각. 기준 시각의 대타.
        now: 판정 시각(앱 서버 시계).
        threshold_seconds: 이보다 오래 조용하면 끊긴 것으로 본다.
    Returns:
        표시용 상태. 저장값을 바꾸지는 않는다.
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
