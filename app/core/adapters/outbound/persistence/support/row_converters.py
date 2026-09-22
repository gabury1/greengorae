"""DB 경계에서 값 모양을 맞추는 변환기 — **읽기·쓰기 양방향**이다."""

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
    # D-row_converters 판정(잔류 — 회수 대상 없음, 방어적 중복): `None`이면 지금
    # 시각으로 채우는 이 기본값은 이미 도메인이 쥔 규칙과 같다 — grep으로 확인한
    # 실제 호출부(`row_converters.py` 모듈 docstring이 명시) 모두 호출 전에
    # 이미 확정된 타임스탬프를 넘긴다: `SensorReport.from_mqtt_payload`
    # (`app/core/ports/contracts/sensor_report.py:60`)가
    # `timestamp=datetime.now(timezone.utc)`로 "노드 시계 불신, 수신 시각을 서버가
    # 확정"하고, `CommandService.send_command`(`command_service.py:97`)가
    # `now = datetime.now(timezone.utc).isoformat()`로 미리 채운다. 즉 옮길 "규칙"이
    # 없다 — 이미 도메인에 있다. 그래도 이 함수 시그니처가 `None`을 타입으로 막지
    # 않아(포트도 마찬가지) 방어망으로 남긴다.
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        # D-row_converters 판정(판정 아님 — 업무 규칙이 아니라 기술적 파싱 방어):
        # naive datetime을 UTC로 간주하는 것은 사업 결정이 아니라 모호한 입력을
        # 다루는 기술적 관례다. `app/core/domain/services/`에 이 규칙을 쥔 곳이
        # 없다(grep 확인) — 애초에 회수할 "업무 판정"이 아니다.
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    raise TypeError(f"Unsupported datetime value: {value!r}")
