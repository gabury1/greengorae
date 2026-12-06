"""캐시 키를 만드는 곳. 키는 프로세스 사이의 계약이라 문자열을 직접 짜지 말고 여기 함수를 부른다.

키는 `gg:` 로 시작한다. 캐시 하나를 여러 용도가 같이 쓰고, 운영 캐시는 DB 번호로 나눌 수 없다.
"""

import zlib
from datetime import datetime, timezone
from uuid import UUID

from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.device.values.mac_address import MacAddress

SERVICE_PREFIX = "gg"

# 진행 중 명령을 나누는 조각 수. 키 이름의 중괄호 안에 조각을 넣어, 같은 조각의 키들이 클러스터에서 같은 슬롯에 놓이게 한다.
SHARD_COUNT = 16

UNSENT_KEY = f"{SERVICE_PREFIX}:unsent"


def command_number_key(hub_mac: str) -> str:
    """허브 하나의 명령 번호 카운터 키. 예: `gg:cmd_id:aabbccddee01`.

    MAC 은 `MacAddress.compact`(콜론 없는 소문자)로 접는다. 표기가 달라도 한 허브는 키 하나다.
    MAC 이 아니면 `ValueError`.
    """
    return f"{SERVICE_PREFIX}:cmd_id:{MacAddress(value=hub_mac).compact}"


def shard_name(index: int) -> str:
    """조각 번호(0 ~ `SHARD_COUNT` - 1)의 이름. 예: `s03`."""
    return f"s{index:02d}"


def shard_names() -> list[str]:
    """조각 이름 전부. 조각을 모두 훑는 읽기가 쓴다."""
    return [shard_name(index) for index in range(SHARD_COUNT)]


def shard_of(command_id: UUID) -> str:
    """명령 id 가 놓이는 조각의 이름. id 의 바이트로 계산하므로 어느 프로세스에서도 같다."""
    return shard_name(zlib.crc32(command_id.bytes) % SHARD_COUNT)


def command_key(command_id: UUID) -> str:
    """진행 중 명령 하나의 해시 키. 예: `gg:{s03}:cmd:<uuid>`."""
    return f"{SERVICE_PREFIX}:{{{shard_of(command_id)}}}:cmd:{command_id}"


def settled_stream_key(shard: str) -> str:
    """조각 하나에서 끝난 명령을 DB 로 내려보내기 전까지 쌓는 스트림 키."""
    return f"{SERVICE_PREFIX}:{{{shard}}}:settled"


def open_set_key(shard: str) -> str:
    """조각 하나의 진행 중 명령 정렬 집합 키. 점수는 만료 시각(epoch 초)이다."""
    return f"{SERVICE_PREFIX}:{{{shard}}}:open"


def ack_key(hub_mac: str, cmd_id: int) -> str:
    """(허브 MAC, 명령 번호) → 명령 id 를 찾는 키. MAC 은 `compact` 로 접는다. MAC 이 아니면 `ValueError`."""
    return f"{SERVICE_PREFIX}:ack:{MacAddress(value=hub_mac).compact}:{cmd_id}"


def latest_key(target_id: UUID, command_type: CommandType) -> str:
    """대상 · 종류별로 가장 나중에 만든 명령의 정렬 키를 두는 키."""
    return f"{SERVICE_PREFIX}:latest:{target_id}:{command_type.value}"


def tick_key(aircon_id: UUID) -> str:
    """에어컨의 가장 나중 자동 틱 명령의 정렬 키를 두는 키."""
    return f"{SERVICE_PREFIX}:tick:{aircon_id}"


def hub_open_key(hub_id: UUID, command_type: CommandType) -> str:
    """허브 · 종류별 진행 중 명령 id 집합 키."""
    return f"{SERVICE_PREFIX}:hubopen:{hub_id}:{command_type.value}"


def sort_time(when: datetime) -> str:
    """UTC 로 바꾼 시각의 고정 폭 문자열. 글자 비교가 곧 시각 비교다."""
    return when.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S.%f")


def sort_key(when: datetime, command_id: UUID) -> str:
    """`(시각, id)` 정렬 키 문자열. 폭이 고정이라 글자 비교가 곧 튜플 비교다. 예: `20261206T010203.000004|<uuid>`."""
    return f"{sort_time(when)}|{str(command_id).lower()}"
