"""DB 경계에서 값 모양을 맞추는 변환기 — **읽기·쓰기 양방향**이다.

도메인 모델을 모르는 것만 담는다. 방향이 섞여 있으니 착각하지 마라:
- `_float`·`_float_or_none`·`_iso_or_none` — **읽기**. DB 행(`Decimal`·`datetime`)을 파이썬/JSON 값으로.
- `_to_utc` — **쓰기**. INSERT 파라미터의 타임스탬프를 aware UTC로 정규화한다.
  호출부 3곳 전부 저장 경로다(`save_sensor_reading`·`save_report`·`save_command_log`).

⚠️ **`_to_utc`는 순수 변환이 아니라 정책을 갖는다** — `None`이면 `now(UTC)`로 채우고,
`str`이면 `fromisoformat`으로 파싱하고, naive면 UTC로 간주하고, 그 외 타입은 `TypeError`다.
"값을 바꾸기만 한다"고 읽으면 안 된다.

🚨 **저장소를 도메인별로 쪼갤 때 이 모듈을 사본으로 만들지 마라.** 이 파일이 존재하는
이유가 그거다 — 이 함수들은 여러 도메인의 메서드가 함께 쓰므로, 저장소를 먼저 쪼개면
어디에 둘지 애매해져 복제가 생긴다. 두 사본이 갈라지면(예: 한쪽만 naive 처리 규칙 변경)
`sensor_readings.measured_at`과 `device_commands.created_at`의 타임존 처리가 서로 달라진다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional


def _float_or_none(value: object) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return value  # type: ignore[return-value]


def _float(value: object) -> float:
    if isinstance(value, Decimal):
        return float(value)
    return value  # type: ignore[return-value]


def _iso_or_none(value: object) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _to_utc(value: object) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    raise TypeError(f"Unsupported datetime value: {value!r}")
