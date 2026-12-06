"""명령 엔티티와 Valkey 해시 칸 사이의 변환. 해시 칸은 전부 문자열이다."""

import json
from datetime import datetime
from enum import Enum
from typing import Mapping
from uuid import UUID

from app.core.domain.models.device.device_command import DeviceCommand

# 엔티티 칸이 아니라 저장소가 해시에 더하는 칸. 엔티티로 되살릴 때 뺀다.
VERSION_FIELD = "ver"
SETTLED_FIELD = "settled"


def _text(value: object) -> str:
    """칸 하나의 값을 해시에 쓸 문자열로. 시각은 시간대가 붙은 ISO, 열거형은 값이다."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def to_fields(command: DeviceCommand) -> list[str]:
    """명령을 `[칸, 값, 칸, 값, …]` 로 편다. 값이 `None` 인 칸은 쓰지 않는다.

    Args:
        command: 저장할 명령.
    Returns:
        스크립트 인자와 `HSET` 에 그대로 실을 수 있는 이름 · 값 번갈아 나열.
    """
    flat: list[str] = []
    for name in DeviceCommand.model_fields:
        value = getattr(command, name)
        if value is None:
            continue
        flat.append(name)
        flat.append(_text(value))
    return flat


def decode_fields(raw: Mapping[bytes | str, bytes | str]) -> dict[str, str]:
    """클라이언트가 bytes 로 준 칸들을 문자열로 푼다."""
    return {_decoded(name): _decoded(value) for name, value in raw.items()}


def _decoded(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


def from_fields(fields: Mapping[str, str]) -> DeviceCommand:
    """해시 칸들에서 명령을 되살린다. 엔티티 검증을 그대로 거치므로 깨진 값은 예외로 올라온다.

    Args:
        fields: `decode_fields` 를 거친 칸들. 저장소 칸(`ver` · `settled`)은 있어도 무시한다.
    Returns:
        되살린 명령.
    Raises:
        ValueError: 칸이 엔티티 검증을 통과하지 못하면(`pydantic.ValidationError` 도 그 하위다).
    """
    values: dict[str, object] = {
        name: value for name, value in fields.items() if name not in (VERSION_FIELD, SETTLED_FIELD)
    }
    if "payload" in values:
        values["payload"] = json.loads(str(values["payload"]))
    if "cmd_id" in values:
        values["cmd_id"] = int(str(values["cmd_id"]))
    return DeviceCommand.model_validate(values)
